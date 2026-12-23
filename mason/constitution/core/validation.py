from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .diagnostics import (
    Diagnostic,
    DiagnosticCode,
    DiagnosticSeverity,
    ValidationError,
)
from .fields import require_enum, require_instance, require_tuple
from .models import (
    Candidate,
    CandidateStatus,
    ConflictRecord,
    ConflictStatus,
    ConstitutionDraft,
    ConstitutionProject,
    DecisionTargetType,
    DraftRevisionRef,
    DraftStatus,
    PrincipleIdentity,
    PrincipleRevision,
    Relation,
    RelationKind,
    ReviewDecision,
)

CANDIDATE_TRANSITIONS: dict[CandidateStatus, frozenset[CandidateStatus]] = {
    CandidateStatus.PROPOSED: frozenset({CandidateStatus.UNDER_REVIEW}),
    CandidateStatus.UNDER_REVIEW: frozenset(
        {
            CandidateStatus.APPROVED,
            CandidateStatus.REJECTED,
            CandidateStatus.NEEDS_REVISION,
            CandidateStatus.DEFERRED,
        }
    ),
    CandidateStatus.NEEDS_REVISION: frozenset({CandidateStatus.UNDER_REVIEW}),
    CandidateStatus.DEFERRED: frozenset({CandidateStatus.UNDER_REVIEW}),
    CandidateStatus.APPROVED: frozenset(),
    CandidateStatus.REJECTED: frozenset(),
}

CONFLICT_TRANSITIONS: dict[ConflictStatus, frozenset[ConflictStatus]] = {
    ConflictStatus.SUSPECTED: frozenset(
        {ConflictStatus.CONFIRMED, ConflictStatus.DISMISSED}
    ),
    ConflictStatus.CONFIRMED: frozenset(
        {ConflictStatus.OPEN, ConflictStatus.DEFERRED}
    ),
    ConflictStatus.OPEN: frozenset(
        {
            ConflictStatus.RESOLVED,
            ConflictStatus.DEFERRED,
            ConflictStatus.DISMISSED,
        }
    ),
    ConflictStatus.DEFERRED: frozenset(
        {
            ConflictStatus.OPEN,
            ConflictStatus.RESOLVED,
            ConflictStatus.DISMISSED,
        }
    ),
    ConflictStatus.RESOLVED: frozenset(),
    ConflictStatus.DISMISSED: frozenset(),
}

DRAFT_TRANSITIONS: dict[DraftStatus, frozenset[DraftStatus]] = {
    DraftStatus.WORKING: frozenset({DraftStatus.REVIEWABLE, DraftStatus.BLOCKED}),
    DraftStatus.REVIEWABLE: frozenset(
        {DraftStatus.VALIDATED, DraftStatus.WORKING, DraftStatus.BLOCKED}
    ),
    DraftStatus.VALIDATED: frozenset(
        {
            DraftStatus.READY_FOR_RATIFICATION,
            DraftStatus.WORKING,
            DraftStatus.BLOCKED,
        }
    ),
    DraftStatus.READY_FOR_RATIFICATION: frozenset(
        {DraftStatus.WORKING, DraftStatus.REVIEWABLE, DraftStatus.BLOCKED}
    ),
    DraftStatus.BLOCKED: frozenset({DraftStatus.WORKING}),
}


@dataclass(frozen=True, kw_only=True, slots=True)
class ConstitutionSnapshot:
    project: ConstitutionProject
    principles: tuple[PrincipleIdentity, ...] = ()
    candidates: tuple[Candidate, ...] = ()
    revisions: tuple[PrincipleRevision, ...] = ()
    relations: tuple[Relation, ...] = ()
    conflicts: tuple[ConflictRecord, ...] = ()
    decisions: tuple[ReviewDecision, ...] = ()
    drafts: tuple[ConstitutionDraft, ...] = ()

    def __post_init__(self) -> None:
        require_instance(self.project, ConstitutionProject, "project")
        for field_name, collection, cls in (
            ("principles", self.principles, PrincipleIdentity),
            ("candidates", self.candidates, Candidate),
            ("revisions", self.revisions, PrincipleRevision),
            ("relations", self.relations, Relation),
            ("conflicts", self.conflicts, ConflictRecord),
            ("decisions", self.decisions, ReviewDecision),
            ("drafts", self.drafts, ConstitutionDraft),
        ):
            items = require_tuple(collection, field_name)
            for index, item in enumerate(items):
                require_instance(item, cls, f"{field_name}[{index}]")


