"""Sugerencias opt-in de vacíos documentales como registros separados (CAI-06)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from mason.contracts import SourceRecord, canonical_sha256

from ..core.diagnostics import Diagnostic, DiagnosticSeverity
from ..core.fields import (
    require_bool, require_id, require_text, require_token, require_version,
)
from ..persistence import (
    EntityBatch, PersistenceError, PersistenceStore, RunCreate,
    RunOutputRef, RunStatus,
)
from ..sources import CuratedDocument, DocumentReader, inventory
from .models import GapCoverage, GapSource, GapSuggestion


class GapError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True, kw_only=True, slots=True)
class GapTopicRequest:
    topic: str
    scope: str
    question: str
    sources: tuple[tuple[SourceRecord, CuratedDocument], ...] = ()
    scope_complete: bool = True

    def __post_init__(self) -> None:
        require_token(self.topic, "topic")
        require_text(self.scope, "scope", max_length=500)
        require_text(self.question, "question", max_length=1_000)
        require_bool(self.scope_complete, "scope_complete")
        if type(self.sources) is not tuple:
            raise ValueError("sources must be a tuple")
        for item in self.sources:
            if (
                type(item) is not tuple
                or len(item) != 2
                or not isinstance(item[0], SourceRecord)
                or not isinstance(item[1], CuratedDocument)
            ):
                raise ValueError("each source must be (SourceRecord, CuratedDocument)")


@dataclass(frozen=True, kw_only=True, slots=True)
class GapResult:
    run_id: str
    enabled: bool
    matrix_version: str
    suggestions: tuple[GapSuggestion, ...]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def suggest_gaps(
    *,
    store: PersistenceStore,
    project_id: str,
    run_id: str,
    matrix: tuple[GapTopicRequest, ...] | list[GapTopicRequest],
    enabled: bool = False,
    matrix_version: str = "1.0",
    reader: DocumentReader | None = None,
    now: Callable[[], str] | None = None,
) -> GapResult:
    """Genera solo GapSuggestion; desactivado no crea ningún registro."""
    if not enabled:
        return GapResult(
            run_id=run_id, enabled=False, matrix_version=matrix_version,
            suggestions=(),
        )
    require_id(project_id, "project_id")
    require_id(run_id, "run_id")
    try:
        require_version(matrix_version, "matrix_version")
    except ValueError as exc:
        raise GapError("INVALID_MATRIX", "matrix_version must be a version") from exc
    if type(matrix) not in (tuple, list) or any(
        not isinstance(item, GapTopicRequest) for item in matrix
    ):
        raise GapError("INVALID_MATRIX", "matrix must contain GapTopicRequest entries")
    seen_topics: set[tuple[str, str]] = set()
    timestamp = (now or _now)()
    suggestions: list[GapSuggestion] = []
    for request in matrix:
        if (request.topic, request.scope) in seen_topics:
            raise GapError("INVALID_MATRIX", "duplicate topic and scope in matrix")
        seen_topics.add((request.topic, request.scope))
        inspected: list[GapSource] = []
        seen_sources: set[tuple[str, str]] = set()
        for source, document in request.sources:
            key = (source.source_id, source.source_revision)
            if key in seen_sources:
                raise GapError("INVALID_MATRIX", "duplicate source in topic")
            seen_sources.add(key)
            if source.project_id != project_id or document.project_id != project_id:
                raise GapError("PROJECT_MISMATCH", "inspected source belongs to another project")
            try:
                registered_source = store.get_source(
                    project_id, source.source_id, source.source_revision
                )
                registered_revision = store.get_document_revision(
                    project_id, document.revision.document_id,
                    document.revision.revision_id,
                )
            except PersistenceError as exc:
                raise GapError(
                    "SOURCE_NOT_REGISTERED",
                    "inspected source or revision is not registered",
                ) from exc
            if (
                registered_source != source
                or registered_revision != document.revision
                or source.document_id != document.revision.document_id
                or source.source_id != document.revision.source_id
                or source.source_revision != document.revision.source_revision
            ):
                raise GapError("SOURCE_CHANGED", "inspected source differs from registry")
            if reader is not None and reader.get_document(
                project_id, document.revision.document_id,
                document.revision.revision_id,
            ) != document:
                raise GapError("SOURCE_CHANGED", "reader returned a different document")
            source_inventory = inventory(source, document)
            coverage = (
                GapCoverage.KNOWN
                if source_inventory.state == "complete"
                else GapCoverage.UNKNOWN
            )
            inspected.append(GapSource(
                source_id=source.source_id,
                source_revision=source.source_revision,
                source_digest_sha256=canonical_sha256(source.to_dict()),
                document_id=document.revision.document_id,
                revision_id=document.revision.revision_id,
                revision_digest_sha256=canonical_sha256(document.revision.to_dict()),
                coverage=coverage,
            ))
        if not inspected or any(
            item.coverage is GapCoverage.UNKNOWN for item in inspected
        ):
            coverage = GapCoverage.UNKNOWN
            reason = (
                "Sin fuentes inspeccionadas para el tema."
                if not inspected
                else "Alguna fuente inspeccionada es parcial, sin texto o no autorizada."
            )
        elif not request.scope_complete:
            coverage = GapCoverage.PARTIAL
            reason = "Solo se inspeccionó parte del ámbito declarado."
        else:
            coverage = GapCoverage.KNOWN
            reason = "Cobertura documental conocida en las fuentes inspeccionadas; ausencia no equivale a regla."
        content = {
            "project_id": project_id,
            "run_id": run_id,
            "topic": request.topic,
            "scope": request.scope,
            "question": request.question,
            "coverage": coverage.value,
            "reason": reason,
            "inspected_sources": [item.to_dict() for item in inspected],
            "matrix_version": matrix_version,
            "created_at": timestamp,
        }
        suggestions.append(GapSuggestion(
            gap_id="gap-" + canonical_sha256(content),
            schema_version="1.0",
            project_id=project_id,
            run_id=run_id,
            topic=request.topic,
            scope=request.scope,
            question=request.question,
            coverage=coverage,
            reason=reason,
            inspected_sources=tuple(inspected),
            matrix_version=matrix_version,
            created_at=timestamp,
        ))

    input_sha256 = canonical_sha256({
        "project_id": project_id,
        "matrix_version": matrix_version,
        "matrix": [
            {
                "topic": item.topic,
                "scope": item.scope,
                "question": item.question,
                "scope_complete": item.scope_complete,
                "sources": [
                    {
                        "source": source.to_dict(),
                        "revision": document.revision.to_dict(),
                    }
                    for source, document in item.sources
                ],
            }
            for item in matrix
        ],
    })
    config_sha256 = canonical_sha256({
        "kind": "gap-suggestions",
        "matrix_version": matrix_version,
        "enabled": True,
    })
    policy_sha256 = canonical_sha256({
        "kind": "gap-matrix-policy",
        "project_id": project_id,
        "matrix_version": matrix_version,
    })
    try:
        root = store.create_run(RunCreate(
            run_id=run_id, project_id=project_id, kind="gap-suggestions",
            input_sha256=input_sha256, config_sha256=config_sha256,
            policy_sha256=policy_sha256,
        ))
    except PersistenceError as exc:
        raise GapError(exc.code, exc.message) from exc
    root = store.update_run(
        project_id, run_id, expected_version=root.version,
        status=RunStatus.RUNNING,
    )
    expected_revision = store.get_state(project_id).revision
    try:
        if suggestions:
            store.commit(
                project_id,
                EntityBatch(gap_suggestions=tuple(suggestions)),
                expected_revision=expected_revision,
            )
    except PersistenceError as exc:
        raw_code = getattr(exc.code, "value", exc.code)
        code = (
            str(raw_code)
            if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", str(raw_code))
            else "GAP_COMMIT_FAILED"
        )
        try:
            store.update_run(
                project_id, run_id, expected_version=root.version,
                status=RunStatus.FAILED,
                diagnostics=(Diagnostic(
                    code=code,
                    message=exc.message[:2000],
                    severity=DiagnosticSeverity.ERROR,
                    target_type="gap-run", target_id=run_id,
                ),),
            )
        except PersistenceError:
            pass
        raise
    store.update_run(
        project_id, run_id, expected_version=root.version,
        status=RunStatus.COMPLETED,
        outputs=tuple(
            RunOutputRef(
                artifact_type="gap-suggestion", artifact_id=item.gap_id,
                digest_sha256=item.digest_sha256, locator="sqlite",
            )
            for item in suggestions
        ),
    )
    return GapResult(
        run_id=run_id, enabled=True, matrix_version=matrix_version,
        suggestions=tuple(suggestions),
    )
