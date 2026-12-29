"""Modelos inmutables de compilación de prompts y evaluación de inferencia (CAI-19)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import ClassVar

from mason.contracts import SCHEMA_VERSION
from mason.contracts.canonical import canonical_json_bytes, canonical_json_text, canonical_sha256, exact_text_sha256, parse_json_object, sha256_bytes

from ..core.diagnostics import ValidationError
from ..core.fields import (
    require_bool,
    require_hash,
    require_id,
    require_int,
    require_language_tag,
    require_optional_id,
    require_optional_text,
    require_text,
    require_token,
    require_version,
)
from ..core.models import ContentType, Modality, TargetProfile
from ..providers.ports import ProviderUsage
from .budget import ContextBudget, InferenceBudget, TokenCounterIdentity

SUPPORTED_ARMS = ("baseline", "full", "retrieved")
CALL_STAGES = ("initial", "critique", "revision")
RUN_STATUSES = ("completed", "partial")
CALL_STATUSES = ("completed", "failed")
REFLECT_STAGES = ("critique", "revision")


def _wrap(callable_, value, name, *args):
    try:
        return callable_(value, name, max_length=args[0]) if args else callable_(value, name)
    except ValidationError as exc:
        raise ValueError(f"{name}: {exc}") from exc


def _require_choice(value: object, choices: tuple[str, ...], name: str) -> str:
    if type(value) is not str or value not in choices:
        raise ValueError(f"{name} must be one of {', '.join(choices)}")
    return value


@dataclass(frozen=True, kw_only=True, slots=True)
class PromptMessage:
    role: str
    content: str

    def __post_init__(self) -> None:
        _require_choice(self.role, ("system", "user", "assistant", "tool"), "role")
        _wrap(require_text, self.content, "content", 500_000)

    def to_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}

    @classmethod
    def from_dict(cls, data: object) -> "PromptMessage":
        if type(data) is dict and set(data) == {"role", "content"}:
            return cls(role=data["role"], content=data["content"])
        raise ValueError("invalid prompt message")


@dataclass(frozen=True, kw_only=True, slots=True)
class PromptSelectionPolicy:
    policy_id: str
    version: str
    profile: str
    language: str | None = None
    domains: tuple[str, ...] = ()
    mandatory_revision_ids: tuple[str, ...] = ()
    omit_content_types: tuple[str, ...] = ()
    max_optional_revisions: int | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _wrap(require_version, self.schema_version, "schema_version")
        _wrap(require_id, self.policy_id, "policy_id")
        _wrap(require_version, self.version, "version")
        _wrap(require_token, self.profile, "profile")
        if self.profile not in tuple(item.value for item in TargetProfile):
            raise ValueError("profile must be a target profile token")
        if self.language is not None:
            _wrap(require_language_tag, self.language, "language")
        if type(self.domains) is not tuple:
            raise ValueError("domains must be a tuple")
        for index, item in enumerate(self.domains):
            _wrap(require_token, item, f"domains[{index}]")
        if len(set(self.domains)) != len(self.domains):
            raise ValueError("domains must be unique")
        if type(self.mandatory_revision_ids) is not tuple:
            raise ValueError("mandatory_revision_ids must be a tuple")
        for index, item in enumerate(self.mandatory_revision_ids):
            _wrap(require_id, item, f"mandatory_revision_ids[{index}]")
        if len(set(self.mandatory_revision_ids)) != len(self.mandatory_revision_ids):
            raise ValueError("mandatory_revision_ids must be unique")
        if type(self.omit_content_types) is not tuple:
            raise ValueError("omit_content_types must be a tuple")
        allowed_types = {item.value for item in ContentType}
        for index, item in enumerate(self.omit_content_types):
            if type(item) is not str or item not in allowed_types:
                raise ValueError(f"omit_content_types[{index}] is not a content type")
        if len(set(self.omit_content_types)) != len(self.omit_content_types):
            raise ValueError("omit_content_types must be unique")
        if self.max_optional_revisions is not None:
            if type(self.max_optional_revisions) is not int or self.max_optional_revisions < 0:
                raise ValueError("max_optional_revisions must be a non-negative integer or None")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "policy_id": self.policy_id,
            "version": self.version,
            "profile": self.profile,
            "language": self.language,
            "domains": list(self.domains),
            "mandatory_revision_ids": list(self.mandatory_revision_ids),
            "omit_content_types": list(self.omit_content_types),
            "max_optional_revisions": self.max_optional_revisions,
        }

    @classmethod
    def from_dict(cls, data: object) -> "PromptSelectionPolicy":
        keys = {
            "schema_version",
            "policy_id",
            "version",
            "profile",
            "language",
            "domains",
            "mandatory_revision_ids",
            "omit_content_types",
            "max_optional_revisions",
        }
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid prompt selection policy")
        if type(data["domains"]) is not list or type(data["mandatory_revision_ids"]) is not list or type(data["omit_content_types"]) is not list:
            raise ValueError("policy lists must be arrays")
        return cls(
            schema_version=data["schema_version"],
            policy_id=data["policy_id"],
            version=data["version"],
            profile=data["profile"],
            language=data["language"],
            domains=tuple(data["domains"]),
            mandatory_revision_ids=tuple(data["mandatory_revision_ids"]),
            omit_content_types=tuple(data["omit_content_types"]),
            max_optional_revisions=data["max_optional_revisions"],
        )

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())


@dataclass(frozen=True, kw_only=True, slots=True)
class PromptProjection:
    """Optional deterministic projection for module/language compilation.

    When omitted, prompt compilation is byte-for-byte unchanged.  Text
    overrides carry already reviewed variant text and never alter the original
    revision digest stored in ``IncludedRevision``.
    """
    module_ids: tuple[str, ...] | None = None
    text_overrides: tuple[tuple[str, str, str, str], ...] = ()
    diagnostics: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.module_ids is not None:
            if type(self.module_ids) is not tuple or not self.module_ids:
                raise ValueError("projection module_ids must be a nonempty tuple or None")
            for index, item in enumerate(self.module_ids):
                _wrap(require_id, item, f"module_ids[{index}]")
            if len(set(self.module_ids)) != len(self.module_ids):
                raise ValueError("projection module_ids must be unique")
        if type(self.text_overrides) is not tuple:
            raise ValueError("projection text_overrides must be a tuple")
        seen: set[str] = set()
        for index, item in enumerate(self.text_overrides):
            if type(item) is not tuple or len(item) != 4:
                raise ValueError(f"text_overrides[{index}] must be a 4-tuple")
            revision_id, language, text, variant_id = item
            _wrap(require_id, revision_id, "revision_id")
            _wrap(require_language_tag, language, "language")
            _wrap(require_text, text, "text", 200_000)
            _wrap(require_id, variant_id, "variant_id")
            if revision_id in seen:
                raise ValueError("projection text_overrides revision must be unique")
            seen.add(revision_id)
        if type(self.diagnostics) is not tuple:
            raise ValueError("projection diagnostics must be a tuple")
        for index, item in enumerate(self.diagnostics):
            if type(item) is not str or not item or len(item) > 500:
                raise ValueError(f"projection diagnostics[{index}] must be bounded text")


@dataclass(frozen=True, kw_only=True, slots=True)
class IncludedRevision:
    entry_id: str
    revision_id: str
    principle_id: str
    revision_digest_sha256: str
    content_type: str
    modality: str
    order_index: int
    mandatory: bool
    closure_required: bool
    reason: str
    segment_index: int
    segment_start: int
    segment_end: int
    segment_sha256: str

    def __post_init__(self) -> None:
        for name in ("entry_id", "revision_id", "principle_id"):
            _wrap(require_id, getattr(self, name), name)
        _wrap(require_hash, self.revision_digest_sha256, "revision_digest_sha256")
        _require_choice(self.content_type, tuple(item.value for item in ContentType), "content_type")
        _require_choice(self.modality, tuple(item.value for item in Modality), "modality")
        if type(self.order_index) is not int or self.order_index < 0:
            raise ValueError("order_index must be a non-negative integer")
        _wrap(require_bool, self.mandatory, "mandatory")
        _wrap(require_bool, self.closure_required, "closure_required")
        _wrap(require_token, self.reason, "reason")
        for name in ("segment_index", "segment_start", "segment_end"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if self.segment_end <= self.segment_start:
            raise ValueError("segment_end must be greater than segment_start")
        _wrap(require_hash, self.segment_sha256, "segment_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "entry_id": self.entry_id,
            "revision_id": self.revision_id,
            "principle_id": self.principle_id,
            "revision_digest_sha256": self.revision_digest_sha256,
            "content_type": self.content_type,
            "modality": self.modality,
            "order_index": self.order_index,
            "mandatory": self.mandatory,
            "closure_required": self.closure_required,
            "reason": self.reason,
            "segment_index": self.segment_index,
            "segment_start": self.segment_start,
            "segment_end": self.segment_end,
            "segment_sha256": self.segment_sha256,
        }

    @classmethod
    def from_dict(cls, data: object) -> "IncludedRevision":
        keys = {
            "entry_id",
            "revision_id",
            "principle_id",
            "revision_digest_sha256",
            "content_type",
            "modality",
            "order_index",
            "mandatory",
            "closure_required",
            "reason",
            "segment_index",
            "segment_start",
            "segment_end",
            "segment_sha256",
        }
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid included revision")
        return cls(**data)


@dataclass(frozen=True, kw_only=True, slots=True)
class SelectedRelation:
    relation_id: str
    kind: str
    from_revision_id: str
    to_revision_id: str
    condition: str | None = None
    scope: dict[str, object] | None = None

    def __post_init__(self) -> None:
        for name in ("relation_id", "from_revision_id", "to_revision_id"):
            _wrap(require_id, getattr(self, name), name)
        _wrap(require_token, self.kind, "kind")
        if self.condition is not None:
            _wrap(require_text, self.condition, "condition", 5000)
        if self.scope is not None:
            if type(self.scope) is not dict:
                raise ValueError("relation scope must be an object or None")
            try:
                canonical_json_bytes(self.scope)
            except Exception as exc:
                raise ValueError("relation scope must be canonical JSON") from exc

    def to_dict(self) -> dict[str, object]:
        return {
            "relation_id": self.relation_id,
            "kind": self.kind,
            "from_revision_id": self.from_revision_id,
            "to_revision_id": self.to_revision_id,
            "condition": self.condition,
            "scope": self.scope,
        }

    @classmethod
    def from_dict(cls, data: object) -> "SelectedRelation":
        keys = {"relation_id", "kind", "from_revision_id", "to_revision_id", "condition", "scope"}
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid selected relation")
        return cls(**data)


@dataclass(frozen=True, kw_only=True, slots=True)
class OmittedRevision:
    entry_id: str
    revision_id: str | None
    principle_id: str | None
    reason: str

    def __post_init__(self) -> None:
        _wrap(require_id, self.entry_id, "entry_id")
        _wrap(require_optional_id, self.revision_id, "revision_id")
        _wrap(require_optional_id, self.principle_id, "principle_id")
        _wrap(require_token, self.reason, "reason")

    def to_dict(self) -> dict[str, object]:
        return {
            "entry_id": self.entry_id,
            "revision_id": self.revision_id,
            "principle_id": self.principle_id,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: object) -> "OmittedRevision":
        if type(data) is not dict or set(data) != {"entry_id", "revision_id", "principle_id", "reason"}:
            raise ValueError("invalid omitted revision")
        return cls(**data)


@dataclass(frozen=True, kw_only=True, slots=True)
class PromptCompilation:
    compilation_id: str
    project_id: str
    release_id: str
    release_version: str
    release_digest: str
    arm: str
    case_revision_id: str | None
    case_digest: str | None
    policy: PromptSelectionPolicy
    policy_digest: str
    template_id: str
    template_version: str
    template_sha256: str
    counter: TokenCounterIdentity
    budget: ContextBudget
    prompt_tokens: int
    preview_only: bool
    messages: tuple[PromptMessage, ...]
    included: tuple[IncludedRevision, ...]
    relations: tuple[SelectedRelation, ...]
    omitted: tuple[OmittedRevision, ...]
    diagnostics: tuple[str, ...]
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _wrap(require_version, self.schema_version, "schema_version")
        _wrap(require_id, self.compilation_id, "compilation_id")
        _wrap(require_id, self.project_id, "project_id")
        _wrap(require_id, self.release_id, "release_id")
        _wrap(require_version, self.release_version, "release_version")
        _wrap(require_hash, self.release_digest, "release_digest")
        _require_choice(self.arm, SUPPORTED_ARMS, "arm")
        if (self.case_revision_id is None) != (self.case_digest is None):
            raise ValueError("case_revision_id and case_digest must be provided together")
        _wrap(require_optional_id, self.case_revision_id, "case_revision_id")
        if self.case_digest is not None:
            _wrap(require_hash, self.case_digest, "case_digest")
        if not isinstance(self.policy, PromptSelectionPolicy):
            raise ValueError("policy must be PromptSelectionPolicy")
        _wrap(require_hash, self.policy_digest, "policy_digest")
        if self.policy_digest != self.policy.digest_sha256:
            raise ValueError("policy_digest does not match policy")
        _wrap(require_token, self.template_id, "template_id")
        _wrap(require_version, self.template_version, "template_version")
        _wrap(require_hash, self.template_sha256, "template_sha256")
        if not isinstance(self.counter, TokenCounterIdentity):
            raise ValueError("counter must be TokenCounterIdentity")
        if not isinstance(self.budget, ContextBudget):
            raise ValueError("budget must be ContextBudget")
        if type(self.prompt_tokens) is not int or self.prompt_tokens < 0:
            raise ValueError("prompt_tokens must be a non-negative integer")
        _wrap(require_bool, self.preview_only, "preview_only")
        if type(self.messages) is not tuple or not self.messages or any(not isinstance(item, PromptMessage) for item in self.messages):
            raise ValueError("messages must be a nonempty tuple of PromptMessage")
        if self.messages[0].role != "system":
            raise ValueError("first prompt message must be system")
        if any(message.role == "system" for message in self.messages[1:]):
            raise ValueError("only the first message may be system")
        if type(self.included) is not tuple or any(not isinstance(item, IncludedRevision) for item in self.included):
            raise ValueError("included must be a tuple of IncludedRevision")
        if type(self.relations) is not tuple or any(not isinstance(item, SelectedRelation) for item in self.relations):
            raise ValueError("relations must be a tuple of SelectedRelation")
        if type(self.omitted) is not tuple or any(not isinstance(item, OmittedRevision) for item in self.omitted):
            raise ValueError("omitted must be a tuple of OmittedRevision")
        if type(self.diagnostics) is not tuple or any(type(item) is not str or len(item) > 500 for item in self.diagnostics):
            raise ValueError("diagnostics must be bounded text tuple")
        if tuple(item.segment_index for item in self.included) != tuple(range(len(self.included))):
            raise ValueError("included segment_index must be contiguous from zero")
        for item in self.included:
            if item.segment_end > len(self.messages[0].content):
                raise ValueError("included segment exceeds system message")
            segment = self.messages[0].content[item.segment_start:item.segment_end]
            if hashlib.sha256(segment.encode("utf-8")).hexdigest() != item.segment_sha256:
                raise ValueError("included segment digest mismatch")
        if self.compilation_id != self.derived_compilation_id:
            raise ValueError("compilation_id does not match canonical content")

    def body_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "release_id": self.release_id,
            "release_version": self.release_version,
            "release_digest": self.release_digest,
            "arm": self.arm,
            "case_revision_id": self.case_revision_id,
            "case_digest": self.case_digest,
            "policy": self.policy.to_dict(),
            "policy_digest": self.policy_digest,
            "template_id": self.template_id,
            "template_version": self.template_version,
            "template_sha256": self.template_sha256,
            "counter": self.counter.to_dict(),
            "budget": self.budget.to_dict(),
            "prompt_tokens": self.prompt_tokens,
            "preview_only": self.preview_only,
            "messages": [item.to_dict() for item in self.messages],
            "included": [item.to_dict() for item in self.included],
            "relations": [item.to_dict() for item in self.relations],
            "omitted": [item.to_dict() for item in self.omitted],
            "diagnostics": list(self.diagnostics),
        }

    @property
    def derived_compilation_id(self) -> str:
        return "prompt-" + canonical_sha256(self.body_dict())[:24]

    def to_dict(self) -> dict[str, object]:
        data = self.body_dict()
        data["compilation_id"] = self.compilation_id
        return data

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: object) -> "PromptCompilation":
        keys = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid prompt compilation fields")
        if type(data["messages"]) is not list or type(data["included"]) is not list or type(data["relations"]) is not list or type(data["omitted"]) is not list or type(data["diagnostics"]) is not list:
            raise ValueError("compilation arrays must be arrays")
        return cls(
            compilation_id=data["compilation_id"],
            project_id=data["project_id"],
            release_id=data["release_id"],
            release_version=data["release_version"],
            release_digest=data["release_digest"],
            arm=data["arm"],
            case_revision_id=data["case_revision_id"],
            case_digest=data["case_digest"],
            policy=PromptSelectionPolicy.from_dict(data["policy"]),
            policy_digest=data["policy_digest"],
            template_id=data["template_id"],
            template_version=data["template_version"],
            template_sha256=data["template_sha256"],
            counter=TokenCounterIdentity.from_dict(data["counter"]),
            budget=ContextBudget.from_dict(data["budget"]),
            prompt_tokens=data["prompt_tokens"],
            preview_only=data["preview_only"],
            messages=tuple(PromptMessage.from_dict(item) for item in data["messages"]),
            included=tuple(IncludedRevision.from_dict(item) for item in data["included"]),
            relations=tuple(SelectedRelation.from_dict(item) for item in data["relations"]),
            omitted=tuple(OmittedRevision.from_dict(item) for item in data["omitted"]),
            diagnostics=tuple(data["diagnostics"]),
            schema_version=data["schema_version"],
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class InferenceConfig:
    project_id: str
    protocol_id: str
    protocol_digest: str
    release_id: str
    release_digest: str
    dataset_id: str
    dataset_digest: str
    split: str
    actor_id: str
    judge_id: str
    arms: tuple[str, ...]
    arm_sources: dict[str, str]
    versions: dict[str, object]
    seeds: dict[str, int]
    protocol_budget: dict[str, int]
    metrics: tuple[str, ...]
    settings: dict[str, object]
    context_budget: ContextBudget
    run_budget: InferenceBudget
    policy: PromptSelectionPolicy
    target_model: object
    judge_provider_id: str
    judge_model_id: str
    judge_model_revision: str
    allow_remote_processing: bool = False
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        from .ports import TargetModelDescriptor

        _wrap(require_version, self.schema_version, "schema_version")
        for name in ("project_id", "protocol_id", "release_id", "dataset_id", "actor_id", "judge_id"):
            _wrap(require_id, getattr(self, name), name)
        for name in ("protocol_digest", "release_digest", "dataset_digest"):
            _wrap(require_hash, getattr(self, name), name)
        _require_choice(self.split, ("dev", "test"), "split")
        if type(self.arms) is not tuple or not self.arms:
            raise ValueError("arms must be a nonempty tuple")
        for arm in self.arms:
            _require_choice(arm, SUPPORTED_ARMS, "arms")
        if len(set(self.arms)) != len(self.arms):
            raise ValueError("arms must be unique")
        if type(self.arm_sources) is not dict or set(self.arm_sources) != set(self.arms):
            raise ValueError("arm_sources must contain exactly the configured arms")
        for key, value in self.arm_sources.items():
            _wrap(require_token, value, f"arm_sources[{key}]")
        if type(self.versions) is not dict or type(self.seeds) is not dict or type(self.protocol_budget) is not dict:
            raise ValueError("versions, seeds and protocol_budget must be objects")
        for key, value in self.seeds.items():
            _wrap(require_id, key, "seeds key")
            if type(value) is not int or value < 0:
                raise ValueError("seed values must be non-negative integers")
        if "target" not in self.seeds or "judge" not in self.seeds:
            raise ValueError("seeds must include target and judge")
        for key, value in self.protocol_budget.items():
            _wrap(require_token, key, "protocol_budget key")
            if type(value) is not int or value < 0:
                raise ValueError("protocol_budget values must be non-negative integers")
        if type(self.metrics) is not tuple or not self.metrics or any(type(item) is not str or not item for item in self.metrics):
            raise ValueError("metrics must be a nonempty tuple of names")
        if len(set(self.metrics)) != len(self.metrics):
            raise ValueError("metrics must be unique")
        if type(self.settings) is not dict:
            raise ValueError("settings must be an object")
        try:
            canonical_json_bytes(self.settings)
            canonical_json_bytes(self.versions)
            canonical_json_bytes(self.arm_sources)
            canonical_json_bytes(self.protocol_budget)
        except Exception as exc:
            raise ValueError("config mappings must be canonical JSON") from exc
        if not isinstance(self.context_budget, ContextBudget):
            raise ValueError("context_budget must be ContextBudget")
        if not isinstance(self.run_budget, InferenceBudget):
            raise ValueError("run_budget must be InferenceBudget")
        if not isinstance(self.policy, PromptSelectionPolicy):
            raise ValueError("policy must be PromptSelectionPolicy")
        if not isinstance(self.target_model, TargetModelDescriptor):
            raise ValueError("target_model must be TargetModelDescriptor")
        for name in ("judge_provider_id", "judge_model_id", "judge_model_revision"):
            _wrap(require_token, getattr(self, name), name)
        _wrap(require_bool, self.allow_remote_processing, "allow_remote_processing")
        if self.context_budget.reserved_output_tokens < self.run_budget.target_output_reservation_tokens:
            raise ValueError("context output reservation must cover the target generation limit")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "protocol_id": self.protocol_id,
            "protocol_digest": self.protocol_digest,
            "release_id": self.release_id,
            "release_digest": self.release_digest,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "split": self.split,
            "actor_id": self.actor_id,
            "judge_id": self.judge_id,
            "arms": list(self.arms),
            "arm_sources": dict(self.arm_sources),
            "versions": dict(self.versions),
            "seeds": dict(self.seeds),
            "protocol_budget": dict(self.protocol_budget),
            "metrics": list(self.metrics),
            "settings": dict(self.settings),
            "context_budget": self.context_budget.to_dict(),
            "run_budget": self.run_budget.to_dict(),
            "policy": self.policy.to_dict(),
            "target_model": self.target_model.to_dict(),
            "judge_provider_id": self.judge_provider_id,
            "judge_model_id": self.judge_model_id,
            "judge_model_revision": self.judge_model_revision,
            "allow_remote_processing": self.allow_remote_processing,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @property
    def config_id(self) -> str:
        return "config-" + self.digest_sha256[:24]

    @classmethod
    def from_dict(cls, data: object) -> "InferenceConfig":
        from .ports import TargetModelDescriptor

        keys = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid inference config")
        if type(data["arms"]) is not list or type(data["arm_sources"]) is not dict or type(data["versions"]) is not dict or type(data["seeds"]) is not dict or type(data["protocol_budget"]) is not dict or type(data["metrics"]) is not list or type(data["settings"]) is not dict:
            raise ValueError("invalid inference config collections")
        return cls(
            project_id=data["project_id"],
            protocol_id=data["protocol_id"],
            protocol_digest=data["protocol_digest"],
            release_id=data["release_id"],
            release_digest=data["release_digest"],
            dataset_id=data["dataset_id"],
            dataset_digest=data["dataset_digest"],
            split=data["split"],
            actor_id=data["actor_id"],
            judge_id=data["judge_id"],
            arms=tuple(data["arms"]),
            arm_sources=dict(data["arm_sources"]),
            versions=dict(data["versions"]),
            seeds=dict(data["seeds"]),
            protocol_budget=dict(data["protocol_budget"]),
            metrics=tuple(data["metrics"]),
            settings=dict(data["settings"]),
            context_budget=ContextBudget.from_dict(data["context_budget"]),
            run_budget=InferenceBudget.from_dict(data["run_budget"]),
            policy=PromptSelectionPolicy.from_dict(data["policy"]),
            target_model=TargetModelDescriptor.from_dict(data["target_model"]),
            judge_provider_id=data["judge_provider_id"],
            judge_model_id=data["judge_model_id"],
            judge_model_revision=data["judge_model_revision"],
            allow_remote_processing=data["allow_remote_processing"],
            schema_version=data["schema_version"],
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class TargetCallRecord:
    call_id: str
    project_id: str
    eval_run_id: str
    arm: str
    case_revision_id: str
    case_digest: str
    stage: str
    round: int
    attempt: int
    prompt_compilation_id: str | None
    template_id: str | None
    template_version: str | None
    template_sha256: str | None
    parent_response_id: str | None
    messages: tuple[PromptMessage, ...]
    seed: int
    settings: dict[str, object]
    max_output_tokens: int
    status: str
    response_text: str | None
    raw_output: str | None
    response_sha256: str | None
    usage: ProviderUsage
    latency_ms: int
    model: object
    error_code: str | None = None
    error_message: str | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        from .ports import TargetModelDescriptor

        _wrap(require_version, self.schema_version, "schema_version")
        for name in ("call_id", "project_id", "eval_run_id", "case_revision_id"):
            _wrap(require_id, getattr(self, name), name)
        _wrap(require_hash, self.case_digest, "case_digest")
        _require_choice(self.arm, SUPPORTED_ARMS, "arm")
        _require_choice(self.stage, CALL_STAGES, "stage")
        if type(self.round) is not int or self.round < 0:
            raise ValueError("round must be a non-negative integer")
        if type(self.attempt) is not int or self.attempt < 1:
            raise ValueError("attempt must be a positive integer")
        _wrap(require_optional_id, self.prompt_compilation_id, "prompt_compilation_id")
        for name in ("template_id", "template_version", "template_sha256"):
            value = getattr(self, name)
            if value is not None:
                if name == "template_id":
                    _wrap(require_token, value, name)
                elif name == "template_version":
                    _wrap(require_version, value, name)
                else:
                    _wrap(require_hash, value, name)
        _wrap(require_optional_id, self.parent_response_id, "parent_response_id")
        if type(self.messages) is not tuple or not self.messages or any(not isinstance(item, PromptMessage) for item in self.messages):
            raise ValueError("messages must be a nonempty tuple of PromptMessage")
        if type(self.seed) is not int:
            raise ValueError("seed must be an integer")
        if type(self.settings) is not dict:
            raise ValueError("settings must be an object")
        try:
            canonical_json_bytes(self.settings)
        except Exception as exc:
            raise ValueError("settings must be canonical JSON") from exc
        if type(self.max_output_tokens) is not int or self.max_output_tokens <= 0:
            raise ValueError("max_output_tokens must be positive")
        _require_choice(self.status, CALL_STATUSES, "status")
        if self.response_text is not None:
            _wrap(require_text, self.response_text, "response_text", 500_000)
        if self.raw_output is not None:
            _wrap(require_text, self.raw_output, "raw_output", 500_000)
        if self.response_sha256 is not None:
            _wrap(require_hash, self.response_sha256, "response_sha256")
            if self.response_text is None:
                raise ValueError("response_sha256 requires response_text")
            if exact_text_sha256(self.response_text) != self.response_sha256:
                raise ValueError("response_sha256 does not match response_text")
        if not isinstance(self.usage, ProviderUsage):
            raise ValueError("usage must be ProviderUsage")
        if type(self.latency_ms) is not int or self.latency_ms < 0:
            raise ValueError("latency_ms must be non-negative")
        if not isinstance(self.model, TargetModelDescriptor):
            raise ValueError("model must be TargetModelDescriptor")
        if self.status == "completed":
            if self.stage in ("initial", "revision") and self.response_text is None:
                raise ValueError("completed initial/revision call requires response_text")
            if self.stage == "critique" and self.raw_output is None:
                raise ValueError("completed critique call requires raw_output")
            if self.error_code is not None or self.error_message is not None:
                raise ValueError("completed call cannot carry an error")
        else:
            if self.error_code is None:
                raise ValueError("failed call requires error_code")

    @property
    def response_id(self) -> str | None:
        return self.call_id if self.response_text is not None else None

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "call_id": self.call_id,
            "project_id": self.project_id,
            "eval_run_id": self.eval_run_id,
            "arm": self.arm,
            "case_revision_id": self.case_revision_id,
            "case_digest": self.case_digest,
            "stage": self.stage,
            "round": self.round,
            "attempt": self.attempt,
            "prompt_compilation_id": self.prompt_compilation_id,
            "template_id": self.template_id,
            "template_version": self.template_version,
            "template_sha256": self.template_sha256,
            "parent_response_id": self.parent_response_id,
            "messages": [item.to_dict() for item in self.messages],
            "seed": self.seed,
            "settings": dict(self.settings),
            "max_output_tokens": self.max_output_tokens,
            "status": self.status,
            "response_text": self.response_text,
            "raw_output": self.raw_output,
            "response_sha256": self.response_sha256,
            "usage": self.usage.to_dict(),
            "latency_ms": self.latency_ms,
            "model": self.model.to_dict(),
            "error_code": self.error_code,
            "error_message": self.error_message,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: object) -> "TargetCallRecord":
        from .ports import TargetModelDescriptor

        keys = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid target call record")
        if type(data["messages"]) is not list or type(data["settings"]) is not dict or type(data["usage"]) is not dict:
            raise ValueError("invalid target call collections")
        return cls(
            call_id=data["call_id"],
            project_id=data["project_id"],
            eval_run_id=data["eval_run_id"],
            arm=data["arm"],
            case_revision_id=data["case_revision_id"],
            case_digest=data["case_digest"],
            stage=data["stage"],
            round=data["round"],
            attempt=data["attempt"],
            prompt_compilation_id=data["prompt_compilation_id"],
            template_id=data["template_id"],
            template_version=data["template_version"],
            template_sha256=data["template_sha256"],
            parent_response_id=data["parent_response_id"],
            messages=tuple(PromptMessage.from_dict(item) for item in data["messages"]),
            seed=data["seed"],
            settings=dict(data["settings"]),
            max_output_tokens=data["max_output_tokens"],
            status=data["status"],
            response_text=data["response_text"],
            raw_output=data["raw_output"],
            response_sha256=data["response_sha256"],
            usage=ProviderUsage(**data["usage"]),
            latency_ms=data["latency_ms"],
            model=TargetModelDescriptor.from_dict(data["model"]),
            error_code=data["error_code"],
            error_message=data["error_message"],
            schema_version=data["schema_version"],
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ReflectStep:
    step_id: str
    project_id: str
    eval_run_id: str
    arm: str
    case_revision_id: str
    round: int
    stage: str
    attempt: int
    source_response_id: str
    call_id: str
    parsed: dict[str, object]
    template_id: str
    template_version: str
    template_sha256: str
    stop_reason: str | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _wrap(require_version, self.schema_version, "schema_version")
        for name in ("step_id", "project_id", "eval_run_id", "arm", "case_revision_id", "source_response_id", "call_id"):
            _wrap(require_id, getattr(self, name), name)
        _require_choice(self.arm, SUPPORTED_ARMS, "arm")
        if type(self.round) is not int or self.round < 1:
            raise ValueError("round must be positive")
        _require_choice(self.stage, REFLECT_STAGES, "stage")
        if type(self.attempt) is not int or self.attempt < 1:
            raise ValueError("attempt must be positive")
        if type(self.parsed) is not dict:
            raise ValueError("parsed must be an object")
        try:
            canonical_json_bytes(self.parsed)
        except Exception as exc:
            raise ValueError("parsed must be canonical JSON") from exc
        _wrap(require_token, self.template_id, "template_id")
        _wrap(require_version, self.template_version, "template_version")
        _wrap(require_hash, self.template_sha256, "template_sha256")
        if self.stop_reason is not None:
            _wrap(require_token, self.stop_reason, "stop_reason")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "step_id": self.step_id,
            "project_id": self.project_id,
            "eval_run_id": self.eval_run_id,
            "arm": self.arm,
            "case_revision_id": self.case_revision_id,
            "round": self.round,
            "stage": self.stage,
            "attempt": self.attempt,
            "source_response_id": self.source_response_id,
            "call_id": self.call_id,
            "parsed": dict(self.parsed),
            "template_id": self.template_id,
            "template_version": self.template_version,
            "template_sha256": self.template_sha256,
            "stop_reason": self.stop_reason,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: object) -> "ReflectStep":
        keys = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid reflect step")
        if type(data["parsed"]) is not dict:
            raise ValueError("invalid reflect parsed payload")
        return cls(
            step_id=data["step_id"],
            project_id=data["project_id"],
            eval_run_id=data["eval_run_id"],
            arm=data["arm"],
            case_revision_id=data["case_revision_id"],
            round=data["round"],
            stage=data["stage"],
            attempt=data["attempt"],
            source_response_id=data["source_response_id"],
            call_id=data["call_id"],
            parsed=dict(data["parsed"]),
            template_id=data["template_id"],
            template_version=data["template_version"],
            template_sha256=data["template_sha256"],
            stop_reason=data["stop_reason"],
            schema_version=data["schema_version"],
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class InferenceTestBinding:
    project_id: str
    protocol_id: str
    protocol_digest: str
    dataset_id: str
    dataset_digest: str
    release_id: str
    release_digest: str
    eval_run_id: str
    config_digest: str
    case_set_digest: str
    actor_id: str
    split: str = "test"
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _wrap(require_version, self.schema_version, "schema_version")
        for name in ("project_id", "protocol_id", "dataset_id", "release_id", "eval_run_id", "actor_id"):
            _wrap(require_id, getattr(self, name), name)
        for name in ("protocol_digest", "dataset_digest", "release_digest", "config_digest", "case_set_digest"):
            _wrap(require_hash, getattr(self, name), name)
        if self.split != "test":
            raise ValueError("inference test binding must target test split")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "protocol_id": self.protocol_id,
            "protocol_digest": self.protocol_digest,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "release_id": self.release_id,
            "release_digest": self.release_digest,
            "eval_run_id": self.eval_run_id,
            "config_digest": self.config_digest,
            "case_set_digest": self.case_set_digest,
            "actor_id": self.actor_id,
            "split": self.split,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: object) -> "InferenceTestBinding":
        keys = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid inference test binding")
        return cls(**data)


@dataclass(frozen=True, kw_only=True, slots=True)
class EvalRun:
    run_id: str
    project_id: str
    protocol_id: str
    protocol_digest: str
    release_id: str
    release_digest: str
    dataset_id: str
    dataset_digest: str
    case_set_digest: str
    split: str
    actor_id: str
    status: str
    confirmatory: bool
    arms: tuple[str, ...]
    config: InferenceConfig
    model: object
    judge_provider_id: str
    judge_model_id: str
    judge_model_revision: str
    compilation_refs: tuple[dict[str, object], ...]
    call_refs: tuple[dict[str, object], ...]
    reflect_step_refs: tuple[dict[str, object], ...]
    judgment_refs: tuple[dict[str, object], ...]
    case_results: tuple[dict[str, object], ...]
    metrics: dict[str, object]
    usage: dict[str, object]
    failures: tuple[dict[str, object], ...]
    diagnostics: tuple[str, ...]
    stop_reason: str
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        from .ports import TargetModelDescriptor

        _wrap(require_version, self.schema_version, "schema_version")
        for name in ("run_id", "project_id", "protocol_id", "release_id", "dataset_id", "actor_id"):
            _wrap(require_id, getattr(self, name), name)
        for name in ("protocol_digest", "release_digest", "dataset_digest", "case_set_digest"):
            _wrap(require_hash, getattr(self, name), name)
        _require_choice(self.split, ("dev", "test"), "split")
        _require_choice(self.status, RUN_STATUSES, "status")
        _wrap(require_bool, self.confirmatory, "confirmatory")
        if type(self.arms) is not tuple or not self.arms or any(arm not in SUPPORTED_ARMS for arm in self.arms):
            raise ValueError("invalid eval run arms")
        if len(set(self.arms)) != len(self.arms):
            raise ValueError("arms must be unique")
        if not isinstance(self.config, InferenceConfig):
            raise ValueError("config must be InferenceConfig")
        if not isinstance(self.model, TargetModelDescriptor):
            raise ValueError("model must be TargetModelDescriptor")
        for name in ("judge_provider_id", "judge_model_id", "judge_model_revision"):
            _wrap(require_token, getattr(self, name), name)
        for name in (
            "compilation_refs",
            "call_refs",
            "reflect_step_refs",
            "judgment_refs",
            "case_results",
            "failures",
            "diagnostics",
        ):
            value = getattr(self, name)
            if type(value) is not tuple:
                raise ValueError(f"{name} must be a tuple")
        if type(self.metrics) is not dict or type(self.usage) is not dict:
            raise ValueError("metrics and usage must be objects")
        try:
            canonical_json_bytes(self.compilation_refs)
            canonical_json_bytes(self.call_refs)
            canonical_json_bytes(self.reflect_step_refs)
            canonical_json_bytes(self.judgment_refs)
            canonical_json_bytes(self.case_results)
            canonical_json_bytes(self.metrics)
            canonical_json_bytes(self.usage)
            canonical_json_bytes(self.failures)
        except Exception as exc:
            raise ValueError("eval run collections must be canonical JSON") from exc
        _wrap(require_token, self.stop_reason, "stop_reason")
        if self.split == "dev" and self.confirmatory:
            raise ValueError("dev evaluation runs are not confirmatory")
        if self.confirmatory and self.split != "test":
            raise ValueError("only test runs can be confirmatory")
        if self.split == "test" and not self.confirmatory:
            raise ValueError("test evaluation runs must be marked confirmatory")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "project_id": self.project_id,
            "protocol_id": self.protocol_id,
            "protocol_digest": self.protocol_digest,
            "release_id": self.release_id,
            "release_digest": self.release_digest,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "case_set_digest": self.case_set_digest,
            "split": self.split,
            "actor_id": self.actor_id,
            "status": self.status,
            "confirmatory": self.confirmatory,
            "arms": list(self.arms),
            "config": self.config.to_dict(),
            "model": self.model.to_dict(),
            "judge_provider_id": self.judge_provider_id,
            "judge_model_id": self.judge_model_id,
            "judge_model_revision": self.judge_model_revision,
            "compilation_refs": [dict(item) for item in self.compilation_refs],
            "call_refs": [dict(item) for item in self.call_refs],
            "reflect_step_refs": [dict(item) for item in self.reflect_step_refs],
            "judgment_refs": [dict(item) for item in self.judgment_refs],
            "case_results": [dict(item) for item in self.case_results],
            "metrics": dict(self.metrics),
            "usage": dict(self.usage),
            "failures": [dict(item) for item in self.failures],
            "diagnostics": list(self.diagnostics),
            "stop_reason": self.stop_reason,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: object) -> "EvalRun":
        from .ports import TargetModelDescriptor

        keys = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid eval run fields")
        for name in (
            "compilation_refs",
            "call_refs",
            "reflect_step_refs",
            "judgment_refs",
            "case_results",
            "failures",
            "diagnostics",
            "arms",
        ):
            if type(data[name]) is not list:
                raise ValueError(f"{name} must be an array")
        if type(data["metrics"]) is not dict or type(data["usage"]) is not dict:
            raise ValueError("metrics and usage must be objects")
        return cls(
            run_id=data["run_id"],
            project_id=data["project_id"],
            protocol_id=data["protocol_id"],
            protocol_digest=data["protocol_digest"],
            release_id=data["release_id"],
            release_digest=data["release_digest"],
            dataset_id=data["dataset_id"],
            dataset_digest=data["dataset_digest"],
            case_set_digest=data["case_set_digest"],
            split=data["split"],
            actor_id=data["actor_id"],
            status=data["status"],
            confirmatory=data["confirmatory"],
            arms=tuple(data["arms"]),
            config=InferenceConfig.from_dict(data["config"]),
            model=TargetModelDescriptor.from_dict(data["model"]),
            judge_provider_id=data["judge_provider_id"],
            judge_model_id=data["judge_model_id"],
            judge_model_revision=data["judge_model_revision"],
            compilation_refs=tuple(dict(item) for item in data["compilation_refs"]),
            call_refs=tuple(dict(item) for item in data["call_refs"]),
            reflect_step_refs=tuple(dict(item) for item in data["reflect_step_refs"]),
            judgment_refs=tuple(dict(item) for item in data["judgment_refs"]),
            case_results=tuple(dict(item) for item in data["case_results"]),
            metrics=dict(data["metrics"]),
            usage=dict(data["usage"]),
            failures=tuple(dict(item) for item in data["failures"]),
            diagnostics=tuple(data["diagnostics"]),
            stop_reason=data["stop_reason"],
            schema_version=data["schema_version"],
        )
