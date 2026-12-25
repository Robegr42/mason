"""Immutable canonical models for CAI-11 synthesis and intrinsic validation.

The normative content of a draft is never rewritten here: composition entries
reference exact approved revision revisions and carry their literal text and
metadata.  These models deliberately do not import any provider, network or
model runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from mason.contracts.canonical import SCHEMA_VERSION, canonical_sha256

from ..core.fields import (
    check_record_type,
    ensure_exact_fields,
    ensure_mapping,
    field_names,
    json_bool,
    json_enum,
    json_list,
    json_optional_str,
    json_str,
    require_bool,
    require_enum,
    require_hash,
    require_id,
    require_instance,
    require_language_tag,
    require_optional_id,
    require_optional_text,
    require_schema_version,
    require_text,
    require_token,
    require_tuple,
    require_version,
)
from ..core.models import (
    ContentType,
    DraftRevisionRef,
    Modality,
    OriginKind,
    PolicyReference,
    Scope,
)

RULES_VERSION = "1.0"
CONTENT_VERSION = "1.0"


class SelectionMode(str, Enum):
    EXPLICIT = "explicit"
    ALL_APPROVED_CURRENT = "all_approved_current"


class SectionKind(str, Enum):
    PREAMBLE = "preamble"
    PURPOSE_AND_ROLE = "purpose_and_role"
    VALUES = "values"
    GENERAL_PRINCIPLES = "general_principles"
    RESTRICTIONS = "restrictions"
    DOMAIN_MODULES = "domain_modules"
    META_PRINCIPLES = "meta_principles"
    NON_NORMATIVE_CONTEXT = "non_normative_context"
    ANNEXES = "annexes"


SECTION_ORDER: tuple[SectionKind, ...] = (
    SectionKind.PREAMBLE,
    SectionKind.PURPOSE_AND_ROLE,
    SectionKind.VALUES,
    SectionKind.GENERAL_PRINCIPLES,
    SectionKind.RESTRICTIONS,
    SectionKind.DOMAIN_MODULES,
    SectionKind.META_PRINCIPLES,
    SectionKind.NON_NORMATIVE_CONTEXT,
    SectionKind.ANNEXES,
)

_SECTION_INDEX = {item: index for index, item in enumerate(SECTION_ORDER)}


def classify_content_type(content_type: ContentType) -> SectionKind:
    """Map an approved revision's declared type to the canonical section."""

    if content_type in (ContentType.PURPOSE, ContentType.ROLE):
        return SectionKind.PURPOSE_AND_ROLE
    if content_type is ContentType.VALUE:
        return SectionKind.VALUES
    if content_type is ContentType.BEHAVIORAL_PRINCIPLE:
        return SectionKind.GENERAL_PRINCIPLES
    if content_type is ContentType.HARD_CONSTRAINT:
        return SectionKind.RESTRICTIONS
    if content_type is ContentType.DOMAIN_RULE:
        return SectionKind.DOMAIN_MODULES
    if content_type is ContentType.META_PRINCIPLE:
        return SectionKind.META_PRINCIPLES
    return SectionKind.NON_NORMATIVE_CONTEXT


class FindingLevel(str, Enum):
    BLOCKER = "blocker"
    WARNING = "warning"
    UNKNOWN = "unknown"


class CoverageDimension(str, Enum):
    SECTION = "section"
    SOURCE = "source"
    SCOPE = "scope"


class CoverageState(str, Enum):
    KNOWN = "known"
    PARTIAL = "partial"
    UNKNOWN = "unknown"


class CompositionBasis(str, Enum):
    PROJECT_METADATA = "project_metadata"
    APPROVED_REVISION = "approved_revision"
    PROVENANCE_METADATA = "provenance_metadata"


class ReferenceKind(str, Enum):
    PROJECT = "project"
    DRAFT = "draft"
    COMPOSITION = "composition"
    POLICY_REFERENCE = "policy_reference"
    PRINCIPLE_IDENTITY = "principle_identity"
    PRINCIPLE_REVISION = "principle_revision"
    RELATION = "relation"
    CONFLICT = "conflict"
    SOURCE = "source"
    DOCUMENT_REVISION = "document_revision"
    EVIDENCE_SPAN = "evidence_span"
    AUTHORITY_POLICY = "authority_policy"
    GOVERNANCE_POLICY = "governance_policy"
    REVIEW_DECISION = "review_decision"
    SECTION = "section"
    SCOPE = "scope"


class AuthorityTargetType(str, Enum):
    PROJECT = "project"
    PRINCIPLE_IDENTITY = "principle_identity"
    PRINCIPLE_REVISION = "principle_revision"
    RELATION = "relation"
    CONFLICT = "conflict"
    REVIEW_DECISION = "review_decision"
    DRAFT = "draft"
    SOURCE = "source"
    DOCUMENT_REVISION = "document_revision"
    EVIDENCE_SPAN = "evidence_span"


class IntrinsicDiagnosticCode(str, Enum):
    EMPTY_SELECTION = "EMPTY_SELECTION"
    DUPLICATE_SELECTION = "DUPLICATE_SELECTION"
    REVISION_NOT_FOUND = "REVISION_NOT_FOUND"
    REVISION_NOT_APPROVED = "REVISION_NOT_APPROVED"
    REVISION_HISTORICAL = "REVISION_HISTORICAL"
    PRINCIPLE_NOT_FOUND = "PRINCIPLE_NOT_FOUND"
    DUPLICATE_INCOMPATIBLE = "DUPLICATE_INCOMPATIBLE"
    REVISION_CHANGED = "REVISION_CHANGED"
    COMPOSITION_MISSING = "COMPOSITION_MISSING"
    COMPOSITION_MISMATCH = "COMPOSITION_MISMATCH"
    CONTENT_DIGEST_MISMATCH = "CONTENT_DIGEST_MISMATCH"
    SOURCE_REFERENCE_UNAVAILABLE = "SOURCE_REFERENCE_UNAVAILABLE"
    SOURCE_NOT_AUTHORIZED = "SOURCE_NOT_AUTHORIZED"
    EVIDENCE_REQUIRED_MISSING = "EVIDENCE_REQUIRED_MISSING"
    EVIDENCE_REQUIRED_UNVERIFIABLE = "EVIDENCE_REQUIRED_UNVERIFIABLE"
    EVIDENCE_OPTIONAL_UNVERIFIED = "EVIDENCE_OPTIONAL_UNVERIFIED"
    EVIDENCE_PARTIAL = "EVIDENCE_PARTIAL"
    AUTHORITY_REQUIRED_MISSING = "AUTHORITY_REQUIRED_MISSING"
    AUTHORITY_UNRESOLVED = "AUTHORITY_UNRESOLVED"
    AUTHORITY_UNVERIFIED = "AUTHORITY_UNVERIFIED"
    CRITICAL_CONFLICT_OPEN = "CRITICAL_CONFLICT_OPEN"
    UNRESOLVED_CONFLICT = "UNRESOLVED_CONFLICT"
    PRECEDENCE_CYCLE = "PRECEDENCE_CYCLE"
    POSSIBLE_PRECEDENCE_CYCLE = "POSSIBLE_PRECEDENCE_CYCLE"
    DEPENDENCY_CYCLE = "DEPENDENCY_CYCLE"
    REFINEMENT_CYCLE = "REFINEMENT_CYCLE"
    LINEAGE_CYCLE = "LINEAGE_CYCLE"
    SCOPE_OUTSIDE_PROJECT = "SCOPE_OUTSIDE_PROJECT"
    SCOPE_UNCERTAIN = "SCOPE_UNCERTAIN"
    DISPUTED_REVISION = "DISPUTED_REVISION"
    UNDERDETERMINED_REVISION = "UNDERDETERMINED_REVISION"
    DISPUTE_FLAG = "DISPUTE_FLAG"
    BRANCHED_LINEAGE = "BRANCHED_LINEAGE"
    REVIEWABLE_CONTENT_EXCLUDED = "REVIEWABLE_CONTENT_EXCLUDED"


