"""Deterministic synthesis evaluation and intrinsic validation primitives."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping, Sequence

from mason.contracts import (
    DocumentRevision,
    EvidenceSpan,
    PermissionPurpose,
    PermissionStatus,
    SourceRecord,
    SourceStatus,
)
from mason.contracts.canonical import canonical_sha256

from ..core.models import (
    ConflictStatus,
    ContentType,
    DeliberationStatus,
    DraftRevisionRef,
    Modality,
    OriginKind,
    PrincipleRevision,
    ReviewStatus,
    Severity,
)
from ..core.validation import ConstitutionSnapshot
from ..graph import build_graph
from ..graph.service import ScopeMatch, compare_scopes
from ..sources.bridge import DocumentReader, SourceError, verify_span
from .models import (
    AuthorityAssignment,
    AuthorityPolicy,
    AuthorityTargetType,
    CompositionBasis,
    CompositionEntry,
    CompositionRevision,
    CompositionSection,
    CoverageDimension,
    CoverageRecord,
    CoverageState,
    ExactReference,
    FindingLevel,
    InputDigest,
    IntrinsicDiagnosticCode,
    IntrinsicFinding,
    IntrinsicValidationReport,
    ReferenceKind,
    SECTION_ORDER,
    SectionKind,
    SelectionMode,
    SourceSpanReference,
    SynthesisConfig,
    canonical_coverage,
    canonical_findings,
    canonical_input_digests,
    classify_content_type,
    reference_key,
    section_index,
)

_NORMATIVE_MODALITIES = (
    Modality.OBLIGATION,
    Modality.PROHIBITION,
    Modality.PERMISSION,
)
_DOCUMENT_ORIGINS = (OriginKind.DOCUMENT_EXPLICIT, OriginKind.DOCUMENT_IMPLICIT)


@dataclass(frozen=True, slots=True)
class Evaluation:
    selected_revision_ids: tuple[str, ...]
    included_revisions: tuple[PrincipleRevision, ...]
    manifest: tuple[DraftRevisionRef, ...]
    revisions: tuple[CompositionRevision, ...]
    sections: tuple[CompositionSection, ...]
    findings: tuple[IntrinsicFinding, ...]
    coverage: tuple[CoverageRecord, ...]
    input_digests: tuple[InputDigest, ...]
    limitations: tuple[str, ...]

    @property
    def blocked(self) -> bool:
        return any(item.level is FindingLevel.BLOCKER for item in self.findings)


def revision_reference(revision: PrincipleRevision) -> ExactReference:
    return ExactReference(
        kind=ReferenceKind.PRINCIPLE_REVISION,
        ref_id=revision.revision_id,
        qualifier=revision.principle_id,
        digest_sha256=canonical_sha256(revision.to_dict()),
    )


def _missing_revision_reference(revision_id: str) -> ExactReference:
    return ExactReference(
        kind=ReferenceKind.PRINCIPLE_REVISION,
        ref_id=revision_id,
        qualifier="missing",
    )


def relation_reference(relation: object) -> ExactReference:
    relation_id = getattr(relation, "relation_id")
    return ExactReference(
        kind=ReferenceKind.RELATION,
        ref_id=relation_id,
        digest_sha256=canonical_sha256(getattr(relation, "to_dict")()),
    )


def conflict_reference(conflict: object) -> ExactReference:
    conflict_id = getattr(conflict, "conflict_id")
    return ExactReference(
        kind=ReferenceKind.CONFLICT,
        ref_id=conflict_id,
        digest_sha256=canonical_sha256(getattr(conflict, "to_dict")()),
    )


def source_reference(source: SourceRecord) -> ExactReference:
    return ExactReference(
        kind=ReferenceKind.SOURCE,
        ref_id=source.source_id,
        qualifier=source.source_revision,
        digest_sha256=canonical_sha256(source.to_dict()),
    )


def document_reference(revision: DocumentRevision) -> ExactReference:
    return ExactReference(
        kind=ReferenceKind.DOCUMENT_REVISION,
        ref_id=revision.document_id,
        qualifier=revision.revision_id,
        digest_sha256=canonical_sha256(revision.to_dict()),
    )


def span_reference(span: EvidenceSpan) -> ExactReference:
    return ExactReference(
        kind=ReferenceKind.EVIDENCE_SPAN,
        ref_id=span.span_id,
        digest_sha256=canonical_sha256(span.to_dict()),
    )


def policy_reference(policy_ref: object) -> ExactReference:
    return ExactReference(
        kind=ReferenceKind.POLICY_REFERENCE,
        ref_id=getattr(policy_ref, "policy_id"),
        qualifier=getattr(policy_ref, "version"),
        digest_sha256=canonical_sha256(getattr(policy_ref, "to_dict")()),
    )


def authority_reference(authority_policy: AuthorityPolicy) -> ExactReference:
    return ExactReference(
        kind=ReferenceKind.AUTHORITY_POLICY,
        ref_id=authority_policy.policy_id,
        qualifier=authority_policy.version,
        digest_sha256=authority_policy.digest_sha256,
    )


def section_reference(section: SectionKind) -> ExactReference:
    return ExactReference(kind=ReferenceKind.SECTION, ref_id=section.value)


def _scope_key(scope: object) -> str:
    return "scope/" + canonical_sha256(getattr(scope, "to_dict")())


def _current_approved_ids(snapshot: ConstitutionSnapshot) -> tuple[str, ...]:
    parents = {rev.parent_revision_id for rev in snapshot.revisions if rev.parent_revision_id}
    return tuple(
        sorted(
            rev.revision_id
            for rev in snapshot.revisions
            if rev.review_status is ReviewStatus.APPROVED
            and rev.revision_id not in parents
        )
    )


def _children_map(snapshot: ConstitutionSnapshot) -> dict[str, list[str]]:
    children: dict[str, list[str]] = defaultdict(list)
    for revision in snapshot.revisions:
        if revision.parent_revision_id is not None:
            children[revision.parent_revision_id].append(revision.revision_id)
    for values in children.values():
        values.sort()
    return children


def _effective_selection_ids(
    snapshot: ConstitutionSnapshot, config: SynthesisConfig, requested: tuple[str, ...]
) -> tuple[str, ...]:
    if config.selection_mode is SelectionMode.ALL_APPROVED_CURRENT:
        return _current_approved_ids(snapshot)
    return tuple(sorted(set(requested)))


def authority_target_object(
    assignment: AuthorityAssignment,
    *,
    project: object,
    snapshot: ConstitutionSnapshot,
    sources_by_key: Mapping[tuple[str, str], SourceRecord],
    documents_by_key: Mapping[tuple[str, str], DocumentRevision],
    spans_by_id: Mapping[str, EvidenceSpan],
) -> object | None:
    target_type = assignment.target_type
    target_id = assignment.target_id
    revision_id = assignment.target_revision_id
    if target_type is AuthorityTargetType.PROJECT:
        return project if getattr(project, "project_id") == target_id else None
    if target_type is AuthorityTargetType.PRINCIPLE_IDENTITY:
        return next(
            (item for item in snapshot.principles if item.principle_id == target_id),
            None,
        )
    if target_type is AuthorityTargetType.PRINCIPLE_REVISION:
        return next(
            (item for item in snapshot.revisions if item.revision_id == target_id),
            None,
        )
    if target_type is AuthorityTargetType.RELATION:
        return next(
            (item for item in snapshot.relations if item.relation_id == target_id),
            None,
        )
    if target_type is AuthorityTargetType.CONFLICT:
        return next(
            (item for item in snapshot.conflicts if item.conflict_id == target_id),
            None,
        )
    if target_type is AuthorityTargetType.REVIEW_DECISION:
        return next(
            (item for item in snapshot.decisions if item.event_id == target_id),
            None,
        )
    if target_type is AuthorityTargetType.DRAFT:
        return next(
            (item for item in snapshot.drafts if item.draft_id == target_id),
            None,
        )
    if target_type is AuthorityTargetType.SOURCE:
        assert revision_id is not None
        return sources_by_key.get((target_id, revision_id))
    if target_type is AuthorityTargetType.DOCUMENT_REVISION:
        assert revision_id is not None
        return documents_by_key.get((target_id, revision_id))
    if target_type is AuthorityTargetType.EVIDENCE_SPAN:
        return spans_by_id.get(target_id)
    return None


def authority_assignment_is_current(
    assignment: AuthorityAssignment,
    *,
    project: object,
    snapshot: ConstitutionSnapshot,
    sources_by_key: Mapping[tuple[str, str], SourceRecord],
    documents_by_key: Mapping[tuple[str, str], DocumentRevision],
    spans_by_id: Mapping[str, EvidenceSpan],
) -> object | None:
    target = authority_target_object(
        assignment,
        project=project,
        snapshot=snapshot,
        sources_by_key=sources_by_key,
        documents_by_key=documents_by_key,
        spans_by_id=spans_by_id,
    )
    if target is None:
        return None
    if canonical_sha256(getattr(target, "to_dict")()) != assignment.target_digest_sha256:
        return None
    return target


def compute_relevant_input_digests(
    *,
    project: object,
    snapshot: ConstitutionSnapshot,
    config: SynthesisConfig,
    requested_selection: Sequence[str],
    authority_policy: AuthorityPolicy | None,
    governance_policy: object | None,
    source_records: Sequence[SourceRecord],
    document_revisions: Sequence[DocumentRevision],
    evidence_spans: Sequence[EvidenceSpan],
) -> tuple[InputDigest, ...]:
    """Hash exactly the inputs that can affect an intrinsic report.

    Runs, review tasks and unrelated project revisions are intentionally absent.
    """

    digests: list[InputDigest] = []
    project_id = getattr(project, "project_id")
    digest_missing = lambda payload: canonical_sha256(payload)

    project = snapshot.project if hasattr(snapshot, "project") else project
    digests.append(
        InputDigest(
            kind="project",
            input_id=project.project_id,
            digest_sha256=canonical_sha256(project.to_dict()),
        )
    )
    digests.append(
        InputDigest(
            kind="synthesis-config",
            input_id="config",
            digest_sha256=config.digest_sha256,
        )
    )
    policy = config.policy_ref
    digests.append(
        InputDigest(
            kind="draft-policy",
            input_id=f"{policy.policy_id}/{policy.version}",
            digest_sha256=canonical_sha256(policy.to_dict()),
        )
    )
    if governance_policy is not None:
        digests.append(
            InputDigest(
                kind="governance-policy",
                input_id=getattr(governance_policy, "policy_id"),
                digest_sha256=getattr(governance_policy, "digest_sha256"),
            )
        )

    received = tuple(sorted(requested_selection))
    if config.selection_mode is SelectionMode.ALL_APPROVED_CURRENT:
        selection_ids = _current_approved_ids(snapshot)
    else:
        selection_ids = received
    digests.append(
        InputDigest(
            kind="selection",
            input_id="selection",
            digest_sha256=canonical_sha256(
                {
                    "mode": config.selection_mode.value,
                    "revision_ids": list(selection_ids),
                }
            ),
        )
    )

    revisions_by_id = {item.revision_id: item for item in snapshot.revisions}
    children = _children_map(snapshot)
    tracked: set[str] = set()
    queue: list[str] = []
    for revision_id in selection_ids:
        if revision_id in revisions_by_id:
            tracked.add(revision_id)
            queue.append(revision_id)
    while queue:
        parent = queue.pop()
        for child in children.get(parent, ()):
            if child not in tracked:
                tracked.add(child)
                queue.append(child)
    for revision_id in sorted(set(selection_ids) | tracked):
        revision = revisions_by_id.get(revision_id)
        digest = (
            canonical_sha256(revision.to_dict())
            if revision is not None
            else digest_missing({"missing_revision": revision_id})
        )
        digests.append(
            InputDigest(
                kind="principle-revision",
                input_id=revision_id,
                digest_sha256=digest,
            )
        )

    tracked_relations = [
        relation
        for relation in snapshot.relations
        if relation.from_revision_id in tracked or relation.to_revision_id in tracked
    ]
    for relation in tracked_relations:
        digests.append(
            InputDigest(
                kind="relation",
                input_id=relation.relation_id,
                digest_sha256=canonical_sha256(relation.to_dict()),
            )
        )
    for conflict in snapshot.conflicts:
        if set(conflict.revision_ids) & tracked:
            digests.append(
                InputDigest(
                    kind="conflict",
                    input_id=conflict.conflict_id,
                    digest_sha256=canonical_sha256(conflict.to_dict()),
                )
            )

    spans_by_id = {item.span_id: item for item in evidence_spans}
    sources_by_id: dict[str, list[SourceRecord]] = defaultdict(list)
    sources_by_key: dict[tuple[str, str], SourceRecord] = {}
    for source in source_records:
        sources_by_id[source.source_id].append(source)
        sources_by_key[(source.source_id, source.source_revision)] = source
    documents_by_key = {
        (item.document_id, item.revision_id): item for item in document_revisions
    }

    span_ids: set[str] = set()
    for revision_id in tracked:
        revision = revisions_by_id.get(revision_id)
        if revision is not None:
            span_ids.update(revision.origin.evidence_span_ids)
    for relation in tracked_relations:
        span_ids.update(relation.evidence_span_ids)
    for span_id in sorted(span_ids):
        span = spans_by_id.get(span_id)
        if span is None:
            digests.append(
                InputDigest(
                    kind="evidence-span",
                    input_id=span_id,
                    digest_sha256=digest_missing({"missing_span": span_id}),
                )
            )
            continue
        digests.append(
            InputDigest(
                kind="evidence-span",
                input_id=span_id,
                digest_sha256=canonical_sha256(span.to_dict()),
            )
        )
        versions = sources_by_id.get(span.source_id, [])
        seen_versions: set[str] = set()
        for source in versions:
            seen_versions.add(source.source_revision)
            digests.append(
                InputDigest(
                    kind="source",
                    input_id=f"{source.source_id}/{source.source_revision}",
                    digest_sha256=canonical_sha256(source.to_dict()),
                )
            )
        if span.source_revision not in seen_versions:
            digests.append(
                InputDigest(
                    kind="source",
                    input_id=f"{span.source_id}/{span.source_revision}",
                    digest_sha256=digest_missing(
                        {
                            "missing_source": span.source_id,
                            "source_revision": span.source_revision,
                        }
                    ),
                )
            )
        document = documents_by_key.get((span.document_id, span.revision_id))
        digests.append(
            InputDigest(
                kind="document-revision",
                input_id=f"{span.document_id}/{span.revision_id}",
                digest_sha256=(
                    canonical_sha256(document.to_dict())
                    if document is not None
                    else digest_missing(
                        {
                            "missing_document_revision": span.document_id,
                            "revision_id": span.revision_id,
                        }
                    )
                ),
            )
        )

    if authority_policy is not None:
        digests.append(
            InputDigest(
                kind="authority-policy",
                input_id=authority_policy.policy_id,
                digest_sha256=authority_policy.digest_sha256,
            )
        )
        for assignment in authority_policy.assignments:
            target_id = f"{assignment.target_type.value}/{assignment.target_id}"
            if assignment.target_revision_id is not None:
                target_id += f"/{assignment.target_revision_id}"
            target = authority_target_object(
                assignment,
                project=project,
                snapshot=snapshot,
                sources_by_key=sources_by_key,
                documents_by_key=documents_by_key,
                spans_by_id=spans_by_id,
            )
            digests.append(
                InputDigest(
                    kind="authority-target",
                    input_id=target_id,
                    digest_sha256=(
                        canonical_sha256(target.to_dict())
                        if target is not None
                        else digest_missing(
                            {
                                "missing_authority_target": target_id,
                                "assignment": assignment.authority_ref,
                            }
                        )
                    ),
                )
            )

    return canonical_input_digests(tuple(digests))


def _entry_id(section: SectionKind, key: str) -> str:
    return "entry-" + canonical_sha256({"section": section.value, "key": key})


def _build_sections(
    project: object,
    included: tuple[PrincipleRevision, ...],
    *,
    source_records: Sequence[SourceRecord],
    document_revisions: Sequence[DocumentRevision],
    evidence_spans: Sequence[EvidenceSpan],
) -> tuple[CompositionSection, ...]:
    by_section: dict[SectionKind, list[CompositionEntry]] = {
        section: [] for section in SECTION_ORDER
    }
    for field_name, text, attribution in (
        ("name", project.name, "project.name"),
        ("purpose", project.purpose, "project.purpose"),
        ("languages", ", ".join(project.languages), "project.languages"),
        (
            "target_profile",
            project.target_profile.value,
            "project.target_profile",
        ),
    ):
        by_section[SectionKind.PREAMBLE].append(
            CompositionEntry(
                entry_id=_entry_id(SectionKind.PREAMBLE, field_name),
                section=SectionKind.PREAMBLE,
                basis=CompositionBasis.PROJECT_METADATA,
                text=text,
                attribution=attribution,
            )
        )

    spans_by_id = {item.span_id: item for item in evidence_spans}
    sources_by_key = {
        (item.source_id, item.source_revision): item for item in source_records
    }
    documents_by_key = {
        (item.document_id, item.revision_id): item for item in document_revisions
    }
    for revision in included:
        section = classify_content_type(revision.type)
        source_refs: list[SourceSpanReference] = []
        for span_id in revision.origin.evidence_span_ids:
            span = spans_by_id.get(span_id)
            if span is None:
                continue
            source = sources_by_key.get((span.source_id, span.source_revision))
            document = documents_by_key.get((span.document_id, span.revision_id))
            if source is None or document is None:
                continue
            source_refs.append(
                SourceSpanReference(
                    span_id=span.span_id,
                    span_digest_sha256=canonical_sha256(span.to_dict()),
                    source_id=source.source_id,
                    source_revision=source.source_revision,
                    source_digest_sha256=canonical_sha256(source.to_dict()),
                    document_id=document.document_id,
                    revision_id=document.revision_id,
                    revision_digest_sha256=canonical_sha256(document.to_dict()),
                )
            )
        by_section[section].append(
            CompositionEntry(
                entry_id=_entry_id(
                    section, f"{revision.principle_id}/{revision.revision_id}"
                ),
                section=section,
                basis=CompositionBasis.APPROVED_REVISION,
                text=revision.text,
                attribution=f"approved_revision:{revision.revision_id}",
                principle_id=revision.principle_id,
                revision_id=revision.revision_id,
                revision_digest_sha256=canonical_sha256(revision.to_dict()),
                label=revision.label,
                title=revision.title,
                content_type=revision.type,
                modality=revision.modality,
                language=revision.language,
                scope=revision.scope,
                conditions=revision.conditions,
                exceptions=revision.exceptions,
                authority_ref=revision.authority_ref,
                origin_kind=revision.origin.kind,
                origin_span_ids=revision.origin.evidence_span_ids,
                source_refs=tuple(source_refs),
            )
        )
        by_section[SectionKind.ANNEXES].append(
            CompositionEntry(
                entry_id=_entry_id(
                    SectionKind.ANNEXES,
                    f"provenance/{revision.principle_id}/{revision.revision_id}",
                ),
                section=SectionKind.ANNEXES,
                basis=CompositionBasis.PROVENANCE_METADATA,
                text=(
                    f"{revision.principle_id} / {revision.revision_id}; "
                    f"origin={revision.origin.kind.value}; "
                    f"spans={','.join(revision.origin.evidence_span_ids) or 'none'}"
                ),
                attribution="draft.manifest",
            )
        )

    sections: list[CompositionSection] = []
    for section in SECTION_ORDER:
        entries = sorted(
            by_section[section],
            key=lambda item: (
                item.principle_id or "",
                item.revision_id or "",
                item.entry_id,
            ),
        )
        sections.append(CompositionSection(section=section, entries=tuple(entries)))
    return tuple(sections)


def _source_authorization(
    source: SourceRecord, all_versions: Sequence[SourceRecord], project_id: str
) -> bool:
    def version_allowed(item: SourceRecord) -> bool:
        return item.status is SourceStatus.ACCEPTED and any(
            permission.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES
            and permission.status is PermissionStatus.ALLOWED
            for permission in item.permissions
        )

    return (
        source.project_id == project_id
        and version_allowed(source)
        and all(version_allowed(item) for item in all_versions)
    )


def evaluate(
    *,
    project: object,
    snapshot: ConstitutionSnapshot,
    store: object,
    selected_revision_ids: Sequence[str],
    config: SynthesisConfig,
    authority_policy: AuthorityPolicy | None,
    governance_policy: object | None,
    source_records: Sequence[SourceRecord],
    document_revisions: Sequence[DocumentRevision],
    evidence_spans: Sequence[EvidenceSpan],
    reader: DocumentReader | None,
) -> Evaluation:
    """Build sections and findings from exact approved revisions."""

    project_id = project.project_id
    requested = tuple(selected_revision_ids)
    findings: list[IntrinsicFinding] = []

    def add_finding(
        code: IntrinsicDiagnosticCode,
        level: FindingLevel,
        message: str,
        references: Sequence[ExactReference] = (),
        section: SectionKind | None = None,
    ) -> None:
        findings.append(
            IntrinsicFinding(
                code=code,
                level=level,
                message=message,
                section=section,
                references=tuple(references),
            )
        )

    revisions_by_id = {item.revision_id: item for item in snapshot.revisions}
    principles_by_id = {item.principle_id: item for item in snapshot.principles}
    children = _children_map(snapshot)

    if config.selection_mode is SelectionMode.ALL_APPROVED_CURRENT:
        if requested:
            raise ValueError(
                "all_approved_current selection does not accept selected_revision_ids"
            )
        effective = _current_approved_ids(snapshot)
    else:
        effective = tuple(sorted(set(requested)))

    if not effective:
        add_finding(
            IntrinsicDiagnosticCode.EMPTY_SELECTION,
            FindingLevel.BLOCKER,
            "The selection contains no current approved revision.",
            references=(
                ExactReference(
                    kind=ReferenceKind.DRAFT,
                    ref_id=config.draft_id or "draft-pending",
                ),
            ),
        )

    if config.selection_mode is SelectionMode.EXPLICIT:
        duplicate_ids = sorted(
            {revision_id for revision_id in requested if requested.count(revision_id) > 1}
        )
        for revision_id in duplicate_ids:
            duplicate_refs = []
            revision = revisions_by_id.get(revision_id)
            if revision is not None:
                duplicate_refs.append(revision_reference(revision))
            else:
                duplicate_refs.append(_missing_revision_reference(revision_id))
            add_finding(
                IntrinsicDiagnosticCode.DUPLICATE_SELECTION,
                FindingLevel.BLOCKER,
                f"Selected revision {revision_id!r} appears more than once.",
                references=tuple(duplicate_refs),
            )

    candidates: list[PrincipleRevision] = []
    for revision_id in effective:
        revision = revisions_by_id.get(revision_id)
        if revision is None:
            add_finding(
                IntrinsicDiagnosticCode.REVISION_NOT_FOUND,
                FindingLevel.BLOCKER,
                f"Selected revision {revision_id!r} is not present in the project.",
                references=(_missing_revision_reference(revision_id),),
            )
            continue
        if revision.project_id != project_id:
            add_finding(
                IntrinsicDiagnosticCode.REVISION_NOT_FOUND,
                FindingLevel.BLOCKER,
                f"Selected revision {revision_id!r} belongs to another project.",
                references=(revision_reference(revision),),
            )
            continue
        if revision.review_status is not ReviewStatus.APPROVED:
            add_finding(
                IntrinsicDiagnosticCode.REVISION_NOT_APPROVED,
                FindingLevel.BLOCKER,
                (
                    f"Selected revision {revision_id!r} has review status "
                    f"{revision.review_status.value}, not approved."
                ),
                references=(revision_reference(revision),),
                section=classify_content_type(revision.type),
            )
            continue
        if children.get(revision_id):
            add_finding(
                IntrinsicDiagnosticCode.REVISION_HISTORICAL,
                FindingLevel.BLOCKER,
                f"Selected revision {revision_id!r} is historical because a child exists.",
                references=(revision_reference(revision),),
                section=classify_content_type(revision.type),
            )
            continue
        if revision.principle_id not in principles_by_id:
            add_finding(
                IntrinsicDiagnosticCode.PRINCIPLE_NOT_FOUND,
                FindingLevel.BLOCKER,
                f"Principle {revision.principle_id!r} is not present in the project.",
                references=(revision_reference(revision),),
                section=classify_content_type(revision.type),
            )
            continue
        candidates.append(revision)

    by_principle: dict[str, list[PrincipleRevision]] = defaultdict(list)
    for revision in candidates:
        by_principle[revision.principle_id].append(revision)
    incompatible_principles = {
        principle_id
        for principle_id, items in by_principle.items()
        if len(items) > 1
    }
    for principle_id in sorted(incompatible_principles):
        items = sorted(by_principle[principle_id], key=lambda item: item.revision_id)
        add_finding(
            IntrinsicDiagnosticCode.DUPLICATE_INCOMPATIBLE,
            FindingLevel.BLOCKER,
            (
                f"Multiple current approved revisions for principle {principle_id!r} "
                "cannot be composed as one normative identity."
            ),
            references=tuple(revision_reference(item) for item in items),
        )

    included = sorted(
        (
            revision
            for revision in candidates
            if revision.principle_id not in incompatible_principles
        ),
        key=lambda revision: (
            section_index(classify_content_type(revision.type)),
            revision.scope.profiles,
            revision.scope.domains,
            revision.principle_id,
            revision.revision_id,
        ),
    )

    # Detect literal duplicates whose normative meaning is incompatible.
    by_text: dict[str, list[PrincipleRevision]] = defaultdict(list)
    for revision in included:
        by_text[revision.text].append(revision)
    for text in sorted(by_text):
        group = sorted(by_text[text], key=lambda item: (item.principle_id, item.revision_id))
        for left_index in range(len(group)):
            for right_index in range(left_index + 1, len(group)):
                left, right = group[left_index], group[right_index]
                semantic_left = (
                    left.type,
                    left.modality,
                    left.conditions,
                    left.exceptions,
                )
                semantic_right = (
                    right.type,
                    right.modality,
                    right.conditions,
                    right.exceptions,
                )
                if semantic_left != semantic_right:
                    add_finding(
                        IntrinsicDiagnosticCode.DUPLICATE_INCOMPATIBLE,
                        FindingLevel.BLOCKER,
                        (
                            "Duplicate literal text carries incompatible type, modality, "
                            "conditions, or exceptions."
                        ),
                        references=(
                            revision_reference(left),
                            revision_reference(right),
                        ),
                    )

    sections = _build_sections(
        project,
        tuple(included),
        source_records=source_records,
        document_revisions=document_revisions,
        evidence_spans=evidence_spans,
    )
    entry_by_revision: dict[str, CompositionEntry] = {
        entry.revision_id: entry
        for section in sections
        for entry in section.entries
        if entry.basis is CompositionBasis.APPROVED_REVISION
        and entry.revision_id is not None
    }
    manifest = tuple(
        DraftRevisionRef(
            principle_id=revision.principle_id,
            revision_id=revision.revision_id,
        )
        for revision in included
    )
    composition_revisions = tuple(
        CompositionRevision(
            principle_id=revision.principle_id,
            revision_id=revision.revision_id,
            revision_digest_sha256=canonical_sha256(revision.to_dict()),
            section=classify_content_type(revision.type),
        )
        for revision in included
    )

    spans_by_id = {item.span_id: item for item in evidence_spans}
    sources_by_id: dict[str, list[SourceRecord]] = defaultdict(list)
    sources_by_key: dict[tuple[str, str], SourceRecord] = {}
    for source in source_records:
        sources_by_id[source.source_id].append(source)
        sources_by_key[(source.source_id, source.source_revision)] = source
    documents_by_key = {
        (item.document_id, item.revision_id): item for item in document_revisions
    }

    support_incomplete: set[str] = set()
    source_states: dict[str, dict[str, object]] = {}
    scope_groups: dict[str, list[PrincipleRevision]] = defaultdict(list)

    for revision in included:
        entry = entry_by_revision[revision.revision_id]
        section = entry.section
        rev_ref = revision_reference(revision)
        if revision.deliberation_status is DeliberationStatus.CONTESTED:
            add_finding(
                IntrinsicDiagnosticCode.DISPUTED_REVISION,
                FindingLevel.UNKNOWN,
                f"Revision {revision.revision_id!r} is explicitly contested.",
                references=(rev_ref,),
                section=section,
            )
        elif revision.deliberation_status is DeliberationStatus.UNDERDETERMINED:
            add_finding(
                IntrinsicDiagnosticCode.UNDERDETERMINED_REVISION,
                FindingLevel.UNKNOWN,
                f"Revision {revision.revision_id!r} remains underdetermined.",
                references=(rev_ref,),
                section=section,
            )
        for flag in revision.dispute_flags:
            add_finding(
                IntrinsicDiagnosticCode.DISPUTE_FLAG,
                FindingLevel.UNKNOWN,
                f"Revision {revision.revision_id!r} carries dispute flag {flag!r}.",
                references=(rev_ref,),
                section=section,
            )

        scope_match = compare_scopes(revision.scope, project.scope)
        scope_state = (
            CoverageState.KNOWN
            if scope_match is ScopeMatch.OVERLAP
            else CoverageState.UNKNOWN
        )
        scope_key = _scope_key(revision.scope)
        scope_groups[scope_key].append(revision)
        if scope_match is ScopeMatch.DISJOINT:
            add_finding(
                IntrinsicDiagnosticCode.SCOPE_OUTSIDE_PROJECT,
                FindingLevel.UNKNOWN,
                f"Revision {revision.revision_id!r} scope is disjoint from the project scope.",
                references=(rev_ref,),
                section=section,
            )
        elif scope_match is ScopeMatch.UNKNOWN:
            add_finding(
                IntrinsicDiagnosticCode.SCOPE_UNCERTAIN,
                FindingLevel.UNKNOWN,
                f"Revision {revision.revision_id!r} scope relation to the project is unknown.",
                references=(rev_ref,),
                section=section,
            )
        if scope_state is CoverageState.UNKNOWN:
            support_incomplete.add(revision.revision_id)

        span_ids = tuple(revision.origin.evidence_span_ids)
        required_evidence = (
            revision.origin.kind in _DOCUMENT_ORIGINS
            or (
                config.require_evidence_for_all_normative
                and revision.modality in _NORMATIVE_MODALITIES
            )
        )
        if required_evidence and not span_ids:
            support_incomplete.add(revision.revision_id)
            add_finding(
                IntrinsicDiagnosticCode.EVIDENCE_REQUIRED_MISSING,
                FindingLevel.BLOCKER,
                (
                    f"Revision {revision.revision_id!r} requires textual evidence but "
                    "declares no evidence span."
                ),
                references=(rev_ref,),
                section=section,
            )
        for span_id in span_ids:
            span = spans_by_id.get(span_id)
            if span is None:
                support_incomplete.add(revision.revision_id)
                state_bucket = source_states.setdefault(
                    f"span/{span_id}",
                    {
                        "state": CoverageState.UNKNOWN,
                        "refs": set(),
                    },
                )
                state_bucket["refs"].add(rev_ref)
                state_bucket["refs"].add(
                    ExactReference(
                        kind=ReferenceKind.EVIDENCE_SPAN,
                        ref_id=span_id,
                        qualifier="missing",
                    )
                )
                add_finding(
                    IntrinsicDiagnosticCode.SOURCE_REFERENCE_UNAVAILABLE,
                    FindingLevel.BLOCKER,
                    f"Evidence span {span_id!r} referenced by {revision.revision_id!r} is unavailable.",
                    references=(rev_ref,),
                    section=section,
                )
                continue
            source = sources_by_key.get((span.source_id, span.source_revision))
            document = documents_by_key.get((span.document_id, span.revision_id))
            if source is None or document is None:
                support_incomplete.add(revision.revision_id)
                refs = [rev_ref, span_reference(span)]
                if source is not None:
                    refs.append(source_reference(source))
                if document is not None:
                    refs.append(document_reference(document))
                add_finding(
                    IntrinsicDiagnosticCode.SOURCE_REFERENCE_UNAVAILABLE,
                    FindingLevel.BLOCKER,
                    (
                        f"Evidence span {span_id!r} cannot resolve its persisted source "
                        "or document revision."
                    ),
                    references=tuple(refs),
                    section=section,
                )
                continue
            all_versions = sources_by_id.get(source.source_id, [source])
            authorized = _source_authorization(source, all_versions, project_id)
            source_key = f"{source.source_id}/{source.source_revision}"
            bucket = source_states.setdefault(
                source_key,
                {"state": CoverageState.KNOWN, "refs": set(), "verified": 0, "issues": 0},
            )
            bucket["refs"].add(source_reference(source))
            bucket["refs"].add(span_reference(span))
            bucket["refs"].add(document_reference(document))
            if not authorized:
                support_incomplete.add(revision.revision_id)
                bucket["state"] = CoverageState.UNKNOWN
                bucket["issues"] = int(bucket["issues"]) + 1
                add_finding(
                    IntrinsicDiagnosticCode.SOURCE_NOT_AUTHORIZED,
                    FindingLevel.BLOCKER,
                    (
                        f"Source {source.source_id!r} revision {source.source_revision!r} "
                        "lacks accepted constitutional_sources permission history."
                    ),
                    references=(rev_ref, source_reference(source), span_reference(span)),
                    section=section,
                )
                continue
            if reader is None:
                support_incomplete.add(revision.revision_id)
                bucket["issues"] = int(bucket["issues"]) + 1
                bucket["state"] = CoverageState.UNKNOWN
                if required_evidence:
                    add_finding(
                        IntrinsicDiagnosticCode.EVIDENCE_REQUIRED_UNVERIFIABLE,
                        FindingLevel.BLOCKER,
                        (
                            f"Required evidence span {span_id!r} cannot be textually verified "
                            "without a curated document reader."
                        ),
                        references=(rev_ref, span_reference(span), document_reference(document)),
                        section=section,
                    )
                else:
                    add_finding(
                        IntrinsicDiagnosticCode.EVIDENCE_OPTIONAL_UNVERIFIED,
                        FindingLevel.UNKNOWN,
                        f"Optional evidence span {span_id!r} was not textually verified.",
                        references=(rev_ref, span_reference(span), document_reference(document)),
                        section=section,
                    )
                continue
            try:
                verify_span(store, reader, project_id, span)
            except SourceError as exc:
                support_incomplete.add(revision.revision_id)
                bucket["issues"] = int(bucket["issues"]) + 1
                bucket["state"] = (
                    CoverageState.PARTIAL
                    if int(bucket.get("verified", 0))
                    else CoverageState.UNKNOWN
                )
                if exc.code == "SOURCE_ACCESS_DENIED":
                    code = IntrinsicDiagnosticCode.SOURCE_NOT_AUTHORIZED
                    level = FindingLevel.BLOCKER
                    message = f"Evidence span {span_id!r} is denied by source permissions."
                elif exc.code == "SOURCE_REVISION_UNAVAILABLE":
                    code = IntrinsicDiagnosticCode.SOURCE_REFERENCE_UNAVAILABLE
                    level = FindingLevel.BLOCKER
                    message = f"Evidence span {span_id!r} source text is unavailable."
                elif required_evidence:
                    code = IntrinsicDiagnosticCode.EVIDENCE_REQUIRED_UNVERIFIABLE
                    level = FindingLevel.BLOCKER
                    message = (
                        f"Required evidence span {span_id!r} failed textual verification: "
                        f"{exc.code}."
                    )
                elif exc.code == "PARTIAL_SOURCE":
                    code = IntrinsicDiagnosticCode.EVIDENCE_PARTIAL
                    level = FindingLevel.UNKNOWN
                    message = f"Optional evidence span {span_id!r} comes from a partial source."
                else:
                    code = IntrinsicDiagnosticCode.EVIDENCE_OPTIONAL_UNVERIFIED
                    level = FindingLevel.UNKNOWN
                    message = (
                        f"Optional evidence span {span_id!r} failed textual verification: "
                        f"{exc.code}."
                    )
                add_finding(
                    code,
                    level if isinstance(level, FindingLevel) else FindingLevel.UNKNOWN,
                    message,
                    references=(rev_ref, span_reference(span), source_reference(source), document_reference(document)),
                    section=section,
                )
                continue
            if bucket["issues"]:
                bucket["state"] = CoverageState.PARTIAL
            bucket["verified"] = int(bucket.get("verified", 0)) + 1

        if revision.authority_ref is not None:
            refs = [rev_ref]
            if authority_policy is not None:
                refs.append(authority_reference(authority_policy))
            if authority_policy is None:
                support_incomplete.add(revision.revision_id)
                add_finding(
                    IntrinsicDiagnosticCode.AUTHORITY_UNRESOLVED,
                    FindingLevel.BLOCKER,
                    (
                        f"Revision {revision.revision_id!r} cites authority_ref "
                        f"{revision.authority_ref!r}, but no authority policy was supplied."
                    ),
                    references=tuple(refs),
                    section=section,
                )
            else:
                assignment = next(
                    (
                        item
                        for item in authority_policy.assignments
                        if item.authority_ref == revision.authority_ref
                    ),
                    None,
                )
                if assignment is None:
                    support_incomplete.add(revision.revision_id)
                    add_finding(
                        IntrinsicDiagnosticCode.AUTHORITY_UNRESOLVED,
                        FindingLevel.BLOCKER,
                        (
                            f"Authority reference {revision.authority_ref!r} has no assignment "
                            "in the supplied authority policy."
                        ),
                        references=tuple(refs),
                        section=section,
                    )
                elif authority_assignment_is_current(
                    assignment,
                    project=project,
                    snapshot=snapshot,
                    sources_by_key=sources_by_key,
                    documents_by_key=documents_by_key,
                    spans_by_id=spans_by_id,
                ) is None:
                    support_incomplete.add(revision.revision_id)
                    add_finding(
                        IntrinsicDiagnosticCode.AUTHORITY_UNRESOLVED,
                        FindingLevel.BLOCKER,
                        (
                            f"Authority reference {revision.authority_ref!r} does not match "
                            "a current project ID and digest."
                        ),
                        references=tuple(refs),
                        section=section,
                    )
        elif (
            config.require_authority_for_normative
            and revision.modality in _NORMATIVE_MODALITIES
        ):
            support_incomplete.add(revision.revision_id)
            add_finding(
                IntrinsicDiagnosticCode.AUTHORITY_REQUIRED_MISSING,
                FindingLevel.BLOCKER,
                (
                    f"Revision {revision.revision_id!r} requires authority but declares "
                    "no authority_ref."
                ),
                references=(rev_ref,),
                section=section,
            )

    included_ids = {item.revision_id for item in included}
    revisions_ref_by_id = {
        item.revision_id: item for item in snapshot.revisions
    }
    for conflict in sorted(snapshot.conflicts, key=lambda item: item.conflict_id):
        if not (set(conflict.revision_ids) & included_ids):
            continue
        if conflict.status in (ConflictStatus.RESOLVED, ConflictStatus.DISMISSED):
            continue
        refs = [conflict_reference(conflict)]
        refs.extend(
            revision_reference(revisions_ref_by_id[revision_id])
            for revision_id in conflict.revision_ids
            if revision_id in revisions_ref_by_id
        )
        if conflict.severity is Severity.CRITICAL:
            add_finding(
                IntrinsicDiagnosticCode.CRITICAL_CONFLICT_OPEN,
                FindingLevel.BLOCKER,
                (
                    f"Critical conflict {conflict.conflict_id!r} is still "
                    f"{conflict.status.value} for selected revisions."
                ),
                references=tuple(refs),
            )
        else:
            add_finding(
                IntrinsicDiagnosticCode.UNRESOLVED_CONFLICT,
                FindingLevel.UNKNOWN,
                (
                    f"Conflict {conflict.conflict_id!r} involving selected revisions is "
                    f"{conflict.status.value}."
                ),
                references=tuple(refs),
            )

    graph = build_graph(
        store,
        project_id,
        max_nodes=max(500, len(snapshot.revisions) + 16),
        max_edges=max(2000, len(snapshot.relations) + 16),
    )
    relations_by_id = {item.relation_id: item for item in snapshot.relations}

    def graph_refs(revision_ids: Sequence[str], relation_ids: Sequence[str]) -> tuple[ExactReference, ...]:
        refs: list[ExactReference] = []
        for revision_id in revision_ids:
            revision = revisions_ref_by_id.get(revision_id)
            if revision is not None:
                refs.append(revision_reference(revision))
        for relation_id in relation_ids:
            relation = relations_by_id.get(relation_id)
            if relation is not None:
                refs.append(relation_reference(relation))
        return tuple(refs)

    for issue in graph.issues:
        if issue.code in ("SOURCE_NOT_AUTHORIZED", "SOURCE_REFERENCE_UNAVAILABLE"):
            continue
        if issue.revision_ids and not (set(issue.revision_ids) & included_ids):
            continue
        refs = graph_refs(issue.revision_ids, issue.relation_ids)
        if issue.code == "COAPPLICABLE_PRECEDENCE_CYCLE":
            add_finding(
                IntrinsicDiagnosticCode.PRECEDENCE_CYCLE,
                FindingLevel.BLOCKER,
                "Coapplicable precedence override cycle involving selected revisions.",
                references=refs,
            )
        elif issue.code == "POSSIBLE_PRECEDENCE_CYCLE":
            add_finding(
                IntrinsicDiagnosticCode.POSSIBLE_PRECEDENCE_CYCLE,
                FindingLevel.UNKNOWN,
                "Precedence override cycle is possible but scope or conditions are uncertain.",
                references=refs,
            )
        elif issue.code == "AUTHORITY_UNVERIFIED":
            add_finding(
                IntrinsicDiagnosticCode.AUTHORITY_UNVERIFIED,
                (
                    FindingLevel.BLOCKER
                    if config.require_authority_for_normative
                    else FindingLevel.UNKNOWN
                ),
                "Active override or exception authority is not automatically verified.",
                references=refs,
            )
        elif issue.code == "BRANCHED_REVISION_LINEAGE":
            add_finding(
                IntrinsicDiagnosticCode.BRANCHED_LINEAGE,
                FindingLevel.UNKNOWN,
                "Selected lineage has multiple current leaves for at least one principle.",
                references=refs,
            )
        elif issue.code == "DEPENDENCY_CYCLE":
            add_finding(
                IntrinsicDiagnosticCode.DEPENDENCY_CYCLE,
                FindingLevel.UNKNOWN,
                "Dependency cycle involves selected revisions.",
                references=refs,
            )
        elif issue.code == "REFINEMENT_CYCLE":
            add_finding(
                IntrinsicDiagnosticCode.REFINEMENT_CYCLE,
                FindingLevel.UNKNOWN,
                "Refinement cycle involves selected revisions.",
                references=refs,
            )
        elif issue.code == "LINEAGE_CYCLE":
            add_finding(
                IntrinsicDiagnosticCode.LINEAGE_CYCLE,
                FindingLevel.UNKNOWN,
                "Derived/lineage cycle involves selected revisions.",
                references=refs,
            )

    revisions_by_section: dict[SectionKind, set[str]] = defaultdict(set)
    for revision in included:
        revisions_by_section[classify_content_type(revision.type)].add(
            revision.revision_id
        )

    coverage: list[CoverageRecord] = []
    for section in SECTION_ORDER:
        entries = next(item.entries for item in sections if item.section is section)
        if not entries:
            state = CoverageState.UNKNOWN
            detail = "No selected approved revision or attributable project metadata is available."
        else:
            revision_ids = revisions_by_section.get(section, set())
            if section in (SectionKind.PREAMBLE, SectionKind.ANNEXES):
                state = CoverageState.KNOWN
                detail = "Explicitly attributed project or provenance metadata is present."
            else:
                state = (
                    CoverageState.PARTIAL
                    if revision_ids & support_incomplete
                    else CoverageState.KNOWN
                )
                detail = (
                    "Some entries have incomplete source, scope, or authority support."
                    if state is CoverageState.PARTIAL
                    else "All selected entries for this section are literally present."
                )
        coverage.append(
            CoverageRecord(
                dimension=CoverageDimension.SECTION,
                key=section.value,
                state=state,
                references=(section_reference(section),),
                detail=detail,
            )
        )

    for key in sorted(source_states):
        bucket = source_states[key]
        refs = tuple(bucket["refs"])  # type: ignore[arg-type]
        state = bucket["state"]
        coverage.append(
            CoverageRecord(
                dimension=CoverageDimension.SOURCE,
                key=key,
                state=state,  # type: ignore[arg-type]
                references=refs,
                detail=(
                    "Curated textual verification succeeded."
                    if state is CoverageState.KNOWN
                    else "Textual verification is partial or missing; this is not a pass."
                ),
            )
        )

    for key in sorted(scope_groups):
        revisions = sorted(scope_groups[key], key=lambda item: item.revision_id)
        match = compare_scopes(revisions[0].scope, project.scope)
        state = (
            CoverageState.KNOWN
            if match is ScopeMatch.OVERLAP
            else CoverageState.UNKNOWN
        )
        coverage.append(
            CoverageRecord(
                dimension=CoverageDimension.SCOPE,
                key=key,
                state=state,
                references=tuple(revision_reference(item) for item in revisions),
                scope=revisions[0].scope,
                detail=(
                    "Explicit scope labels overlap the project scope."
                    if state is CoverageState.KNOWN
                    else "Scope relation is disjoint or cannot be decided from explicit labels."
                ),
            )
        )

    input_digests = compute_relevant_input_digests(
        project=project,
        snapshot=snapshot,
        config=config,
        requested_selection=requested,
        authority_policy=authority_policy,
        governance_policy=governance_policy,
        source_records=source_records,
        document_revisions=document_revisions,
        evidence_spans=evidence_spans,
    )
    limitations = [
        "Conflict and scope checks are conservative; no blocker-free report proves semantic consistency.",
        "Intrinsic validation checks exact text, provenance and policies only; it is not human ratification.",
        "Graph and conflict analyses are provisional evidence and never constitute approval or ratification.",
    ]
    if reader is None:
        limitations.append(
            "No curated document reader was supplied; textual evidence remains unverified."
        )
    return Evaluation(
        selected_revision_ids=effective,
        included_revisions=tuple(included),
        manifest=manifest,
        revisions=composition_revisions,
        sections=sections,
        findings=canonical_findings(tuple(findings)),
        coverage=canonical_coverage(tuple(coverage)),
        input_digests=input_digests,
        limitations=tuple(sorted(set(limitations))),
    )


def validate_composition_entries(
    composition: object,
    snapshot: ConstitutionSnapshot,
) -> tuple[IntrinsicFinding, ...]:
    """Check that every approved entry still matches its exact revision.

    Detects semantic content changes (modality, condition, exception, text,
    scope, authority, digest) independently of draft status or decisions.
    """

    revisions_by_id = {item.revision_id: item for item in snapshot.revisions}
    findings: list[IntrinsicFinding] = []
    for section in composition.sections:
        for entry in section.entries:
            if entry.basis is not CompositionBasis.APPROVED_REVISION:
                continue
            revision = revisions_by_id.get(entry.revision_id)
            if revision is None:
                findings.append(
                    IntrinsicFinding(
                        code=IntrinsicDiagnosticCode.REVISION_CHANGED,
                        level=FindingLevel.BLOCKER,
                        message=(
                            f"Composition entry references unavailable revision "
                            f"{entry.revision_id!r}."
                        ),
                        section=entry.section,
                        references=(_missing_revision_reference(entry.revision_id),),
                    )
                )
                continue
            revision_digest = canonical_sha256(revision.to_dict())
            differences: list[str] = []
            scalar_fields = (
                ("principle_id", revision.principle_id, entry.principle_id),
                ("text", revision.text, entry.text),
                ("type", revision.type, entry.content_type),
                ("modality", revision.modality, entry.modality),
                ("language", revision.language, entry.language),
                ("scope", revision.scope, entry.scope),
                ("conditions", revision.conditions, entry.conditions),
                ("exceptions", revision.exceptions, entry.exceptions),
                ("authority_ref", revision.authority_ref, entry.authority_ref),
                ("origin_kind", revision.origin.kind, entry.origin_kind),
                ("label", revision.label, entry.label),
                ("title", revision.title, entry.title),
                (
                    "origin_span_ids",
                    tuple(sorted(revision.origin.evidence_span_ids)),
                    tuple(sorted(entry.origin_span_ids)),
                ),
            )
            for name, expected, actual in scalar_fields:
                if expected != actual:
                    differences.append(name)
            if revision_digest != entry.revision_digest_sha256:
                differences.append("revision_digest_sha256")
            if differences:
                findings.append(
                    IntrinsicFinding(
                        code=IntrinsicDiagnosticCode.REVISION_CHANGED,
                        level=FindingLevel.BLOCKER,
                        message=(
                            f"Revision {revision.revision_id!r} differs from its exact "
                            f"composition fields: {', '.join(sorted(differences))}."
                        ),
                        section=entry.section,
                        references=(revision_reference(revision),),
                    )
                )
    return canonical_findings(tuple(findings))


__all__ = [
    "Evaluation",
    "authority_assignment_is_current",
    "authority_reference",
    "authority_target_object",
    "compute_relevant_input_digests",
    "conflict_reference",
    "document_reference",
    "evaluate",
    "load_current_snapshot",
    "policy_reference",
    "require_current_intrinsic_report",
    "relation_reference",
    "revision_reference",
    "section_reference",
    "source_reference",
    "span_reference",
    "validate_composition_entries",
]


def load_current_snapshot(
    store: object,
    connection: object,
    project_id: str,
) -> tuple[object, ConstitutionSnapshot, tuple[SourceRecord, ...], tuple[DocumentRevision, ...], tuple[EvidenceSpan, ...]]:
    """Decode the current snapshot using an already-open SQLite transaction."""

    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR

    project_row = store._require_project_row(connection, project_id)  # type: ignore[attr-defined]
    project = store._decode_project(project_row)  # type: ignore[attr-defined]
    specs = _SPECS_BY_APPEND_ATTR
    values: dict[str, tuple[object, ...]] = {}
    for name in (
        "principles",
        "candidates",
        "revisions",
        "relations",
        "conflicts",
        "decisions",
        "drafts",
    ):
        values[name] = store._fetch_all(connection, specs[name], project_id)  # type: ignore[attr-defined]
    snapshot = ConstitutionSnapshot(
        project=project,
        principles=values["principles"],
        candidates=values["candidates"],
        revisions=values["revisions"],
        relations=values["relations"],
        conflicts=values["conflicts"],
        decisions=values["decisions"],
        drafts=values["drafts"],
    )
    return (
        project,
        snapshot,
        tuple(store._fetch_all(connection, specs["sources"], project_id)),  # type: ignore[attr-defined]
        tuple(
            store._fetch_all(connection, specs["document_revisions"], project_id)  # type: ignore[attr-defined]
        ),
        tuple(store._fetch_all(connection, specs["evidence_spans"], project_id)),  # type: ignore[attr-defined]
    )


def _gov_deny(message: str, code: str = "GOVERNANCE_DENIED") -> None:
    from ..persistence.errors import PersistenceError

    raise PersistenceError(code, message)


def require_current_intrinsic_report(
    store: object,
    connection: object,
    project_id: str,
    draft: object,
    *,
    allowed_statuses: tuple[str, ...] = ("reviewable",),
) -> IntrinsicValidationReport:
    """Governance gate: current provenance-linked, blocker-free report or deny."""

    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    from .models import draft_content_digest, legacy_draft_content_digest

    specs = _SPECS_BY_APPEND_ATTR
    report_spec = specs["intrinsic_reports"]
    comp_spec = specs["draft_compositions"]
    all_reports = store._fetch_all(connection, report_spec, project_id)  # type: ignore[attr-defined]
    draft_reports = [
        item
        for item in all_reports
        if isinstance(item, IntrinsicValidationReport)
        and item.draft_id == getattr(draft, "draft_id")
    ]
    if not draft_reports:
        _gov_deny("draft validation requires a persisted intrinsic validation report")
    report = draft_reports[-1]
    if report.composition_id is None or report.composition_digest_sha256 is None:
        _gov_deny(
            "draft validation requires a report linked to an exact persisted composition"
        )
    comp_row = store._entity_row(  # type: ignore[attr-defined]
        connection,
        comp_spec,
        project_id,
        (report.composition_id,),
    )
    if comp_row is None:
        _gov_deny("intrinsic report composition is unavailable")
    composition = store._load_spec_entity_from_row(comp_spec, comp_row)  # type: ignore[attr-defined]
    if (
        not isinstance(composition, object)
        or composition.project_id != project_id
        or composition.draft_id != report.draft_id
        or composition.composition_id != report.composition_id
        or composition.digest_sha256 != report.composition_digest_sha256
        or composition.draft_content_sha256 != report.draft_content_sha256
        or draft_content_digest(draft, composition.sections)
        != report.draft_content_sha256
        or composition.configuration.digest_sha256 != report.configuration_sha256
        or composition.configuration.rules_version != report.rules_version
        or composition.policy_ref != report.policy_ref
        or getattr(draft, "policy_ref") != report.policy_ref
        or getattr(draft, "manifest") != composition.manifest
        or getattr(draft, "parent_release_id")
        != composition.configuration.parent_release_id
    ):
        _gov_deny("intrinsic report does not exactly match the current draft and composition")
    if getattr(draft, "status").value not in allowed_statuses:
        _gov_deny("draft status does not permit this operation")
    if report.blocked:
        _gov_deny("draft validation requires a blocker-free intrinsic report")

    project, snapshot, sources, documents, spans = load_current_snapshot(
        store, connection, project_id
    )
    if canonical_sha256(getattr(project, "to_dict")()) != canonical_sha256(
        snapshot.project.to_dict()
    ):
        _gov_deny("current project changed during validation")
    tamper_findings = validate_composition_entries(composition, snapshot)
    if any(item.level is FindingLevel.BLOCKER for item in tamper_findings):
        _gov_deny("composition no longer matches its exact approved revisions")

    governance_policy = store._gov_policy(connection, project_id)  # type: ignore[attr-defined]
    requested = (
        tuple(composition.selected_revision_ids)
        if composition.configuration.selection_mode is SelectionMode.EXPLICIT
        else ()
    )
    current_inputs = compute_relevant_input_digests(
        project=project,
        snapshot=snapshot,
        config=composition.configuration,
        requested_selection=requested,
        authority_policy=composition.authority_policy,
        governance_policy=governance_policy,
        source_records=sources,
        document_revisions=documents,
        evidence_spans=spans,
    )
    if current_inputs != report.input_digests:
        _gov_deny(
            "intrinsic validation report is stale for current exact inputs",
            "STALE_REVISION",
        )
    return report
