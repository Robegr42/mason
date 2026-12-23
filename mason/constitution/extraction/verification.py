"""Verificación literal y semántica de candidatos (CAI-06)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Callable

from mason.contracts import (
    EvidenceSpan,
    exact_text_sha256,
    canonical_sha256,
)

from ..core.diagnostics import Diagnostic, DiagnosticSeverity
from ..core.models import Candidate, Modality
from ..persistence import (
    EntityBatch, PersistenceError, PersistenceErrorCode, PersistenceStore,
    RunCreate, RunOutputRef, RunStatus,
)
from ..prompts import T_VERIFY_01
from ..providers import (
    ExecutionLimits, ExecutionPolicy, GenerationRequest, Provider,
    ProviderError, ProviderErrorCode, ProviderExecutor,
)
from ..sources import DocumentReader, SourceError, verify_span
from .models import (
    AssessmentMethod,
    AssessmentVerdict,
    CheckOutcome,
    CheckResults,
    EvidenceAssessment,
    SpanReference,
    candidate_digest,
    span_reference,
)


class VerificationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


_MODALITY_CUES: dict[Modality, re.Pattern[str]] = {
    Modality.OBLIGATION: re.compile(
        r"\b(?:debe|deber[aá]|deber[aá]n|obligad[oa]s?|se exige|es obligatorio)\b",
        re.I,
    ),
    Modality.PROHIBITION: re.compile(
        r"\b(?:prohibid[oa]s?|no debe|no se permite|se proh[ií]be)\b", re.I
    ),
    Modality.PERMISSION: re.compile(
        r"\b(?:puede|podr[aá]|se permite|autorizad[oa]s?)\b", re.I
    ),
    Modality.PREFERENCE: re.compile(
        r"\b(?:preferible|se prefiere|se prioriza)\b", re.I
    ),
    Modality.GUIDANCE: re.compile(
        r"\b(?:se recomienda|conviene|se aconseja)\b", re.I
    ),
}
_EXCEPTION_RE = re.compile(r"\b(?:salvo|excepto|a menos que)\b", re.I)
_CONDITION_RE = re.compile(r"\b(?:si|siempre que|cuando|en caso de)\b", re.I)
_NEGATIVE_EXAMPLE_RE = re.compile(
    r"\b(?:ejemplo negativo|contraejemplo|ejemplo de lo que no)\b", re.I
)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text.casefold())
    return "".join(
        character for character in normalized
        if not unicodedata.combining(character)
    )


def _tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for raw in re.findall(r"[a-z0-9]+", _normalize(text)):
        if len(raw) < 4:
            continue
        token = raw
        if token.endswith("es") and len(token) > 5:
            token = token[:-2]
        elif token.endswith("s") and len(token) > 4:
            token = token[:-1]
        tokens.add(token)
    return tokens


def _phrase_supported(phrase: str, text: str) -> bool:
    normalized_phrase = " ".join(_normalize(phrase).split())
    normalized_text = " ".join(_normalize(text).split())
    if not normalized_phrase:
        return False
    if normalized_phrase in normalized_text:
        return True
    phrase_tokens = _tokens(phrase)
    return bool(phrase_tokens) and phrase_tokens.issubset(_tokens(text))


def deterministic_checks(candidate: Candidate, text: str) -> CheckResults:
    """Compara señales evidentes sin declarar equivalencia semántica."""
    if candidate.suggested_modality is None:
        modality = CheckOutcome.NOT_APPLICABLE
    else:
        target = _MODALITY_CUES[candidate.suggested_modality]
        if target.search(text):
            modality = CheckOutcome.SUPPORTED
        elif any(
            cue.search(text)
            for other, cue in _MODALITY_CUES.items()
            if other is not candidate.suggested_modality
        ):
            modality = CheckOutcome.CONTRADICTORY
        else:
            modality = CheckOutcome.INSUFFICIENT

    if candidate.suggested_scope is None:
        scope = CheckOutcome.NOT_APPLICABLE
    else:
        scope_tokens = _tokens(candidate.suggested_scope)
        if not scope_tokens:
            scope = CheckOutcome.INSUFFICIENT
        elif scope_tokens.intersection(_tokens(text)):
            scope = CheckOutcome.SUPPORTED
        else:
            scope = CheckOutcome.PARTIALLY_SUPPORTED

    clean_text = re.sub(
        r"\b(?:salvo|excepto)\s+(?:cuando|si)\b", " ", text, flags=re.I
    )
    if _CONDITION_RE.search(clean_text):
        if not candidate.conditions:
            conditions = CheckOutcome.OMITTED
        elif all(_phrase_supported(item, text) for item in candidate.conditions):
            conditions = CheckOutcome.SUPPORTED
        else:
            conditions = CheckOutcome.PARTIALLY_SUPPORTED
    elif candidate.conditions:
        conditions = CheckOutcome.PARTIALLY_SUPPORTED
    else:
        conditions = CheckOutcome.NOT_APPLICABLE

    if _EXCEPTION_RE.search(text):
        if not candidate.exceptions:
            exceptions = CheckOutcome.OMITTED
        elif all(_phrase_supported(item, text) for item in candidate.exceptions):
            exceptions = CheckOutcome.SUPPORTED
        else:
            exceptions = CheckOutcome.PARTIALLY_SUPPORTED
    elif candidate.exceptions:
        exceptions = CheckOutcome.PARTIALLY_SUPPORTED
    else:
        exceptions = CheckOutcome.NOT_APPLICABLE

    return CheckResults(
        modality=modality,
        scope=scope,
        conditions=conditions,
        exceptions=exceptions,
    )


def verdict_from_checks(checks: CheckResults) -> AssessmentVerdict:
    outcomes = (
        checks.modality, checks.scope, checks.conditions, checks.exceptions,
    )
    if any(item is CheckOutcome.CONTRADICTORY for item in outcomes):
        return AssessmentVerdict.CONTRADICTORY
    if any(item is CheckOutcome.INSUFFICIENT for item in outcomes):
        return AssessmentVerdict.INSUFFICIENT
    if any(
        item in (CheckOutcome.OMITTED, CheckOutcome.PARTIALLY_SUPPORTED)
        for item in outcomes
    ):
        return AssessmentVerdict.PARTIALLY_SUPPORTED
    if any(item is CheckOutcome.SUPPORTED for item in outcomes):
        return AssessmentVerdict.SUPPORTED
    return AssessmentVerdict.INSUFFICIENT


def combine_checks(deterministic: CheckResults, semantic: CheckResults) -> CheckResults:
    def one(left: CheckOutcome, right: CheckOutcome) -> CheckOutcome:
        if CheckOutcome.CONTRADICTORY in (left, right):
            return CheckOutcome.CONTRADICTORY
        if left is CheckOutcome.OMITTED or right is CheckOutcome.OMITTED:
            return CheckOutcome.OMITTED
        if CheckOutcome.INSUFFICIENT in (left, right):
            return CheckOutcome.INSUFFICIENT
        if CheckOutcome.PARTIALLY_SUPPORTED in (left, right):
            return CheckOutcome.PARTIALLY_SUPPORTED
        if left is CheckOutcome.SUPPORTED or right is CheckOutcome.SUPPORTED:
            return CheckOutcome.SUPPORTED
        return CheckOutcome.NOT_APPLICABLE

    return CheckResults(
        modality=one(deterministic.modality, semantic.modality),
        scope=one(deterministic.scope, semantic.scope),
        conditions=one(deterministic.conditions, semantic.conditions),
        exceptions=one(deterministic.exceptions, semantic.exceptions),
    )


def combine_verdict(
    checks: CheckResults,
    semantic_verdict: AssessmentVerdict,
) -> AssessmentVerdict:
    outcomes = (
        checks.modality, checks.scope, checks.conditions, checks.exceptions,
    )
    if (
        semantic_verdict is AssessmentVerdict.CONTRADICTORY
        or any(item is CheckOutcome.CONTRADICTORY for item in outcomes)
    ):
        return AssessmentVerdict.CONTRADICTORY
    if semantic_verdict is AssessmentVerdict.REQUIRES_CONTEXT:
        return AssessmentVerdict.REQUIRES_CONTEXT
    if (
        semantic_verdict is AssessmentVerdict.INSUFFICIENT
        or any(item is CheckOutcome.INSUFFICIENT for item in outcomes)
    ):
        return AssessmentVerdict.INSUFFICIENT
    if any(
        item in (CheckOutcome.OMITTED, CheckOutcome.PARTIALLY_SUPPORTED)
        for item in outcomes
    ) or semantic_verdict is AssessmentVerdict.PARTIALLY_SUPPORTED:
        return AssessmentVerdict.PARTIALLY_SUPPORTED
    if semantic_verdict is AssessmentVerdict.SUPPORTED:
        return AssessmentVerdict.SUPPORTED
    return AssessmentVerdict.INSUFFICIENT


def build_assessment(
    *,
    project_id: str,
    run_id: str,
    candidate: Candidate,
    spans: tuple[SpanReference, ...],
    verdict: AssessmentVerdict,
    method: AssessmentMethod,
    checks: CheckResults,
    reason: str,
    uncertainty: str,
    created_at: str | None = None,
    template_id: str | None = None,
    template_version: str | None = None,
    template_sha256: str | None = None,
    provider_id: str | None = None,
    model_id: str | None = None,
    model_revision: str | None = None,
    provider_run_id: str | None = None,
    shares_extractor_provider_model: bool | None = None,
) -> EvidenceAssessment:
    timestamp = created_at or _now()
    content = {
        "project_id": project_id,
        "run_id": run_id,
        "candidate_id": candidate.candidate_id,
        "candidate_digest_sha256": candidate_digest(candidate),
        "spans": [item.to_dict() for item in spans],
        "verdict": verdict.value,
        "method": method.value,
        "checks": checks.to_dict(),
        "reason": reason,
        "uncertainty": uncertainty,
        "template_id": template_id,
        "template_version": template_version,
        "template_sha256": template_sha256,
        "provider_id": provider_id,
        "model_id": model_id,
        "model_revision": model_revision,
        "provider_run_id": provider_run_id,
        "shares_extractor_provider_model": shares_extractor_provider_model,
        "created_at": timestamp,
    }
    return EvidenceAssessment(
        assessment_id="assessment-" + canonical_sha256(content),
        schema_version="1.0",
        project_id=project_id,
        run_id=run_id,
        candidate_id=candidate.candidate_id,
        candidate_digest_sha256=content["candidate_digest_sha256"],
        spans=spans,
        verdict=verdict,
        method=method,
        checks=checks,
        reason=reason,
        uncertainty=uncertainty,
        template_id=template_id,
        template_version=template_version,
        template_sha256=template_sha256,
        provider_id=provider_id,
        model_id=model_id,
        model_revision=model_revision,
        provider_run_id=provider_run_id,
        shares_extractor_provider_model=shares_extractor_provider_model,
        created_at=timestamp,
    )


def _resolve_candidate(
    store: PersistenceStore, project_id: str, candidate_id: str,
    expected_digest: str | None,
) -> Candidate:
    try:
        candidate = store.get_candidate(project_id, candidate_id)
    except PersistenceError as exc:
        if exc.code == PersistenceErrorCode.ENTITY_NOT_FOUND.value:
            raise VerificationError("CANDIDATE_NOT_FOUND", "candidate is unavailable") from exc
        raise
    if candidate.project_id != project_id:
        raise VerificationError("PROJECT_MISMATCH", "candidate belongs to another project")
    if expected_digest is not None and candidate_digest(candidate) != expected_digest:
        raise VerificationError("CANDIDATE_STALE", "candidate version changed")
    if not candidate.origin.evidence_span_ids:
        raise VerificationError(
            "CANDIDATE_WITHOUT_EVIDENCE", "candidate has no evidence spans"
        )
    return candidate


def _resolve_spans(
    store: PersistenceStore, project_id: str, candidate: Candidate,
) -> tuple[tuple[EvidenceSpan, ...], tuple[SpanReference, ...], tuple]:
    spans: list[EvidenceSpan] = []
    refs: list[SpanReference] = []
    revisions: list[object] = []
    for span_id in candidate.origin.evidence_span_ids:
        try:
            span = store.get_evidence_span(project_id, span_id)
            revision = store.get_document_revision(
                project_id, span.document_id, span.revision_id
            )
        except PersistenceError as exc:
            raise VerificationError(
                "SPAN_UNAVAILABLE", "candidate evidence span is unavailable in project"
            ) from exc
        if (
            revision.source_id, revision.source_revision, revision.document_id,
            revision.revision_id,
        ) != (
            span.source_id, span.source_revision, span.document_id,
            span.revision_id,
        ):
            raise VerificationError(
                "SPAN_UNAVAILABLE", "span and document revision differ"
            )
        try:
            store.get_source(project_id, span.source_id, span.source_revision)
        except PersistenceError as exc:
            raise VerificationError(
                "SPAN_UNAVAILABLE", "span source is unavailable in project"
            ) from exc
        spans.append(span)
        refs.append(span_reference(span, revision))
        revisions.append(revision)
    return tuple(spans), tuple(refs), tuple(revisions)


def _validate_semantic_citations(
    payload: object, spans: tuple[EvidenceSpan, ...],
) -> None:
    if type(payload) is not dict or type(payload.get("citations")) is not list:
        raise VerificationError("INVALID_PROVIDER_RESPONSE", "missing citations")
    by_id = {span.span_id: span for span in spans}
    if not payload["citations"]:
        raise VerificationError("MISSING_EVIDENCE", "verifier returned no citations")
    for citation in payload["citations"]:
        if type(citation) is not dict:
            raise VerificationError("INVALID_PROVIDER_RESPONSE", "invalid citation")
        span = by_id.get(citation.get("span_id"))
        excerpt = citation.get("excerpt")
        if span is None or type(excerpt) is not str or not excerpt:
            raise VerificationError("INVALID_SPAN", "citation references unknown span")
        if span.excerpt is not None and excerpt != span.excerpt:
            raise VerificationError("INVALID_SPAN", "citation excerpt differs from span")
        if exact_text_sha256(excerpt) != span.excerpt_sha256:
            raise VerificationError("INVALID_SPAN", "citation hash differs from span")


def _fail_root(
    store: PersistenceStore, project_id: str, run_id: str, root_version: int,
    code: str, message: str, *, cancelled: bool = False,
) -> None:
    try:
        store.update_run(
            project_id, run_id, expected_version=root_version,
            status=RunStatus.CANCELLED if cancelled else RunStatus.FAILED,
            diagnostics=(Diagnostic(
                code=code, message=message[:2000],
                severity=DiagnosticSeverity.ERROR,
                target_type="verification-run", target_id=run_id,
            ),),
        )
    except PersistenceError:
        pass


def _commit_assessment(
    store: PersistenceStore, project_id: str, run_id: str,
    root_version: int, assessment: EvidenceAssessment,
    expected_revision: int,
) -> EvidenceAssessment:
    try:
        store.commit(
            project_id,
            EntityBatch(evidence_assessments=(assessment,)),
            expected_revision=expected_revision,
        )
    except PersistenceError as exc:
        _fail_root(
            store, project_id, run_id, root_version, "ASSESSMENT_COMMIT_FAILED",
            f"{exc.code}: {exc.message}",
        )
        raise
    store.update_run(
        project_id, run_id, expected_version=root_version,
        status=RunStatus.COMPLETED,
        outputs=(RunOutputRef(
            artifact_type="evidence-assessment",
            artifact_id=assessment.assessment_id,
            digest_sha256=assessment.digest_sha256,
            locator="sqlite",
        ),),
    )
    return assessment


def verify_candidate(
    *,
    store: PersistenceStore,
    reader: DocumentReader,
    candidate_id: str,
    policy: ExecutionPolicy,
    project_scope: str,
    run_id: str,
    provider: Provider | None = None,
    expected_candidate_digest: str | None = None,
    executor: ProviderExecutor | None = None,
    settings: dict[str, object] | None = None,
    limits: ExecutionLimits | None = None,
    should_cancel: Callable[[], bool] | None = None,
    now: Callable[[], str] | None = None,
) -> EvidenceAssessment:
    """Evalúa un candidato exacto; nunca modifica su estado ni lo ratifica."""
    if not isinstance(policy, ExecutionPolicy):
        raise VerificationError("INVALID_POLICY", "policy must be ExecutionPolicy")
    if type(project_scope) is not str or not project_scope.strip():
        raise VerificationError("INVALID_SCOPE", "project scope must be nonempty text")
    project_id = policy.project_id
    candidate = _resolve_candidate(
        store, project_id, candidate_id, expected_candidate_digest
    )
    spans, refs, _revisions = _resolve_spans(store, project_id, candidate)
    sources: list[object] = []
    seen_sources: set[tuple[str, str]] = set()
    for span in spans:
        key = (span.source_id, span.source_revision)
        if key not in seen_sources:
            seen_sources.add(key)
            try:
                sources.append(store.get_source(project_id, *key))
            except PersistenceError as exc:
                raise VerificationError(
                    "SPAN_UNAVAILABLE", "span source is unavailable"
                ) from exc

    settings = {"temperature": 0} if settings is None else settings
    limits = ExecutionLimits() if limits is None else limits
    template = T_VERIFY_01 if provider is not None else None
    descriptor = provider.descriptor if provider is not None else None
    input_sha256 = canonical_sha256({
        "candidate": candidate.to_dict(),
        "spans": [span.to_dict() for span in spans],
        "project_scope": project_scope,
        "template": template.template_sha256 if template is not None else None,
    })
    config_sha256 = canonical_sha256({
        "template_sha256": template.template_sha256 if template is not None else None,
        "provider": descriptor.to_dict() if descriptor is not None else None,
        "settings": settings,
        "limits": asdict(limits),
    })
    policy_sha256 = policy.digest()
    expected_revision = store.get_state(project_id).revision
    try:
        root = store.create_run(RunCreate(
            run_id=run_id, project_id=project_id, kind="evidence-verification",
            input_sha256=input_sha256, config_sha256=config_sha256,
            policy_sha256=policy_sha256,
            prompt_sha256=template.template_sha256 if template is not None else None,
            provider_id=descriptor.provider_id if descriptor is not None else None,
            model_id=descriptor.model_id if descriptor is not None else None,
        ))
    except PersistenceError as exc:
        if exc.code == PersistenceErrorCode.RUN_ALREADY_EXISTS.value:
            raise VerificationError("RUN_ALREADY_EXISTS", "verification run exists") from exc
        raise
    root = store.update_run(
        project_id, run_id, expected_version=root.version,
        status=RunStatus.RUNNING,
    )
    created_at = (now or _now)()

    # Capa determinista: resuelve spans, permisos, revisión y texto exacto.
    verified_texts: list[str] = []
    blocked: SourceError | None = None
    try:
        for span in spans:
            verified_texts.append(verify_span(store, reader, project_id, span))
    except SourceError as exc:
        blocked = exc
    if blocked is not None:
        verdict = (
            AssessmentVerdict.REQUIRES_CONTEXT
            if blocked.code == "PARTIAL_SOURCE"
            else AssessmentVerdict.INSUFFICIENT
        )
        insufficient = CheckOutcome.INSUFFICIENT
        assessment = build_assessment(
            project_id=project_id, run_id=run_id, candidate=candidate,
            spans=refs,
            verdict=verdict,
            method=AssessmentMethod.DETERMINISTIC,
            checks=CheckResults(
                modality=insufficient,
                scope=insufficient,
                conditions=insufficient,
                exceptions=insufficient,
            ),
            reason=f"Verificación literal bloqueada: {blocked.code}.",
            uncertainty="No se consultó al proveedor; la evidencia no es verificable.",
            created_at=created_at,
        )
        return _commit_assessment(
            store, project_id, run_id, root.version, assessment, expected_revision
        )

    text = "\n".join(verified_texts)
    checks = deterministic_checks(candidate, text)
    deterministic_verdict = verdict_from_checks(checks)
    if provider is None:
        assessment = build_assessment(
            project_id=project_id, run_id=run_id, candidate=candidate,
            spans=refs, verdict=deterministic_verdict,
            method=AssessmentMethod.DETERMINISTIC, checks=checks,
            reason="Comprobación literal determinista; sin juicio semántico.",
            uncertainty=(
                "No hubo revisión semántica ni humana; el veredicto no ratifica "
                "la formulación."
            ),
            created_at=created_at,
        )
        return _commit_assessment(
            store, project_id, run_id, root.version, assessment, expected_revision
        )

    assert template is not None and descriptor is not None
    child_run_id = "vcall-" + canonical_sha256({
        "run_id": run_id,
        "candidate_digest": candidate_digest(candidate),
        "spans": [item.to_dict() for item in spans],
    })
    request = GenerationRequest(
        run_id=child_run_id, parent_run_id=run_id,
        kind="evidence-verification-call", policy=policy, template=template,
        parameters={
            "project_scope": project_scope,
            "candidate_json": candidate.to_dict(),
            "source_spans_json": [
                {"span_id": span.span_id, "excerpt": span.excerpt}
                for span in spans
            ],
        },
        settings=settings, sources=tuple(sources), spans=spans, limits=limits,
        should_cancel=should_cancel,
    )
    executor = executor or ProviderExecutor(store)
    try:
        result = executor.execute(request, provider)
    except ProviderError as exc:
        _fail_root(
            store, project_id, run_id, root.version, exc.code.value,
            str(exc), cancelled=exc.code is ProviderErrorCode.PROVIDER_CANCELLED,
        )
        raise
    try:
        payload = result.validated_payload
        _validate_semantic_citations(payload, spans)
        if type(payload) is not dict:
            raise VerificationError("INVALID_PROVIDER_RESPONSE", "invalid payload")
        semantic_verdict = AssessmentVerdict(payload["verdict"])
        raw_checks = payload["checks"]
        semantic_checks = CheckResults(
            modality=CheckOutcome(raw_checks["modality"]),
            scope=CheckOutcome(raw_checks["scope"]),
            conditions=CheckOutcome(raw_checks["conditions"]),
            exceptions=CheckOutcome(raw_checks["exceptions"]),
        )
        semantic_reason = payload["reason"]
        semantic_uncertainty = payload["uncertainty"]
        if type(semantic_reason) is not str or type(semantic_uncertainty) is not str:
            raise VerificationError("INVALID_PROVIDER_RESPONSE", "invalid reason or uncertainty")
    except (VerificationError, KeyError, ValueError, TypeError) as exc:
        code = exc.code if isinstance(exc, VerificationError) else "INVALID_PROVIDER_RESPONSE"
        _fail_root(
            store, project_id, run_id, root.version, code,
            str(exc) or "invalid semantic verifier payload",
        )
        if isinstance(exc, VerificationError):
            raise
        raise VerificationError(code, "invalid semantic verifier payload") from exc

    combined_checks = combine_checks(checks, semantic_checks)
    verdict = combine_verdict(combined_checks, semantic_verdict)
    generator_run = None
    if candidate.origin.generator_run_id is not None:
        try:
            generator_run = store.get_run(project_id, candidate.origin.generator_run_id)
        except PersistenceError:
            generator_run = None
    shares: bool | None
    if generator_run is None:
        shares = None
    else:
        shares = bool(
            generator_run.provider_id == descriptor.provider_id
            and generator_run.model_id == descriptor.model_id
        )
    uncertainty_parts = [
        semantic_uncertainty,
        "Veredicto automático provisional; no ratifica ni aprueba el candidato.",
    ]
    if generator_run is None:
        uncertainty_parts.append("No se pudo comprobar independencia frente al extractor.")
    elif shares:
        uncertainty_parts.append("Comparte proveedor y modelo con el extractor.")
    else:
        uncertainty_parts.append("Proveedor o modelo distinto del extractor.")
    deterministic_summary = (
        f"det: modalidad={checks.modality.value}, ámbito={checks.scope.value}, "
        f"condiciones={checks.conditions.value}, excepciones={checks.exceptions.value}"
    )
    assessment = build_assessment(
        project_id=project_id, run_id=run_id, candidate=candidate, spans=refs,
        verdict=verdict, method=AssessmentMethod.COMBINED, checks=combined_checks,
        reason=f"{semantic_reason} [{deterministic_summary}]",
        uncertainty=" ".join(uncertainty_parts),
        created_at=created_at,
        template_id=template.template_id, template_version=template.version,
        template_sha256=template.template_sha256,
        provider_id=descriptor.provider_id, model_id=descriptor.model_id,
        model_revision=descriptor.model_revision,
        provider_run_id=child_run_id,
        shares_extractor_provider_model=shares,
    )
    return _commit_assessment(
        store, project_id, run_id, root.version, assessment, expected_revision
    )