@dataclass(frozen=True, kw_only=True, slots=True)
class ExactReference:
    kind: ReferenceKind
    ref_id: str
    qualifier: str | None = None
    digest_sha256: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "intrinsic_reference"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_enum(self.kind, ReferenceKind, "kind")
        require_text(self.ref_id, "ref_id", max_length=300)
        require_optional_text(self.qualifier, "qualifier", max_length=300)
        if self.digest_sha256 is not None:
            require_hash(self.digest_sha256, "digest_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "kind": self.kind.value,
            "ref_id": self.ref_id,
            "qualifier": self.qualifier,
            "digest_sha256": self.digest_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> ExactReference:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            kind=json_enum(mapping["kind"], ReferenceKind, "kind"),
            ref_id=json_str(mapping["ref_id"], "ref_id"),
            qualifier=json_optional_str(mapping["qualifier"], "qualifier"),
            digest_sha256=json_optional_str(mapping["digest_sha256"], "digest_sha256"),
        )


def _reference_key(item: ExactReference) -> tuple[str, str, str, str]:
    return (
        item.kind.value,
        item.ref_id,
        item.qualifier or "",
        item.digest_sha256 or "",
    )


def _canonical_references(
    values: tuple[ExactReference, ...], field: str
) -> tuple[ExactReference, ...]:
    checked = require_tuple(values, field)
    for index, item in enumerate(checked):
        require_instance(item, ExactReference, f"{field}[{index}]")
    return tuple(sorted(dict.fromkeys(checked), key=_reference_key))  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class InputDigest:
    kind: str
    input_id: str
    digest_sha256: str
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "intrinsic_input_digest"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_token(self.kind, "kind")
        require_text(self.input_id, "input_id", max_length=300)
        require_hash(self.digest_sha256, "digest_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "kind": self.kind,
            "input_id": self.input_id,
            "digest_sha256": self.digest_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> InputDigest:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            kind=json_str(mapping["kind"], "kind"),
            input_id=json_str(mapping["input_id"], "input_id"),
            digest_sha256=json_str(mapping["digest_sha256"], "digest_sha256"),
        )


def canonical_input_digests(values: tuple[InputDigest, ...]) -> tuple[InputDigest, ...]:
    checked = require_tuple(values, "input_digests")
    by_key: dict[tuple[str, str], InputDigest] = {}
    for index, item in enumerate(checked):
        require_instance(item, InputDigest, f"input_digests[{index}]")
        assert isinstance(item, InputDigest)
        key = (item.kind, item.input_id)
        if key in by_key and by_key[key] != item:
            raise ValueError(f"conflicting input digest for {key!r}")
        by_key[key] = item
    return tuple(by_key[key] for key in sorted(by_key))


