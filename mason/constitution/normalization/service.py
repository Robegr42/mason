"""Conservative, offline normalization with immutable lineage and CAS."""

from __future__ import annotations

import re
from collections import defaultdict

from mason.contracts.canonical import canonical_sha256

from ..core.diagnostics import Diagnostic
from ..core.models import Candidate
from ..persistence import PersistenceError, PersistenceStore, RunCreate, RunOutputRef, RunStatus
from .lexical import ALGORITHM_VERSION, exact_fingerprint, normalize_search, propose_pairs
from .models import (
    AssessmentRef, AtomizationSuggestion, CandidateView, DuplicateCluster,
    NormalizationRun, PairSuggestion, SourceRef,
)

_NEGATION = re.compile(r"\b(?:no|nunca|jam[aá]s|sin)\b", re.I)
_CONNECTOR = re.compile(r"\s+(y|o)\s+", re.I)


class NormalizationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _view(store: PersistenceStore, candidate: Candidate, language: str) -> CandidateView:
    project_id = candidate.project_id
    digest = canonical_sha256(candidate.to_dict())
    sources: list[SourceRef] = []
    for span_id in sorted(candidate.origin.evidence_span_ids):
        span = store.get_evidence_span(project_id, span_id)
        source = store.get_source(project_id, span.source_id, span.source_revision)
        revision = store.get_document_revision(project_id, span.document_id, span.revision_id)
        if source.language is not None and source.language.lower().split("-")[0] != language.lower().split("-")[0]:
            raise NormalizationError("LANGUAGE_MISMATCH", "source language differs from normalization language")
        sources.append(SourceRef(
            span_id=span.span_id, span_digest_sha256=canonical_sha256(span.to_dict()),
            source_id=span.source_id, source_revision=span.source_revision,
            source_digest_sha256=canonical_sha256(source.to_dict()),
            document_id=span.document_id, revision_id=span.revision_id,
            revision_digest_sha256=canonical_sha256(revision.to_dict()),
        ))
    assessments = tuple(sorted((
        AssessmentRef(assessment_id=item.assessment_id,
                      digest_sha256=item.digest_sha256, verdict=item.verdict.value)
        for item in store.list_evidence_assessments(project_id, candidate_id=candidate.candidate_id)
        if item.candidate_digest_sha256 == digest
    ), key=lambda item: item.assessment_id))
    return CandidateView(
        candidate_id=candidate.candidate_id, candidate_digest_sha256=digest,
        original_statement=candidate.suggested_statement,
        search_statement=normalize_search(candidate.suggested_statement),
        language=language, algorithm_version=ALGORITHM_VERSION,
        fingerprint_sha256=exact_fingerprint(candidate, language=language),
        content_type=candidate.suggested_type.value if candidate.suggested_type else None,
        modality=candidate.suggested_modality.value if candidate.suggested_modality else None,
        scope=candidate.suggested_scope, conditions=candidate.conditions,
        exceptions=candidate.exceptions, doubts=candidate.doubts,
        origin_kind=candidate.origin.kind.value, candidate_status=candidate.status.value,
        rationale=candidate.rationale, sources=tuple(sources), assessments=assessments,
    )


def _clusters(run_id: str, views: tuple[CandidateView, ...]) -> tuple[DuplicateCluster, ...]:
    grouped: dict[str, list[CandidateView]] = defaultdict(list)
    for view in views:
        grouped[view.fingerprint_sha256].append(view)
    clusters: list[DuplicateCluster] = []
    for fingerprint, members in sorted(grouped.items()):
        if len(members) < 2:
            continue
        members.sort(key=lambda item: item.candidate_id)
        sources = {ref.span_id: ref for view in members for ref in view.sources}
        assessments = {ref.assessment_id: ref for view in members for ref in view.assessments}
        member_ids = tuple(view.candidate_id for view in members)
        clusters.append(DuplicateCluster(
            cluster_id="cluster-" + canonical_sha256({"run_id": run_id, "fingerprint": fingerprint,
                                                     "members": member_ids}),
            fingerprint_sha256=fingerprint, member_ids=member_ids,
            member_digests=tuple(view.candidate_digest_sha256 for view in members),
            sources=tuple(sources[key] for key in sorted(sources)),
            assessments=tuple(assessments[key] for key in sorted(assessments)),
        ))
    return tuple(clusters)


