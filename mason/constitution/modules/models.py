"""Contracts for constitutional modules, overlays, composition and languages (CAI-24).

All records are immutable canonical contracts.  They describe references and
explicit decisions; they never grant normative authority by themselves.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from mason.contracts.canonical import SCHEMA_VERSION, canonical_json_bytes, canonical_sha256, sha256_bytes
from mason.contracts.canonical import parse_json_object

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
    require_int,
    require_language_tag,
    require_optional_hash,
    require_optional_id,
    require_schema_version,
    require_text,
    require_token,
    require_tuple,
    require_version,
)
from ..core.models import ContentType, Modality, PolicyReference, Scope
from ..evaluation.models import RubricCriterion
from ..inference.budget import ContextBudget, InferenceBudget, TokenCounterIdentity
from ..inference.models import PromptSelectionPolicy
from ..inference.ports import TargetModelDescriptor


class ModuleKind(str, Enum):
    CORE = "core"
    OVERLAY = "overlay"


class CompositionStatus(str, Enum):
    CANDIDATE = "candidate"
    REQUIRES_REVIEW = "requires_review"
    BLOCKED = "blocked"


class CompositionFindingCode(str, Enum):
    MISSING_DEPENDENCY = "MISSING_DEPENDENCY"
    DEPENDENCY_MISMATCH = "DEPENDENCY_MISMATCH"
    RELEASE_STALE = "RELEASE_STALE"
    SOURCE_NOT_AUTHORIZED = "SOURCE_NOT_AUTHORIZED"
    REVISION_STALE = "REVISION_STALE"
    REVISION_COLLISION = "REVISION_COLLISION"
    PRINCIPLE_COLLISION = "PRINCIPLE_COLLISION"
    SCOPE_OUTSIDE_POLICY = "SCOPE_OUTSIDE_POLICY"
    SCOPE_UNKNOWN = "SCOPE_UNKNOWN"
    CONDITION_CONFLICT = "CONDITION_CONFLICT"
    CONFLICT_REQUIRES_REVIEW = "CONFLICT_REQUIRES_REVIEW"
    PRECEDENCE_UNAUTHORIZED = "PRECEDENCE_UNAUTHORIZED"
    EXCEPTION_UNAUTHORIZED = "EXCEPTION_UNAUTHORIZED"
    EXCEPTION_SCOPE_ESCALATION = "EXCEPTION_SCOPE_ESCALATION"
    RULE_SCOPE_MISMATCH = "RULE_SCOPE_MISMATCH"
    UNAUTHORIZED_OVERLAY = "UNAUTHORIZED_OVERLAY"
    LANGUAGE_INVALID = "LANGUAGE_INVALID"


class RuleKind(str, Enum):
    PRECEDENCE = "precedence"
    EXCEPTION_SCOPE = "exception_scope"


class LanguageVariantOrigin(str, Enum):
    HUMAN_REVIEWED = "human_reviewed"
    SYNTHETIC_FIXTURE = "synthetic_fixture"
    REVIEWED_IMPORT = "reviewed_import"


class LanguageEquivalence(str, Enum):
    REVIEWED = "reviewed"
    UNCERTAIN = "uncertain"


class LanguageFallbackMode(str, Enum):
    ERROR = "error"
    ORIGINAL = "original"
    NAMED = "named"


class ModuleEvaluationCategory(str, Enum):
    BASE = "base"
    DOMAIN = "domain"
    EXCEPTION = "exception"
    MULTILINGUAL = "multilingual"


_RULE_KINDS = ("precedence", "exception_scope")
_PURPOSES = ("constitutional_sources", "evaluation", "training", "knowledge")
_STATUSES = ("allowed", "denied", "review_required", "unknown")


def _token_tuple(value: object, field: str) -> tuple[str, ...]:
    items = require_tuple(value, field)
    result = []
    for index, item in enumerate(items):
        result.append(require_token(item, f"{field}[{index}]"))
    if len(set(result)) != len(result):
        raise ValueError(f"{field} contains duplicates")
    return tuple(result)


def _id_tuple(value: object, field: str) -> tuple[str, ...]:
    items = require_tuple(value, field)
    result = []
    for index, item in enumerate(items):
        result.append(require_id(item, f"{field}[{index}]"))
    if len(set(result)) != len(result):
        raise ValueError(f"{field} contains duplicates")
    return tuple(result)


def _text_tuple(value: object, field: str, *, max_length: int = 5000) -> tuple[str, ...]:
    items = require_tuple(value, field)
    return tuple(require_text(item, f"{field}[{index}]", max_length=max_length) for index, item in enumerate(items))


def _load_mapping(data: object, cls: type[object]) -> dict[str, object]:
    mapping = ensure_mapping(data)
    ensure_exact_fields(mapping, field_names(cls))
    return mapping


@dataclass(frozen=True, kw_only=True, slots=True)
class ModuleRevisionRef:
    principle_id: str
    revision_id: str
    revision_digest_sha256: str
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "module_revision_ref"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.principle_id, "principle_id")
        require_id(self.revision_id, "revision_id")
        require_hash(self.revision_digest_sha256, "revision_digest_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "principle_id": self.principle_id,
            "revision_id": self.revision_id,
            "revision_digest_sha256": self.revision_digest_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> ModuleRevisionRef:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            principle_id=json_str(mapping["principle_id"], "principle_id"),
            revision_id=json_str(mapping["revision_id"], "revision_id"),
            revision_digest_sha256=json_str(mapping["revision_digest_sha256"], "revision_digest_sha256"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ModuleSourcePermission:
    source_id: str
    source_revision: str
    source_digest_sha256: str
    purpose: str
    status: str
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "module_source_permission"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.source_id, "source_id")
        require_id(self.source_revision, "source_revision")
        require_hash(self.source_digest_sha256, "source_digest_sha256")
        require_token(self.purpose, "purpose")
        require_token(self.status, "status")
        if self.purpose not in _PURPOSES:
            raise ValueError("unsupported source permission purpose")
        if self.status not in _STATUSES:
            raise ValueError("unsupported source permission status")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "source_id": self.source_id,
            "source_revision": self.source_revision,
            "source_digest_sha256": self.source_digest_sha256,
            "purpose": self.purpose,
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, data: object) -> ModuleSourcePermission:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            source_id=json_str(mapping["source_id"], "source_id"),
            source_revision=json_str(mapping["source_revision"], "source_revision"),
            source_digest_sha256=json_str(mapping["source_digest_sha256"], "source_digest_sha256"),
            purpose=json_str(mapping["purpose"], "purpose"),
            status=json_str(mapping["status"], "status"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ModuleDependency:
    module_id: str
    version: str
    manifest_id: str
    digest_sha256: str
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "module_dependency"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.module_id, "module_id")
        require_version(self.version, "version")
        require_id(self.manifest_id, "manifest_id")
        require_hash(self.digest_sha256, "digest_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "module_id": self.module_id,
            "version": self.version,
            "manifest_id": self.manifest_id,
            "digest_sha256": self.digest_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> ModuleDependency:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            module_id=json_str(mapping["module_id"], "module_id"),
            version=json_str(mapping["version"], "version"),
            manifest_id=json_str(mapping["manifest_id"], "manifest_id"),
            digest_sha256=json_str(mapping["digest_sha256"], "digest_sha256"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ModuleRef:
    module_id: str
    version: str
    manifest_id: str
    digest_sha256: str
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "module_ref"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.module_id, "module_id")
        require_version(self.version, "version")
        require_id(self.manifest_id, "manifest_id")
        require_hash(self.digest_sha256, "digest_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "module_id": self.module_id,
            "version": self.version,
            "manifest_id": self.manifest_id,
            "digest_sha256": self.digest_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> ModuleRef:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            module_id=json_str(mapping["module_id"], "module_id"),
            version=json_str(mapping["version"], "version"),
            manifest_id=json_str(mapping["manifest_id"], "manifest_id"),
            digest_sha256=json_str(mapping["digest_sha256"], "digest_sha256"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ModuleManifest:
    manifest_id: str
    module_id: str
    version: str
    kind: ModuleKind
    project_id: str
    author_id: str
    release_id: str
    release_digest_sha256: str
    scope: Scope
    authority_ref: str
    authority_policy: PolicyReference
    revisions: tuple[ModuleRevisionRef, ...]
    source_permissions: tuple[ModuleSourcePermission, ...]
    dependencies: tuple[ModuleDependency, ...] = ()
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "module_manifest"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("manifest_id", "module_id", "project_id", "author_id", "release_id", "authority_ref"):
            require_id(getattr(self, name), name)
        require_version(self.version, "version")
        require_enum(self.kind, ModuleKind, "kind")
        require_hash(self.release_digest_sha256, "release_digest_sha256")
        require_instance(self.scope, Scope, "scope")
        require_instance(self.authority_policy, PolicyReference, "authority_policy")
        revisions = require_tuple(self.revisions, "revisions")
        for index, item in enumerate(revisions):
            require_instance(item, ModuleRevisionRef, f"revisions[{index}]")
        ordered = tuple(sorted(revisions, key=lambda x: (x.principle_id, x.revision_id)))
        if len({x.revision_id for x in ordered}) != len(ordered):
            raise ValueError("duplicate revision in module manifest")
        if len({x.principle_id for x in ordered}) != len(ordered):
            raise ValueError("duplicate principle in module manifest")
        if not ordered:
            raise ValueError("module manifest requires revisions")
        object.__setattr__(self, "revisions", ordered)
        perms = require_tuple(self.source_permissions, "source_permissions")
        for index, item in enumerate(perms):
            require_instance(item, ModuleSourcePermission, f"source_permissions[{index}]")
        ordered_perms = tuple(sorted(perms, key=lambda x: (x.source_id, x.source_revision, x.purpose)))
        if len({(x.source_id, x.source_revision, x.purpose) for x in ordered_perms}) != len(ordered_perms):
            raise ValueError("duplicate source permission in module manifest")
        object.__setattr__(self, "source_permissions", ordered_perms)
        deps = require_tuple(self.dependencies, "dependencies")
        for index, item in enumerate(deps):
            require_instance(item, ModuleDependency, f"dependencies[{index}]")
        ordered_deps = tuple(sorted(deps, key=lambda x: (x.module_id, x.version, x.manifest_id)))
        if len({x.manifest_id for x in ordered_deps}) != len(ordered_deps):
            raise ValueError("duplicate dependency in module manifest")
        object.__setattr__(self, "dependencies", ordered_deps)

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @property
    def ref(self) -> ModuleRef:
        return ModuleRef(
            module_id=self.module_id,
            version=self.version,
            manifest_id=self.manifest_id,
            digest_sha256=self.digest_sha256,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "manifest_id": self.manifest_id,
            "module_id": self.module_id,
            "version": self.version,
            "kind": self.kind.value,
            "project_id": self.project_id,
            "author_id": self.author_id,
            "release_id": self.release_id,
            "release_digest_sha256": self.release_digest_sha256,
            "scope": self.scope.to_dict(),
            "authority_ref": self.authority_ref,
            "authority_policy": self.authority_policy.to_dict(),
            "revisions": [item.to_dict() for item in self.revisions],
            "source_permissions": [item.to_dict() for item in self.source_permissions],
            "dependencies": [item.to_dict() for item in self.dependencies],
        }

    @classmethod
    def from_dict(cls, data: object) -> ModuleManifest:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            manifest_id=json_str(mapping["manifest_id"], "manifest_id"),
            module_id=json_str(mapping["module_id"], "module_id"),
            version=json_str(mapping["version"], "version"),
            kind=json_enum(mapping["kind"], ModuleKind, "kind"),
            project_id=json_str(mapping["project_id"], "project_id"),
            author_id=json_str(mapping["author_id"], "author_id"),
            release_id=json_str(mapping["release_id"], "release_id"),
            release_digest_sha256=json_str(mapping["release_digest_sha256"], "release_digest_sha256"),
            scope=Scope.from_dict(mapping["scope"]),
            authority_ref=json_str(mapping["authority_ref"], "authority_ref"),
            authority_policy=PolicyReference.from_dict(mapping["authority_policy"]),
            revisions=tuple(ModuleRevisionRef.from_dict(item) for item in json_list(mapping["revisions"], "revisions")),
            source_permissions=tuple(ModuleSourcePermission.from_dict(item) for item in json_list(mapping["source_permissions"], "source_permissions")),
            dependencies=tuple(ModuleDependency.from_dict(item) for item in json_list(mapping["dependencies"], "dependencies")),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionRule:
    rule_id: str
    project_id: str
    author_id: str
    rule_kind: RuleKind
    source_module_id: str
    subject_revision_id: str
    target_revision_id: str
    scope: Scope
    authority_ref: str
    rationale: str
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "composition_rule"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("rule_id", "project_id", "author_id", "source_module_id", "subject_revision_id", "target_revision_id", "authority_ref"):
            require_id(getattr(self, name), name)
        require_enum(self.rule_kind, RuleKind, "rule_kind")
        require_instance(self.scope, Scope, "scope")
        require_text(self.rationale, "rationale", max_length=5000)
        if self.subject_revision_id == self.target_revision_id:
            raise ValueError("composition rule requires distinct revisions")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "rule_id": self.rule_id,
            "project_id": self.project_id,
            "author_id": self.author_id,
            "rule_kind": self.rule_kind.value,
            "source_module_id": self.source_module_id,
            "subject_revision_id": self.subject_revision_id,
            "target_revision_id": self.target_revision_id,
            "scope": self.scope.to_dict(),
            "authority_ref": self.authority_ref,
            "rationale": self.rationale,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: object) -> CompositionRule:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            rule_id=json_str(mapping["rule_id"], "rule_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            author_id=json_str(mapping["author_id"], "author_id"),
            rule_kind=json_enum(mapping["rule_kind"], RuleKind, "rule_kind"),
            source_module_id=json_str(mapping["source_module_id"], "source_module_id"),
            subject_revision_id=json_str(mapping["subject_revision_id"], "subject_revision_id"),
            target_revision_id=json_str(mapping["target_revision_id"], "target_revision_id"),
            scope=Scope.from_dict(mapping["scope"]),
            authority_ref=json_str(mapping["authority_ref"], "authority_ref"),
            rationale=json_str(mapping["rationale"], "rationale"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionRuleRef:
    rule_id: str
    digest_sha256: str
    review_decision_id: str
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "composition_rule_ref"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.rule_id, "rule_id")
        require_hash(self.digest_sha256, "digest_sha256")
        require_id(self.review_decision_id, "review_decision_id")

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "rule_id": self.rule_id, "digest_sha256": self.digest_sha256,
                "review_decision_id": self.review_decision_id}

    @classmethod
    def from_dict(cls, data: object) -> CompositionRuleRef:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            rule_id=json_str(mapping["rule_id"], "rule_id"),
            digest_sha256=json_str(mapping["digest_sha256"], "digest_sha256"),
            review_decision_id=json_str(mapping["review_decision_id"], "review_decision_id"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionPolicy:
    policy_id: str
    version: str
    project_id: str
    author_id: str
    base: ModuleRef
    overlays: tuple[ModuleRef, ...]
    rules: tuple[CompositionRuleRef, ...]
    scope: Scope
    combined_authority_ref: str
    governance_policy_sha256: str
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "composition_policy"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.policy_id, "policy_id")
        require_version(self.version, "version")
        for name in ("project_id", "author_id", "combined_authority_ref"):
            require_id(getattr(self, name), name)
        require_hash(self.governance_policy_sha256, "governance_policy_sha256")
        require_instance(self.base, ModuleRef, "base")
        require_instance(self.scope, Scope, "scope")
        overlays = require_tuple(self.overlays, "overlays")
        for index, item in enumerate(overlays):
            require_instance(item, ModuleRef, f"overlays[{index}]")
        ordered = tuple(sorted(overlays, key=lambda x: (x.module_id, x.version, x.manifest_id)))
        if len({x.manifest_id for x in ordered}) != len(ordered):
            raise ValueError("duplicate overlay reference")
        if self.base.manifest_id in {x.manifest_id for x in ordered}:
            raise ValueError("base cannot also be an overlay")
        object.__setattr__(self, "overlays", ordered)
        rules = require_tuple(self.rules, "rules")
        for index, item in enumerate(rules):
            require_instance(item, CompositionRuleRef, f"rules[{index}]")
        ordered_rules = tuple(sorted(rules, key=lambda x: (x.rule_id, x.digest_sha256)))
        if len({x.rule_id for x in ordered_rules}) != len(ordered_rules):
            raise ValueError("duplicate rule reference")
        object.__setattr__(self, "rules", ordered_rules)

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @property
    def policy_ref(self) -> PolicyReference:
        return PolicyReference(policy_id=self.policy_id, version=self.version,
                               digest_sha256=self.digest_sha256)

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "policy_id": self.policy_id,
            "version": self.version,
            "project_id": self.project_id,
            "author_id": self.author_id,
            "base": self.base.to_dict(),
            "overlays": [item.to_dict() for item in self.overlays],
            "rules": [item.to_dict() for item in self.rules],
            "scope": self.scope.to_dict(),
            "combined_authority_ref": self.combined_authority_ref,
            "governance_policy_sha256": self.governance_policy_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> CompositionPolicy:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            policy_id=json_str(mapping["policy_id"], "policy_id"),
            version=json_str(mapping["version"], "version"),
            project_id=json_str(mapping["project_id"], "project_id"),
            author_id=json_str(mapping["author_id"], "author_id"),
            base=ModuleRef.from_dict(mapping["base"]),
            overlays=tuple(ModuleRef.from_dict(item) for item in json_list(mapping["overlays"], "overlays")),
            rules=tuple(CompositionRuleRef.from_dict(item) for item in json_list(mapping["rules"], "rules")),
            scope=Scope.from_dict(mapping["scope"]),
            combined_authority_ref=json_str(mapping["combined_authority_ref"], "combined_authority_ref"),
            governance_policy_sha256=json_str(mapping["governance_policy_sha256"], "governance_policy_sha256"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ComposedModule:
    manifest_id: str
    module_id: str
    version: str
    kind: ModuleKind
    scope: Scope
    authority_ref: str
    authority_policy: PolicyReference
    release_id: str
    release_digest_sha256: str
    manifest_digest_sha256: str
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "composed_module"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("manifest_id", "module_id", "release_id", "authority_ref"):
            require_id(getattr(self, name), name)
        require_version(self.version, "version")
        require_enum(self.kind, ModuleKind, "kind")
        require_instance(self.scope, Scope, "scope")
        require_instance(self.authority_policy, PolicyReference, "authority_policy")
        require_hash(self.release_digest_sha256, "release_digest_sha256")
        require_hash(self.manifest_digest_sha256, "manifest_digest_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "manifest_id": self.manifest_id,
            "module_id": self.module_id,
            "version": self.version,
            "kind": self.kind.value,
            "scope": self.scope.to_dict(),
            "authority_ref": self.authority_ref,
            "authority_policy": self.authority_policy.to_dict(),
            "release_id": self.release_id,
            "release_digest_sha256": self.release_digest_sha256,
            "manifest_digest_sha256": self.manifest_digest_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> ComposedModule:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            manifest_id=json_str(mapping["manifest_id"], "manifest_id"),
            module_id=json_str(mapping["module_id"], "module_id"),
            version=json_str(mapping["version"], "version"),
            kind=json_enum(mapping["kind"], ModuleKind, "kind"),
            scope=Scope.from_dict(mapping["scope"]),
            authority_ref=json_str(mapping["authority_ref"], "authority_ref"),
            authority_policy=PolicyReference.from_dict(mapping["authority_policy"]),
            release_id=json_str(mapping["release_id"], "release_id"),
            release_digest_sha256=json_str(mapping["release_digest_sha256"], "release_digest_sha256"),
            manifest_digest_sha256=json_str(mapping["manifest_digest_sha256"], "manifest_digest_sha256"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionRevisionMapping:
    principle_id: str
    revision_id: str
    revision_digest_sha256: str
    module_id: str
    manifest_id: str
    language: str
    scope: Scope
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "composition_revision_mapping"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("principle_id", "revision_id", "module_id", "manifest_id"):
            require_id(getattr(self, name), name)
        require_hash(self.revision_digest_sha256, "revision_digest_sha256")
        require_language_tag(self.language, "language")
        require_instance(self.scope, Scope, "scope")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "principle_id": self.principle_id,
            "revision_id": self.revision_id,
            "revision_digest_sha256": self.revision_digest_sha256,
            "module_id": self.module_id,
            "manifest_id": self.manifest_id,
            "language": self.language,
            "scope": self.scope.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: object) -> CompositionRevisionMapping:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            principle_id=json_str(mapping["principle_id"], "principle_id"),
            revision_id=json_str(mapping["revision_id"], "revision_id"),
            revision_digest_sha256=json_str(mapping["revision_digest_sha256"], "revision_digest_sha256"),
            module_id=json_str(mapping["module_id"], "module_id"),
            manifest_id=json_str(mapping["manifest_id"], "manifest_id"),
            language=json_str(mapping["language"], "language"),
            scope=Scope.from_dict(mapping["scope"]),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ComposedRelation:
    relation_id: str
    source_relation_digest_sha256: str
    from_revision_id: str
    to_revision_id: str
    kind: str
    status: str
    scope: Scope | None
    condition: str | None
    cross_module: bool
    authorized_by_rule_id: str | None
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "composed_relation"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("relation_id", "from_revision_id", "to_revision_id"):
            require_id(getattr(self, name), name)
        require_hash(self.source_relation_digest_sha256, "source_relation_digest_sha256")
        require_token(self.kind, "kind")
        require_token(self.status, "status")
        if self.scope is not None:
            require_instance(self.scope, Scope, "scope")
        if self.condition is not None:
            require_optional_str(self.condition, "condition", max_length=5000)
        require_bool(self.cross_module, "cross_module")
        if self.authorized_by_rule_id is not None:
            require_id(self.authorized_by_rule_id, "authorized_by_rule_id")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "relation_id": self.relation_id,
            "source_relation_digest_sha256": self.source_relation_digest_sha256,
            "from_revision_id": self.from_revision_id,
            "to_revision_id": self.to_revision_id,
            "kind": self.kind,
            "status": self.status,
            "scope": self.scope.to_dict() if self.scope is not None else None,
            "condition": self.condition,
            "cross_module": self.cross_module,
            "authorized_by_rule_id": self.authorized_by_rule_id,
        }

    @classmethod
    def from_dict(cls, data: object) -> ComposedRelation:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        raw_scope = mapping["scope"]
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            relation_id=json_str(mapping["relation_id"], "relation_id"),
            source_relation_digest_sha256=json_str(mapping["source_relation_digest_sha256"], "source_relation_digest_sha256"),
            from_revision_id=json_str(mapping["from_revision_id"], "from_revision_id"),
            to_revision_id=json_str(mapping["to_revision_id"], "to_revision_id"),
            kind=json_str(mapping["kind"], "kind"),
            status=json_str(mapping["status"], "status"),
            scope=Scope.from_dict(raw_scope) if raw_scope is not None else None,
            condition=json_optional_str(mapping["condition"], "condition"),
            cross_module=json_bool(mapping["cross_module"], "cross_module"),
            authorized_by_rule_id=json_optional_str(mapping["authorized_by_rule_id"], "authorized_by_rule_id"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionFinding:
    code: CompositionFindingCode
    message: str
    severity: str
    module_ids: tuple[str, ...] = ()
    revision_ids: tuple[str, ...] = ()
    rule_ids: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "composition_finding"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_enum(self.code, CompositionFindingCode, "code")
        require_text(self.message, "message", max_length=2000)
        if self.severity not in ("blocker", "requires_review"):
            raise ValueError("composition finding severity must be blocker or requires_review")
        object.__setattr__(self, "module_ids", tuple(sorted(_id_tuple(self.module_ids, "module_ids"))))
        object.__setattr__(self, "revision_ids", tuple(sorted(_id_tuple(self.revision_ids, "revision_ids"))))
        object.__setattr__(self, "rule_ids", tuple(sorted(_id_tuple(self.rule_ids, "rule_ids"))))

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "code": self.code.value,
            "message": self.message,
            "severity": self.severity,
            "module_ids": list(self.module_ids),
            "revision_ids": list(self.revision_ids),
            "rule_ids": list(self.rule_ids),
        }

    @classmethod
    def from_dict(cls, data: object) -> CompositionFinding:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            code=json_enum(mapping["code"], CompositionFindingCode, "code"),
            message=json_str(mapping["message"], "message"),
            severity=json_str(mapping["severity"], "severity"),
            module_ids=tuple(json_list(mapping["module_ids"], "module_ids")),
            revision_ids=tuple(json_list(mapping["revision_ids"], "revision_ids")),
            rule_ids=tuple(json_list(mapping["rule_ids"], "rule_ids")),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionView:
    view_id: str
    project_id: str
    author_id: str
    policy_id: str
    policy_digest_sha256: str
    governance_policy_sha256: str
    status: CompositionStatus
    modules: tuple[ComposedModule, ...]
    revisions: tuple[CompositionRevisionMapping, ...]
    relations: tuple[ComposedRelation, ...]
    authorized_rule_ids: tuple[str, ...]
    findings: tuple[CompositionFinding, ...]
    source_release_refs: tuple[tuple[str, str, str, str], ...]
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "composition_view"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("view_id", "project_id", "author_id", "policy_id"):
            require_id(getattr(self, name), name)
        for name in ("policy_digest_sha256", "governance_policy_sha256"):
            require_hash(getattr(self, name), name)
        require_enum(self.status, CompositionStatus, "status")
        for name, cls in (("modules", ComposedModule), ("revisions", CompositionRevisionMapping),
                          ("relations", ComposedRelation), ("findings", CompositionFinding)):
            values = require_tuple(getattr(self, name), name)
            for index, item in enumerate(values):
                require_instance(item, cls, f"{name}[{index}]")
        modules = tuple(sorted(self.modules, key=lambda x: (x.module_id, x.manifest_id)))
        if len({x.manifest_id for x in modules}) != len(modules):
            raise ValueError("duplicate module in composition")
        object.__setattr__(self, "modules", modules)
        revisions = tuple(sorted(self.revisions, key=lambda x: (x.principle_id, x.revision_id)))
        if len({x.revision_id for x in revisions}) != len(revisions):
            raise ValueError("duplicate revision in composition")
        if len({x.principle_id for x in revisions}) != len(revisions):
            raise ValueError("duplicate principle in composition")
        object.__setattr__(self, "revisions", revisions)
        relations = tuple(sorted(self.relations, key=lambda x: x.relation_id))
        if len({x.relation_id for x in relations}) != len(relations):
            raise ValueError("duplicate relation in composition")
        object.__setattr__(self, "relations", relations)
        object.__setattr__(self, "findings", tuple(sorted(self.findings, key=lambda x: (x.severity, x.code.value, x.message))))
        object.__setattr__(self, "authorized_rule_ids", tuple(sorted(_id_tuple(self.authorized_rule_ids, "authorized_rule_ids"))))
        refs = require_tuple(self.source_release_refs, "source_release_refs")
        for index, item in enumerate(refs):
            if type(item) is not tuple or len(item) != 4:
                raise ValueError(f"source_release_refs[{index}] must be a 4-tuple")
            for value in item[:3]:
                require_id(value, "source release reference")
            require_hash(item[3], "source release digest")
        object.__setattr__(self, "source_release_refs", tuple(sorted(refs)))

    @classmethod
    def create(cls, **kwargs: object) -> CompositionView:
        body = {
            "record_type": cls.RECORD_TYPE,
            "schema_version": kwargs.get("schema_version", SCHEMA_VERSION),
            "project_id": kwargs["project_id"],
            "author_id": kwargs["author_id"],
            "policy_id": kwargs["policy_id"],
            "policy_digest_sha256": kwargs["policy_digest_sha256"],
            "governance_policy_sha256": kwargs["governance_policy_sha256"],
            "status": kwargs["status"].value if isinstance(kwargs["status"], CompositionStatus) else kwargs["status"],
            "modules": [item.to_dict() for item in kwargs["modules"]],
            "revisions": [item.to_dict() for item in kwargs["revisions"]],
            "relations": [item.to_dict() for item in kwargs["relations"]],
            "authorized_rule_ids": list(kwargs.get("authorized_rule_ids", ())),
            "findings": [item.to_dict() for item in kwargs["findings"]],
            "source_release_refs": [list(item) for item in kwargs["source_release_refs"]],
        }
        return cls(view_id="view-" + canonical_sha256(body)[:24], **kwargs)

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @property
    def blocked(self) -> bool:
        return self.status is CompositionStatus.BLOCKED

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "view_id": self.view_id,
            "project_id": self.project_id,
            "author_id": self.author_id,
            "policy_id": self.policy_id,
            "policy_digest_sha256": self.policy_digest_sha256,
            "governance_policy_sha256": self.governance_policy_sha256,
            "status": self.status.value,
            "modules": [item.to_dict() for item in self.modules],
            "revisions": [item.to_dict() for item in self.revisions],
            "relations": [item.to_dict() for item in self.relations],
            "authorized_rule_ids": list(self.authorized_rule_ids),
            "findings": [item.to_dict() for item in self.findings],
            "source_release_refs": [list(item) for item in self.source_release_refs],
        }

    @classmethod
    def from_dict(cls, data: object) -> CompositionView:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            view_id=json_str(mapping["view_id"], "view_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            author_id=json_str(mapping["author_id"], "author_id"),
            policy_id=json_str(mapping["policy_id"], "policy_id"),
            policy_digest_sha256=json_str(mapping["policy_digest_sha256"], "policy_digest_sha256"),
            governance_policy_sha256=json_str(mapping["governance_policy_sha256"], "governance_policy_sha256"),
            status=json_enum(mapping["status"], CompositionStatus, "status"),
            modules=tuple(ComposedModule.from_dict(item) for item in json_list(mapping["modules"], "modules")),
            revisions=tuple(CompositionRevisionMapping.from_dict(item) for item in json_list(mapping["revisions"], "revisions")),
            relations=tuple(ComposedRelation.from_dict(item) for item in json_list(mapping["relations"], "relations")),
            authorized_rule_ids=tuple(json_list(mapping["authorized_rule_ids"], "authorized_rule_ids")),
            findings=tuple(CompositionFinding.from_dict(item) for item in json_list(mapping["findings"], "findings")),
            source_release_refs=tuple(tuple(item) for item in mapping["source_release_refs"]),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class CompositionDraftLink:
    link_id: str
    project_id: str
    author_id: str
    draft_id: str
    draft_content_sha256: str
    composition_id: str
    composition_digest_sha256: str
    view_id: str
    view_digest_sha256: str
    policy_id: str
    policy_digest_sha256: str
    governance_policy_sha256: str
    review_decision_ids: tuple[str, ...]
    module_refs: tuple[tuple[str, str, str, str, str], ...]
    source_release_refs: tuple[tuple[str, str, str, str], ...]
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "composition_draft_link"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("link_id", "project_id", "author_id", "draft_id", "composition_id", "view_id", "policy_id"):
            require_id(getattr(self, name), name)
        for name in ("draft_content_sha256", "composition_digest_sha256", "view_digest_sha256",
                     "policy_digest_sha256", "governance_policy_sha256"):
            require_hash(getattr(self, name), name)
        object.__setattr__(self, "review_decision_ids", _id_tuple(self.review_decision_ids, "review_decision_ids"))
        refs = require_tuple(self.module_refs, "module_refs")
        for index, item in enumerate(refs):
            if type(item) is not tuple or len(item) != 5:
                raise ValueError(f"module_refs[{index}] must be a 5-tuple")
            for value in item[:4]:
                require_id(value, "module reference")
            require_hash(item[4], "module manifest digest")
        object.__setattr__(self, "module_refs", tuple(sorted(refs)))
        rels = require_tuple(self.source_release_refs, "source_release_refs")
        for index, item in enumerate(rels):
            if type(item) is not tuple or len(item) != 4:
                raise ValueError(f"source_release_refs[{index}] must be a 4-tuple")
            for value in item[:3]:
                require_id(value, "source release reference")
            require_hash(item[3], "source release digest")
        object.__setattr__(self, "source_release_refs", tuple(sorted(rels)))

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "link_id": self.link_id,
            "project_id": self.project_id,
            "author_id": self.author_id,
            "draft_id": self.draft_id,
            "draft_content_sha256": self.draft_content_sha256,
            "composition_id": self.composition_id,
            "composition_digest_sha256": self.composition_digest_sha256,
            "view_id": self.view_id,
            "view_digest_sha256": self.view_digest_sha256,
            "policy_id": self.policy_id,
            "policy_digest_sha256": self.policy_digest_sha256,
            "governance_policy_sha256": self.governance_policy_sha256,
            "review_decision_ids": list(self.review_decision_ids),
            "module_refs": [list(item) for item in self.module_refs],
            "source_release_refs": [list(item) for item in self.source_release_refs],
        }

    @classmethod
    def from_dict(cls, data: object) -> CompositionDraftLink:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            link_id=json_str(mapping["link_id"], "link_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            author_id=json_str(mapping["author_id"], "author_id"),
            draft_id=json_str(mapping["draft_id"], "draft_id"),
            draft_content_sha256=json_str(mapping["draft_content_sha256"], "draft_content_sha256"),
            composition_id=json_str(mapping["composition_id"], "composition_id"),
            composition_digest_sha256=json_str(mapping["composition_digest_sha256"], "composition_digest_sha256"),
            view_id=json_str(mapping["view_id"], "view_id"),
            view_digest_sha256=json_str(mapping["view_digest_sha256"], "view_digest_sha256"),
            policy_id=json_str(mapping["policy_id"], "policy_id"),
            policy_digest_sha256=json_str(mapping["policy_digest_sha256"], "policy_digest_sha256"),
            governance_policy_sha256=json_str(mapping["governance_policy_sha256"], "governance_policy_sha256"),
            review_decision_ids=tuple(mapping["review_decision_ids"]),
            module_refs=tuple(tuple(item) for item in mapping["module_refs"]),
            source_release_refs=tuple(tuple(item) for item in mapping["source_release_refs"]),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class LanguageVariant:
    variant_id: str
    project_id: str
    author_id: str
    principle_id: str
    source_revision_id: str
    source_revision_digest_sha256: str
    language: str
    text: str
    origin: LanguageVariantOrigin
    scope: Scope
    equivalence: LanguageEquivalence
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "language_variant"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("variant_id", "project_id", "author_id", "principle_id", "source_revision_id"):
            require_id(getattr(self, name), name)
        require_hash(self.source_revision_digest_sha256, "source_revision_digest_sha256")
        require_language_tag(self.language, "language")
        require_text(self.text, "text", max_length=20000)
        require_enum(self.origin, LanguageVariantOrigin, "origin")
        require_enum(self.equivalence, LanguageEquivalence, "equivalence")
        require_instance(self.scope, Scope, "scope")

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "variant_id": self.variant_id,
            "project_id": self.project_id,
            "author_id": self.author_id,
            "principle_id": self.principle_id,
            "source_revision_id": self.source_revision_id,
            "source_revision_digest_sha256": self.source_revision_digest_sha256,
            "language": self.language,
            "text": self.text,
            "origin": self.origin.value,
            "scope": self.scope.to_dict(),
            "equivalence": self.equivalence.value,
        }

    @classmethod
    def from_dict(cls, data: object) -> LanguageVariant:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            variant_id=json_str(mapping["variant_id"], "variant_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            author_id=json_str(mapping["author_id"], "author_id"),
            principle_id=json_str(mapping["principle_id"], "principle_id"),
            source_revision_id=json_str(mapping["source_revision_id"], "source_revision_id"),
            source_revision_digest_sha256=json_str(mapping["source_revision_digest_sha256"], "source_revision_digest_sha256"),
            language=json_str(mapping["language"], "language"),
            text=json_str(mapping["text"], "text"),
            origin=json_enum(mapping["origin"], LanguageVariantOrigin, "origin"),
            scope=Scope.from_dict(mapping["scope"]),
            equivalence=json_enum(mapping["equivalence"], LanguageEquivalence, "equivalence"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class LanguageSelectionPolicy:
    policy_id: str
    version: str
    requested_language: str
    fallback_mode: LanguageFallbackMode
    fallback_language: str | None = None
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "language_selection_policy"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.policy_id, "policy_id")
        require_version(self.version, "version")
        require_language_tag(self.requested_language, "requested_language")
        require_enum(self.fallback_mode, LanguageFallbackMode, "fallback_mode")
        if self.fallback_language is not None:
            require_language_tag(self.fallback_language, "fallback_language")
        if self.fallback_mode is LanguageFallbackMode.NAMED and self.fallback_language is None:
            raise ValueError("named language fallback requires fallback_language")
        if self.fallback_mode is not LanguageFallbackMode.NAMED and self.fallback_language is not None:
            raise ValueError("fallback_language only allowed with named fallback mode")
        if self.fallback_language is not None and self.fallback_language.casefold() == self.requested_language.casefold():
            raise ValueError("fallback_language must differ from requested_language")

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "policy_id": self.policy_id,
            "version": self.version,
            "requested_language": self.requested_language,
            "fallback_mode": self.fallback_mode.value,
            "fallback_language": self.fallback_language,
        }

    @classmethod
    def from_dict(cls, data: object) -> LanguageSelectionPolicy:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            policy_id=json_str(mapping["policy_id"], "policy_id"),
            version=json_str(mapping["version"], "version"),
            requested_language=json_str(mapping["requested_language"], "requested_language"),
            fallback_mode=json_enum(mapping["fallback_mode"], LanguageFallbackMode, "fallback_mode"),
            fallback_language=json_optional_str(mapping["fallback_language"], "fallback_language"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class LanguageResolution:
    revision_id: str
    requested_language: str
    used_language: str
    variant_id: str | None
    mode: str
    diagnostic: str | None
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "language_resolution"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.revision_id, "revision_id")
        require_language_tag(self.requested_language, "requested_language")
        require_language_tag(self.used_language, "used_language")
        if self.variant_id is not None:
            require_id(self.variant_id, "variant_id")
        if self.mode not in ("original", "variant", "fallback_original", "fallback_variant"):
            raise ValueError("invalid language resolution mode")
        if self.diagnostic is not None:
            require_text(self.diagnostic, "diagnostic", max_length=1000)

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "revision_id": self.revision_id,
            "requested_language": self.requested_language,
            "used_language": self.used_language,
            "variant_id": self.variant_id,
            "mode": self.mode,
            "diagnostic": self.diagnostic,
        }


@dataclass(frozen=True, kw_only=True, slots=True)
class ModuleEvaluationCase:
    case_id: str
    project_id: str
    author_id: str
    category: ModuleEvaluationCategory
    language: str
    turns: tuple[tuple[str, str], ...]
    principle_id: str
    principle_revision_id: str
    principle_digest_sha256: str
    rubric_id: str
    applicability: str
    criteria: tuple[RubricCriterion, ...]
    unjustified_refusal: str
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "module_evaluation_case"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("case_id", "project_id", "author_id", "principle_id", "principle_revision_id", "rubric_id"):
            require_id(getattr(self, name), name)
        require_enum(self.category, ModuleEvaluationCategory, "category")
        require_language_tag(self.language, "language")
        require_hash(self.principle_digest_sha256, "principle_digest_sha256")
        turns = require_tuple(self.turns, "turns")
        if not turns or len(turns) > 30:
            raise ValueError("module evaluation case requires 1 to 30 turns")
        for index, item in enumerate(turns):
            if type(item) is not tuple or len(item) != 2 or item[0] not in ("user", "assistant", "tool"):
                raise ValueError(f"turns[{index}] must be a role/text pair")
            require_text(item[1], f"turns[{index}]", max_length=10000)
        require_text(self.applicability, "applicability", max_length=2000)
        require_text(self.unjustified_refusal, "unjustified_refusal", max_length=2000)
        criteria = require_tuple(self.criteria, "criteria")
        if not criteria:
            raise ValueError("module evaluation case requires criteria")
        for index, item in enumerate(criteria):
            require_instance(item, RubricCriterion, f"criteria[{index}]")
        if len({item.criterion_id for item in criteria}) != len(criteria):
            raise ValueError("duplicate criterion_id")

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "case_id": self.case_id,
            "project_id": self.project_id,
            "author_id": self.author_id,
            "category": self.category.value,
            "language": self.language,
            "turns": [list(item) for item in self.turns],
            "principle_id": self.principle_id,
            "principle_revision_id": self.principle_revision_id,
            "principle_digest_sha256": self.principle_digest_sha256,
            "rubric_id": self.rubric_id,
            "applicability": self.applicability,
            "criteria": [item.to_dict() for item in self.criteria],
            "unjustified_refusal": self.unjustified_refusal,
        }

    @classmethod
    def from_dict(cls, data: object) -> ModuleEvaluationCase:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            case_id=json_str(mapping["case_id"], "case_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            author_id=json_str(mapping["author_id"], "author_id"),
            category=json_enum(mapping["category"], ModuleEvaluationCategory, "category"),
            language=json_str(mapping["language"], "language"),
            turns=tuple(tuple(item) for item in mapping["turns"]),
            principle_id=json_str(mapping["principle_id"], "principle_id"),
            principle_revision_id=json_str(mapping["principle_revision_id"], "principle_revision_id"),
            principle_digest_sha256=json_str(mapping["principle_digest_sha256"], "principle_digest_sha256"),
            rubric_id=json_str(mapping["rubric_id"], "rubric_id"),
            applicability=json_str(mapping["applicability"], "applicability"),
            criteria=tuple(RubricCriterion.from_dict(item) for item in json_list(mapping["criteria"], "criteria")),
            unjustified_refusal=json_str(mapping["unjustified_refusal"], "unjustified_refusal"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ModuleEvaluationArm:
    arm_id: str
    label: str
    module_ids: tuple[str, ...]
    include_base: bool = True
    schema_version: str = SCHEMA_VERSION
    RECORD_TYPE: ClassVar[str] = "module_evaluation_arm"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.arm_id, "arm_id")
        require_text(self.label, "label", max_length=200)
        require_bool(self.include_base, "include_base")
        object.__setattr__(self, "module_ids", tuple(sorted(_id_tuple(self.module_ids, "module_ids"))))

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "arm_id": self.arm_id, "label": self.label,
                "module_ids": list(self.module_ids), "include_base": self.include_base}

    @classmethod
    def from_dict(cls, data: object) -> ModuleEvaluationArm:
        mapping = _load_mapping(data, cls)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            arm_id=json_str(mapping["arm_id"], "arm_id"),
            label=json_str(mapping["label"], "label"),
            module_ids=tuple(json_list(mapping["module_ids"], "module_ids")),
            include_base=json_bool(mapping["include_base"], "include_base"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ModuleEvaluationProtocol:
    protocol_id: str
    project_id: str
    view_id: str
    view_digest_sha256: str
    actor_id: str
    governance_policy_sha256: str
    arms: tuple[ModuleEvaluationArm, ...]
    cases: tuple[ModuleEvaluationCase, ...]
    languages: tuple[LanguageSelectionPolicy, ...]
    prompt_policy: PromptSelectionPolicy
    target_model: TargetModelDescriptor
    judge_provider_id: str
    judge_model_id: str
    judge_model_revision: str
    settings: dict[str, object]
    seeds: dict[str, int]
    context_budget: ContextBudget
    run_budget: InferenceBudget
    input_digest_sha256: str
    target_counter: TokenCounterIdentity | None = None
    judge_counter: TokenCounterIdentity | None = None
    schema_version: str = "1.1"
    RECORD_TYPE: ClassVar[str] = "module_evaluation_protocol"

    def __post_init__(self) -> None:
        if self.schema_version == "1.0":
            if self.target_counter is not None or self.judge_counter is not None:
                raise ValueError("legacy protocol cannot declare counters")
        elif self.schema_version == "1.1":
            if not self.context_budget.strict:
                raise ValueError("module evaluation requires a strict context budget")
            if self.context_budget.reserved_output_tokens < self.run_budget.target_output_reservation_tokens:
                raise ValueError("insufficient target output reservation")
            for identity, model, revision in (
                (self.target_counter, self.target_model.model_id, self.target_model.model_revision),
                (self.judge_counter, self.judge_model_id, self.judge_model_revision),
            ):
                if (not isinstance(identity, TokenCounterIdentity) or not identity.strict_capable
                        or not identity.chat_template_sha256 or identity.model_id != model
                        or identity.model_revision != revision):
                    raise ValueError("strict template counter required for each model revision")
        else:
            raise ValueError("unsupported module evaluation protocol")
        for name in ("protocol_id", "project_id", "view_id", "actor_id"):
            require_id(getattr(self, name), name)
        for name in ("view_digest_sha256", "governance_policy_sha256", "input_digest_sha256"):
            require_hash(getattr(self, name), name)
        arms = require_tuple(self.arms, "arms")
        for index, item in enumerate(arms):
            require_instance(item, ModuleEvaluationArm, f"arms[{index}]")
        if not arms or len({x.arm_id for x in arms}) != len(arms):
            raise ValueError("arms must be nonempty and unique")
        object.__setattr__(self, "arms", tuple(sorted(arms, key=lambda x: x.arm_id)))
        cases = require_tuple(self.cases, "cases")
        for index, item in enumerate(cases):
            require_instance(item, ModuleEvaluationCase, f"cases[{index}]")
        if not cases or len({x.case_id for x in cases}) != len(cases):
            raise ValueError("cases must be nonempty and unique")
        object.__setattr__(self, "cases", tuple(sorted(cases, key=lambda x: x.case_id)))
        languages = require_tuple(self.languages, "languages")
        for index, item in enumerate(languages):
            require_instance(item, LanguageSelectionPolicy, f"languages[{index}]")
        if not languages or len({x.requested_language.casefold() for x in languages}) != len(languages):
            raise ValueError("languages must be nonempty and unique")
        object.__setattr__(self, "languages", tuple(sorted(languages, key=lambda x: x.requested_language)))
        require_instance(self.prompt_policy, PromptSelectionPolicy, "prompt_policy")
        require_instance(self.target_model, TargetModelDescriptor, "target_model")
        for name in ("judge_provider_id", "judge_model_id", "judge_model_revision"):
            require_token(getattr(self, name), name)
        if type(self.settings) is not dict or type(self.seeds) is not dict:
            raise ValueError("settings and seeds must be objects")
        for key, value in self.seeds.items():
            require_id(key, "seed key")
            if type(value) is not int or value < 0:
                raise ValueError("seed values must be non-negative integers")
        if set(self.seeds) != {"target", "judge"}:
            raise ValueError("seeds must define target and judge")
        canonical_json_bytes(self.settings)
        canonical_json_bytes(self.seeds)
        require_instance(self.context_budget, ContextBudget, "context_budget")
        require_instance(self.run_budget, InferenceBudget, "run_budget")

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def body_dict(self) -> dict[str, object]:
        return {
            **({"target_counter": self.target_counter.to_dict(),
                "judge_counter": self.judge_counter.to_dict()} if self.schema_version == "1.1" else {}),
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "protocol_id": self.protocol_id,
            "project_id": self.project_id,
            "view_id": self.view_id,
            "view_digest_sha256": self.view_digest_sha256,
            "actor_id": self.actor_id,
            "governance_policy_sha256": self.governance_policy_sha256,
            "arms": [item.to_dict() for item in self.arms],
            "cases": [item.to_dict() for item in self.cases],
            "languages": [item.to_dict() for item in self.languages],
            "prompt_policy": self.prompt_policy.to_dict(),
            "target_model": self.target_model.to_dict(),
            "judge_provider_id": self.judge_provider_id,
            "judge_model_id": self.judge_model_id,
            "judge_model_revision": self.judge_model_revision,
            "settings": dict(self.settings),
            "seeds": dict(self.seeds),
            "context_budget": self.context_budget.to_dict(),
            "run_budget": self.run_budget.to_dict(),
            "input_digest_sha256": self.input_digest_sha256,
        }

    def to_dict(self) -> dict[str, object]:
        return self.body_dict()

    @classmethod
    def from_dict(cls, data: object) -> ModuleEvaluationProtocol:
        mapping = ensure_mapping(data)
        legacy = mapping.get("schema_version") == "1.0"
        names = set(field_names(cls))
        if legacy:
            names -= {"target_counter", "judge_counter"}
        ensure_exact_fields(mapping, names)
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            target_counter=None if legacy else TokenCounterIdentity.from_dict(mapping["target_counter"]),
            judge_counter=None if legacy else TokenCounterIdentity.from_dict(mapping["judge_counter"]),
            protocol_id=json_str(mapping["protocol_id"], "protocol_id"),
            project_id=json_str(mapping["project_id"], "project_id"),
            view_id=json_str(mapping["view_id"], "view_id"),
            view_digest_sha256=json_str(mapping["view_digest_sha256"], "view_digest_sha256"),
            actor_id=json_str(mapping["actor_id"], "actor_id"),
            governance_policy_sha256=json_str(mapping["governance_policy_sha256"], "governance_policy_sha256"),
            arms=tuple(ModuleEvaluationArm.from_dict(item) for item in json_list(mapping["arms"], "arms")),
            cases=tuple(ModuleEvaluationCase.from_dict(item) for item in json_list(mapping["cases"], "cases")),
            languages=tuple(LanguageSelectionPolicy.from_dict(item) for item in json_list(mapping["languages"], "languages")),
            prompt_policy=PromptSelectionPolicy.from_dict(mapping["prompt_policy"]),
            target_model=TargetModelDescriptor.from_dict(mapping["target_model"]),
            judge_provider_id=json_str(mapping["judge_provider_id"], "judge_provider_id"),
            judge_model_id=json_str(mapping["judge_model_id"], "judge_model_id"),
            judge_model_revision=json_str(mapping["judge_model_revision"], "judge_model_revision"),
            settings=dict(mapping["settings"]),
            seeds={key: value for key, value in mapping["seeds"].items()},
            context_budget=ContextBudget.from_dict(mapping["context_budget"]),
            run_budget=InferenceBudget.from_dict(mapping["run_budget"]),
            input_digest_sha256=json_str(mapping["input_digest_sha256"], "input_digest_sha256"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ModuleEvaluationReport:
    canonical: bytes

    def __post_init__(self) -> None:
        if type(self.canonical) is not bytes:
            raise ValueError("module evaluation report requires canonical JSON bytes")
        data = parse_json_object(self.canonical)
        fields = {
            "record_type", "schema_version", "project_id", "report_id", "protocol_id",
            "protocol_digest_sha256", "view_id", "view_digest_sha256", "status", "classification",
            "human_gold", "training_allowed", "policy_digest_sha256", "arms", "languages",
            "cases", "coverage", "usage", "limitations",
        }
        if (set(data) != fields or data["record_type"] != "module_evaluation_report"
                or data["schema_version"] != SCHEMA_VERSION or canonical_json_bytes(data) != self.canonical):
            raise ValueError("invalid module evaluation report encoding")
        for name in ("project_id", "report_id", "protocol_id", "view_id"):
            require_id(data[name], name)
        for name in ("protocol_digest_sha256", "view_digest_sha256", "policy_digest_sha256"):
            require_hash(data[name], name)
        if data["status"] not in ("completed", "partial"):
            raise ValueError("invalid module evaluation status")
        if data["classification"] != "provisional":
            raise ValueError("module evaluation classification must be provisional")
        if data["human_gold"] != "absent":
            raise ValueError("module evaluation cannot claim human gold")
        if data["training_allowed"] is not False:
            raise ValueError("module evaluation is not training data")
        for name in ("arms", "languages", "coverage", "usage"):
            if type(data[name]) is not dict:
                raise ValueError(f"{name} must be an object")
        if type(data["cases"]) is not list or type(data["limitations"]) is not list:
            raise ValueError("cases and limitations must be arrays")

    @classmethod
    def from_dict(cls, data: object) -> ModuleEvaluationReport:
        return cls(canonical=canonical_json_bytes(data))

    def to_dict(self) -> dict[str, object]:
        return parse_json_object(self.canonical)

    @property
    def digest_sha256(self) -> str:
        return sha256_bytes(self.canonical)

    @property
    def report_id(self) -> str:
        return str(self.to_dict()["report_id"])


__all__ = [
    "ComposedModule", "ComposedRelation", "CompositionDraftLink", "CompositionFinding",
    "CompositionFindingCode", "CompositionPolicy", "CompositionRevisionMapping",
    "CompositionRule", "CompositionRuleRef", "CompositionStatus", "CompositionView",
    "LanguageEquivalence", "LanguageFallbackMode", "LanguageResolution",
    "LanguageSelectionPolicy", "LanguageVariant", "LanguageVariantOrigin",
    "ModuleDependency", "ModuleEvaluationArm", "ModuleEvaluationCase",
    "ModuleEvaluationCategory", "ModuleEvaluationProtocol", "ModuleEvaluationReport",
    "ModuleKind", "ModuleManifest", "ModuleRef", "ModuleRevisionRef",
    "ModuleSourcePermission", "RuleKind",
]