@dataclass(frozen=True, kw_only=True, slots=True)
class AuthorityAssignment:
    authority_ref: str
    target_type: AuthorityTargetType
    target_id: str
    target_revision_id: str | None
    target_digest_sha256: str
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "authority_assignment"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.authority_ref, "authority_ref")
        require_enum(self.target_type, AuthorityTargetType, "target_type")
        require_id(self.target_id, "target_id")
        require_optional_id(self.target_revision_id, "target_revision_id")
        require_hash(self.target_digest_sha256, "target_digest_sha256")
        if self.target_type in (
            AuthorityTargetType.SOURCE,
            AuthorityTargetType.DOCUMENT_REVISION,
        ) and self.target_revision_id is None:
            raise ValueError(
                f"{self.target_type.value} authority target requires target_revision_id"
            )
        if self.target_type not in (
            AuthorityTargetType.SOURCE,
            AuthorityTargetType.DOCUMENT_REVISION,
        ) and self.target_revision_id is not None:
            raise ValueError(
                f"{self.target_type.value} authority target cannot name a revision"
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "authority_ref": self.authority_ref,
            "target_type": self.target_type.value,
            "target_id": self.target_id,
            "target_revision_id": self.target_revision_id,
            "target_digest_sha256": self.target_digest_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> AuthorityAssignment:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            authority_ref=json_str(mapping["authority_ref"], "authority_ref"),
            target_type=json_enum(
                mapping["target_type"], AuthorityTargetType, "target_type"
            ),
            target_id=json_str(mapping["target_id"], "target_id"),
            target_revision_id=json_optional_str(
                mapping["target_revision_id"], "target_revision_id"
            ),
            target_digest_sha256=json_str(
                mapping["target_digest_sha256"], "target_digest_sha256"
            ),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class AuthorityPolicy:
    """Explicit caller-supplied authority table; never inferred from text."""

    policy_id: str
    version: str
    assignments: tuple[AuthorityAssignment, ...]
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "authority_policy"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.policy_id, "policy_id")
        require_version(self.version, "version")
        assignments = require_tuple(self.assignments, "assignments")
        seen: set[str] = set()
        for index, item in enumerate(assignments):
            require_instance(item, AuthorityAssignment, f"assignments[{index}]")
            assert isinstance(item, AuthorityAssignment)
            if item.authority_ref in seen:
                raise ValueError(f"duplicate authority_ref {item.authority_ref!r}")
            seen.add(item.authority_ref)
        object.__setattr__(
            self,
            "assignments",
            tuple(sorted(assignments, key=lambda item: item.authority_ref)),  # type: ignore[union-attr]
        )

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "policy_id": self.policy_id,
            "version": self.version,
            "assignments": [item.to_dict() for item in self.assignments],
        }

    @classmethod
    def from_dict(cls, data: object) -> AuthorityPolicy:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            policy_id=json_str(mapping["policy_id"], "policy_id"),
            version=json_str(mapping["version"], "version"),
            assignments=tuple(
                AuthorityAssignment.from_dict(item)
                for item in json_list(mapping["assignments"], "assignments")
            ),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class SynthesisConfig:
    policy_ref: PolicyReference
    selection_mode: SelectionMode = SelectionMode.EXPLICIT
    require_evidence_for_all_normative: bool = False
    require_authority_for_normative: bool = False
    parent_release_id: str | None = None
    draft_id: str | None = None
    rules_version: str = RULES_VERSION
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "synthesis_config"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_instance(self.policy_ref, PolicyReference, "policy_ref")
        require_enum(self.selection_mode, SelectionMode, "selection_mode")
        require_bool(
            self.require_evidence_for_all_normative,
            "require_evidence_for_all_normative",
        )
        require_bool(
            self.require_authority_for_normative,
            "require_authority_for_normative",
        )
        require_optional_id(self.parent_release_id, "parent_release_id")
        require_optional_id(self.draft_id, "draft_id")
        require_version(self.rules_version, "rules_version")

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "policy_ref": self.policy_ref.to_dict(),
            "selection_mode": self.selection_mode.value,
            "require_evidence_for_all_normative": self.require_evidence_for_all_normative,
            "require_authority_for_normative": self.require_authority_for_normative,
            "parent_release_id": self.parent_release_id,
            "draft_id": self.draft_id,
            "rules_version": self.rules_version,
        }

    @classmethod
    def from_dict(cls, data: object) -> SynthesisConfig:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            policy_ref=PolicyReference.from_dict(mapping["policy_ref"]),
            selection_mode=json_enum(
                mapping["selection_mode"], SelectionMode, "selection_mode"
            ),
            require_evidence_for_all_normative=json_bool(
                mapping["require_evidence_for_all_normative"],
                "require_evidence_for_all_normative",
            ),
            require_authority_for_normative=json_bool(
                mapping["require_authority_for_normative"],
                "require_authority_for_normative",
            ),
            parent_release_id=json_optional_str(
                mapping["parent_release_id"], "parent_release_id"
            ),
            draft_id=json_optional_str(mapping["draft_id"], "draft_id"),
            rules_version=json_str(mapping["rules_version"], "rules_version"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class SourceSpanReference:
    span_id: str
    span_digest_sha256: str
    source_id: str
    source_revision: str
    source_digest_sha256: str
    document_id: str
    revision_id: str
    revision_digest_sha256: str
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "synthesis_source_span_ref"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in (
            "span_id",
            "source_id",
            "source_revision",
            "document_id",
            "revision_id",
        ):
            require_id(getattr(self, name), name)
        for name in (
            "span_digest_sha256",
            "source_digest_sha256",
            "revision_digest_sha256",
        ):
            require_hash(getattr(self, name), name)

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            **{
                name: getattr(self, name)
                for name in (
                    "span_id",
                    "span_digest_sha256",
                    "source_id",
                    "source_revision",
                    "source_digest_sha256",
                    "document_id",
                    "revision_id",
                    "revision_digest_sha256",
                )
            },
        }

    @classmethod
    def from_dict(cls, data: object) -> SourceSpanReference:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            span_id=json_str(mapping["span_id"], "span_id"),
            span_digest_sha256=json_str(
                mapping["span_digest_sha256"], "span_digest_sha256"
            ),
            source_id=json_str(mapping["source_id"], "source_id"),
            source_revision=json_str(mapping["source_revision"], "source_revision"),
            source_digest_sha256=json_str(
                mapping["source_digest_sha256"], "source_digest_sha256"
            ),
            document_id=json_str(mapping["document_id"], "document_id"),
            revision_id=json_str(mapping["revision_id"], "revision_id"),
            revision_digest_sha256=json_str(
                mapping["revision_digest_sha256"], "revision_digest_sha256"
            ),
        )


def _text_tuple(value: object, field: str, *, max_length: int = 5000) -> tuple[str, ...]:
    result = require_tuple(value, field)
    for index, item in enumerate(result):
        require_text(item, f"{field}[{index}]", max_length=max_length)
    return result  # type: ignore[return-value]