def _pairs(
    run_id: str, candidates: tuple[Candidate, ...], views: tuple[CandidateView, ...],
    max_posting: int,
) -> tuple[tuple[PairSuggestion, ...], int]:
    by_id = {view.candidate_id: view for view in views}
    retrieved = propose_pairs(candidates, max_posting=max_posting)
    proposals: list[PairSuggestion] = []
    for left_id, right_id, score in retrieved:
        left, right = by_id[left_id], by_id[right_id]
        if left.fingerprint_sha256 == right.fingerprint_sha256:
            continue
        reasons: list[str] = []
        if left.modality != right.modality:
            reasons.append("MODALITY_DIFF")
        if left.scope != right.scope:
            reasons.append("SCOPE_DIFF")
        if left.conditions != right.conditions:
            reasons.append("CONDITION_DIFF")
        if left.exceptions != right.exceptions:
            reasons.append("EXCEPTION_DIFF")
        if bool(_NEGATION.search(left.search_statement)) != bool(_NEGATION.search(right.search_statement)):
            reasons.append("NEGATION_DIFF")
        if left.origin_kind != right.origin_kind:
            reasons.append("ORIGIN_DIFF")
        classification = "uncertain" if reasons or score < 0.5 else "overlaps"
        if not reasons:
            reasons.append("LEXICAL_SIMILARITY")
        proposals.append(PairSuggestion(
            pair_id="pair-" + canonical_sha256({"run_id": run_id, "left": left_id, "right": right_id}),
            left_candidate_id=left_id, right_candidate_id=right_id,
            score_basis_points=round(score * 10_000), classification=classification,
            reasons=tuple(reasons),
        ))
    return tuple(proposals), len(retrieved)


def _atomizations(run_id: str, views: tuple[CandidateView, ...]) -> tuple[AtomizationSuggestion, ...]:
    suggestions: list[AtomizationSuggestion] = []
    for view in views:
        parts = _CONNECTOR.split(view.original_statement)
        if len(parts) != 3 or not parts[0].strip() or not parts[2].strip():
            continue
        operator = "and" if parts[1].casefold() == "y" else "or"
        suggestions.append(AtomizationSuggestion(
            suggestion_id="atom-" + canonical_sha256({"run_id": run_id, "candidate_id": view.candidate_id,
                                                       "digest": view.candidate_digest_sha256}),
            candidate_id=view.candidate_id, candidate_digest_sha256=view.candidate_digest_sha256,
            operator=operator, parts=(parts[0].strip(), parts[2].strip()),
            conditions=view.conditions, exceptions=view.exceptions,
        ))
    return tuple(suggestions)


def normalize_project(
    *, store: PersistenceStore, project_id: str, run_id: str,
    language: str = "es", max_posting: int = 100,
    max_candidates: int = 500, policy_sha256: str | None = None,
) -> NormalizationRun:
    """Build and persist one immutable, review-only analysis of a project."""
    if type(max_candidates) is not int or max_candidates < 1:
        raise NormalizationError("INVALID_LIMIT", "max_candidates must be positive")
    if type(max_posting) is not int or max_posting < 2:
        raise NormalizationError("INVALID_LIMIT", "max_posting must be at least 2")
    if type(language) is not str or not language.strip():
        raise NormalizationError("INVALID_LANGUAGE", "language must be explicit")
    state = store.get_state(project_id)
    project = store.get_project(project_id)
    candidates = tuple(sorted(store.list_candidates(project_id), key=lambda item: item.candidate_id))
    if len(candidates) > max_candidates:
        raise NormalizationError("TOO_MANY_CANDIDATES", "project exceeds bounded lexical batch")
    views = tuple(_view(store, candidate, language) for candidate in candidates)
    input_sha256 = canonical_sha256({"project_state_digest": state.digest_sha256,
                                     "views": [view.to_dict() for view in views]})
    config_sha256 = canonical_sha256({"algorithm": ALGORITHM_VERSION, "language": language,
                                      "max_posting": max_posting, "max_candidates": max_candidates})
    policy_digest = policy_sha256 or canonical_sha256(project.to_dict())
    run = store.create_run(RunCreate(
        run_id=run_id, project_id=project_id, kind="candidate-normalization",
        input_sha256=input_sha256, config_sha256=config_sha256, policy_sha256=policy_digest,
    ))
    run = store.update_run(project_id, run_id, expected_version=run.version, status=RunStatus.RUNNING)
    pairs, examined_pairs = _pairs(run_id, candidates, views, max_posting)
    artifact = NormalizationRun(
        run_id=run_id, project_id=project_id,
        input_sha256=input_sha256, config_sha256=config_sha256,
        policy_sha256=policy_digest,
        input_candidate_ids=tuple(view.candidate_id for view in views),
        views=views, pairs=pairs, clusters=_clusters(run_id, views),
        atomizations=_atomizations(run_id, views), examined_pairs=examined_pairs,
    )
    try:
        store.append_normalization_run(project_id, artifact, expected_revision=state.revision)
    except PersistenceError as exc:
        store.update_run(
            project_id, run_id, expected_version=run.version, status=RunStatus.FAILED,
            diagnostics=(Diagnostic(code=exc.code, message="normalization commit failed"),),
        )
        raise
    store.update_run(
        project_id, run_id, expected_version=run.version, status=RunStatus.COMPLETED,
        outputs=(RunOutputRef(artifact_type="normalization-run", artifact_id=run_id,
                              digest_sha256=artifact.digest_sha256, locator="sqlite"),),
    )
    return artifact