def validate_candidate_transition(
    previous: CandidateStatus,
    new: CandidateStatus,
) -> tuple[Diagnostic, ...]:
    require_enum(previous, CandidateStatus, "previous")
    require_enum(new, CandidateStatus, "new")
    if new not in CANDIDATE_TRANSITIONS[previous]:
        return (
            Diagnostic(
                code=DiagnosticCode.INVALID_TRANSITION.value,
                message=(
                    f"candidate transition {previous.value!r} -> {new.value!r} "
                    "is not allowed"
                ),
                target_type="candidate",
            ),
        )
    return ()


def validate_conflict_transition(
    previous: ConflictStatus,
    new: ConflictStatus,
) -> tuple[Diagnostic, ...]:
    require_enum(previous, ConflictStatus, "previous")
    require_enum(new, ConflictStatus, "new")
    if new not in CONFLICT_TRANSITIONS[previous]:
        return (
            Diagnostic(
                code=DiagnosticCode.INVALID_TRANSITION.value,
                message=(
                    f"conflict transition {previous.value!r} -> {new.value!r} "
                    "is not allowed"
                ),
                target_type="conflict",
            ),
        )
    return ()


def validate_draft_transition(
    previous: DraftStatus,
    new: DraftStatus,
) -> tuple[Diagnostic, ...]:
    require_enum(previous, DraftStatus, "previous")
    require_enum(new, DraftStatus, "new")
    if new not in DRAFT_TRANSITIONS[previous]:
        return (
            Diagnostic(
                code=DiagnosticCode.INVALID_TRANSITION.value,
                message=(
                    f"draft transition {previous.value!r} -> {new.value!r} "
                    "is not allowed"
                ),
                target_type="draft",
            ),
        )
    return ()


def validate_revision_lineage(
    parent: PrincipleRevision,
    child: PrincipleRevision,
) -> tuple[Diagnostic, ...]:
    diagnostics: list[Diagnostic] = []
    if child.parent_revision_id != parent.revision_id:
        diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.REVISION_MISMATCH.value,
                message="child.parent_revision_id must equal parent.revision_id",
                target_type="principle_revision",
                target_id=child.revision_id,
                field="parent_revision_id",
            )
        )
    if parent.principle_id != child.principle_id:
        diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.REVISION_MISMATCH.value,
                message="lineage revisions must share the same principle_id",
                target_type="principle_revision",
                target_id=child.revision_id,
                field="principle_id",
            )
        )
    if parent.project_id != child.project_id:
        diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.PROJECT_MISMATCH.value,
                message="lineage revisions must belong to the same project",
                target_type="principle_revision",
                target_id=child.revision_id,
                field="project_id",
            )
        )
    if parent.revision_id == child.revision_id:
        diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.INVALID_STATE.value,
                message="a revision cannot be its own lineage parent",
                target_type="principle_revision",
                target_id=child.revision_id,
                field="revision_id",
            )
        )
    return tuple(diagnostics)