def _id_tuple(
    value: object, field: str, *, require_unique_items: bool = True
) -> tuple[str, ...]:
    result = require_tuple(value, field)
    for index, item in enumerate(result):
        require_id(item, f"{field}[{index}]")
    if require_unique_items and len(result) != len(set(result)):
        raise ValueError(f"{field} contains duplicates")
    return result  # type: ignore[return-value]


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionEntry:
    entry_id: str
    section: SectionKind
    basis: CompositionBasis
    text: str
    attribution: str
    principle_id: str | None = None
    revision_id: str | None = None
    revision_digest_sha256: str | None = None
    label: str | None = None
    title: str | None = None
    content_type: ContentType | None = None
    modality: Modality | None = None
    language: str | None = None
    scope: Scope | None = None
    conditions: tuple[str, ...] = ()
    exceptions: tuple[str, ...] = ()
    authority_ref: str | None = None
    origin_kind: OriginKind | None = None
    origin_span_ids: tuple[str, ...] = ()
    source_refs: tuple[SourceSpanReference, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "draft_composition_entry"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.entry_id, "entry_id")
        require_enum(self.section, SectionKind, "section")
        require_enum(self.basis, CompositionBasis, "basis")
        require_text(self.text, "text")
        require_text(self.attribution, "attribution", max_length=300)
        require_optional_id(self.principle_id, "principle_id")
        require_optional_id(self.revision_id, "revision_id")
        if self.revision_digest_sha256 is not None:
            require_hash(self.revision_digest_sha256, "revision_digest_sha256")
        require_optional_text(self.label, "label", max_length=200)
        require_optional_text(self.title, "title", max_length=500)
        if self.content_type is not None:
            require_enum(self.content_type, ContentType, "content_type")
        if self.modality is not None:
            require_enum(self.modality, Modality, "modality")
        if self.language is not None:
            require_language_tag(self.language, "language")
        if self.scope is not None:
            require_instance(self.scope, Scope, "scope")
        _text_tuple(self.conditions, "conditions")
        _text_tuple(self.exceptions, "exceptions")
        require_optional_id(self.authority_ref, "authority_ref")
        if self.origin_kind is not None:
            require_enum(self.origin_kind, OriginKind, "origin_kind")
        origin_spans = _id_tuple(self.origin_span_ids, "origin_span_ids")
        object.__setattr__(self, "origin_span_ids", tuple(sorted(origin_spans)))
        refs = require_tuple(self.source_refs, "source_refs")
        for index, item in enumerate(refs):
            require_instance(item, SourceSpanReference, f"source_refs[{index}]")
        refs_sorted = tuple(sorted(refs, key=lambda item: item.span_id))  # type: ignore[union-attr]
        if len({item.span_id for item in refs_sorted}) != len(refs_sorted):
            raise ValueError("duplicate source span reference")
        object.__setattr__(self, "source_refs", refs_sorted)
        if self.basis is CompositionBasis.APPROVED_REVISION:
            if (
                self.principle_id is None
                or self.revision_id is None
                or self.revision_digest_sha256 is None
                or self.content_type is None
                or self.modality is None
                or self.language is None
                or self.scope is None
                or self.origin_kind is None
            ):
                raise ValueError("approved revision entry lacks exact revision metadata")
        else:
            if any(
                item is not None
                for item in (
                    self.principle_id,
                    self.revision_id,
                    self.revision_digest_sha256,
                    self.content_type,
                    self.modality,
                    self.language,
                    self.scope,
                    self.authority_ref,
                    self.origin_kind,
                )
            ) or self.conditions or self.exceptions or self.origin_span_ids or self.source_refs:
                raise ValueError("metadata entry cannot claim revision provenance")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "entry_id": self.entry_id,
            "section": self.section.value,
            "basis": self.basis.value,
            "text": self.text,
            "attribution": self.attribution,
            "principle_id": self.principle_id,
            "revision_id": self.revision_id,
            "revision_digest_sha256": self.revision_digest_sha256,
            "label": self.label,
            "title": self.title,
            "content_type": (
                self.content_type.value if self.content_type is not None else None
            ),
            "modality": self.modality.value if self.modality is not None else None,
            "language": self.language,
            "scope": self.scope.to_dict() if self.scope is not None else None,
            "conditions": list(self.conditions),
            "exceptions": list(self.exceptions),
            "authority_ref": self.authority_ref,
            "origin_kind": (
                self.origin_kind.value if self.origin_kind is not None else None
            ),
            "origin_span_ids": list(self.origin_span_ids),
            "source_refs": [item.to_dict() for item in self.source_refs],
        }

    @classmethod
    def from_dict(cls, data: object) -> CompositionEntry:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        raw_type = json_optional_str(mapping["content_type"], "content_type")
        raw_modality = json_optional_str(mapping["modality"], "modality")
        raw_origin = json_optional_str(mapping["origin_kind"], "origin_kind")
        raw_scope = mapping["scope"]
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            entry_id=json_str(mapping["entry_id"], "entry_id"),
            section=json_enum(mapping["section"], SectionKind, "section"),
            basis=json_enum(mapping["basis"], CompositionBasis, "basis"),
            text=json_str(mapping["text"], "text"),
            attribution=json_str(mapping["attribution"], "attribution"),
            principle_id=json_optional_str(mapping["principle_id"], "principle_id"),
            revision_id=json_optional_str(mapping["revision_id"], "revision_id"),
            revision_digest_sha256=json_optional_str(
                mapping["revision_digest_sha256"], "revision_digest_sha256"
            ),
            label=json_optional_str(mapping["label"], "label"),
            title=json_optional_str(mapping["title"], "title"),
            content_type=(
                json_enum(raw_type, ContentType, "content_type")
                if raw_type is not None
                else None
            ),
            modality=(
                json_enum(raw_modality, Modality, "modality")
                if raw_modality is not None
                else None
            ),
            language=json_optional_str(mapping["language"], "language"),
            scope=Scope.from_dict(raw_scope) if raw_scope is not None else None,
            conditions=tuple(
                json_str(item, f"conditions[{index}]")
                for index, item in enumerate(json_list(mapping["conditions"], "conditions"))
            ),
            exceptions=tuple(
                json_str(item, f"exceptions[{index}]")
                for index, item in enumerate(json_list(mapping["exceptions"], "exceptions"))
            ),
            authority_ref=json_optional_str(mapping["authority_ref"], "authority_ref"),
            origin_kind=(
                json_enum(raw_origin, OriginKind, "origin_kind")
                if raw_origin is not None
                else None
            ),
            origin_span_ids=tuple(
                json_str(item, f"origin_span_ids[{index}]")
                for index, item in enumerate(
                    json_list(mapping["origin_span_ids"], "origin_span_ids")
                )
            ),
            source_refs=tuple(
                SourceSpanReference.from_dict(item)
                for item in json_list(mapping["source_refs"], "source_refs")
            ),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionSection:
    section: SectionKind
    entries: tuple[CompositionEntry, ...]
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "draft_composition_section"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_enum(self.section, SectionKind, "section")
        entries = require_tuple(self.entries, "entries")
        seen: set[str] = set()
        for index, item in enumerate(entries):
            require_instance(item, CompositionEntry, f"entries[{index}]")
            assert isinstance(item, CompositionEntry)
            if item.section is not self.section:
                raise ValueError("entry section differs from containing section")
            if item.entry_id in seen:
                raise ValueError(f"duplicate entry_id {item.entry_id!r}")
            seen.add(item.entry_id)

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "section": self.section.value,
            "entries": [item.to_dict() for item in self.entries],
        }

    @classmethod
    def from_dict(cls, data: object) -> CompositionSection:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            section=json_enum(mapping["section"], SectionKind, "section"),
            entries=tuple(
                CompositionEntry.from_dict(item)
                for item in json_list(mapping["entries"], "entries")
            ),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionRevision:
    principle_id: str
    revision_id: str
    revision_digest_sha256: str
    section: SectionKind
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "draft_composition_revision"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.principle_id, "principle_id")
        require_id(self.revision_id, "revision_id")
        require_hash(self.revision_digest_sha256, "revision_digest_sha256")
        require_enum(self.section, SectionKind, "section")
        if self.section in (SectionKind.PREAMBLE, SectionKind.ANNEXES):
            raise ValueError("revision cannot belong to preamble or annexes")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "principle_id": self.principle_id,
            "revision_id": self.revision_id,
            "revision_digest_sha256": self.revision_digest_sha256,
            "section": self.section.value,
        }

    @classmethod
    def from_dict(cls, data: object) -> CompositionRevision:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            principle_id=json_str(mapping["principle_id"], "principle_id"),
            revision_id=json_str(mapping["revision_id"], "revision_id"),
            revision_digest_sha256=json_str(
                mapping["revision_digest_sha256"], "revision_digest_sha256"
            ),
            section=json_enum(mapping["section"], SectionKind, "section"),
        )


