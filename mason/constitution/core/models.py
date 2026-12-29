from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from mason.contracts.canonical import SCHEMA_VERSION

from .fields import (
    check_record_type,
    ensure_exact_fields,
    ensure_mapping,
    field_names,
    json_enum,
    json_list,
    json_optional_str,
    json_str,
    raise_validation_error,
    require_code,
    require_enum,
    require_hash,
    require_id,
    require_instance,
    require_language_tag,
    require_optional_id,
    require_optional_text,
    require_schema_version,
    require_text,
    require_timestamp,
    require_token,
    require_tuple,
    require_unique,
    require_version,
)
from .diagnostics import DiagnosticCode


class TargetProfile(str, Enum):
    GENERAL = "general"
    DOMAIN = "domain"
    HYBRID = "hybrid"


class ContentType(str, Enum):
    PURPOSE = "purpose"
    ROLE = "role"
    VALUE = "value"
    BEHAVIORAL_PRINCIPLE = "behavioral_principle"
    HARD_CONSTRAINT = "hard_constraint"
    DOMAIN_RULE = "domain_rule"
    META_PRINCIPLE = "meta_principle"
    DEFINITION = "definition"
    CONTEXT = "context"
    EXAMPLE = "example"


class Modality(str, Enum):
    OBLIGATION = "obligation"
    PROHIBITION = "prohibition"
    PERMISSION = "permission"
    PREFERENCE = "preference"
    GUIDANCE = "guidance"


class ReviewStatus(str, Enum):
    PROPOSED = "proposed"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    NEEDS_REVISION = "needs_revision"
    DEFERRED = "deferred"


class DeliberationStatus(str, Enum):
    SETTLED = "settled"
    CONTESTED = "contested"
    UNDERDETERMINED = "underdetermined"


class CandidateStatus(str, Enum):
    PROPOSED = "proposed"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    NEEDS_REVISION = "needs_revision"
    DEFERRED = "deferred"


class OriginKind(str, Enum):
    DOCUMENT_EXPLICIT = "document_explicit"
    DOCUMENT_IMPLICIT = "document_implicit"
    VALUE_INDUCTION = "value_induction"
    PARTICIPANT_PROPOSAL = "participant_proposal"
    FEEDBACK = "feedback"
    IMPORT = "import"
    OTHER = "other"


class RelationKind(str, Enum):
    EQUIVALENT_TO = "equivalent_to"
    REFINES = "refines"
    SUPPORTS = "supports"
    CONFLICTS_WITH = "conflicts_with"
    OVERRIDES = "overrides"
    DEPENDS_ON = "depends_on"
    EXCEPTION_TO = "exception_to"
    DERIVED_FROM = "derived_from"
    SUPERSEDES = "supersedes"
    DEFINES = "defines"
    EXEMPLIFIES = "exemplifies"


class RelationStatus(str, Enum):
    PROPOSED = "proposed"
    ACTIVE = "active"
    REJECTED = "rejected"
    OBSOLETE = "obsolete"


class ConflictKind(str, Enum):
    DIRECT_CONTRADICTION = "direct_contradiction"
    AUTHORITY_COLLISION = "authority_collision"
    CONDITIONAL_COAPPLICATION = "conditional_coapplication"
    INCOMPATIBLE_EXCEPTION = "incompatible_exception"
    DEPENDENCY_CYCLE = "dependency_cycle"
    AMBIGUITY = "ambiguity"
    VALUE_TENSION = "value_tension"
    MISSING_METAPRINCIPLE = "missing_metaprinciple"


class ConflictStatus(str, Enum):
    SUSPECTED = "suspected"
    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"
    OPEN = "open"
    RESOLVED = "resolved"
    DEFERRED = "deferred"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class DecisionTargetType(str, Enum):
    SOURCE = "source"
    PROJECT = "project"
    CANDIDATE = "candidate"
    PRINCIPLE_REVISION = "principle_revision"
    RELATION = "relation"
    CONFLICT = "conflict"
    DRAFT = "draft"
    NORMALIZATION_SUGGESTION = "normalization_suggestion"
    CASE = "case"
    TASK = "task"
    MODULE_MANIFEST = "module_manifest"
    COMPOSITION_POLICY = "composition_policy"
    COMPOSITION_RULE = "composition_rule"
    COMPOSITION_VIEW = "composition_view"
    LANGUAGE_VARIANT = "language_variant"


class DecisionAction(str, Enum):
    APPROVE = "approve"
    REJECT = "reject"
    DEFER = "defer"
    REQUEST_REVISION = "request_revision"
    MODIFY = "modify"
    MERGE = "merge"
    SPLIT = "split"
    ASSIGN_AUTHORITY = "assign_authority"
    RESOLVE_CONFLICT = "resolve_conflict"
    VALIDATE_DRAFT = "validate_draft"
    AUTHORIZE_COMPOSITION = "authorize_composition"


