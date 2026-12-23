"""Ruta opt-in de extracción documental implícita (CAI-06)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Callable

from mason.contracts import (
    EvidenceSpan,
    SourceRecord,
    canonical_sha256,
    exact_text_sha256,
)

from ..core.diagnostics import Diagnostic, DiagnosticSeverity
from ..core.models import (
    Candidate, CandidateStatus, ContentType, Origin, OriginKind,
)
from ..persistence import (
    EntityBatch, PersistenceError, PersistenceStore, RunCreate,
    RunOutputRef, RunStatus,
)
from ..prompts import PromptTemplate, T_IMPLICIT_01
from ..providers import (
    ExecutionLimits, ExecutionPolicy, GenerationRequest, Provider,
    ProviderError, ProviderExecutor,
)
from ..sources import (
    Block, CuratedDocument, DocumentReader, SourceError, inventory,
    verify_span,
)
from .explicit import _span
from .models import AssessmentMethod, EvidenceAssessment, span_reference
from .verification import (
    VerificationError, build_assessment, deterministic_checks,
    verdict_from_checks,
)

_MAX_SPAN_CHARS = 10_000
_NEGATIVE_EXAMPLE = re.compile(
    r"\b(?:ejemplo negativo|contraejemplo|ejemplo de lo que no)\b", re.I
)


class ProposalError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True, kw_only=True, slots=True)
class ProposalOutcome:
    block_id: str
    status: str
    reason: str | None = None
    span_id: str | None = None
    candidate_ids: tuple[str, ...] = ()
    assessment_ids: tuple[str, ...] = ()
    provider_run_id: str | None = None


@dataclass(frozen=True, kw_only=True, slots=True)
class ProposalResult:
    run_id: str
    enabled: bool
    candidate_ids: tuple[str, ...]
    assessment_ids: tuple[str, ...]
    outcomes: tuple[ProposalOutcome, ...]
    questions: tuple[str, ...] = ()


def _existing(store: PersistenceStore, project_id: str, kind: str, entity_id: str):
    try:
        if kind == "span":
            return store.get_evidence_span(project_id, entity_id)
        if kind == "candidate":
            return store.get_candidate(project_id, entity_id)
        return store.get_evidence_assessment(project_id, entity_id)
    except PersistenceError as exc:
        if exc.code == "ENTITY_NOT_FOUND":
            return None
        raise


def _proposal_candidate(
    *,
    item: dict[str, object],
    source: SourceRecord,
    span: EvidenceSpan,
    child_run_id: str,
    origin_kind: OriginKind,
    content_type: ContentType,
    route: str,
) -> Candidate:
    evidence = {
        "project_id": source.project_id,
        "span_id": span.span_id,
        "origin_kind": origin_kind.value,
        "content_type": content_type.value,
        "route": route,
        "proposal": item,
    }
    return Candidate(
        schema_version="1.1",
        candidate_id="candidate-" + canonical_sha256(evidence),
        project_id=source.project_id,
        origin=Origin(
            kind=origin_kind,
            evidence_span_ids=(span.span_id,),
            generator_run_id=child_run_id,
        ),
        suggested_statement=item["statement"],
        suggested_type=content_type,
        suggested_modality=None,
        rationale=item["rationale"],
        suggested_scope=item["scope"],
        conditions=tuple(item["conditions"]),
        exceptions=tuple(item["exceptions"]),
        doubts=tuple(item["doubts"]),
        status=CandidateStatus.PROPOSED,
    )


def _validate_proposal_citation(item: object, span: EvidenceSpan) -> None:
    if type(item) is not dict:
        raise ProposalError("INVALID_PAYLOAD", "candidate must be an object")
    citations = item.get("citations")
    if type(citations) is not list or not citations:
        raise ProposalError("MISSING_EVIDENCE", "candidate requires a citation")
    for citation in citations:
        if type(citation) is not dict:
            raise ProposalError("INVALID_SPAN", "citation must be an object")
        if citation.get("span_id") != span.span_id:
            raise ProposalError("INVALID_SPAN", "candidate cites an unverified span")
        excerpt = citation.get("excerpt")
        if type(excerpt) is not str:
            raise ProposalError("INVALID_SPAN", "citation excerpt is missing")
        if span.excerpt is not None and excerpt != span.excerpt:
            raise ProposalError("INVALID_SPAN", "citation excerpt differs from span")
        if exact_text_sha256(excerpt) != span.excerpt_sha256:
            raise ProposalError("INVALID_SPAN", "citation hash differs from span")


def _same_candidate_proposal(
    stored: Candidate, proposed: Candidate,
) -> bool:
    """Compara una propuesta sin confundir el run de creación original."""
    return (
        stored.schema_version == proposed.schema_version
        and stored.project_id == proposed.project_id
        and stored.origin.kind is proposed.origin.kind
        and stored.origin.evidence_span_ids == proposed.origin.evidence_span_ids
        and stored.suggested_statement == proposed.suggested_statement
        and stored.suggested_type is proposed.suggested_type
        and stored.suggested_modality is proposed.suggested_modality
        and stored.rationale == proposed.rationale
        and stored.diagnostics == proposed.diagnostics
        and stored.status is proposed.status
        and stored.suggested_scope == proposed.suggested_scope
        and stored.conditions == proposed.conditions
        and stored.exceptions == proposed.exceptions
        and stored.doubts == proposed.doubts
    )


def _run_proposal_route(
    *,
    store: PersistenceStore,
    reader: DocumentReader,
    source: SourceRecord,
    document: CuratedDocument,
    provider: Provider,
    policy: ExecutionPolicy,
    project_scope: str,
    run_id: str,
    enabled: bool,
    template: PromptTemplate,
    origin_kind: OriginKind,
    content_type: ContentType,
    route: str,
    executor: ProviderExecutor | None = None,
    settings: dict[str, object] | None = None,
    limits: ExecutionLimits | None = None,
    should_cancel: Callable[[], bool] | None = None,
    now: Callable[[], str] | None = None,
) -> ProposalResult:
    if not enabled:
        return ProposalResult(
            run_id=run_id, enabled=False, candidate_ids=(),
            assessment_ids=(), outcomes=(), questions=(),
        )
    if source.project_id != policy.project_id or document.project_id != source.project_id:
        raise ProposalError("PROJECT_MISMATCH", "source, document and policy must share a project")
    if type(project_scope) is not str or not project_scope.strip():
        raise ProposalError("INVALID_SCOPE", "project scope must be nonempty text")
    try:
        registered_source = store.get_source(
            source.project_id, source.source_id, source.source_revision
        )
        registered_revision = store.get_document_revision(
            source.project_id, document.revision.document_id,
            document.revision.revision_id,
        )
    except PersistenceError as exc:
        raise ProposalError("SOURCE_CHANGED", "source or revision is not registered") from exc
    if registered_source != source or registered_revision != document.revision:
        raise ProposalError("SOURCE_CHANGED", "source differs from registered revision")
    if source.source_id != document.revision.source_id or source.source_revision != document.revision.source_revision:
        raise ProposalError("SOURCE_CHANGED", "source and document revision differ")
    if reader.get_document(
        source.project_id, document.revision.document_id,
        document.revision.revision_id,
    ) != document:
        raise ProposalError("SOURCE_CHANGED", "reader returned a different document")
    leaves = document.leaves()
    if len({block.block_id for block in leaves}) != len(leaves):
        raise ProposalError("DUPLICATE_BLOCK", "document contains duplicate leaf block IDs")
    source_inventory = inventory(source, document)
    settings = {"temperature": 0} if settings is None else settings
    limits = ExecutionLimits() if limits is None else limits
    descriptor = provider.descriptor
    input_sha256 = canonical_sha256({
        "project_id": source.project_id,
        "source": source.to_dict(),
        "revision": document.revision.to_dict(),
        "document_partial": document.partial,
        "route": route,
        "blocks": [
            {
                "block_id": block.block_id,
                "text_sha256": (
                    exact_text_sha256(block.text)
                    if block.text is not None else None
                ),
                "kind": block.kind,
                "partial": block.partial,
                "page": block.page,
                "section": block.section,
                "locator": block.locator,
            }
            for block in leaves
        ],
    })
    config_sha256 = canonical_sha256({
        "template_sha256": template.template_sha256,
        "provider": descriptor.to_dict(),
        "project_scope": project_scope,
        "settings": settings,
        "limits": asdict(limits),
        "origin_kind": origin_kind.value,
        "content_type": content_type.value,
        "route": route,
    })
    policy_sha256 = policy.digest()
    root = store.create_run(RunCreate(
        run_id=run_id, project_id=source.project_id, kind=route,
        input_sha256=input_sha256, config_sha256=config_sha256,
        policy_sha256=policy_sha256, prompt_sha256=template.template_sha256,
        provider_id=descriptor.provider_id, model_id=descriptor.model_id,
    ))
    root = store.update_run(
        source.project_id, run_id, expected_version=root.version,
        status=RunStatus.RUNNING,
    )
    executor = executor or ProviderExecutor(store)
    outcomes: list[ProposalOutcome] = []
    questions: list[str] = []
    diagnostics: list[Diagnostic] = []

    def note_omitted(block_id: str, reason: str) -> None:
        outcomes.append(ProposalOutcome(
            block_id=block_id, status="omitted", reason=reason,
        ))
        diagnostics.append(Diagnostic(
            code=reason,
            message=f"Bloque omitido sin propuesta: {reason}.",
            severity=DiagnosticSeverity.WARNING,
            target_type="proposal-run", target_id=run_id,
        ))

    all_candidate_ids: list[str] = []
    all_assessment_ids: list[str] = []
    assessment_outputs: list[RunOutputRef] = []
    for block in leaves:
        if source.language is not None and not (
            source.language.lower() == "es"
            or source.language.lower().startswith("es-")
        ):
            note_omitted(block.block_id, "UNSUPPORTED_LANGUAGE")
            continue
        if source_inventory.state != "complete":
            reason = (
                "SOURCE_ACCESS_DENIED"
                if source_inventory.state == "unauthorized"
                else "PARTIAL_SOURCE"
            )
            note_omitted(block.block_id, reason)
            continue
        if not block.text or not block.text.strip() or block.partial:
            note_omitted(block.block_id, "NO_COMPLETE_TEXT")
            continue
        if len(block.text) > _MAX_SPAN_CHARS:
            note_omitted(block.block_id, "BLOCK_TOO_LONG")
            continue
        if _NEGATIVE_EXAMPLE.search(block.text):
            outcomes.append(ProposalOutcome(
                block_id=block.block_id, status="processed",
                reason="NON_NORMATIVE",
            ))
            continue
        span = _span(source, document, block)
        child_run_id = "pcall-" + canonical_sha256({
            "run_id": run_id, "block_id": block.block_id, "route": route,
        })
        try:
            verify_span(store, reader, source.project_id, span)
            expected_revision = store.get_state(source.project_id).revision
            result = executor.execute(GenerationRequest(
                run_id=child_run_id, parent_run_id=run_id,
                kind=route + "-call", policy=policy, template=template,
                parameters={
                    "project_scope": project_scope,
                    "source_spans_json": [
                        {"span_id": span.span_id, "excerpt": span.excerpt}
                    ],
                },
                settings=settings, sources=(source,), spans=(span,),
                limits=limits, should_cancel=should_cancel,
            ), provider)
            verified_text = verify_span(store, reader, source.project_id, span)
            payload = result.validated_payload
            if (
                type(payload) is not dict
                or type(payload.get("candidates")) is not list
                or type(payload.get("questions")) is not list
            ):
                raise ProposalError("INVALID_PAYLOAD", "unexpected proposal shape")
            block_questions: list[str] = []
            for question in payload["questions"]:
                if type(question) is not str or not question.strip():
                    raise ProposalError("INVALID_PAYLOAD", "invalid review question")
                block_questions.append(question)
            proposed_candidates: list[Candidate] = []
            for item in payload["candidates"]:
                _validate_proposal_citation(item, span)
                assert type(item) is dict
                proposed_candidates.append(_proposal_candidate(
                    item=item, source=source, span=span,
                    child_run_id=child_run_id, origin_kind=origin_kind,
                    content_type=content_type, route=route,
                ))
            if len({item.candidate_id for item in proposed_candidates}) != len(proposed_candidates):
                raise ProposalError("DUPLICATE_CANDIDATE", "response repeats a candidate")
            old_span = _existing(store, source.project_id, "span", span.span_id)
            if old_span is not None and old_span != span:
                raise ProposalError("SPAN_COLLISION", "existing span has different content")
            new_candidates: list[Candidate] = []
            new_assessments: list[EvidenceAssessment] = []
            resolved_candidates: list[Candidate] = []
            assessments: list[EvidenceAssessment] = []
            for proposed in proposed_candidates:
                old = _existing(
                    store, source.project_id, "candidate", proposed.candidate_id
                )
                if old is None:
                    stored_candidate = proposed
                    new_candidates.append(proposed)
                elif _same_candidate_proposal(old, proposed):
                    stored_candidate = old
                else:
                    raise ProposalError(
                        "CANDIDATE_COLLISION",
                        "candidate ID has different content",
                    )
                checks = deterministic_checks(stored_candidate, verified_text)
                verdict = verdict_from_checks(checks)
                assessment = build_assessment(
                    project_id=source.project_id, run_id=run_id,
                    candidate=stored_candidate,
                    spans=(span_reference(span, document.revision),),
                    verdict=verdict, method=AssessmentMethod.DETERMINISTIC,
                    checks=checks,
                    reason=(
                        "Valor declarado con cita literal verificada; "
                        "sin ratificación."
                        if origin_kind is OriginKind.VALUE_INDUCTION
                        else "Propuesta implícita con cita literal verificada; "
                        "sin ratificación."
                    ),
                    uncertainty=(
                        "Valor propuesto sin modalidad normativa; la evidencia "
                        "requiere revisión humana."
                        if origin_kind is OriginKind.VALUE_INDUCTION
                        else "Candidato propuesto no normativo; la evidencia "
                        "indirecta requiere revisión humana."
                    ),
                    created_at=(now or _default_now)(),
                )
                old_assessment = _existing(
                    store, source.project_id, "assessment",
                    assessment.assessment_id,
                )
                if old_assessment is not None and old_assessment != assessment:
                    raise ProposalError(
                        "ASSESSMENT_COLLISION",
                        "assessment ID has different content",
                    )
                if old_assessment is None:
                    new_assessments.append(assessment)
                resolved_candidates.append(stored_candidate)
                assessments.append(assessment)
            batch = EntityBatch(
                evidence_spans=(span,) if old_span is None else (),
                candidates=tuple(new_candidates),
                evidence_assessments=tuple(new_assessments),
            )
            if not batch.is_empty:
                store.commit(
                    source.project_id, batch,
                    expected_revision=expected_revision,
                )
            for question in block_questions:
                questions.append(question)
                diagnostics.append(Diagnostic(
                    code="REVIEW_QUESTION",
                    message=f"Evidencia insuficiente: {question}"[:2000],
                    severity=DiagnosticSeverity.WARNING,
                    target_type="proposal-run", target_id=run_id,
                ))
            for assessment in assessments:
                all_assessment_ids.append(assessment.assessment_id)
                assessment_outputs.append(RunOutputRef(
                    artifact_type="evidence-assessment",
                    artifact_id=assessment.assessment_id,
                    digest_sha256=assessment.digest_sha256,
                    locator="sqlite",
                ))
            for candidate in resolved_candidates:
                all_candidate_ids.append(candidate.candidate_id)
            outcomes.append(ProposalOutcome(
                block_id=block.block_id, status="processed",
                span_id=span.span_id,
                candidate_ids=tuple(item.candidate_id for item in resolved_candidates),
                assessment_ids=tuple(item.assessment_id for item in assessments),
                provider_run_id=child_run_id,
            ))
        except (
            ProviderError, SourceError, PersistenceError, VerificationError,
            ProposalError, ValueError,
        ) as exc:
            raw_code = getattr(exc, "code", "PROPOSAL_FAILED")
            if hasattr(raw_code, "value"):
                raw_code = raw_code.value
            raw_code = str(raw_code)
            code = (
                raw_code
                if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", raw_code)
                else "PROPOSAL_FAILED"
            )
            outcomes.append(ProposalOutcome(
                block_id=block.block_id, status="failed", reason=code,
                provider_run_id=child_run_id,
            ))
            diagnostics.append(Diagnostic(
                code=code,
                message=str(exc)[:2000],
                severity=DiagnosticSeverity.ERROR,
                target_type="proposal-run", target_id=run_id,
            ))
    status = (
        RunStatus.PARTIAL
        if (
            not outcomes
            or any(item.status != "processed" for item in outcomes)
            or bool(questions)
        )
        else RunStatus.COMPLETED
    )
    store.update_run(
        source.project_id, run_id, expected_version=root.version,
        status=status, outputs=tuple(assessment_outputs),
        diagnostics=tuple(diagnostics),
    )
    return ProposalResult(
        run_id=run_id, enabled=True,
        candidate_ids=tuple(all_candidate_ids),
        assessment_ids=tuple(all_assessment_ids),
        outcomes=tuple(outcomes), questions=tuple(questions),
    )


def _default_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def extract_implicit(
    *,
    store: PersistenceStore,
    reader: DocumentReader,
    source: SourceRecord,
    document: CuratedDocument,
    provider: Provider,
    policy: ExecutionPolicy,
    project_scope: str,
    run_id: str,
    enabled: bool = False,
    executor: ProviderExecutor | None = None,
    settings: dict[str, object] | None = None,
    limits: ExecutionLimits | None = None,
    should_cancel: Callable[[], bool] | None = None,
    now: Callable[[], str] | None = None,
) -> ProposalResult:
    """Ruta opt-in; con enabled=False no escribe ni invoca al proveedor."""
    return _run_proposal_route(
        store=store, reader=reader, source=source, document=document,
        provider=provider, policy=policy, project_scope=project_scope,
        run_id=run_id, enabled=enabled, template=T_IMPLICIT_01,
        origin_kind=OriginKind.DOCUMENT_IMPLICIT,
        content_type=ContentType.BEHAVIORAL_PRINCIPLE,
        route="implicit-extraction", executor=executor, settings=settings,
        limits=limits, should_cancel=should_cancel, now=now,
    )