def _draft_content_payload(
    *,
    project_id: str,
    draft_id: str,
    manifest: tuple[DraftRevisionRef, ...],
    policy_ref: PolicyReference,
    parent_release_id: str | None,
    sections: tuple[CompositionSection, ...],
    draft_schema_version: str,
) -> dict[str, object]:
    return {
        "record_type": "draft_content",
        "schema_version": CONTENT_VERSION,
        "draft_schema_version": draft_schema_version,
        "project_id": project_id,
        "draft_id": draft_id,
        "manifest": [item.to_dict() for item in manifest],
        "policy_ref": policy_ref.to_dict(),
        "parent_release_id": parent_release_id,
        "sections": [item.to_dict() for item in sections],
    }


def draft_content_digest_from_parts(
    *,
    project_id: str,
    draft_id: str,
    manifest: tuple[DraftRevisionRef, ...],
    policy_ref: PolicyReference,
    parent_release_id: str | None,
    sections: tuple[CompositionSection, ...],
    draft_schema_version: str = SCHEMA_VERSION,
) -> str:
    return canonical_sha256(
        _draft_content_payload(
            project_id=project_id,
            draft_id=draft_id,
            manifest=manifest,
            policy_ref=policy_ref,
            parent_release_id=parent_release_id,
            sections=sections,
            draft_schema_version=draft_schema_version,
        )
    )


def draft_content_digest(draft: object, sections: tuple[CompositionSection, ...]) -> str:
    """Digest normative draft content, excluding status and decision_ids."""

    assert hasattr(draft, "project_id") and hasattr(draft, "draft_id")
    return draft_content_digest_from_parts(
        project_id=getattr(draft, "project_id"),
        draft_id=getattr(draft, "draft_id"),
        manifest=getattr(draft, "manifest"),
        policy_ref=getattr(draft, "policy_ref"),
        parent_release_id=getattr(draft, "parent_release_id"),
        sections=sections,
        draft_schema_version=getattr(draft, "schema_version"),
    )


def legacy_draft_content_digest(draft: object) -> str:
    """Digest a stored draft that predates composition artifacts.

    Status and decision IDs are deliberately excluded, just as for composed
    drafts, so review decisions do not mutate content identity.
    """

    return canonical_sha256(
        {
            "record_type": "legacy_draft_content",
            "schema_version": CONTENT_VERSION,
            "draft_schema_version": getattr(draft, "schema_version"),
            "project_id": getattr(draft, "project_id"),
            "draft_id": getattr(draft, "draft_id"),
            "manifest": [item.to_dict() for item in getattr(draft, "manifest")],
            "policy_ref": getattr(draft, "policy_ref").to_dict(),
            "parent_release_id": getattr(draft, "parent_release_id"),
        }
    )


def _composition_payload(
    *,
    project_id: str,
    draft_id: str,
    draft_content_sha256: str,
    selected_revision_ids: tuple[str, ...],
    manifest: tuple[DraftRevisionRef, ...],
    revisions: tuple[CompositionRevision, ...],
    sections: tuple[CompositionSection, ...],
    configuration: SynthesisConfig,
    policy_ref: PolicyReference,
    authority_policy: AuthorityPolicy | None,
    input_digests: tuple[InputDigest, ...],
    provenance_state_digest_sha256: str,
) -> dict[str, object]:
    return {
        "record_type": "draft_composition",
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id,
        "draft_id": draft_id,
        "draft_content_sha256": draft_content_sha256,
        "selected_revision_ids": list(selected_revision_ids),
        "manifest": [item.to_dict() for item in manifest],
        "revisions": [item.to_dict() for item in revisions],
        "sections": [item.to_dict() for item in sections],
        "configuration": configuration.to_dict(),
        "policy_ref": policy_ref.to_dict(),
        "authority_policy": (
            authority_policy.to_dict() if authority_policy is not None else None
        ),
        "input_digests": [item.to_dict() for item in input_digests],
        "provenance_state_digest_sha256": provenance_state_digest_sha256,
    }


