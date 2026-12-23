"""Extracción documental explícita con evidencias verificadas y cobertura."""

from __future__ import annotations

import re
from dataclasses import asdict
from pathlib import Path

from mason.contracts import EvidenceSpan, SourceRecord, SpanCoverage, canonical_sha256, exact_text_sha256

from ..core.models import Candidate, CandidateStatus, Modality, Origin, OriginKind
from ..persistence import (
    EntityBatch, PersistenceError, PersistenceErrorCode, PersistenceStore,
    RunCreate, RunOutputRef, RunStatus,
)
from ..prompts import T_EXT_01
from ..providers import (
    ExecutionLimits, ExecutionPolicy, GenerationRequest, Provider,
    ProviderError, ProviderExecutor,
)
from ..sources import Block, CuratedDocument, DocumentReader, SourceError, inventory, verify_span
from .manifest import BlockOutcome, ExtractionManifest, load_manifest, save_manifest

_CUES = {
    Modality.OBLIGATION: re.compile(r"\b(?:debe|deberá|deber[aá]n|obligad[oa]s?|se exige|es obligatorio)\b", re.I),
    Modality.PROHIBITION: re.compile(r"\b(?:prohibid[oa]s?|no debe|no se permite|se proh[ií]be)\b", re.I),
    Modality.PERMISSION: re.compile(r"\b(?:puede|podrá|se permite|autorizad[oa]s?)\b", re.I),
    Modality.PREFERENCE: re.compile(r"\b(?:preferible|se prefiere|se prioriza)\b", re.I),
    Modality.GUIDANCE: re.compile(r"\b(?:se recomienda|conviene|se aconseja)\b", re.I),
}
_EXCEPTION = re.compile(r"\b(?:salvo|excepto|a menos que)\b", re.I)
_CONDITION = re.compile(r"\b(?:si|siempre que|cuando|en caso de)\b", re.I)
_NEGATIVE_EXAMPLE = re.compile(r"\b(?:ejemplo negativo|contraejemplo|ejemplo de lo que no)\b", re.I)
_NON_NORMATIVE_KINDS = frozenset({"example", "context", "definition"})
_MAX_SPAN_CHARS = 10_000  # T-EXT-01 limita los excerpts citados a 10 000 caracteres.


class ExtractionError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _span(source: SourceRecord, document: CuratedDocument, block: Block) -> EvidenceSpan:
    assert block.text is not None
    digest = canonical_sha256({
        "source_id": source.source_id, "source_revision": source.source_revision,
        "revision_id": document.revision.revision_id, "block_id": block.block_id,
        "text_sha256": exact_text_sha256(block.text),
    })
    return EvidenceSpan(
        span_id="span-" + digest, source_id=source.source_id,
        source_revision=source.source_revision, document_id=document.revision.document_id,
        revision_id=document.revision.revision_id,
        derived_sha256=document.revision.derived_sha256, block_id=block.block_id,
        offset_start=0, offset_end=len(block.text), excerpt_sha256=exact_text_sha256(block.text),
        excerpt=block.text, coverage=SpanCoverage.FULL_BLOCK,
        page=block.page, section=block.section, locator=block.locator,
    )


def _validate_explicit(item: dict[str, object], cited_text: str) -> None:
    """Conservative surface guard; CAI-06 must do semantic verification."""
    if _NEGATIVE_EXAMPLE.search(cited_text):
        raise ExtractionError("NON_NORMATIVE_EXAMPLE", "negative example cannot establish a norm")
    modality = Modality(item["modality"])
    if not _CUES[modality].search(cited_text):
        raise ExtractionError("MODALITY_NOT_EXPLICIT", "modality lacks an explicit cue in its citation")
    if modality is not Modality.PROHIBITION and _CUES[Modality.PROHIBITION].search(cited_text):
        raise ExtractionError("MODALITY_CONFLICT", "citation contains a prohibition cue")
    if _EXCEPTION.search(cited_text) and not item["exceptions"]:
        raise ExtractionError("EXCEPTION_OMITTED", "explicit exception was omitted")
    condition_text = re.sub(r"\b(?:salvo|excepto)\s+(?:cuando|si)\b", "", cited_text, flags=re.I)
    if _CONDITION.search(condition_text) and not item["conditions"]:
        raise ExtractionError("CONDITION_OMITTED", "explicit condition was omitted")