class DraftStatus(str, Enum):
    WORKING = "working"
    REVIEWABLE = "reviewable"
    VALIDATED = "validated"
    READY_FOR_RATIFICATION = "ready_for_ratification"
    BLOCKED = "blocked"


@dataclass(frozen=True, kw_only=True, slots=True)
class PolicyReference:
    policy_id: str
    version: str
    digest_sha256: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "policy_reference"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.policy_id, "policy_id")
        require_version(self.version, "version")
        if self.digest_sha256 is not None:
            require_hash(self.digest_sha256, "digest_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "policy_id": self.policy_id,
            "version": self.version,
            "digest_sha256": self.digest_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> PolicyReference:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            policy_id=json_str(mapping["policy_id"], "policy_id"),
            version=json_str(mapping["version"], "version"),
            digest_sha256=json_optional_str(mapping["digest_sha256"], "digest_sha256"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class Scope:
    profiles: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "scope"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        profiles = require_tuple(self.profiles, "profiles")
        domains = require_tuple(self.domains, "domains")
        for index, item in enumerate(profiles):
            require_token(item, f"profiles[{index}]")
        for index, item in enumerate(domains):
            require_token(item, f"domains[{index}]")
        require_unique(profiles, "profiles")
        require_unique(domains, "domains")
        if not profiles and not domains:
            raise_validation_error(
                DiagnosticCode.INVALID_VALUE,
                "scope must declare at least one profile or domain",
                field="scope",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "profiles": list(self.profiles),
            "domains": list(self.domains),
        }

    @classmethod
    def from_dict(cls, data: object) -> Scope:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        profiles = tuple(
            json_str(item, f"profiles[{index}]")
            for index, item in enumerate(json_list(mapping["profiles"], "profiles"))
        )
        domains = tuple(
            json_str(item, f"domains[{index}]")
            for index, item in enumerate(json_list(mapping["domains"], "domains"))
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            profiles=profiles,
            domains=domains,
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class Origin:
    kind: OriginKind
    evidence_span_ids: tuple[str, ...] = ()
    feedback_ids: tuple[str, ...] = ()
    generator_run_id: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "origin"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_enum(self.kind, OriginKind, "kind")
        spans = require_tuple(self.evidence_span_ids, "evidence_span_ids")
        for index, item in enumerate(spans):
            require_id(item, f"evidence_span_ids[{index}]")
        require_unique(spans, "evidence_span_ids")
        feedback = require_tuple(self.feedback_ids, "feedback_ids")
        for index, item in enumerate(feedback):
            require_id(item, f"feedback_ids[{index}]")
        require_unique(feedback, "feedback_ids")
        require_optional_id(self.generator_run_id, "generator_run_id")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "kind": self.kind.value,
            "evidence_span_ids": list(self.evidence_span_ids),
            "feedback_ids": list(self.feedback_ids),
            "generator_run_id": self.generator_run_id,
        }

    @classmethod
    def from_dict(cls, data: object) -> Origin:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        spans = tuple(
            json_str(item, f"evidence_span_ids[{index}]")
            for index, item in enumerate(
                json_list(mapping["evidence_span_ids"], "evidence_span_ids")
            )
        )
        feedback = tuple(
            json_str(item, f"feedback_ids[{index}]")
            for index, item in enumerate(
                json_list(mapping["feedback_ids"], "feedback_ids")
            )
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            kind=json_enum(mapping["kind"], OriginKind, "kind"),
            evidence_span_ids=spans,
            feedback_ids=feedback,
            generator_run_id=json_optional_str(
                mapping["generator_run_id"],
                "generator_run_id",
            ),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ConstitutionProject:
    project_id: str
    name: str
    purpose: str
    target_profile: TargetProfile
    scope: Scope
    languages: tuple[str, ...]
    authority_policy: PolicyReference
    ratification_policy: PolicyReference
    config_ref: PolicyReference
    actors: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "constitution_project"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.project_id, "project_id")
        require_text(self.name, "name", max_length=500)
        require_text(self.purpose, "purpose", max_length=5000)
        require_enum(self.target_profile, TargetProfile, "target_profile")
        require_instance(self.scope, Scope, "scope")
        languages = require_tuple(self.languages, "languages")
        if not languages:
            raise_validation_error(
                DiagnosticCode.INVALID_VALUE,
                "project must declare at least one language",
                field="languages",
            )
        for index, language in enumerate(languages):
            require_language_tag(language, f"languages[{index}]")
        require_unique(languages, "languages")
        require_instance(self.authority_policy, PolicyReference, "authority_policy")
        require_instance(
            self.ratification_policy,
            PolicyReference,
            "ratification_policy",
        )
        require_instance(self.config_ref, PolicyReference, "config_ref")
        actors = require_tuple(self.actors, "actors")
        for index, actor in enumerate(actors):
            require_token(actor, f"actors[{index}]")
        require_unique(actors, "actors")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "name": self.name,
            "purpose": self.purpose,
            "target_profile": self.target_profile.value,
            "scope": self.scope.to_dict(),
            "languages": list(self.languages),
            "authority_policy": self.authority_policy.to_dict(),
            "ratification_policy": self.ratification_policy.to_dict(),
            "config_ref": self.config_ref.to_dict(),
            "actors": list(self.actors),
        }

    @classmethod
    def from_dict(cls, data: object) -> ConstitutionProject:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        languages = tuple(
            json_str(item, f"languages[{index}]")
            for index, item in enumerate(json_list(mapping["languages"], "languages"))
        )
        actors = tuple(
            json_str(item, f"actors[{index}]")
            for index, item in enumerate(json_list(mapping["actors"], "actors"))
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            project_id=json_str(mapping["project_id"], "project_id"),
            name=json_str(mapping["name"], "name"),
            purpose=json_str(mapping["purpose"], "purpose"),
            target_profile=json_enum(
                mapping["target_profile"],
                TargetProfile,
                "target_profile",
            ),
            scope=Scope.from_dict(mapping["scope"]),
            languages=languages,
            authority_policy=PolicyReference.from_dict(mapping["authority_policy"]),
            ratification_policy=PolicyReference.from_dict(
                mapping["ratification_policy"]
            ),
            config_ref=PolicyReference.from_dict(mapping["config_ref"]),
            actors=actors,
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class PrincipleIdentity:
    principle_id: str
    project_id: str
    display_label: str | None = None
    display_title: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "principle_identity"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.principle_id, "principle_id")
        require_id(self.project_id, "project_id")
        require_optional_text(self.display_label, "display_label", max_length=200)
        require_optional_text(self.display_title, "display_title", max_length=500)

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "principle_id": self.principle_id,
            "project_id": self.project_id,
            "display_label": self.display_label,
            "display_title": self.display_title,
        }

    @classmethod
    def from_dict(cls, data: object) -> PrincipleIdentity:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            principle_id=json_str(mapping["principle_id"], "principle_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            display_label=json_optional_str(mapping["display_label"], "display_label"),
            display_title=json_optional_str(mapping["display_title"], "display_title"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class Candidate:
    candidate_id: str
    project_id: str
    origin: Origin
    suggested_statement: str
    suggested_type: ContentType | None = None
    suggested_modality: Modality | None = None
    rationale: str | None = None
    diagnostics: tuple[str, ...] = ()
    status: CandidateStatus = CandidateStatus.PROPOSED
    schema_version: str = SCHEMA_VERSION
    suggested_scope: str | None = None
    conditions: tuple[str, ...] = ()
    exceptions: tuple[str, ...] = ()
    doubts: tuple[str, ...] = ()

    RECORD_TYPE: ClassVar[str] = "candidate"

    def __post_init__(self) -> None:
        if self.schema_version not in (SCHEMA_VERSION, "1.1") or type(self.schema_version) is not str:
            require_schema_version(self.schema_version)
        if self.schema_version == SCHEMA_VERSION and (self.suggested_scope is not None or self.conditions or self.exceptions or self.doubts):
            raise_validation_error(DiagnosticCode.INVALID_VALUE, "candidate 1.0 cannot contain 1.1 fields", field="schema_version")
        require_optional_text(self.suggested_scope, "suggested_scope")
        for name in ("conditions", "exceptions", "doubts"):
            for index, item in enumerate(require_tuple(getattr(self, name), name)):
                require_text(item, f"{name}[{index}]")
        require_id(self.candidate_id, "candidate_id")
        require_id(self.project_id, "project_id")
        require_instance(self.origin, Origin, "origin")
        require_text(self.suggested_statement, "suggested_statement")
        if self.suggested_type is not None:
            require_enum(self.suggested_type, ContentType, "suggested_type")
        if self.suggested_modality is not None:
            require_enum(self.suggested_modality, Modality, "suggested_modality")
        require_optional_text(self.rationale, "rationale")
        diagnostics = require_tuple(self.diagnostics, "diagnostics")
        for index, code in enumerate(diagnostics):
            require_code(code, f"diagnostics[{index}]")
        require_unique(diagnostics, "diagnostics")
        require_enum(self.status, CandidateStatus, "status")

    def to_dict(self) -> dict[str, object]:
        result = {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "candidate_id": self.candidate_id,
            "project_id": self.project_id,
            "origin": self.origin.to_dict(),
            "suggested_statement": self.suggested_statement,
            "suggested_type": (
                self.suggested_type.value if self.suggested_type is not None else None
            ),
            "suggested_modality": (
                self.suggested_modality.value
                if self.suggested_modality is not None
                else None
            ),
            "rationale": self.rationale,
            "diagnostics": list(self.diagnostics),
            "status": self.status.value,
        }
        if self.schema_version == "1.1":
            result.update(suggested_scope=self.suggested_scope, conditions=list(self.conditions), exceptions=list(self.exceptions), doubts=list(self.doubts))
        return result

    @classmethod
    def from_dict(cls, data: object) -> Candidate:
        mapping = ensure_mapping(data)
        version = json_str(mapping.get("schema_version"), "schema_version")
        if version not in (SCHEMA_VERSION, "1.1"):
            require_schema_version(version)
        new_fields = frozenset(("suggested_scope", "conditions", "exceptions", "doubts"))
        ensure_exact_fields(mapping, field_names(cls) if version == "1.1" else field_names(cls) - new_fields)
        check_record_type(mapping, cls.RECORD_TYPE)
        raw_type = json_optional_str(mapping["suggested_type"], "suggested_type")
        raw_modality = json_optional_str(
            mapping["suggested_modality"],
            "suggested_modality",
        )
        diagnostics = tuple(
            json_str(item, f"diagnostics[{index}]")
            for index, item in enumerate(json_list(mapping["diagnostics"], "diagnostics"))
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            candidate_id=json_str(mapping["candidate_id"], "candidate_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            origin=Origin.from_dict(mapping["origin"]),
            suggested_statement=json_str(
                mapping["suggested_statement"],
                "suggested_statement",
            ),
            suggested_type=(
                json_enum(raw_type, ContentType, "suggested_type")
                if raw_type is not None
                else None
            ),
            suggested_modality=(
                json_enum(raw_modality, Modality, "suggested_modality")
                if raw_modality is not None
                else None
            ),
            rationale=json_optional_str(mapping["rationale"], "rationale"),
            diagnostics=diagnostics,
            status=json_enum(mapping["status"], CandidateStatus, "status"),
            suggested_scope=json_optional_str(mapping["suggested_scope"], "suggested_scope") if version == "1.1" else None,
            **{name: tuple(json_str(item, f"{name}[{index}]") for index, item in enumerate(json_list(mapping[name], name))) if version == "1.1" else () for name in ("conditions", "exceptions", "doubts")},
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class PrincipleRevision:
    principle_id: str
    revision_id: str
    project_id: str
    text: str
    rationale: str
    type: ContentType
    modality: Modality
    language: str
    scope: Scope
    origin: Origin
    parent_revision_id: str | None = None
    label: str | None = None
    title: str | None = None
    conditions: tuple[str, ...] = ()
    exceptions: tuple[str, ...] = ()
    authority_ref: str | None = None
    review_status: ReviewStatus = ReviewStatus.PROPOSED
    deliberation_status: DeliberationStatus = DeliberationStatus.UNDERDETERMINED
    review_decision_ids: tuple[str, ...] = ()
    risk_tags: tuple[str, ...] = ()
    dispute_flags: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "principle_revision"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.principle_id, "principle_id")
        require_id(self.revision_id, "revision_id")
        require_id(self.project_id, "project_id")
        require_optional_id(self.parent_revision_id, "parent_revision_id")
        if self.parent_revision_id == self.revision_id:
            raise_validation_error(
                DiagnosticCode.INVALID_STATE,
                "a principle revision cannot be its own parent",
                field="parent_revision_id",
            )
        require_optional_text(self.label, "label", max_length=200)
        require_optional_text(self.title, "title", max_length=500)
        require_text(self.text, "text")
        require_text(self.rationale, "rationale")
        require_enum(self.type, ContentType, "type")
        require_enum(self.modality, Modality, "modality")
        require_language_tag(self.language, "language")
        require_instance(self.scope, Scope, "scope")
        conditions = require_tuple(self.conditions, "conditions")
        for index, item in enumerate(conditions):
            require_text(item, f"conditions[{index}]", max_length=5000)
        exceptions = require_tuple(self.exceptions, "exceptions")
        for index, item in enumerate(exceptions):
            require_text(item, f"exceptions[{index}]", max_length=5000)
        require_instance(self.origin, Origin, "origin")
        require_optional_id(self.authority_ref, "authority_ref")
        require_enum(self.review_status, ReviewStatus, "review_status")
        require_enum(
            self.deliberation_status,
            DeliberationStatus,
            "deliberation_status",
        )
        decisions = require_tuple(self.review_decision_ids, "review_decision_ids")
        for index, item in enumerate(decisions):
            require_id(item, f"review_decision_ids[{index}]")
        require_unique(decisions, "review_decision_ids")
        risk_tags = require_tuple(self.risk_tags, "risk_tags")
        for index, item in enumerate(risk_tags):
            require_token(item, f"risk_tags[{index}]")
        require_unique(risk_tags, "risk_tags")
        dispute_flags = require_tuple(self.dispute_flags, "dispute_flags")
        for index, item in enumerate(dispute_flags):
            require_token(item, f"dispute_flags[{index}]")
        require_unique(dispute_flags, "dispute_flags")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "principle_id": self.principle_id,
            "revision_id": self.revision_id,
            "project_id": self.project_id,
            "parent_revision_id": self.parent_revision_id,
            "label": self.label,
            "title": self.title,
            "text": self.text,
            "rationale": self.rationale,
            "type": self.type.value,
            "modality": self.modality.value,
            "language": self.language,
            "scope": self.scope.to_dict(),
            "conditions": list(self.conditions),
            "exceptions": list(self.exceptions),
            "origin": self.origin.to_dict(),
            "authority_ref": self.authority_ref,
            "review_status": self.review_status.value,
            "deliberation_status": self.deliberation_status.value,
            "review_decision_ids": list(self.review_decision_ids),
            "risk_tags": list(self.risk_tags),
            "dispute_flags": list(self.dispute_flags),
        }

    @classmethod
    def from_dict(cls, data: object) -> PrincipleRevision:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        conditions = tuple(
            json_str(item, f"conditions[{index}]")
            for index, item in enumerate(
                json_list(mapping["conditions"], "conditions")
            )
        )
        exceptions = tuple(
            json_str(item, f"exceptions[{index}]")
            for index, item in enumerate(
                json_list(mapping["exceptions"], "exceptions")
            )
        )
        decisions = tuple(
            json_str(item, f"review_decision_ids[{index}]")
            for index, item in enumerate(
                json_list(mapping["review_decision_ids"], "review_decision_ids")
            )
        )
        risk_tags = tuple(
            json_str(item, f"risk_tags[{index}]")
            for index, item in enumerate(json_list(mapping["risk_tags"], "risk_tags"))
        )
        dispute_flags = tuple(
            json_str(item, f"dispute_flags[{index}]")
            for index, item in enumerate(
                json_list(mapping["dispute_flags"], "dispute_flags")
            )
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            principle_id=json_str(mapping["principle_id"], "principle_id"),
            revision_id=json_str(mapping["revision_id"], "revision_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            parent_revision_id=json_optional_str(
                mapping["parent_revision_id"],
                "parent_revision_id",
            ),
            label=json_optional_str(mapping["label"], "label"),
            title=json_optional_str(mapping["title"], "title"),
            text=json_str(mapping["text"], "text"),
            rationale=json_str(mapping["rationale"], "rationale"),
            type=json_enum(mapping["type"], ContentType, "type"),
            modality=json_enum(mapping["modality"], Modality, "modality"),
            language=json_str(mapping["language"], "language"),
            scope=Scope.from_dict(mapping["scope"]),
            conditions=conditions,
            exceptions=exceptions,
            origin=Origin.from_dict(mapping["origin"]),
            authority_ref=json_optional_str(mapping["authority_ref"], "authority_ref"),
            review_status=json_enum(
                mapping["review_status"],
                ReviewStatus,
                "review_status",
            ),
            deliberation_status=json_enum(
                mapping["deliberation_status"],
                DeliberationStatus,
                "deliberation_status",
            ),
            review_decision_ids=decisions,
            risk_tags=risk_tags,
            dispute_flags=dispute_flags,
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class Relation:
    relation_id: str
    project_id: str
    from_revision_id: str
    to_revision_id: str
    kind: RelationKind
    status: RelationStatus = RelationStatus.PROPOSED
    scope: Scope | None = None
    condition: str | None = None
    evidence_span_ids: tuple[str, ...] = ()
    supporting_analysis_id: str | None = None
    supporting_decision_id: str | None = None
    conflict_record_id: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "relation"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.relation_id, "relation_id")
        require_id(self.project_id, "project_id")
        require_id(self.from_revision_id, "from_revision_id")
        require_id(self.to_revision_id, "to_revision_id")
        if self.from_revision_id == self.to_revision_id:
            raise_validation_error(
                DiagnosticCode.INVALID_STATE,
                "relation endpoints must be distinct revisions",
                field="to_revision_id",
            )
        require_enum(self.kind, RelationKind, "kind")
        require_enum(self.status, RelationStatus, "status")
        if self.scope is not None:
            require_instance(self.scope, Scope, "scope")
        require_optional_text(self.condition, "condition", max_length=5000)
        spans = require_tuple(self.evidence_span_ids, "evidence_span_ids")
        for index, item in enumerate(spans):
            require_id(item, f"evidence_span_ids[{index}]")
        require_unique(spans, "evidence_span_ids")
        require_optional_id(self.supporting_analysis_id, "supporting_analysis_id")
        require_optional_id(self.supporting_decision_id, "supporting_decision_id")
        require_optional_id(self.conflict_record_id, "conflict_record_id")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "relation_id": self.relation_id,
            "project_id": self.project_id,
            "from_revision_id": self.from_revision_id,
            "to_revision_id": self.to_revision_id,
            "kind": self.kind.value,
            "status": self.status.value,
            "scope": self.scope.to_dict() if self.scope is not None else None,
            "condition": self.condition,
            "evidence_span_ids": list(self.evidence_span_ids),
            "supporting_analysis_id": self.supporting_analysis_id,
            "supporting_decision_id": self.supporting_decision_id,
            "conflict_record_id": self.conflict_record_id,
        }

    @classmethod
    def from_dict(cls, data: object) -> Relation:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        raw_scope = mapping["scope"]
        scope = None if raw_scope is None else Scope.from_dict(raw_scope)
        spans = tuple(
            json_str(item, f"evidence_span_ids[{index}]")
            for index, item in enumerate(
                json_list(mapping["evidence_span_ids"], "evidence_span_ids")
            )
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            relation_id=json_str(mapping["relation_id"], "relation_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            from_revision_id=json_str(
                mapping["from_revision_id"],
                "from_revision_id",
            ),
            to_revision_id=json_str(mapping["to_revision_id"], "to_revision_id"),
            kind=json_enum(mapping["kind"], RelationKind, "kind"),
            status=json_enum(mapping["status"], RelationStatus, "status"),
            scope=scope,
            condition=json_optional_str(mapping["condition"], "condition"),
            evidence_span_ids=spans,
            supporting_analysis_id=json_optional_str(
                mapping["supporting_analysis_id"],
                "supporting_analysis_id",
            ),
            supporting_decision_id=json_optional_str(
                mapping["supporting_decision_id"],
                "supporting_decision_id",
            ),
            conflict_record_id=json_optional_str(
                mapping["conflict_record_id"],
                "conflict_record_id",
            ),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ConflictRecord:
    conflict_id: str
    project_id: str
    revision_ids: tuple[str, ...]
    kind: ConflictKind
    severity: Severity
    applicability: str | None = None
    witness_condition: str | None = None
    uncertainty_notes: str | None = None
    options: tuple[str, ...] = ()
    status: ConflictStatus = ConflictStatus.SUSPECTED
    resolution_summary: str | None = None
    resolution_decision_ids: tuple[str, ...] = ()
    test_case_ids: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "conflict_record"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.conflict_id, "conflict_id")
        require_id(self.project_id, "project_id")
        revisions = require_tuple(self.revision_ids, "revision_ids")
        if len(revisions) < 2:
            raise_validation_error(
                DiagnosticCode.INVALID_VALUE,
                "a conflict must involve at least two revisions",
                field="revision_ids",
            )
        for index, item in enumerate(revisions):
            require_id(item, f"revision_ids[{index}]")
        require_unique(revisions, "revision_ids")
        require_enum(self.kind, ConflictKind, "kind")
        require_enum(self.severity, Severity, "severity")
        require_optional_text(self.applicability, "applicability", max_length=5000)
        require_optional_text(
            self.witness_condition,
            "witness_condition",
            max_length=5000,
        )
        require_optional_text(
            self.uncertainty_notes,
            "uncertainty_notes",
            max_length=5000,
        )
        options = require_tuple(self.options, "options")
        for index, item in enumerate(options):
            require_text(item, f"options[{index}]", max_length=5000)
        require_enum(self.status, ConflictStatus, "status")
        require_optional_text(
            self.resolution_summary,
            "resolution_summary",
            max_length=5000,
        )
        decisions = require_tuple(
            self.resolution_decision_ids,
            "resolution_decision_ids",
        )
        for index, item in enumerate(decisions):
            require_id(item, f"resolution_decision_ids[{index}]")
        require_unique(decisions, "resolution_decision_ids")
        test_cases = require_tuple(self.test_case_ids, "test_case_ids")
        for index, item in enumerate(test_cases):
            require_id(item, f"test_case_ids[{index}]")
        require_unique(test_cases, "test_case_ids")
        if self.status is ConflictStatus.RESOLVED and self.resolution_summary is None:
            raise_validation_error(
                DiagnosticCode.INVALID_STATE,
                "resolved conflicts require a resolution_summary",
                field="resolution_summary",
            )
        if (
            self.status is not ConflictStatus.RESOLVED
            and self.resolution_summary is not None
        ):
            raise_validation_error(
                DiagnosticCode.INVALID_STATE,
                "resolution_summary is only allowed when status is resolved",
                field="resolution_summary",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "conflict_id": self.conflict_id,
            "project_id": self.project_id,
            "revision_ids": list(self.revision_ids),
            "kind": self.kind.value,
            "severity": self.severity.value,
            "applicability": self.applicability,
            "witness_condition": self.witness_condition,
            "uncertainty_notes": self.uncertainty_notes,
            "options": list(self.options),
            "status": self.status.value,
            "resolution_summary": self.resolution_summary,
            "resolution_decision_ids": list(self.resolution_decision_ids),
            "test_case_ids": list(self.test_case_ids),
        }

    @classmethod
    def from_dict(cls, data: object) -> ConflictRecord:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        revisions = tuple(
            json_str(item, f"revision_ids[{index}]")
            for index, item in enumerate(
                json_list(mapping["revision_ids"], "revision_ids")
            )
        )
        options = tuple(
            json_str(item, f"options[{index}]")
            for index, item in enumerate(json_list(mapping["options"], "options"))
        )
        decisions = tuple(
            json_str(item, f"resolution_decision_ids[{index}]")
            for index, item in enumerate(
                json_list(
                    mapping["resolution_decision_ids"],
                    "resolution_decision_ids",
                )
            )
        )
        test_cases = tuple(
            json_str(item, f"test_case_ids[{index}]")
            for index, item in enumerate(
                json_list(mapping["test_case_ids"], "test_case_ids")
            )
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            conflict_id=json_str(mapping["conflict_id"], "conflict_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            revision_ids=revisions,
            kind=json_enum(mapping["kind"], ConflictKind, "kind"),
            severity=json_enum(mapping["severity"], Severity, "severity"),
            applicability=json_optional_str(
                mapping["applicability"],
                "applicability",
            ),
            witness_condition=json_optional_str(
                mapping["witness_condition"],
                "witness_condition",
            ),
            uncertainty_notes=json_optional_str(
                mapping["uncertainty_notes"],
                "uncertainty_notes",
            ),
            options=options,
            status=json_enum(mapping["status"], ConflictStatus, "status"),
            resolution_summary=json_optional_str(
                mapping["resolution_summary"],
                "resolution_summary",
            ),
            resolution_decision_ids=decisions,
            test_case_ids=test_cases,
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ReviewDecision:
    event_id: str
    project_id: str
    actor_id: str
    actor_role: str
    timestamp_utc: str
    target_type: DecisionTargetType
    target_id: str
    action: DecisionAction
    justification: str
    expected_revision_id: str | None = None
    changes: tuple[str, ...] = ()
    parent_event_id: str | None = None
    policy_ref: PolicyReference | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "review_decision"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.event_id, "event_id")
        require_id(self.project_id, "project_id")
        require_id(self.actor_id, "actor_id")
        require_token(self.actor_role, "actor_role")
        require_timestamp(self.timestamp_utc, "timestamp_utc")
        require_enum(self.target_type, DecisionTargetType, "target_type")
        require_id(self.target_id, "target_id")
        require_enum(self.action, DecisionAction, "action")
        require_text(self.justification, "justification", max_length=5000)
        require_optional_id(self.expected_revision_id, "expected_revision_id")
        changes = require_tuple(self.changes, "changes")
        for index, item in enumerate(changes):
            require_text(item, f"changes[{index}]", max_length=2000)
        require_optional_id(self.parent_event_id, "parent_event_id")
        if self.parent_event_id == self.event_id:
            raise_validation_error(
                DiagnosticCode.INVALID_STATE,
                "a review decision cannot be its own parent event",
                field="parent_event_id",
            )
        if self.policy_ref is not None:
            require_instance(self.policy_ref, PolicyReference, "policy_ref")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "project_id": self.project_id,
            "actor_id": self.actor_id,
            "actor_role": self.actor_role,
            "timestamp_utc": self.timestamp_utc,
            "target_type": self.target_type.value,
            "target_id": self.target_id,
            "action": self.action.value,
            "justification": self.justification,
            "expected_revision_id": self.expected_revision_id,
            "changes": list(self.changes),
            "parent_event_id": self.parent_event_id,
            "policy_ref": (
                self.policy_ref.to_dict() if self.policy_ref is not None else None
            ),
        }

    @classmethod
    def from_dict(cls, data: object) -> ReviewDecision:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        changes = tuple(
            json_str(item, f"changes[{index}]")
            for index, item in enumerate(json_list(mapping["changes"], "changes"))
        )
        raw_policy = mapping["policy_ref"]
        policy_ref = (
            None
            if raw_policy is None
            else PolicyReference.from_dict(raw_policy)
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            event_id=json_str(mapping["event_id"], "event_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            actor_id=json_str(mapping["actor_id"], "actor_id"),
            actor_role=json_str(mapping["actor_role"], "actor_role"),
            timestamp_utc=json_str(mapping["timestamp_utc"], "timestamp_utc"),
            target_type=json_enum(
                mapping["target_type"],
                DecisionTargetType,
                "target_type",
            ),
            target_id=json_str(mapping["target_id"], "target_id"),
            action=json_enum(mapping["action"], DecisionAction, "action"),
            justification=json_str(mapping["justification"], "justification"),
            expected_revision_id=json_optional_str(
                mapping["expected_revision_id"],
                "expected_revision_id",
            ),
            changes=changes,
            parent_event_id=json_optional_str(
                mapping["parent_event_id"],
                "parent_event_id",
            ),
            policy_ref=policy_ref,
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class DraftRevisionRef:
    principle_id: str
    revision_id: str
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "draft_revision_ref"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.principle_id, "principle_id")
        require_id(self.revision_id, "revision_id")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "principle_id": self.principle_id,
            "revision_id": self.revision_id,
        }

    @classmethod
    def from_dict(cls, data: object) -> DraftRevisionRef:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            principle_id=json_str(mapping["principle_id"], "principle_id"),
            revision_id=json_str(mapping["revision_id"], "revision_id"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ConstitutionDraft:
    draft_id: str
    project_id: str
    manifest: tuple[DraftRevisionRef, ...]
    policy_ref: PolicyReference
    status: DraftStatus = DraftStatus.WORKING
    parent_release_id: str | None = None
    decision_ids: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "constitution_draft"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.draft_id, "draft_id")
        require_id(self.project_id, "project_id")
        manifest = require_tuple(self.manifest, "manifest")
        seen_principles: set[str] = set()
        seen_revisions: set[str] = set()
        for index, entry in enumerate(manifest):
            require_instance(entry, DraftRevisionRef, f"manifest[{index}]")
            assert isinstance(entry, DraftRevisionRef)
            if entry.principle_id in seen_principles:
                raise_validation_error(
                    DiagnosticCode.DUPLICATE_ITEM,
                    f"duplicate principle_id {entry.principle_id!r} in manifest",
                    field="manifest",
                )
            if entry.revision_id in seen_revisions:
                raise_validation_error(
                    DiagnosticCode.DUPLICATE_ITEM,
                    f"duplicate revision_id {entry.revision_id!r} in manifest",
                    field="manifest",
                )
            seen_principles.add(entry.principle_id)
            seen_revisions.add(entry.revision_id)
        require_instance(self.policy_ref, PolicyReference, "policy_ref")
        require_enum(self.status, DraftStatus, "status")
        require_optional_id(self.parent_release_id, "parent_release_id")
        decisions = require_tuple(self.decision_ids, "decision_ids")
        for index, item in enumerate(decisions):
            require_id(item, f"decision_ids[{index}]")
        require_unique(decisions, "decision_ids")
        if (
            self.status
            in (DraftStatus.VALIDATED, DraftStatus.READY_FOR_RATIFICATION)
            and not manifest
        ):
            raise_validation_error(
                DiagnosticCode.INVALID_STATE,
                "validated or ratification-ready drafts require at least one revision",
                field="manifest",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "draft_id": self.draft_id,
            "project_id": self.project_id,
            "manifest": [entry.to_dict() for entry in self.manifest],
            "policy_ref": self.policy_ref.to_dict(),
            "status": self.status.value,
            "parent_release_id": self.parent_release_id,
            "decision_ids": list(self.decision_ids),
        }

    @classmethod
    def from_dict(cls, data: object) -> ConstitutionDraft:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        manifest = tuple(
            DraftRevisionRef.from_dict(item)
            for item in json_list(mapping["manifest"], "manifest")
        )
        decisions = tuple(
            json_str(item, f"decision_ids[{index}]")
            for index, item in enumerate(
                json_list(mapping["decision_ids"], "decision_ids")
            )
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            draft_id=json_str(mapping["draft_id"], "draft_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            manifest=manifest,
            policy_ref=PolicyReference.from_dict(mapping["policy_ref"]),
            status=json_enum(mapping["status"], DraftStatus, "status"),
            parent_release_id=json_optional_str(
                mapping["parent_release_id"],
                "parent_release_id",
            ),
            decision_ids=decisions,
        )