@dataclass(frozen=True, kw_only=True, slots=True)
class DraftComposition:
    composition_id: str
    project_id: str
    draft_id: str
    draft_content_sha256: str
    selected_revision_ids: tuple[str, ...]
    manifest: tuple[DraftRevisionRef, ...]
    revisions: tuple[CompositionRevision, ...]
    sections: tuple[CompositionSection, ...]
    configuration: SynthesisConfig
    policy_ref: PolicyReference
    authority_policy: AuthorityPolicy | None
    input_digests: tuple[InputDigest, ...]
    provenance_state_digest_sha256: str
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "draft_composition"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.composition_id, "composition_id")
        require_id(self.project_id, "project_id")
        require_id(self.draft_id, "draft_id")
        require_hash(self.draft_content_sha256, "draft_content_sha256")
        selected = _id_tuple(self.selected_revision_ids, "selected_revision_ids")
        if list(selected) != sorted(selected):
            raise ValueError("selected_revision_ids must be canonical sorted")
        require_instance(self.manifest, tuple, "manifest")
        require_instance(self.revisions, tuple, "revisions")
        require_instance(self.sections, tuple, "sections")
        require_instance(self.configuration, SynthesisConfig, "configuration")
        require_instance(self.policy_ref, PolicyReference, "policy_ref")
        if self.authority_policy is not None:
            require_instance(self.authority_policy, AuthorityPolicy, "authority_policy")
        require_hash(
            self.provenance_state_digest_sha256,
            "provenance_state_digest_sha256",
        )
        if self.policy_ref != self.configuration.policy_ref:
            raise ValueError("composition policy_ref differs from configuration")
        if tuple(section.section for section in self.sections) != SECTION_ORDER:
            raise ValueError("composition sections must be complete and canonically ordered")
        for index, item in enumerate(self.manifest):
            require_instance(item, DraftRevisionRef, f"manifest[{index}]")
        for index, item in enumerate(self.revisions):
            require_instance(item, CompositionRevision, f"revisions[{index}]")
        expected_manifest = tuple(
            DraftRevisionRef(
                principle_id=item.principle_id,
                revision_id=item.revision_id,
            )
            for item in self.revisions
        )
        if self.manifest != expected_manifest:
            raise ValueError("manifest does not match ordered composition revisions")
        if len({item.revision_id for item in self.revisions}) != len(self.revisions):
            raise ValueError("duplicate revision in composition")
        if len({item.principle_id for item in self.revisions}) != len(self.revisions):
            raise ValueError("duplicate principle in composition")
        expected_entries = [
            (entry.principle_id, entry.revision_id, entry.revision_digest_sha256, section.section)
            for section in self.sections
            for entry in section.entries
            if entry.basis is CompositionBasis.APPROVED_REVISION
        ]
        expected_revisions = [
            (item.principle_id, item.revision_id, item.revision_digest_sha256, item.section)
            for item in self.revisions
        ]
        if sorted(expected_entries) != sorted(expected_revisions):
            raise ValueError("composition entries do not match composition revisions")
        content_digest = draft_content_digest_from_parts(
            project_id=self.project_id,
            draft_id=self.draft_id,
            manifest=self.manifest,
            policy_ref=self.policy_ref,
            parent_release_id=self.configuration.parent_release_id,
            sections=self.sections,
        )
        if content_digest != self.draft_content_sha256:
            raise ValueError("composition draft content digest mismatch")
        object.__setattr__(
            self, "input_digests", canonical_input_digests(self.input_digests)
        )
        payload = _composition_payload(
            project_id=self.project_id,
            draft_id=self.draft_id,
            draft_content_sha256=self.draft_content_sha256,
            selected_revision_ids=self.selected_revision_ids,
            manifest=self.manifest,
            revisions=self.revisions,
            sections=self.sections,
            configuration=self.configuration,
            policy_ref=self.policy_ref,
            authority_policy=self.authority_policy,
            input_digests=self.input_digests,
            provenance_state_digest_sha256=self.provenance_state_digest_sha256,
        )
        identity_payload = {
            key: value
            for key, value in payload.items()
            if key != "provenance_state_digest_sha256"
        }
        expected_id = "composition-" + canonical_sha256(identity_payload)
        if self.composition_id != expected_id:
            raise ValueError("composition_id does not match canonical composition payload")

    @classmethod
    def create(
        cls,
        *,
        project_id: str,
        draft_id: str,
        draft_content_sha256: str,
        selected_revision_ids: tuple[str, ...],
        manifest: tuple[DraftRevisionRef, ...],
        revisions: tuple[CompositionRevision, ...],
        sections: tuple[CompositionSection, ...],
        configuration: SynthesisConfig,
        policy_ref: PolicyReference,
        authority_policy: AuthorityPolicy | None,
        input_digests: tuple[InputDigest, ...],
        provenance_state_digest_sha256: str,
    ) -> DraftComposition:
        canonical_inputs = canonical_input_digests(input_digests)
        payload = _composition_payload(
            project_id=project_id,
            draft_id=draft_id,
            draft_content_sha256=draft_content_sha256,
            selected_revision_ids=selected_revision_ids,
            manifest=manifest,
            revisions=revisions,
            sections=sections,
            configuration=configuration,
            policy_ref=policy_ref,
            authority_policy=authority_policy,
            input_digests=canonical_inputs,
            provenance_state_digest_sha256=provenance_state_digest_sha256,
        )
        identity_payload = {
            key: value
            for key, value in payload.items()
            if key != "provenance_state_digest_sha256"
        }
        return cls(
            composition_id="composition-" + canonical_sha256(identity_payload),
            project_id=project_id,
            draft_id=draft_id,
            draft_content_sha256=draft_content_sha256,
            selected_revision_ids=selected_revision_ids,
            manifest=manifest,
            revisions=revisions,
            sections=sections,
            configuration=configuration,
            policy_ref=policy_ref,
            authority_policy=authority_policy,
            input_digests=canonical_inputs,
            provenance_state_digest_sha256=provenance_state_digest_sha256,
        )

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "composition_id": self.composition_id,
            "project_id": self.project_id,
            "draft_id": self.draft_id,
            "draft_content_sha256": self.draft_content_sha256,
            "selected_revision_ids": list(self.selected_revision_ids),
            "manifest": [item.to_dict() for item in self.manifest],
            "revisions": [item.to_dict() for item in self.revisions],
            "sections": [item.to_dict() for item in self.sections],
            "configuration": self.configuration.to_dict(),
            "policy_ref": self.policy_ref.to_dict(),
            "authority_policy": (
                self.authority_policy.to_dict()
                if self.authority_policy is not None
                else None
            ),
            "input_digests": [item.to_dict() for item in self.input_digests],
            "provenance_state_digest_sha256": self.provenance_state_digest_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> DraftComposition:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        raw_authority = mapping["authority_policy"]
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            composition_id=json_str(mapping["composition_id"], "composition_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            draft_id=json_str(mapping["draft_id"], "draft_id"),
            draft_content_sha256=json_str(
                mapping["draft_content_sha256"], "draft_content_sha256"
            ),
            selected_revision_ids=tuple(
                json_str(item, f"selected_revision_ids[{index}]")
                for index, item in enumerate(
                    json_list(
                        mapping["selected_revision_ids"], "selected_revision_ids"
                    )
                )
            ),
            manifest=tuple(
                DraftRevisionRef.from_dict(item)
                for item in json_list(mapping["manifest"], "manifest")
            ),
            revisions=tuple(
                CompositionRevision.from_dict(item)
                for item in json_list(mapping["revisions"], "revisions")
            ),
            sections=tuple(
                CompositionSection.from_dict(item)
                for item in json_list(mapping["sections"], "sections")
            ),
            configuration=SynthesisConfig.from_dict(mapping["configuration"]),
            policy_ref=PolicyReference.from_dict(mapping["policy_ref"]),
            authority_policy=(
                AuthorityPolicy.from_dict(raw_authority)
                if raw_authority is not None
                else None
            ),
            input_digests=tuple(
                InputDigest.from_dict(item)
                for item in json_list(mapping["input_digests"], "input_digests")
            ),
            provenance_state_digest_sha256=json_str(
                mapping["provenance_state_digest_sha256"],
                "provenance_state_digest_sha256",
            ),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class IntrinsicFinding:
    code: IntrinsicDiagnosticCode
    level: FindingLevel
    message: str
    section: SectionKind | None = None
    references: tuple[ExactReference, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "intrinsic_finding"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_enum(self.code, IntrinsicDiagnosticCode, "code")
        require_enum(self.level, FindingLevel, "level")
        require_text(self.message, "message")
        if self.section is not None:
            require_enum(self.section, SectionKind, "section")
        object.__setattr__(
            self, "references", _canonical_references(self.references, "references")
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "code": self.code.value,
            "level": self.level.value,
            "message": self.message,
            "section": self.section.value if self.section is not None else None,
            "references": [item.to_dict() for item in self.references],
        }

    @classmethod
    def from_dict(cls, data: object) -> IntrinsicFinding:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        raw_section = json_optional_str(mapping["section"], "section")
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            code=json_enum(mapping["code"], IntrinsicDiagnosticCode, "code"),
            level=json_enum(mapping["level"], FindingLevel, "level"),
            message=json_str(mapping["message"], "message"),
            section=(
                json_enum(raw_section, SectionKind, "section")
                if raw_section is not None
                else None
            ),
            references=tuple(
                ExactReference.from_dict(item)
                for item in json_list(mapping["references"], "references")
            ),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CoverageRecord:
    dimension: CoverageDimension
    key: str
    state: CoverageState
    references: tuple[ExactReference, ...] = ()
    scope: Scope | None = None
    detail: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "intrinsic_coverage"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_enum(self.dimension, CoverageDimension, "dimension")
        require_text(self.key, "key", max_length=500)
        require_enum(self.state, CoverageState, "state")
        object.__setattr__(
            self, "references", _canonical_references(self.references, "references")
        )
        if self.scope is not None:
            require_instance(self.scope, Scope, "scope")
        if self.dimension is not CoverageDimension.SCOPE and self.scope is not None:
            raise ValueError("only scope coverage may embed a Scope")
        require_optional_text(self.detail, "detail")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "dimension": self.dimension.value,
            "key": self.key,
            "state": self.state.value,
            "references": [item.to_dict() for item in self.references],
            "scope": self.scope.to_dict() if self.scope is not None else None,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, data: object) -> CoverageRecord:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        raw_scope = mapping["scope"]
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            dimension=json_enum(
                mapping["dimension"], CoverageDimension, "dimension"
            ),
            key=json_str(mapping["key"], "key"),
            state=json_enum(mapping["state"], CoverageState, "state"),
            references=tuple(
                ExactReference.from_dict(item)
                for item in json_list(mapping["references"], "references")
            ),
            scope=Scope.from_dict(raw_scope) if raw_scope is not None else None,
            detail=json_optional_str(mapping["detail"], "detail"),
        )