def _candidate(
    item: dict[str, object], source: SourceRecord, span: EvidenceSpan, provider_run_id: str,
) -> Candidate:
    evidence = {"project_id": source.project_id, "span_id": span.span_id, "proposal": item}
    return Candidate(
        schema_version="1.1", candidate_id="candidate-" + canonical_sha256(evidence),
        project_id=source.project_id,
        origin=Origin(kind=OriginKind.DOCUMENT_EXPLICIT,
                      evidence_span_ids=(span.span_id,), generator_run_id=provider_run_id),
        suggested_statement=item["statement"], suggested_modality=Modality(item["modality"]),
        suggested_scope=item["scope"], conditions=tuple(item["conditions"]),
        exceptions=tuple(item["exceptions"]), doubts=tuple(item["doubts"]),
        status=CandidateStatus.PROPOSED,
    )


def _get_existing(store: PersistenceStore, project_id: str, kind: str, entity_id: str):
    try:
        if kind == "span":
            return store.get_evidence_span(project_id, entity_id)
        return store.get_candidate(project_id, entity_id)
    except PersistenceError as exc:
        if exc.code == PersistenceErrorCode.ENTITY_NOT_FOUND.value:
            return None
        raise


def extract_explicit(
    *, store: PersistenceStore, reader: DocumentReader, source: SourceRecord,
    document: CuratedDocument, provider: Provider, policy: ExecutionPolicy,
    project_scope: str, run_id: str, manifest_directory: str | Path,
    executor: ProviderExecutor | None = None, settings: dict[str, object] | None = None,
    limits: ExecutionLimits | None = None, max_blocks: int | None = None,
) -> ExtractionManifest:
    """Process one registered document revision; every block is accounted for."""
    if source.project_id != policy.project_id or document.project_id != source.project_id:
        raise ExtractionError("PROJECT_MISMATCH", "source, document and policy must share a project")
    if not project_scope or type(project_scope) is not str:
        raise ExtractionError("INVALID_SCOPE", "project scope must be nonempty text")
    if max_blocks is not None and (type(max_blocks) is not int or max_blocks < 0):
        raise ExtractionError("INVALID_LIMIT", "max_blocks must be a nonnegative integer")
    if store.get_source(source.project_id, source.source_id, source.source_revision) != source:
        raise ExtractionError("SOURCE_CHANGED", "source differs from registered revision")
    if store.get_document_revision(source.project_id, document.revision.document_id, document.revision.revision_id) != document.revision:
        raise ExtractionError("SOURCE_CHANGED", "document revision differs from registered revision")
    if source.source_id != document.revision.source_id or source.source_revision != document.revision.source_revision:
        raise ExtractionError("SOURCE_CHANGED", "source and document revision differ")
    if reader.get_document(source.project_id, document.revision.document_id, document.revision.revision_id) != document:
        raise ExtractionError("SOURCE_CHANGED", "reader returned a different document")
    leaves = document.leaves()
    if len({block.block_id for block in leaves}) != len(leaves):
        raise ExtractionError("DUPLICATE_BLOCK", "document contains duplicate leaf block IDs")
    prior_span_ids = {
        span.span_id for span in store.list_evidence_spans(source.project_id)
        if span.source_id == source.source_id and span.source_revision != source.source_revision
    }
    prior_candidate_ids = tuple(sorted(
        candidate.candidate_id for candidate in store.list_candidates(source.project_id)
        if prior_span_ids.intersection(candidate.origin.evidence_span_ids)
    ))
    inventory_result = inventory(source, document)
    settings = {"temperature": 0} if settings is None else settings
    limits = ExecutionLimits() if limits is None else limits
    descriptor = provider.descriptor
    input_sha256 = canonical_sha256({
        "project_id": source.project_id, "source": source.to_dict(),
        "revision": document.revision.to_dict(), "document_partial": document.partial,
        "blocks": [{"block_id": b.block_id, "text_sha256": exact_text_sha256(b.text) if b.text is not None else None,
                    "kind": b.kind, "partial": b.partial, "page": b.page, "section": b.section,
                    "locator": b.locator} for b in leaves],
    })
    config_sha256 = canonical_sha256({
        "template_sha256": T_EXT_01.template_sha256, "provider": descriptor.to_dict(),
        "project_scope": project_scope, "settings": settings, "limits": asdict(limits),
    })
    policy_sha256 = policy.digest()
    try:
        previous_run = store.get_run(source.project_id, run_id)
    except PersistenceError as exc:
        if exc.code != PersistenceErrorCode.RUN_NOT_FOUND.value:
            raise
        previous_run = None
    previous_outcomes: dict[str, BlockOutcome] = {}
    if previous_run is None:
        run = store.create_run(RunCreate(
            run_id=run_id, project_id=source.project_id, kind="explicit-extraction",
            input_sha256=input_sha256, config_sha256=config_sha256,
            policy_sha256=policy_sha256, prompt_sha256=T_EXT_01.template_sha256,
            provider_id=descriptor.provider_id, model_id=descriptor.model_id,
        ))
        run = store.update_run(source.project_id, run_id, expected_version=run.version, status=RunStatus.RUNNING)
    else:
        if previous_run.kind != "explicit-extraction" or previous_run.status is not RunStatus.PAUSED:
            raise ExtractionError("RUN_NOT_PAUSED", "only a paused extraction run can resume")
        previous_manifest = load_run_manifest(store, manifest_directory, source.project_id, run_id)
        if (input_sha256, config_sha256, policy_sha256) != (
            previous_manifest.input_sha256, previous_manifest.config_sha256,
            previous_manifest.policy_sha256,
        ):
            raise ExtractionError("RUN_INPUT_MISMATCH", "source, configuration or policy changed")
        if tuple(item.block_id for item in previous_manifest.outcomes) != tuple(block.block_id for block in leaves):
            raise ExtractionError("RUN_INPUT_MISMATCH", "document inventory changed")
        previous_outcomes = {item.block_id: item for item in previous_manifest.outcomes}
        if previous_manifest.prior_candidate_ids != prior_candidate_ids:
            raise ExtractionError("RUN_INPUT_MISMATCH", "prior candidate lineage changed")
        run = store.resume_run(
            source.project_id, run_id, input_sha256=input_sha256,
            config_sha256=config_sha256, policy_sha256=policy_sha256,
            expected_version=previous_run.version,
        )
    executor = executor or ProviderExecutor(store)
    outcomes: list[BlockOutcome] = []
    attempted = 0
    for block in leaves:
        prior = previous_outcomes.get(block.block_id)
        if prior is not None and prior.reason != "PENDING":
            outcomes.append(prior)
            continue
        if max_blocks is not None and attempted >= max_blocks:
            outcomes.append(BlockOutcome(block_id=block.block_id, status="omitted", reason="PENDING"))
            continue
        attempted += 1
        if source.language is not None and not (
            source.language.lower() == "es" or source.language.lower().startswith("es-")
        ):
            outcomes.append(BlockOutcome(block_id=block.block_id, status="omitted", reason="UNSUPPORTED_LANGUAGE"))
            continue
        if inventory_result.state != "complete":
            reason = "SOURCE_ACCESS_DENIED" if inventory_result.state == "unauthorized" else "PARTIAL_SOURCE"
            outcomes.append(BlockOutcome(block_id=block.block_id, status="omitted", reason=reason))
            continue
        if not block.text or not block.text.strip() or block.partial:
            outcomes.append(BlockOutcome(block_id=block.block_id, status="omitted", reason="NO_COMPLETE_TEXT"))
            continue
        if len(block.text) > _MAX_SPAN_CHARS:
            outcomes.append(BlockOutcome(block_id=block.block_id, status="omitted", reason="BLOCK_TOO_LONG"))
            continue
        if block.kind in _NON_NORMATIVE_KINDS or _NEGATIVE_EXAMPLE.search(block.text):
            outcomes.append(BlockOutcome(block_id=block.block_id, status="processed", reason="NON_NORMATIVE"))
            continue
        span = _span(source, document, block)
        child_run_id = "call-" + canonical_sha256({"run_id": run_id, "block_id": block.block_id})
        try:
            verify_span(store, reader, source.project_id, span)
            expected_revision = store.get_state(source.project_id).revision
            result = executor.execute(GenerationRequest(
                run_id=child_run_id, parent_run_id=run_id, policy=policy,
                template=T_EXT_01,
                parameters={"project_scope": project_scope,
                            "source_spans_json": [{"span_id": span.span_id, "excerpt": span.excerpt}]},
                settings=settings, sources=(source,), spans=(span,), limits=limits,
            ), provider)
            verified_text = verify_span(store, reader, source.project_id, span)
            payload = result.validated_payload
            if type(payload) is not dict or type(payload.get("candidates")) is not list:
                raise ExtractionError("INVALID_PAYLOAD", "validated response has unexpected shape")
            candidates: list[Candidate] = []
            for item in payload["candidates"]:
                if type(item) is not dict or any(citation["span_id"] != span.span_id for citation in item["citations"]):
                    raise ExtractionError("INVALID_SPAN", "candidate cites an unverified span")
                _validate_explicit(item, verified_text)
                candidates.append(_candidate(item, source, span, child_run_id))
            if len({candidate.candidate_id for candidate in candidates}) != len(candidates):
                raise ExtractionError("DUPLICATE_CANDIDATE", "response repeats a candidate")
            old_span = _get_existing(store, source.project_id, "span", span.span_id)
            if old_span is not None and old_span != span:
                raise ExtractionError("SPAN_COLLISION", "existing span ID has different content")
            new_candidates: list[Candidate] = []
            for candidate in candidates:
                old_candidate = _get_existing(store, source.project_id, "candidate", candidate.candidate_id)
                if old_candidate is None:
                    new_candidates.append(candidate)
                elif (old_candidate.suggested_statement, old_candidate.suggested_modality,
                      old_candidate.suggested_scope, old_candidate.conditions, old_candidate.exceptions,
                      old_candidate.doubts, old_candidate.origin.evidence_span_ids) != (
                      candidate.suggested_statement, candidate.suggested_modality,
                      candidate.suggested_scope, candidate.conditions, candidate.exceptions,
                      candidate.doubts, candidate.origin.evidence_span_ids):
                    raise ExtractionError("CANDIDATE_COLLISION", "candidate ID has different content")
            batch = EntityBatch(
                evidence_spans=(span,) if old_span is None else (),
                candidates=tuple(new_candidates),
            )
            if not batch.is_empty:
                store.commit(source.project_id, batch, expected_revision=expected_revision)
            outcomes.append(BlockOutcome(
                block_id=block.block_id, status="processed", span_id=span.span_id,
                candidate_ids=tuple(candidate.candidate_id for candidate in candidates),
                provider_run_id=child_run_id,
            ))
        except (ProviderError, SourceError, PersistenceError, ExtractionError) as exc:
            outcomes.append(BlockOutcome(
                block_id=block.block_id, status="failed", reason=exc.code.value if hasattr(exc.code, "value") else exc.code,
                provider_run_id=child_run_id,
            ))
    manifest = ExtractionManifest(
        project_id=source.project_id, run_id=run_id, source_id=source.source_id,
        source_revision=source.source_revision, document_revision_id=document.revision.revision_id,
        input_sha256=input_sha256, config_sha256=config_sha256, policy_sha256=policy_sha256,
        outcomes=tuple(outcomes), prior_candidate_ids=prior_candidate_ids,
    )
    try:
        save_manifest(manifest_directory, manifest)
    except OSError:
        store.update_run(source.project_id, run_id, expected_version=run.version, status=RunStatus.FAILED)
        raise
    status = (RunStatus.PAUSED if any(item.reason == "PENDING" for item in manifest.outcomes)
              else RunStatus.COMPLETED if manifest.complete else RunStatus.PARTIAL)
    store.update_run(
        source.project_id, run_id, expected_version=run.version,
        status=status,
        outputs=(RunOutputRef(artifact_type="extraction-manifest", artifact_id=run_id,
                              digest_sha256=manifest.digest_sha256, locator="local-manifest"),),
    )
    return manifest


def load_run_manifest(store: PersistenceStore, directory: str | Path, project_id: str, run_id: str) -> ExtractionManifest:
    """Load only manifests whose digest and identity match a paused or terminal run."""
    run = store.get_run(project_id, run_id)
    if run.status not in (RunStatus.COMPLETED, RunStatus.PARTIAL, RunStatus.PAUSED):
        raise ExtractionError("RUN_INCOMPLETE", "run has no completed manifest")
    manifest = load_manifest(directory, project_id, run_id)
    if not any(output.artifact_type == "extraction-manifest" and output.artifact_id == run_id
               and output.digest_sha256 == manifest.digest_sha256 for output in run.outputs):
        raise ExtractionError("MANIFEST_MISMATCH", "manifest digest differs from run output")
    if (manifest.input_sha256, manifest.config_sha256, manifest.policy_sha256) != (
        run.input_sha256, run.config_sha256, run.policy_sha256
    ):
        raise ExtractionError("MANIFEST_MISMATCH", "manifest inputs differ from run")
    return manifest
