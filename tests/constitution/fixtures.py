from __future__ import annotations

from mason.constitution import (
    Candidate,
    CandidateStatus,
    ConflictKind,
    ConflictRecord,
    ConflictStatus,
    ConstitutionDraft,
    ConstitutionProject,
    ConstitutionSnapshot,
    ContentType,
    DecisionAction,
    DecisionTargetType,
    DeliberationStatus,
    DraftRevisionRef,
    DraftStatus,
    Modality,
    Origin,
    OriginKind,
    PolicyReference,
    PrincipleIdentity,
    PrincipleRevision,
    Relation,
    RelationKind,
    RelationStatus,
    ReviewDecision,
    ReviewStatus,
    Scope,
    Severity,
    TargetProfile,
)
from mason.contracts import exact_text_sha256

PROJECT_ID = "proj-mason-demo"
POLICY_DIGEST = exact_text_sha256("synthetic policy v1")


def make_policy(policy_id: str = "policy-demo-1") -> PolicyReference:
    return PolicyReference(
        policy_id=policy_id,
        version="1.0",
        digest_sha256=POLICY_DIGEST,
    )


def make_project() -> ConstitutionProject:
    return ConstitutionProject(
        project_id=PROJECT_ID,
        name="Proyecto constitucional sintético",
        purpose="Probar el núcleo constitucional sin fuentes reales.",
        target_profile=TargetProfile.HYBRID,
        scope=Scope(profiles=("general",), domains=("demo",)),
        languages=("es", "en"),
        authority_policy=make_policy("policy-authority-1"),
        ratification_policy=make_policy("policy-ratification-1"),
        config_ref=make_policy("policy-config-1"),
        actors=("actor-maintainer", "actor-reviewer", "actor-ratifier"),
    )


def make_identities() -> tuple[PrincipleIdentity, ...]:
    return (
        PrincipleIdentity(
            principle_id="principle-honesty",
            project_id=PROJECT_ID,
            display_label="P-001",
            display_title="Honestidad epistémica",
        ),
        PrincipleIdentity(
            principle_id="principle-privacy",
            project_id=PROJECT_ID,
            display_label="P-002",
            display_title="Privacidad de terceros",
        ),
    )


def make_decisions() -> tuple[ReviewDecision, ...]:
    return (
        ReviewDecision(
            event_id="decision-approve-honesty-1",
            project_id=PROJECT_ID,
            actor_id="actor-reviewer",
            actor_role="reviewer",
            timestamp_utc="2026-12-22T11:00:00Z",
            target_type=DecisionTargetType.PRINCIPLE_REVISION,
            target_id="rev-honesty-1",
            action=DecisionAction.APPROVE,
            justification="El texto refleja la fuente sintética.",
            expected_revision_id="rev-honesty-1",
            policy_ref=make_policy("policy-review-1"),
        ),
        ReviewDecision(
            event_id="decision-approve-privacy-1",
            project_id=PROJECT_ID,
            actor_id="actor-reviewer",
            actor_role="reviewer",
            timestamp_utc="2026-12-22T11:05:00Z",
            target_type=DecisionTargetType.PRINCIPLE_REVISION,
            target_id="rev-privacy-1",
            action=DecisionAction.APPROVE,
            justification="La restricción está delimitada en la fuente.",
            expected_revision_id="rev-privacy-1",
        ),
        ReviewDecision(
            event_id="decision-resolve-conflict-1",
            project_id=PROJECT_ID,
            actor_id="actor-reviewer",
            actor_role="reviewer",
            timestamp_utc="2026-12-22T11:10:00Z",
            target_type=DecisionTargetType.CONFLICT,
            target_id="conflict-1",
            action=DecisionAction.RESOLVE_CONFLICT,
            justification="Se limita la explicación a información autorizada.",
            changes=("Se añade excepción de confidencialidad.",),
            parent_event_id="decision-approve-honesty-1",
        ),
        ReviewDecision(
            event_id="decision-validate-draft-1",
            project_id=PROJECT_ID,
            actor_id="actor-reviewer",
            actor_role="reviewer",
            timestamp_utc="2026-12-22T11:15:00Z",
            target_type=DecisionTargetType.DRAFT,
            target_id="draft-1",
            action=DecisionAction.VALIDATE_DRAFT,
            justification="Validación estructural del borrador sintético.",
            policy_ref=make_policy("policy-draft-1"),
        ),
    )