def _finding_sort_key(item: IntrinsicFinding) -> tuple[object, ...]:
    level_order = {
        FindingLevel.BLOCKER: 0,
        FindingLevel.WARNING: 1,
        FindingLevel.UNKNOWN: 2,
    }
    return (
        level_order[item.level],
        item.code.value,
        item.section.value if item.section is not None else "",
        item.message,
        tuple(_reference_key(ref) for ref in item.references),
    )


def canonical_findings(values: tuple[IntrinsicFinding, ...]) -> tuple[IntrinsicFinding, ...]:
    checked = require_tuple(values, "findings")
    for index, item in enumerate(checked):
        require_instance(item, IntrinsicFinding, f"findings[{index}]")
    return tuple(sorted(dict.fromkeys(checked), key=_finding_sort_key))  # type: ignore[arg-type]


def _coverage_sort_key(item: CoverageRecord) -> tuple[str, str, str]:
    return (item.dimension.value, item.key, item.state.value)


def canonical_coverage(values: tuple[CoverageRecord, ...]) -> tuple[CoverageRecord, ...]:
    checked = require_tuple(values, "coverage")
    for index, item in enumerate(checked):
        require_instance(item, CoverageRecord, f"coverage[{index}]")
        assert isinstance(item, CoverageRecord)
    ordered = tuple(sorted(dict.fromkeys(checked), key=_coverage_sort_key))  # type: ignore[arg-type]
    keys: set[tuple[str, str]] = set()
    for item in ordered:
        key = (item.dimension.value, item.key)
        if key in keys:
            raise ValueError(f"duplicate coverage key {key!r}")
        keys.add(key)
    return ordered


def _report_payload(
    *,
    project_id: str,
    draft_id: str,
    draft_content_sha256: str,
    composition_id: str | None,
    composition_digest_sha256: str | None,
    rules_version: str,
    policy_ref: PolicyReference,
    configuration_sha256: str,
    input_digests: tuple[InputDigest, ...],
    findings: tuple[IntrinsicFinding, ...],
    coverage: tuple[CoverageRecord, ...],
    limitations: tuple[str, ...],
    provenance_state_digest_sha256: str,
) -> dict[str, object]:
    return {
        "record_type": "intrinsic_validation_report",
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id,
        "draft_id": draft_id,
        "draft_content_sha256": draft_content_sha256,
        "composition_id": composition_id,
        "composition_digest_sha256": composition_digest_sha256,
        "rules_version": rules_version,
        "policy_ref": policy_ref.to_dict(),
        "configuration_sha256": configuration_sha256,
        "input_digests": [item.to_dict() for item in input_digests],
        "findings": [item.to_dict() for item in findings],
        "coverage": [item.to_dict() for item in coverage],
        "limitations": list(limitations),
        "provenance_state_digest_sha256": provenance_state_digest_sha256,
    }


