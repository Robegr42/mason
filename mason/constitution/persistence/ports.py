"""Puertos y comandos de persistencia constitucional (CAI-02)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from mason.contracts.models import DocumentRevision, EvidenceSpan, SourceRecord

from ..core.models import (
    Candidate,
    ConflictRecord,
    ConstitutionDraft,
    ConstitutionProject,
    PrincipleIdentity,
    PrincipleRevision,
    Relation,
    ReviewDecision,
)
from ..core.validation import ConstitutionSnapshot
from ..extraction.models import EvidenceAssessment, GapSuggestion
from ..normalization.models import NormalizationRun
from ..conflicts.models import ConflictRun, WitnessRecord
from ..synthesis.models import DraftComposition, IntrinsicValidationReport
from .errors import PersistenceError, PersistenceErrorCode
from .runs import RunCreate, RunOutputRef, RunRecord, RunStatus, RunUsage


@dataclass(frozen=True, kw_only=True, slots=True)
class RepositoryState:
    project_id: str
    revision: int
    digest_sha256: str


@dataclass(frozen=True, kw_only=True, slots=True)
class ProjectEvent:
    project_id: str
    sequence: int
    revision: int
    action: str
    entity_type: str
    entity_id: str
    digest_sha256: str
    recorded_at: str


@dataclass(frozen=True, kw_only=True, slots=True)
class EntityBatch:
    """Lote atómico de entidades.

    Los campos ``append_*`` crean filas nuevas y rechazan una clave ya
    existente. Los campos ``replace_*`` existen solo para entidades mutables
    (identidad, candidato, relación, conflicto y borrador) y exigen una fila
    previa; revisiones, decisiones, fuentes, revisiones documentales y spans
    no se pueden reemplazar ni borrar.
    """

    sources: tuple[SourceRecord, ...] = ()
    document_revisions: tuple[DocumentRevision, ...] = ()
    evidence_spans: tuple[EvidenceSpan, ...] = ()
    principles: tuple[PrincipleIdentity, ...] = ()
    candidates: tuple[Candidate, ...] = ()
    revisions: tuple[PrincipleRevision, ...] = ()
    relations: tuple[Relation, ...] = ()
    conflicts: tuple[ConflictRecord, ...] = ()
    decisions: tuple[ReviewDecision, ...] = ()
    drafts: tuple[ConstitutionDraft, ...] = ()
    evidence_assessments: tuple[EvidenceAssessment, ...] = ()
    gap_suggestions: tuple[GapSuggestion, ...] = ()
    normalization_runs: tuple[NormalizationRun, ...] = ()
    conflict_runs: tuple[ConflictRun, ...] = ()
    conflict_witnesses: tuple[WitnessRecord, ...] = ()
    draft_compositions: tuple[DraftComposition, ...] = ()
    intrinsic_reports: tuple[IntrinsicValidationReport, ...] = ()
    replace_principles: tuple[PrincipleIdentity, ...] = ()
    replace_candidates: tuple[Candidate, ...] = ()
    replace_relations: tuple[Relation, ...] = ()
    replace_conflicts: tuple[ConflictRecord, ...] = ()
    replace_drafts: tuple[ConstitutionDraft, ...] = ()

    def __post_init__(self) -> None:
        expected: tuple[tuple[str, type[object]], ...] = (
            ("sources", SourceRecord),
            ("document_revisions", DocumentRevision),
            ("evidence_spans", EvidenceSpan),
            ("principles", PrincipleIdentity),
            ("candidates", Candidate),
            ("revisions", PrincipleRevision),
            ("relations", Relation),
            ("conflicts", ConflictRecord),
            ("decisions", ReviewDecision),
            ("drafts", ConstitutionDraft),
            ("evidence_assessments", EvidenceAssessment),
            ("gap_suggestions", GapSuggestion),
            ("normalization_runs", NormalizationRun),
            ("conflict_runs", ConflictRun),
            ("conflict_witnesses", WitnessRecord),
            ("draft_compositions", DraftComposition),
            ("intrinsic_reports", IntrinsicValidationReport),
            ("replace_principles", PrincipleIdentity),
            ("replace_candidates", Candidate),
            ("replace_relations", Relation),
            ("replace_conflicts", ConflictRecord),
            ("replace_drafts", ConstitutionDraft),
        )
        for field_name, cls in expected:
            values = getattr(self, field_name)
            if type(values) is not tuple:
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_BATCH,
                    f"{field_name} must be a tuple",
                )
            for index, item in enumerate(values):
                if not isinstance(item, cls):
                    raise PersistenceError(
                        PersistenceErrorCode.INVALID_BATCH,
                        f"{field_name}[{index}] must be {cls.__name__}",
                    )

    @property
    def is_empty(self) -> bool:
        return not any(
            (
                self.sources,
                self.document_revisions,
                self.evidence_spans,
                self.principles,
                self.candidates,
                self.revisions,
                self.relations,
                self.conflicts,
                self.decisions,
                self.drafts,
                self.evidence_assessments,
                self.gap_suggestions,
                self.normalization_runs,
                self.conflict_runs,
                self.conflict_witnesses,
                self.draft_compositions,
                self.intrinsic_reports,
                self.replace_principles,
                self.replace_candidates,
                self.replace_relations,
                self.replace_conflicts,
                self.replace_drafts,
            )
        )


class ConstitutionRepository(Protocol):
    def create_project(self, project: ConstitutionProject) -> RepositoryState: ...

    def get_project(self, project_id: str) -> ConstitutionProject: ...

    def list_projects(self) -> tuple[ConstitutionProject, ...]: ...

    def get_state(self, project_id: str) -> RepositoryState: ...

    def commit(
        self,
        project_id: str,
        batch: EntityBatch,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState: ...

    def load_snapshot(self, project_id: str) -> ConstitutionSnapshot: ...

    def list_events(self, project_id: str) -> tuple[ProjectEvent, ...]: ...

    def get_source(
        self, project_id: str, source_id: str, source_revision: str
    ) -> SourceRecord: ...

    def list_sources(
        self, project_id: str, *, source_id: str | None = None
    ) -> tuple[SourceRecord, ...]: ...

    def append_source(
        self,
        project_id: str,
        source: SourceRecord,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState: ...

    def get_document_revision(
        self, project_id: str, document_id: str, revision_id: str
    ) -> DocumentRevision: ...

    def list_document_revisions(
        self, project_id: str, *, document_id: str | None = None
    ) -> tuple[DocumentRevision, ...]: ...

    def append_document_revision(
        self,
        project_id: str,
        revision: DocumentRevision,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState: ...

    def get_evidence_span(self, project_id: str, span_id: str) -> EvidenceSpan: ...

    def list_evidence_spans(
        self, project_id: str, *, document_id: str | None = None
    ) -> tuple[EvidenceSpan, ...]: ...

    def append_evidence_span(
        self,
        project_id: str,
        span: EvidenceSpan,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState: ...

    def get_principle_identity(
        self, project_id: str, principle_id: str
    ) -> PrincipleIdentity: ...

    def list_principle_identities(
        self, project_id: str
    ) -> tuple[PrincipleIdentity, ...]: ...

    def get_candidate(self, project_id: str, candidate_id: str) -> Candidate: ...

    def list_candidates(self, project_id: str) -> tuple[Candidate, ...]: ...

    def get_principle_revision(
        self, project_id: str, revision_id: str
    ) -> PrincipleRevision: ...

    def list_principle_revisions(
        self, project_id: str, *, principle_id: str | None = None
    ) -> tuple[PrincipleRevision, ...]: ...

    def get_relation(self, project_id: str, relation_id: str) -> Relation: ...

    def list_relations(self, project_id: str) -> tuple[Relation, ...]: ...

    def get_conflict(self, project_id: str, conflict_id: str) -> ConflictRecord: ...

    def list_conflicts(self, project_id: str) -> tuple[ConflictRecord, ...]: ...

    def get_decision(self, project_id: str, event_id: str) -> ReviewDecision: ...

    def list_decisions(self, project_id: str) -> tuple[ReviewDecision, ...]: ...

    def get_draft(self, project_id: str, draft_id: str) -> ConstitutionDraft: ...

    def list_drafts(self, project_id: str) -> tuple[ConstitutionDraft, ...]: ...

    def get_draft_composition(
        self, project_id: str, composition_id: str
    ) -> DraftComposition: ...

    def list_draft_compositions(
        self, project_id: str, *, draft_id: str | None = None
    ) -> tuple[DraftComposition, ...]: ...

    def get_intrinsic_validation_report(
        self, project_id: str, report_id: str
    ) -> IntrinsicValidationReport: ...

    def list_intrinsic_validation_reports(
        self,
        project_id: str,
        *,
        draft_id: str | None = None,
        composition_id: str | None = None,
        draft_content_sha256: str | None = None,
    ) -> tuple[IntrinsicValidationReport, ...]: ...

    def commit_synthesis(
        self,
        project_id: str,
        batch: EntityBatch,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState: ...

    def close(self) -> None: ...


class RunStore(Protocol):
    def create_run(self, command: RunCreate) -> RunRecord: ...

    def get_run(self, project_id: str, run_id: str) -> RunRecord: ...

    def list_runs(
        self,
        project_id: str,
        *,
        kind: str | None = None,
        status: RunStatus | None = None,
    ) -> tuple[RunRecord, ...]: ...

    def update_run(
        self,
        project_id: str,
        run_id: str,
        *,
        expected_version: int,
        status: RunStatus | None = None,
        outputs: tuple[RunOutputRef, ...] | None = None,
        diagnostics: tuple[object, ...] | None = None,
        usage: RunUsage | None = None,
    ) -> RunRecord: ...

    def resume_run(
        self,
        project_id: str,
        run_id: str,
        *,
        input_sha256: str,
        config_sha256: str,
        policy_sha256: str,
        expected_version: int | None = None,
    ) -> RunRecord: ...


class PersistenceStore(ConstitutionRepository, RunStore, Protocol):
    """Fuente de verdad local que implementa repositorio y RunStore."""

    def get_evidence_assessment(
        self, project_id: str, assessment_id: str
    ) -> EvidenceAssessment: ...

    def list_evidence_assessments(
        self,
        project_id: str,
        *,
        candidate_id: str | None = None,
        source_id: str | None = None,
        run_id: str | None = None,
    ) -> tuple[EvidenceAssessment, ...]: ...

    def append_evidence_assessment(
        self,
        project_id: str,
        assessment: EvidenceAssessment,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState: ...

    def get_gap_suggestion(
        self, project_id: str, gap_id: str
    ) -> GapSuggestion: ...

    def list_gap_suggestions(
        self,
        project_id: str,
        *,
        run_id: str | None = None,
        topic: str | None = None,
        coverage: str | None = None,
        source_id: str | None = None,
    ) -> tuple[GapSuggestion, ...]: ...

    def append_gap_suggestion(
        self,
        project_id: str,
        suggestion: GapSuggestion,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState: ...

    def get_conflict_witness(self, project_id: str, witness_id: str) -> WitnessRecord: ...

    def list_conflict_witnesses(self, project_id: str, *, run_id: str | None = None,
                                analysis_id: str | None = None) -> tuple[WitnessRecord, ...]: ...

    def get_conflict_run(self, project_id: str, run_id: str) -> ConflictRun: ...

    def list_conflict_runs(self, project_id: str) -> tuple[ConflictRun, ...]: ...

    def get_normalization_run(
        self, project_id: str, run_id: str
    ) -> NormalizationRun: ...

    def list_normalization_runs(
        self,
        project_id: str,
        *,
        candidate_id: str | None = None,
        source_id: str | None = None,
        scope: str | None = None,
        modality: str | None = None,
        status: str | None = None,
    ) -> tuple[NormalizationRun, ...]: ...

    def append_normalization_run(
        self,
        project_id: str,
        result: NormalizationRun,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState: ...