def validate_snapshot(snapshot: ConstitutionSnapshot) -> tuple[Diagnostic, ...]:
    """Validate project consistency and internal references in a snapshot.

    Evidence spans and source records are opaque external references here:
    this function checks that referenced identifiers are structurally valid
    (done by constructors) and never claims that a span excerpt was verified
    against a DocumentIR. That verification belongs to CAI-03.
    """

    diagnostics: list[Diagnostic] = []
    project_id = snapshot.project.project_id

    def add(
        code: DiagnosticCode,
        message: str,
        *,
        target_type: str | None = None,
        target_id: str | None = None,
        field: str | None = None,
    ) -> None:
        diagnostics.append(
            Diagnostic(
                code=code.value,
                message=message,
                target_type=target_type,
                target_id=target_id,
                field=field,
            )
        )

    principles_by_id: dict[str, PrincipleIdentity] = {}
    candidates_by_id: dict[str, Candidate] = {}
    revisions_by_id: dict[str, PrincipleRevision] = {}
    relations_by_id: dict[str, Relation] = {}
    conflicts_by_id: dict[str, ConflictRecord] = {}
    decisions_by_id: dict[str, ReviewDecision] = {}
    drafts_by_id: dict[str, ConstitutionDraft] = {}

    def index_entities(
        entities: Iterable[object],
        *,
        target_type: str,
        id_attr: str,
        collection: dict[str, object],
    ) -> None:
        for entity in entities:
            entity_id = getattr(entity, id_attr)
            if entity_id in collection:
                add(
                    DiagnosticCode.DUPLICATE_ITEM,
                    f"duplicate {id_attr} {entity_id!r}",
                    target_type=target_type,
                    target_id=entity_id,
                    field=id_attr,
                )
                continue
            collection[entity_id] = entity
            if getattr(entity, "project_id") != project_id:
                add(
                    DiagnosticCode.PROJECT_MISMATCH,
                    f"{target_type} belongs to another project",
                    target_type=target_type,
                    target_id=entity_id,
                    field="project_id",
                )

    index_entities(
        snapshot.principles,
        target_type="principle_identity",
        id_attr="principle_id",
        collection=principles_by_id,
    )
    index_entities(
        snapshot.candidates,
        target_type="candidate",
        id_attr="candidate_id",
        collection=candidates_by_id,
    )
    index_entities(
        snapshot.revisions,
        target_type="principle_revision",
        id_attr="revision_id",
        collection=revisions_by_id,
    )
    index_entities(
        snapshot.relations,
        target_type="relation",
        id_attr="relation_id",
        collection=relations_by_id,
    )
    index_entities(
        snapshot.conflicts,
        target_type="conflict_record",
        id_attr="conflict_id",
        collection=conflicts_by_id,
    )
    index_entities(
        snapshot.decisions,
        target_type="review_decision",
        id_attr="event_id",
        collection=decisions_by_id,
    )
    index_entities(
        snapshot.drafts,
        target_type="constitution_draft",
        id_attr="draft_id",
        collection=drafts_by_id,
    )

    for revision in snapshot.revisions:
        if revision.principle_id not in principles_by_id:
            add(
                DiagnosticCode.MISSING_REFERENCE,
                f"principle_id {revision.principle_id!r} is not in snapshot",
                target_type="principle_revision",
                target_id=revision.revision_id,
                field="principle_id",
            )
        if revision.parent_revision_id is not None:
            parent = revisions_by_id.get(revision.parent_revision_id)
            if parent is None:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"parent revision {revision.parent_revision_id!r} is not in snapshot",
                    target_type="principle_revision",
                    target_id=revision.revision_id,
                    field="parent_revision_id",
                )
            elif parent.principle_id != revision.principle_id:
                add(
                    DiagnosticCode.REVISION_MISMATCH,
                    "parent revision belongs to a different principle",
                    target_type="principle_revision",
                    target_id=revision.revision_id,
                    field="parent_revision_id",
                )
        visited: set[str] = {revision.revision_id}
        parent_id = revision.parent_revision_id
        while parent_id is not None:
            if parent_id in visited:
                add(
                    DiagnosticCode.INVALID_STATE,
                    "principle revision lineage contains a cycle",
                    target_type="principle_revision",
                    target_id=revision.revision_id,
                    field="parent_revision_id",
                )
                break
            visited.add(parent_id)
            parent_obj = revisions_by_id.get(parent_id)
            if parent_obj is None:
                break
            parent_id = parent_obj.parent_revision_id
        for decision_id in revision.review_decision_ids:
            decision = decisions_by_id.get(decision_id)
            if decision is None:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"review decision {decision_id!r} is not in snapshot",
                    target_type="principle_revision",
                    target_id=revision.revision_id,
                    field="review_decision_ids",
                )
            elif (
                decision.target_type is not DecisionTargetType.PRINCIPLE_REVISION
                or decision.target_id != revision.revision_id
            ):
                add(
                    DiagnosticCode.REVISION_MISMATCH,
                    f"review decision {decision_id!r} targets a different object",
                    target_type="principle_revision",
                    target_id=revision.revision_id,
                    field="review_decision_ids",
                )

    for relation in snapshot.relations:
        for field_name, revision_id in (
            ("from_revision_id", relation.from_revision_id),
            ("to_revision_id", relation.to_revision_id),
        ):
            if revision_id not in revisions_by_id:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"relation endpoint {revision_id!r} is not in snapshot",
                    target_type="relation",
                    target_id=relation.relation_id,
                    field=field_name,
                )
        if relation.supporting_decision_id is not None:
            decision = decisions_by_id.get(relation.supporting_decision_id)
            if decision is None:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"supporting decision {relation.supporting_decision_id!r} is not in snapshot",
                    target_type="relation",
                    target_id=relation.relation_id,
                    field="supporting_decision_id",
                )
            elif (
                decision.target_type is not DecisionTargetType.RELATION
                or decision.target_id != relation.relation_id
            ):
                add(
                    DiagnosticCode.REVISION_MISMATCH,
                    "supporting decision targets a different object",
                    target_type="relation",
                    target_id=relation.relation_id,
                    field="supporting_decision_id",
                )
        if relation.conflict_record_id is not None:
            conflict = conflicts_by_id.get(relation.conflict_record_id)
            if conflict is None:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"conflict record {relation.conflict_record_id!r} is not in snapshot",
                    target_type="relation",
                    target_id=relation.relation_id,
                    field="conflict_record_id",
                )
            elif (
                relation.from_revision_id not in conflict.revision_ids
                or relation.to_revision_id not in conflict.revision_ids
            ):
                add(
                    DiagnosticCode.REVISION_MISMATCH,
                    "relation endpoints are not the conflict's revisions",
                    target_type="relation",
                    target_id=relation.relation_id,
                    field="conflict_record_id",
                )
        if (
            relation.kind is RelationKind.CONFLICTS_WITH
            and relation.conflict_record_id is None
        ):
            add(
                DiagnosticCode.INVALID_STATE,
                "conflicts_with relation must reference conflict_record_id",
                target_type="relation",
                target_id=relation.relation_id,
                field="conflict_record_id",
            )

    for conflict in snapshot.conflicts:
        for revision_id in conflict.revision_ids:
            if revision_id not in revisions_by_id:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"conflict revision {revision_id!r} is not in snapshot",
                    target_type="conflict_record",
                    target_id=conflict.conflict_id,
                    field="revision_ids",
                )
        for decision_id in conflict.resolution_decision_ids:
            decision = decisions_by_id.get(decision_id)
            if decision is None:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"resolution decision {decision_id!r} is not in snapshot",
                    target_type="conflict_record",
                    target_id=conflict.conflict_id,
                    field="resolution_decision_ids",
                )
            elif (
                decision.target_type is not DecisionTargetType.CONFLICT
                or decision.target_id != conflict.conflict_id
            ):
                add(
                    DiagnosticCode.REVISION_MISMATCH,
                    "resolution decision targets a different object",
                    target_type="conflict_record",
                    target_id=conflict.conflict_id,
                    field="resolution_decision_ids",
                )

    for decision in snapshot.decisions:
        target_map: dict[DecisionTargetType, dict[str, object]] = {
            DecisionTargetType.CANDIDATE: candidates_by_id,
            DecisionTargetType.PRINCIPLE_REVISION: revisions_by_id,
            DecisionTargetType.RELATION: relations_by_id,
            DecisionTargetType.CONFLICT: conflicts_by_id,
            DecisionTargetType.DRAFT: drafts_by_id,
        }
        if decision.target_type in target_map:
            if decision.target_id not in target_map[decision.target_type]:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"decision target {decision.target_id!r} is not in snapshot",
                    target_type="review_decision",
                    target_id=decision.event_id,
                    field="target_id",
                )
        if decision.target_type is DecisionTargetType.PRINCIPLE_REVISION:
            if (
                decision.expected_revision_id is not None
                and decision.expected_revision_id != decision.target_id
            ):
                add(
                    DiagnosticCode.REVISION_MISMATCH,
                    "expected_revision_id must match the target principle revision",
                    target_type="review_decision",
                    target_id=decision.event_id,
                    field="expected_revision_id",
                )
        if decision.parent_event_id is not None:
            if decision.parent_event_id not in decisions_by_id:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"parent event {decision.parent_event_id!r} is not in snapshot",
                    target_type="review_decision",
                    target_id=decision.event_id,
                    field="parent_event_id",
                )

    for draft in snapshot.drafts:
        for entry in draft.manifest:
            revision = revisions_by_id.get(entry.revision_id)
            if revision is None:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"draft revision {entry.revision_id!r} is not in snapshot",
                    target_type="constitution_draft",
                    target_id=draft.draft_id,
                    field="manifest",
                )
            elif revision.principle_id != entry.principle_id:
                add(
                    DiagnosticCode.REVISION_MISMATCH,
                    f"revision {entry.revision_id!r} belongs to a different principle",
                    target_type="constitution_draft",
                    target_id=draft.draft_id,
                    field="manifest",
                )
        for decision_id in draft.decision_ids:
            decision = decisions_by_id.get(decision_id)
            if decision is None:
                add(
                    DiagnosticCode.MISSING_REFERENCE,
                    f"draft decision {decision_id!r} is not in snapshot",
                    target_type="constitution_draft",
                    target_id=draft.draft_id,
                    field="decision_ids",
                )
            elif (
                decision.target_type is not DecisionTargetType.DRAFT
                or decision.target_id != draft.draft_id
            ):
                add(
                    DiagnosticCode.REVISION_MISMATCH,
                    "draft decision targets a different object",
                    target_type="constitution_draft",
                    target_id=draft.draft_id,
                    field="decision_ids",
                )

    return tuple(diagnostics)


def assert_valid_snapshot(snapshot: ConstitutionSnapshot) -> None:
    diagnostics = validate_snapshot(snapshot)
    errors = tuple(
        item
        for item in diagnostics
        if item.severity is DiagnosticSeverity.ERROR
    )
    if errors:
        raise ValidationError(errors)