@dataclass(frozen=True, kw_only=True, slots=True)
class IntrinsicValidationReport:
    report_id: str
    project_id: str
    draft_id: str
    draft_content_sha256: str
    composition_id: str | None
    composition_digest_sha256: str | None
    rules_version: str
    policy_ref: PolicyReference
    configuration_sha256: str
    input_digests: tuple[InputDigest, ...]
    findings: tuple[IntrinsicFinding, ...]
    coverage: tuple[CoverageRecord, ...]
    limitations: tuple[str, ...]
    provenance_state_digest_sha256: str
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "intrinsic_validation_report"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.report_id, "report_id")
        require_id(self.project_id, "project_id")
        require_id(self.draft_id, "draft_id")
        require_hash(self.draft_content_sha256, "draft_content_sha256")
        require_optional_id(self.composition_id, "composition_id")
        if self.composition_digest_sha256 is not None:
            require_hash(self.composition_digest_sha256, "composition_digest_sha256")
        if (self.composition_id is None) != (
            self.composition_digest_sha256 is None
        ):
            raise ValueError("composition id and digest must both be present or absent")
        require_version(self.rules_version, "rules_version")
        require_instance(self.policy_ref, PolicyReference, "policy_ref")
        require_hash(self.configuration_sha256, "configuration_sha256")
        require_hash(
            self.provenance_state_digest_sha256,
            "provenance_state_digest_sha256",
        )
        object.__setattr__(
            self, "input_digests", canonical_input_digests(self.input_digests)
        )
        object.__setattr__(self, "findings", canonical_findings(self.findings))
        object.__setattr__(self, "coverage", canonical_coverage(self.coverage))
        limitations = require_tuple(self.limitations, "limitations")
        for index, item in enumerate(limitations):
            require_text(item, f"limitations[{index}]")
        object.__setattr__(self, "limitations", tuple(sorted(set(limitations))))  # type: ignore[arg-type]
        if self.composition_id is None and not any(
            item.code is IntrinsicDiagnosticCode.COMPOSITION_MISSING
            and item.level is FindingLevel.BLOCKER
            for item in self.findings
        ):
            raise ValueError(
                "report without composition must carry COMPOSITION_MISSING blocker"
            )
        payload = _report_payload(
            project_id=self.project_id,
            draft_id=self.draft_id,
            draft_content_sha256=self.draft_content_sha256,
            composition_id=self.composition_id,
            composition_digest_sha256=self.composition_digest_sha256,
            rules_version=self.rules_version,
            policy_ref=self.policy_ref,
            configuration_sha256=self.configuration_sha256,
            input_digests=self.input_digests,
            findings=self.findings,
            coverage=self.coverage,
            limitations=self.limitations,
            provenance_state_digest_sha256=self.provenance_state_digest_sha256,
        )
        identity_payload = {
            key: value
            for key, value in payload.items()
            if key != "provenance_state_digest_sha256"
        }
        expected_id = "report-" + canonical_sha256(identity_payload)
        if self.report_id != expected_id:
            raise ValueError("report_id does not match canonical report payload")

    @classmethod
    def create(
        cls,
        *,
        project_id: str,
        draft_id: str,
        draft_content_sha256: str,
        composition_id: str | None,
        composition_digest_sha256: str | None,
        rules_version: str,
        policy_ref: PolicyReference,
        configuration_sha256: str,
        input_digests: tuple[InputDigest, ...],
        findings: tuple[IntrinsicFinding, ...],
        coverage: tuple[CoverageRecord, ...],
        limitations: tuple[str, ...],
        provenance_state_digest_sha256: str,
    ) -> IntrinsicValidationReport:
        canonical_inputs = canonical_input_digests(input_digests)
        ordered_findings = canonical_findings(findings)
        ordered_coverage = canonical_coverage(coverage)
        canonical_limitations = tuple(sorted(set(limitations)))
        payload = _report_payload(
            project_id=project_id,
            draft_id=draft_id,
            draft_content_sha256=draft_content_sha256,
            composition_id=composition_id,
            composition_digest_sha256=composition_digest_sha256,
            rules_version=rules_version,
            policy_ref=policy_ref,
            configuration_sha256=configuration_sha256,
            input_digests=canonical_inputs,
            findings=ordered_findings,
            coverage=ordered_coverage,
            limitations=canonical_limitations,
            provenance_state_digest_sha256=provenance_state_digest_sha256,
        )
        identity_payload = {
            key: value
            for key, value in payload.items()
            if key != "provenance_state_digest_sha256"
        }
        return cls(
            report_id="report-" + canonical_sha256(identity_payload),
            project_id=project_id,
            draft_id=draft_id,
            draft_content_sha256=draft_content_sha256,
            composition_id=composition_id,
            composition_digest_sha256=composition_digest_sha256,
            rules_version=rules_version,
            policy_ref=policy_ref,
            configuration_sha256=configuration_sha256,
            input_digests=canonical_inputs,
            findings=ordered_findings,
            coverage=ordered_coverage,
            limitations=canonical_limitations,
            provenance_state_digest_sha256=provenance_state_digest_sha256,
        )

    @property
    def blocked(self) -> bool:
        return any(item.level is FindingLevel.BLOCKER for item in self.findings)

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "report_id": self.report_id,
            **_report_payload(
                project_id=self.project_id,
                draft_id=self.draft_id,
                draft_content_sha256=self.draft_content_sha256,
                composition_id=self.composition_id,
                composition_digest_sha256=self.composition_digest_sha256,
                rules_version=self.rules_version,
                policy_ref=self.policy_ref,
                configuration_sha256=self.configuration_sha256,
                input_digests=self.input_digests,
                findings=self.findings,
                coverage=self.coverage,
                limitations=self.limitations,
                provenance_state_digest_sha256=self.provenance_state_digest_sha256,
            ),
        }

    @classmethod
    def from_dict(cls, data: object) -> IntrinsicValidationReport:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            report_id=json_str(mapping["report_id"], "report_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            draft_id=json_str(mapping["draft_id"], "draft_id"),
            draft_content_sha256=json_str(
                mapping["draft_content_sha256"], "draft_content_sha256"
            ),
            composition_id=json_optional_str(
                mapping["composition_id"], "composition_id"
            ),
            composition_digest_sha256=json_optional_str(
                mapping["composition_digest_sha256"], "composition_digest_sha256"
            ),
            rules_version=json_str(mapping["rules_version"], "rules_version"),
            policy_ref=PolicyReference.from_dict(mapping["policy_ref"]),
            configuration_sha256=json_str(
                mapping["configuration_sha256"], "configuration_sha256"
            ),
            input_digests=tuple(
                InputDigest.from_dict(item)
                for item in json_list(mapping["input_digests"], "input_digests")
            ),
            findings=tuple(
                IntrinsicFinding.from_dict(item)
                for item in json_list(mapping["findings"], "findings")
            ),
            coverage=tuple(
                CoverageRecord.from_dict(item)
                for item in json_list(mapping["coverage"], "coverage")
            ),
            limitations=tuple(
                json_str(item, f"limitations[{index}]")
                for index, item in enumerate(
                    json_list(mapping["limitations"], "limitations")
                )
            ),
            provenance_state_digest_sha256=json_str(
                mapping["provenance_state_digest_sha256"],
                "provenance_state_digest_sha256",
            ),
        )


def reference_key(item: ExactReference) -> tuple[str, str, str, str]:
    """Stable key shared by service and validation code."""

    return _reference_key(item)


def section_index(section: SectionKind) -> int:
    return _SECTION_INDEX[section]


__all__ = [
    "CONTENT_VERSION",
    "RULES_VERSION",
    "AuthorityAssignment",
    "AuthorityPolicy",
    "AuthorityTargetType",
    "CompositionBasis",
    "CompositionEntry",
    "CompositionRevision",
    "CompositionSection",
    "CoverageDimension",
    "CoverageRecord",
    "CoverageState",
    "DraftComposition",
    "ExactReference",
    "FindingLevel",
    "InputDigest",
    "IntrinsicDiagnosticCode",
    "IntrinsicFinding",
    "IntrinsicValidationReport",
    "ReferenceKind",
    "SECTION_ORDER",
    "SectionKind",
    "SelectionMode",
    "SourceSpanReference",
    "SynthesisConfig",
    "canonical_coverage",
    "canonical_findings",
    "canonical_input_digests",
    "classify_content_type",
    "draft_content_digest",
    "draft_content_digest_from_parts",
    "legacy_draft_content_digest",
    "reference_key",
    "section_index",
]