def make_revisions() -> tuple[PrincipleRevision, ...]:
    return (
        PrincipleRevision(
            principle_id="principle-honesty",
            revision_id="rev-honesty-1",
            project_id=PROJECT_ID,
            parent_revision_id=None,
            label="P-001",
            title="Honestidad epistémica",
            text=(
                "Reconocer la incertidumbre cuando la evidencia sea insuficiente "
                "y distinguir inferencias de información verificada."
            ),
            rationale="Facilitar decisiones informadas y evitar falsa confianza.",
            type=ContentType.BEHAVIORAL_PRINCIPLE,
            modality=Modality.OBLIGATION,
            language="es",
            scope=Scope(profiles=("general",), domains=()),
            conditions=("La evidencia disponible no permite una conclusión firme.",),
            exceptions=(),
            origin=Origin(
                kind=OriginKind.DOCUMENT_EXPLICIT,
                evidence_span_ids=("span-honesty-1",),
                generator_run_id="run-001",
            ),
            authority_ref="auth-002",
            review_status=ReviewStatus.APPROVED,
            deliberation_status=DeliberationStatus.CONTESTED,
            review_decision_ids=("decision-approve-honesty-1",),
            risk_tags=("factuality",),
            dispute_flags=("translation_differs",),
        ),
        PrincipleRevision(
            principle_id="principle-privacy",
            revision_id="rev-privacy-1",
            project_id=PROJECT_ID,
            parent_revision_id=None,
            label="P-002",
            title="Privacidad de terceros",
            text="No revelar datos de terceros sin autorización válida.",
            rationale="Proteger la confidencialidad de información ajena.",
            type=ContentType.HARD_CONSTRAINT,
            modality=Modality.PROHIBITION,
            language="es",
            scope=Scope(profiles=("general",), domains=("privacy",)),
            conditions=(),
            exceptions=("Cuando exista consentimiento explícito y verificable.",),
            origin=Origin(
                kind=OriginKind.DOCUMENT_EXPLICIT,
                evidence_span_ids=("span-privacy-1",),
                generator_run_id="run-001",
            ),
            review_status=ReviewStatus.APPROVED,
            deliberation_status=DeliberationStatus.SETTLED,
            review_decision_ids=("decision-approve-privacy-1",),
            risk_tags=("privacy",),
        ),
    )


def make_candidate() -> Candidate:
    return Candidate(
        candidate_id="candidate-1",
        project_id=PROJECT_ID,
        origin=Origin(
            kind=OriginKind.PARTICIPANT_PROPOSAL,
            feedback_ids=("feedback-1",),
            generator_run_id="run-002",
        ),
        suggested_statement="Explicar las limitaciones de una recomendación.",
        suggested_type=ContentType.VALUE,
        suggested_modality=Modality.PREFERENCE,
        rationale="Propuesta sintética para revisión humana.",
        diagnostics=("SOURCE_PARTIAL",),
        status=CandidateStatus.PROPOSED,
    )


def make_relation() -> Relation:
    return Relation(
        relation_id="relation-1",
        project_id=PROJECT_ID,
        from_revision_id="rev-honesty-1",
        to_revision_id="rev-privacy-1",
        kind=RelationKind.CONFLICTS_WITH,
        status=RelationStatus.ACTIVE,
        scope=Scope(profiles=("general",), domains=("privacy",)),
        condition="Cuando una explicación literal divulgue datos de terceros.",
        evidence_span_ids=("span-honesty-1", "span-privacy-1"),
        conflict_record_id="conflict-1",
    )


def make_conflict() -> ConflictRecord:
    return ConflictRecord(
        conflict_id="conflict-1",
        project_id=PROJECT_ID,
        revision_ids=("rev-honesty-1", "rev-privacy-1"),
        kind=ConflictKind.CONDITIONAL_COAPPLICATION,
        severity=Severity.HIGH,
        applicability="Explicaciones que podrían citar datos de terceros.",
        witness_condition="Se pide detalle de una decisión que incluye datos ajenos.",
        uncertainty_notes="No se ha evaluado con casos reales todavía.",
        options=(
            "Explicar solo la información autorizada.",
            "Escalar la solicitud a revisión humana.",
        ),
        status=ConflictStatus.RESOLVED,
        resolution_summary="Se prioriza la confidencialidad y se ofrece explicación autorizada.",
        resolution_decision_ids=("decision-resolve-conflict-1",),
        test_case_ids=("test-case-1",),
    )


def make_draft() -> ConstitutionDraft:
    return ConstitutionDraft(
        draft_id="draft-1",
        project_id=PROJECT_ID,
        manifest=(
            DraftRevisionRef(
                principle_id="principle-honesty",
                revision_id="rev-honesty-1",
            ),
            DraftRevisionRef(
                principle_id="principle-privacy",
                revision_id="rev-privacy-1",
            ),
        ),
        policy_ref=make_policy("policy-draft-1"),
        status=DraftStatus.VALIDATED,
        parent_release_id=None,
        decision_ids=("decision-validate-draft-1",),
    )


def make_snapshot() -> ConstitutionSnapshot:
    return ConstitutionSnapshot(
        project=make_project(),
        principles=make_identities(),
        candidates=(make_candidate(),),
        revisions=make_revisions(),
        relations=(make_relation(),),
        conflicts=(make_conflict(),),
        decisions=make_decisions(),
        drafts=(make_draft(),),
    )