def normalization_is_current(
    store: PersistenceStore, artifact: NormalizationRun, *,
    current_policy_sha256: str | None = None,
) -> bool:
    """Check whether referenced candidate and evidence versions still match."""
    try:
        project = store.get_project(artifact.project_id)
        policy_digest = current_policy_sha256 or canonical_sha256(project.to_dict())
        if policy_digest != artifact.policy_sha256:
            return False
        for view in artifact.views:
            candidate = store.get_candidate(artifact.project_id, view.candidate_id)
            if canonical_sha256(candidate.to_dict()) != view.candidate_digest_sha256:
                return False
            for ref in view.sources:
                span = store.get_evidence_span(artifact.project_id, ref.span_id)
                source = store.get_source(artifact.project_id, ref.source_id, ref.source_revision)
                revision = store.get_document_revision(artifact.project_id, ref.document_id, ref.revision_id)
                if any(item.source_revision != ref.source_revision for item in store.list_sources(
                    artifact.project_id, source_id=ref.source_id
                )):
                    return False
                if (canonical_sha256(span.to_dict()) != ref.span_digest_sha256
                        or canonical_sha256(source.to_dict()) != ref.source_digest_sha256
                        or canonical_sha256(revision.to_dict()) != ref.revision_digest_sha256):
                    return False
            for ref in view.assessments:
                assessment = store.get_evidence_assessment(artifact.project_id, ref.assessment_id)
                if assessment.digest_sha256 != ref.digest_sha256:
                    return False
            current_assessments = {
                item.assessment_id for item in store.list_evidence_assessments(
                    artifact.project_id, candidate_id=view.candidate_id
                ) if item.candidate_digest_sha256 == view.candidate_digest_sha256
            }
            if current_assessments != {ref.assessment_id for ref in view.assessments}:
                return False
        return True
    except PersistenceError:
        return False


def load_normalization_result(
    store: PersistenceStore, project_id: str, run_id: str,
) -> NormalizationRun:
    """Return only an artifact bound to a completed RunStore output digest."""
    run = store.get_run(project_id, run_id)
    if run.kind != "candidate-normalization" or run.status is not RunStatus.COMPLETED:
        raise NormalizationError("RUN_INCOMPLETE", "normalization run is not completed")
    artifact = store.get_normalization_run(project_id, run_id)
    if (artifact.input_sha256, artifact.config_sha256, artifact.policy_sha256) != (
        run.input_sha256, run.config_sha256, run.policy_sha256
    ):
        raise NormalizationError("RUN_MISMATCH", "normalization run digests differ")
    if not any(
        output.artifact_type == "normalization-run" and output.artifact_id == run_id
        and output.digest_sha256 == artifact.digest_sha256 for output in run.outputs
    ):
        raise NormalizationError("RUN_MISMATCH", "normalization output digest differs")
    return artifact
