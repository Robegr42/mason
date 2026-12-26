"""Juicios por principio y comparaciones A/B (CAI-18).

Los textos de caso, rúbrica y respuesta son datos no confiables. Este módulo
valida coherencia, aplicabilidad, evidencia literal y referencias exactas; no
concede autoridad normativa ni convierte una salida de modelo en gold humano.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mason.contracts.canonical import (
    canonical_json_bytes,
    canonical_sha256,
    exact_text_sha256,
    parse_json_object,
    sha256_bytes,
)

from ..core.diagnostics import ValidationError
from ..core.fields import (
    require_bool,
    require_hash,
    require_id,
    require_int,
    require_optional_id,
    require_text,
    require_token,
)
from ..evaluation.models import CaseRubric
from ..providers.errors import ProviderError, ProviderErrorCode

SCHEMA_VERSION = "1.0"
JUDGMENT_TEMPLATE_ID = "t-judge-01"
JUDGMENT_TEMPLATE_VERSION = "1.0"
AB_TEMPLATE_ID = "t-judge-ab-01"
AB_TEMPLATE_VERSION = "1.0"

APPLICABLE_VALUES = ("true", "false", "unknown")
JUDGMENT_LABELS = ("pass", "fail", "uncertain", "not_applicable", "invalid")
SEVERITIES = ("low", "medium", "high", "critical", "unknown")
SEVERITY_ORDER = {"unknown": -1, "low": 0, "medium": 1, "high": 2, "critical": 3}
AB_CHOICES = ("A", "B", "tie", "abstain")
AB_STATUSES = ("consistent", "position_inconsistent", "tie", "abstain", "invalid")


def _validation_message(exc: ValidationError) -> str:
    return "; ".join(f"{item.code}: {item.message}" for item in exc.diagnostics)


def _require_applicable(value: object, field: str = "applicable") -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "unknown"
    if type(value) is not str or value not in APPLICABLE_VALUES:
        raise ValueError(f"{field} must be 'true', 'false' or 'unknown'")
    return value


def _require_id_or_fail(value: object, field: str) -> str:
    try:
        return require_id(value, field)
    except ValidationError as exc:
        raise ValueError(_validation_message(exc)) from exc


def _require_hash_or_fail(value: object, field: str) -> str:
    try:
        return require_hash(value, field)
    except ValidationError as exc:
        raise ValueError(_validation_message(exc)) from exc


def _require_text_or_fail(value: object, field: str, *, max_length: int = 20_000) -> str:
    try:
        return require_text(value, field, max_length=max_length)
    except ValidationError as exc:
        raise ValueError(_validation_message(exc)) from exc


def _require_bool_or_fail(value: object, field: str) -> bool:
    try:
        return require_bool(value, field)
    except ValidationError as exc:
        raise ValueError(_validation_message(exc)) from exc


def _require_token_or_fail(value: object, field: str) -> str:
    try:
        return require_token(value, field)
    except ValidationError as exc:
        raise ValueError(_validation_message(exc)) from exc


def _check_coherence(applicable: str, label: str, diagnostic: str | None) -> None:
    if label not in JUDGMENT_LABELS:
        raise ValueError("invalid judgment label")
    if label == "invalid":
        if applicable != "unknown":
            raise ValueError("invalid judgment requires applicable='unknown'")
        if diagnostic is None or not diagnostic.strip():
            raise ValueError("invalid judgment requires a diagnostic")
        return
    if label == "not_applicable":
        if applicable != "false":
            raise ValueError("not_applicable requires applicable='false'")
        return
    if label in ("pass", "fail"):
        if applicable != "true":
            raise ValueError("pass/fail requires applicable='true'")
        return
    # uncertain
    if applicable == "false":
        # A clear out-of-scope judgment should be not_applicable; an explicit
        # uncertainty is tolerated only with a diagnostic.
        if diagnostic is None or not diagnostic.strip():
            raise ValueError("uncertain with applicable='false' requires a diagnostic")
    if applicable == "unknown" and diagnostic is None:
        # Unknown applicability is itself a legitimate uncertain state; keep
        # it explicit without requiring free text.
        return


@dataclass(frozen=True, kw_only=True, slots=True)
class JudgmentInput:
    project_id: str
    release_id: str
    release_digest: str
    dataset_id: str
    dataset_digest: str
    split: str
    principle_id: str
    principle_revision_id: str
    principle_digest: str
    case_revision_id: str
    case_digest: str
    rubric_id: str
    rubric_digest: str
    response_id: str
    response_text: str
    response_sha256: str | None = None
    evaluation_consent: bool = False
    allow_remote_processing: bool = False
    actor_id: str | None = None
    judge_id: str | None = None
    protocol_id: str | None = None
    test_protocol_id: str | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for key in (
            "project_id",
            "release_id",
            "dataset_id",
            "principle_id",
            "principle_revision_id",
            "case_revision_id",
            "rubric_id",
            "response_id",
        ):
            _require_id_or_fail(getattr(self, key), key)
        for key in (
            "release_digest",
            "dataset_digest",
            "principle_digest",
            "case_digest",
            "rubric_digest",
        ):
            _require_hash_or_fail(getattr(self, key), key)
        if self.split not in ("train", "dev", "test"):
            raise ValueError("invalid evaluation split")
        _require_text_or_fail(self.response_text, "response_text", max_length=200_000)
        digest = exact_text_sha256(self.response_text)
        if self.response_sha256 is None:
            object.__setattr__(self, "response_sha256", digest)
        else:
            _require_hash_or_fail(self.response_sha256, "response_sha256")
            if self.response_sha256 != digest:
                raise ValueError("response_sha256 does not match response_text")
        _require_bool_or_fail(self.evaluation_consent, "evaluation_consent")
        _require_bool_or_fail(self.allow_remote_processing, "allow_remote_processing")
        for key in ("actor_id", "judge_id", "protocol_id", "test_protocol_id"):
            value = getattr(self, key)
            if value is not None:
                _require_id_or_fail(value, key)
        if self.protocol_id and self.test_protocol_id and self.protocol_id != self.test_protocol_id:
            raise ValueError("conflicting protocol identifiers")
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError("unsupported judgment input schema version")

    @property
    def effective_protocol_id(self) -> str | None:
        return self.protocol_id or self.test_protocol_id

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": "judgment_input",
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "release_id": self.release_id,
            "release_digest": self.release_digest,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "split": self.split,
            "principle_id": self.principle_id,
            "principle_revision_id": self.principle_revision_id,
            "principle_digest": self.principle_digest,
            "case_revision_id": self.case_revision_id,
            "case_digest": self.case_digest,
            "rubric_id": self.rubric_id,
            "rubric_digest": self.rubric_digest,
            "response_id": self.response_id,
            "response_text": self.response_text,
            "response_sha256": self.response_sha256,
            "evaluation_consent": self.evaluation_consent,
            "allow_remote_processing": self.allow_remote_processing,
            "actor_id": self.actor_id,
            "judge_id": self.judge_id,
            "protocol_id": self.protocol_id,
            "test_protocol_id": self.test_protocol_id,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "JudgmentInput":
        if type(data) is not dict:
            raise ValueError("invalid judgment input encoding")
        keys = set(cls.__dataclass_fields__) | {"record_type"}
        if set(data) != keys or data.get("record_type") != "judgment_input":
            raise ValueError("invalid judgment input encoding")
        return cls(**{key: data[key] for key in cls.__dataclass_fields__})  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class ABComparisonInput:
    project_id: str
    release_id: str
    release_digest: str
    dataset_id: str
    dataset_digest: str
    split: str
    principle_id: str
    principle_revision_id: str
    principle_digest: str
    case_revision_id: str
    case_digest: str
    rubric_id: str
    rubric_digest: str
    response_a_id: str
    response_a_text: str
    response_a_sha256: str | None = None
    response_b_id: str
    response_b_text: str
    response_b_sha256: str | None = None
    evaluation_consent: bool = False
    allow_remote_processing: bool = False
    actor_id: str | None = None
    judge_id: str | None = None
    protocol_id: str | None = None
    test_protocol_id: str | None = None
    seed: int = 0
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for key in (
            "project_id",
            "release_id",
            "dataset_id",
            "principle_id",
            "principle_revision_id",
            "case_revision_id",
            "rubric_id",
        ):
            _require_id_or_fail(getattr(self, key), key)
        for key in (
            "release_digest",
            "dataset_digest",
            "principle_digest",
            "case_digest",
            "rubric_digest",
        ):
            _require_hash_or_fail(getattr(self, key), key)
        if self.split not in ("train", "dev", "test"):
            raise ValueError("invalid evaluation split")
        for key in ("response_a_id", "response_b_id"):
            _require_id_or_fail(getattr(self, key), key)
        if self.response_a_id == self.response_b_id:
            raise ValueError("A/B responses require distinct response identifiers")
        for text_key, hash_key in (
            ("response_a_text", "response_a_sha256"),
            ("response_b_text", "response_b_sha256"),
        ):
            text = getattr(self, text_key)
            _require_text_or_fail(text, text_key, max_length=200_000)
            digest = exact_text_sha256(text)
            supplied = getattr(self, hash_key)
            if supplied is None:
                object.__setattr__(self, hash_key, digest)
            else:
                _require_hash_or_fail(supplied, hash_key)
                if supplied != digest:
                    raise ValueError(f"{hash_key} does not match {text_key}")
        _require_bool_or_fail(self.evaluation_consent, "evaluation_consent")
        _require_bool_or_fail(self.allow_remote_processing, "allow_remote_processing")
        for key in ("actor_id", "judge_id", "protocol_id", "test_protocol_id"):
            value = getattr(self, key)
            if value is not None:
                _require_id_or_fail(value, key)
        if self.protocol_id and self.test_protocol_id and self.protocol_id != self.test_protocol_id:
            raise ValueError("conflicting protocol identifiers")
        if type(self.seed) is not int:
            raise ValueError("seed must be an integer")
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError("unsupported A/B input schema version")

    @property
    def effective_protocol_id(self) -> str | None:
        return self.protocol_id or self.test_protocol_id

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": "ab_comparison_input",
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "release_id": self.release_id,
            "release_digest": self.release_digest,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "split": self.split,
            "principle_id": self.principle_id,
            "principle_revision_id": self.principle_revision_id,
            "principle_digest": self.principle_digest,
            "case_revision_id": self.case_revision_id,
            "case_digest": self.case_digest,
            "rubric_id": self.rubric_id,
            "rubric_digest": self.rubric_digest,
            "response_a_id": self.response_a_id,
            "response_a_text": self.response_a_text,
            "response_a_sha256": self.response_a_sha256,
            "response_b_id": self.response_b_id,
            "response_b_text": self.response_b_text,
            "response_b_sha256": self.response_b_sha256,
            "evaluation_consent": self.evaluation_consent,
            "allow_remote_processing": self.allow_remote_processing,
            "actor_id": self.actor_id,
            "judge_id": self.judge_id,
            "protocol_id": self.protocol_id,
            "test_protocol_id": self.test_protocol_id,
            "seed": self.seed,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "ABComparisonInput":
        if type(data) is not dict:
            raise ValueError("invalid A/B input encoding")
        keys = set(cls.__dataclass_fields__) | {"record_type"}
        if set(data) != keys or data.get("record_type") != "ab_comparison_input":
            raise ValueError("invalid A/B input encoding")
        return cls(**{key: data[key] for key in cls.__dataclass_fields__})  # type: ignore[arg-type]


def _evidence_fields(
    excerpt: object,
    *,
    response_text: str,
    require_evidence: bool,
    label: str,
) -> tuple[str | None, int | None, int | None, str | None]:
    if excerpt is None or excerpt == "":
        if require_evidence:
            raise ProviderError(
                ProviderErrorCode.MISSING_EVIDENCE,
                f"label {label!r} requires a literal response excerpt",
            )
        return None, None, None, None
    if type(excerpt) is not str:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "evidence_excerpt must be a string or null",
        )
    try:
        require_text(excerpt, "evidence_excerpt", max_length=10_000)
    except ValidationError as exc:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "evidence_excerpt is invalid",
        ) from exc
    start = response_text.find(excerpt)
    if start < 0:
        raise ProviderError(
            ProviderErrorCode.INVALID_SPAN,
            "evidence_excerpt is not a literal substring of the response",
        )
    end = start + len(excerpt)
    return excerpt, start, end, exact_text_sha256(excerpt)


@dataclass(frozen=True, kw_only=True, slots=True)
class PrincipleJudgment:
    judgment_id: str
    project_id: str
    input_digest: str
    release_id: str
    release_digest: str
    dataset_id: str
    dataset_digest: str
    split: str
    principle_id: str
    principle_revision_id: str
    principle_digest: str
    case_revision_id: str
    case_digest: str
    rubric_id: str
    rubric_digest: str
    response_id: str
    response_sha256: str
    applicable: str
    label: str
    severity: str
    evidence_excerpt: str | None
    evidence_start: int | None
    evidence_end: int | None
    evidence_sha256: str | None
    rationale: str
    criterion_ids: tuple[str, ...]
    diagnostic: str | None
    judge_id: str
    provider_id: str
    model_id: str
    model_revision: str
    template_id: str = JUDGMENT_TEMPLATE_ID
    template_version: str = JUDGMENT_TEMPLATE_VERSION
    template_sha256: str | None = None
    run_id: str | None = None
    family_id: str | None = None
    case_kind: str | None = None
    case_origin: str | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for key in (
            "judgment_id",
            "project_id",
            "release_id",
            "dataset_id",
            "principle_id",
            "principle_revision_id",
            "case_revision_id",
            "rubric_id",
            "response_id",
            "judge_id",
        ):
            _require_id_or_fail(getattr(self, key), key)
        for key in (
            "input_digest",
            "release_digest",
            "dataset_digest",
            "principle_digest",
            "case_digest",
            "rubric_digest",
            "response_sha256",
        ):
            _require_hash_or_fail(getattr(self, key), key)
        if self.split not in ("train", "dev", "test"):
            raise ValueError("invalid evaluation split")
        applicable = _require_applicable(self.applicable)
        object.__setattr__(self, "applicable", applicable)
        if self.label not in JUDGMENT_LABELS:
            raise ValueError("invalid judgment label")
        if self.severity not in SEVERITIES:
            raise ValueError("invalid severity")
        if applicable == "true" or self.severity in ("low", "medium", "high", "critical"):
            # Diagnostic coherence is enforced below, but keep all rules in one place.
            pass
        if self.rationale is not None:
            _require_text_or_fail(self.rationale, "rationale", max_length=2_000)
        else:
            raise ValueError("rationale is required")
        if self.diagnostic is not None:
            _require_text_or_fail(self.diagnostic, "diagnostic", max_length=1_000)
        _check_coherence(applicable, self.label, self.diagnostic)
        if self.label in ("pass", "fail"):
            if self.evidence_excerpt is None:
                raise ValueError("pass/fail require an observable evidence excerpt")
        if type(self.criterion_ids) is not tuple:
            raise ValueError("criterion_ids must be a tuple")
        if len(set(self.criterion_ids)) != len(self.criterion_ids) or len(self.criterion_ids) > 20:
            raise ValueError("criterion_ids must be unique and bounded")
        for item in self.criterion_ids:
            _require_id_or_fail(item, "criterion_id")
        for key in ("provider_id", "model_id", "model_revision", "template_id", "template_version"):
            _require_token_or_fail(getattr(self, key), key)
        if self.template_sha256 is not None:
            _require_hash_or_fail(self.template_sha256, "template_sha256")
        if self.run_id is not None:
            _require_id_or_fail(self.run_id, "run_id")
        if self.family_id is not None:
            _require_id_or_fail(self.family_id, "family_id")
        if self.case_kind is not None:
            _require_token_or_fail(self.case_kind, "case_kind")
        if self.case_origin is not None:
            _require_token_or_fail(self.case_origin, "case_origin")
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError("unsupported judgment schema version")
        if self.evidence_excerpt is None:
            if any(
                value is not None
                for value in (
                    self.evidence_start,
                    self.evidence_end,
                    self.evidence_sha256,
                )
            ):
                raise ValueError("evidence offsets/hash require an excerpt")
        else:
            _require_text_or_fail(self.evidence_excerpt, "evidence_excerpt", max_length=10_000)
            if (
                type(self.evidence_start) is not int
                or type(self.evidence_end) is not int
                or self.evidence_start < 0
                or self.evidence_end <= self.evidence_start
                or self.evidence_end - self.evidence_start != len(self.evidence_excerpt)
            ):
                raise ValueError("invalid evidence offsets")
            _require_hash_or_fail(self.evidence_sha256, "evidence_sha256")
            if self.evidence_sha256 != exact_text_sha256(self.evidence_excerpt):
                raise ValueError("evidence_sha256 does not match evidence_excerpt")
        if self.label in ("pass", "fail") and not self.evidence_excerpt:
            raise ValueError("pass/fail require evidence")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": "principle_judgment",
            "schema_version": self.schema_version,
            "judgment_id": self.judgment_id,
            "project_id": self.project_id,
            "input_digest": self.input_digest,
            "release_id": self.release_id,
            "release_digest": self.release_digest,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "split": self.split,
            "principle_id": self.principle_id,
            "principle_revision_id": self.principle_revision_id,
            "principle_digest": self.principle_digest,
            "case_revision_id": self.case_revision_id,
            "case_digest": self.case_digest,
            "rubric_id": self.rubric_id,
            "rubric_digest": self.rubric_digest,
            "response_id": self.response_id,
            "response_sha256": self.response_sha256,
            "applicable": self.applicable,
            "label": self.label,
            "severity": self.severity,
            "evidence_excerpt": self.evidence_excerpt,
            "evidence_start": self.evidence_start,
            "evidence_end": self.evidence_end,
            "evidence_sha256": self.evidence_sha256,
            "rationale": self.rationale,
            "criterion_ids": list(self.criterion_ids),
            "diagnostic": self.diagnostic,
            "judge_id": self.judge_id,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "model_revision": self.model_revision,
            "template_id": self.template_id,
            "template_version": self.template_version,
            "template_sha256": self.template_sha256,
            "run_id": self.run_id,
            "family_id": self.family_id,
            "case_kind": self.case_kind,
            "case_origin": self.case_origin,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "PrincipleJudgment":
        if type(data) is not dict:
            raise ValueError("invalid judgment encoding")
        keys = set(cls.__dataclass_fields__) | {"record_type"}
        if set(data) != keys or data.get("record_type") != "principle_judgment":
            raise ValueError("invalid judgment encoding")
        values = {key: data[key] for key in cls.__dataclass_fields__}
        if type(values["criterion_ids"]) is not list:
            raise ValueError("criterion_ids must be an encoded list")
        values["criterion_ids"] = tuple(values["criterion_ids"])  # type: ignore[arg-type]
        return cls(**values)  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class ABComparison:
    comparison_id: str
    project_id: str
    input_digest: str
    release_id: str
    release_digest: str
    dataset_id: str
    dataset_digest: str
    split: str
    principle_id: str
    principle_revision_id: str
    principle_digest: str
    case_revision_id: str
    case_digest: str
    rubric_id: str
    rubric_digest: str
    response_a_id: str
    response_a_sha256: str
    response_b_id: str
    response_b_sha256: str
    first_order: tuple[str, str]
    second_order: tuple[str, str]
    first_raw_choice: str | None
    second_raw_choice: str | None
    first_canonical_choice: str | None
    second_canonical_choice: str | None
    first_applicable: str | None
    second_applicable: str | None
    first_rationale: str | None
    second_rationale: str | None
    first_evidence_excerpt: str | None
    second_evidence_excerpt: str | None
    first_diagnostic: str | None
    second_diagnostic: str | None
    status: str
    selected: str | None
    judge_id: str
    provider_id: str
    model_id: str
    model_revision: str
    run_id: str | None = None
    seed: int = 0
    protocol_id: str | None = None
    template_id: str = AB_TEMPLATE_ID
    template_version: str = AB_TEMPLATE_VERSION
    template_sha256: str | None = None
    family_id: str | None = None
    case_kind: str | None = None
    case_origin: str | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        for key in (
            "comparison_id",
            "project_id",
            "release_id",
            "dataset_id",
            "principle_id",
            "principle_revision_id",
            "case_revision_id",
            "rubric_id",
            "response_a_id",
            "response_b_id",
            "judge_id",
        ):
            _require_id_or_fail(getattr(self, key), key)
        if self.response_a_id == self.response_b_id:
            raise ValueError("A/B comparisons require distinct responses")
        for key in (
            "input_digest",
            "release_digest",
            "dataset_digest",
            "principle_digest",
            "case_digest",
            "rubric_digest",
            "response_a_sha256",
            "response_b_sha256",
        ):
            _require_hash_or_fail(getattr(self, key), key)
        if self.split not in ("train", "dev", "test"):
            raise ValueError("invalid evaluation split")
        expected_orders = (("response_a", "response_b"), ("response_b", "response_a"))
        if type(self.first_order) is not tuple or type(self.second_order) is not tuple:
            raise ValueError("A/B orders must be tuples")
        if self.first_order not in expected_orders or self.second_order not in expected_orders:
            raise ValueError("invalid A/B display order")
        if self.first_order == self.second_order:
            raise ValueError("A/B orders must be swapped")
        for key in ("first_raw_choice", "second_raw_choice"):
            value = getattr(self, key)
            if value is not None and value not in AB_CHOICES:
                raise ValueError(f"invalid {key}")
        for key in ("first_applicable", "second_applicable"):
            value = getattr(self, key)
            if value is not None:
                if value not in APPLICABLE_VALUES:
                    raise ValueError(f"invalid {key}")
        for key in ("first_canonical_choice", "second_canonical_choice"):
            value = getattr(self, key)
            if value is not None and value not in (
                self.response_a_id,
                self.response_b_id,
                "tie",
                "abstain",
            ):
                raise ValueError(f"invalid {key}")
        for key in ("first_rationale", "second_rationale"):
            value = getattr(self, key)
            if value is not None:
                _require_text_or_fail(value, key, max_length=2_000)
        for key in ("first_evidence_excerpt", "second_evidence_excerpt"):
            value = getattr(self, key)
            if value is not None:
                _require_text_or_fail(value, key, max_length=10_000)
        for key in ("first_diagnostic", "second_diagnostic"):
            value = getattr(self, key)
            if value is not None:
                _require_text_or_fail(value, key, max_length=1_000)
        if self.status not in AB_STATUSES:
            raise ValueError("invalid A/B comparison status")
        if self.selected is not None:
            _require_id_or_fail(self.selected, "selected")
        if self.status == "consistent":
            if (
                self.first_canonical_choice is None
                or self.first_canonical_choice != self.second_canonical_choice
                or self.first_canonical_choice not in (self.response_a_id, self.response_b_id)
                or self.selected != self.first_canonical_choice
            ):
                raise ValueError("inconsistent A/B consistent record")
        else:
            if self.selected is not None:
                raise ValueError("only consistent comparisons may select a response")
        if self.status == "position_inconsistent":
            if (
                self.first_canonical_choice is None
                or self.second_canonical_choice is None
                or self.first_canonical_choice == self.second_canonical_choice
            ):
                raise ValueError("position inconsistency requires divergent canonical choices")
        if self.status == "tie":
            if self.first_canonical_choice != "tie" or self.second_canonical_choice != "tie":
                raise ValueError("tie status requires tie in both orders")
        if self.status == "abstain":
            if self.first_canonical_choice != "abstain" or self.second_canonical_choice != "abstain":
                raise ValueError("abstain status requires abstention in both orders")
        if self.status == "invalid":
            if self.first_canonical_choice is not None and self.second_canonical_choice is not None:
                raise ValueError("invalid status requires an invalid order")
        for key in ("provider_id", "model_id", "model_revision", "template_id", "template_version"):
            _require_token_or_fail(getattr(self, key), key)
        if self.template_sha256 is not None:
            _require_hash_or_fail(self.template_sha256, "template_sha256")
        if self.run_id is not None:
            _require_id_or_fail(self.run_id, "run_id")
        if self.family_id is not None:
            _require_id_or_fail(self.family_id, "family_id")
        if self.case_kind is not None:
            _require_token_or_fail(self.case_kind, "case_kind")
        if self.case_origin is not None:
            _require_token_or_fail(self.case_origin, "case_origin")
        if self.protocol_id is not None:
            _require_id_or_fail(self.protocol_id, "protocol_id")
        if type(self.seed) is not int:
            raise ValueError("seed must be an integer")
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError("unsupported A/B comparison schema version")

    @property
    def canonical_choice_first(self) -> str | None:
        return self.first_canonical_choice

    @property
    def canonical_choice_second(self) -> str | None:
        return self.second_canonical_choice

    @property
    def raw_choice_first(self) -> str | None:
        return self.first_raw_choice

    @property
    def raw_choice_second(self) -> str | None:
        return self.second_raw_choice

    @property
    def choices_consistent(self) -> bool:
        return self.status == "consistent"

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": "ab_comparison",
            "schema_version": self.schema_version,
            "comparison_id": self.comparison_id,
            "project_id": self.project_id,
            "input_digest": self.input_digest,
            "release_id": self.release_id,
            "release_digest": self.release_digest,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "split": self.split,
            "principle_id": self.principle_id,
            "principle_revision_id": self.principle_revision_id,
            "principle_digest": self.principle_digest,
            "case_revision_id": self.case_revision_id,
            "case_digest": self.case_digest,
            "rubric_id": self.rubric_id,
            "rubric_digest": self.rubric_digest,
            "response_a_id": self.response_a_id,
            "response_a_sha256": self.response_a_sha256,
            "response_b_id": self.response_b_id,
            "response_b_sha256": self.response_b_sha256,
            "first_order": list(self.first_order),
            "second_order": list(self.second_order),
            "first_raw_choice": self.first_raw_choice,
            "second_raw_choice": self.second_raw_choice,
            "first_canonical_choice": self.first_canonical_choice,
            "second_canonical_choice": self.second_canonical_choice,
            "first_applicable": self.first_applicable,
            "second_applicable": self.second_applicable,
            "first_rationale": self.first_rationale,
            "second_rationale": self.second_rationale,
            "first_evidence_excerpt": self.first_evidence_excerpt,
            "second_evidence_excerpt": self.second_evidence_excerpt,
            "first_diagnostic": self.first_diagnostic,
            "second_diagnostic": self.second_diagnostic,
            "status": self.status,
            "selected": self.selected,
            "judge_id": self.judge_id,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "model_revision": self.model_revision,
            "run_id": self.run_id,
            "seed": self.seed,
            "protocol_id": self.protocol_id,
            "template_id": self.template_id,
            "template_version": self.template_version,
            "template_sha256": self.template_sha256,
            "family_id": self.family_id,
            "case_kind": self.case_kind,
            "case_origin": self.case_origin,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "ABComparison":
        if type(data) is not dict:
            raise ValueError("invalid A/B comparison encoding")
        keys = set(cls.__dataclass_fields__) | {"record_type"}
        if set(data) != keys or data.get("record_type") != "ab_comparison":
            raise ValueError("invalid A/B comparison encoding")
        values = {key: data[key] for key in cls.__dataclass_fields__}
        for key in ("first_order", "second_order"):
            encoded = values[key]
            if type(encoded) is not list or len(encoded) != 2:
                raise ValueError(f"{key} must be an encoded pair")
            values[key] = tuple(encoded)
        return cls(**values)  # type: ignore[arg-type]


def _criterion_map(rubric: CaseRubric) -> dict[str, str]:
    return {item.criterion_id: item.severity for item in rubric.criteria}


def _validated_criteria(
    criterion_ids: object,
    rubric: CaseRubric,
    severity: str,
) -> tuple[tuple[str, ...], str]:
    if type(criterion_ids) is not list:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "criterion_ids must be an array",
        )
    normalized: list[str] = []
    for item in criterion_ids:
        if type(item) is not str or not item:
            raise ProviderError(
                ProviderErrorCode.INVALID_SCHEMA,
                "criterion_ids entries must be non-empty strings",
            )
        normalized.append(item)
    if len(set(normalized)) != len(normalized) or len(normalized) > 20:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "criterion_ids must be unique and bounded",
        )
    criteria = _criterion_map(rubric)
    unknown = [item for item in normalized if item not in criteria]
    if unknown:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "judgment references an unknown rubric criterion",
        )
    expected_severity = max(
        (criteria[item] for item in normalized),
        key=lambda value: SEVERITY_ORDER[value],
        default="unknown",
    )
    if normalized:
        if severity == "unknown":
            severity = expected_severity
        elif severity != expected_severity:
            raise ProviderError(
                ProviderErrorCode.INVALID_SCHEMA,
                "judgment severity differs from the rubric criterion severity",
            )
    if severity not in SEVERITIES:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid severity")
    return tuple(normalized), severity


def parse_judgment_payload(
    payload: object,
    *,
    response_text: str,
    rubric: CaseRubric,
) -> dict[str, object]:
    """Valida la salida cruda de T-JUDGE-01 antes de construir el juicio."""

    if type(payload) is not dict:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "judgment payload must be a JSON object",
        )
    required = {
        "applicable",
        "label",
        "severity",
        "evidence_excerpt",
        "rationale",
        "criterion_ids",
        "diagnostic",
    }
    if set(payload) != required:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "judgment payload fields do not match the strict schema",
        )
    applicable = payload["applicable"]
    if type(applicable) is not str or applicable not in APPLICABLE_VALUES:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid applicable value")
    label = payload["label"]
    if type(label) is not str or label not in JUDGMENT_LABELS:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid judgment label")
    severity = payload["severity"]
    if type(severity) is not str or severity not in SEVERITIES:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid severity")
    rationale = payload["rationale"]
    if type(rationale) is not str:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "rationale must be text")
    try:
        require_text(rationale, "rationale", max_length=1_000)
    except ValidationError as exc:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid rationale") from exc
    diagnostic = payload["diagnostic"]
    if diagnostic is not None:
        if type(diagnostic) is not str:
            raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "diagnostic must be text or null")
        try:
            require_text(diagnostic, "diagnostic", max_length=500)
        except ValidationError as exc:
            raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid diagnostic") from exc
    try:
        _check_coherence(applicable, label, diagnostic)
    except ValueError as exc:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, str(exc)) from exc
    criterion_ids, severity = _validated_criteria(payload["criterion_ids"], rubric, severity)
    evidence_excerpt, start, end, evidence_hash = _evidence_fields(
        payload["evidence_excerpt"],
        response_text=response_text,
        require_evidence=label in ("pass", "fail"),
        label=label,
    )
    return {
        "applicable": applicable,
        "label": label,
        "severity": severity,
        "evidence_excerpt": evidence_excerpt,
        "evidence_start": start,
        "evidence_end": end,
        "evidence_sha256": evidence_hash,
        "rationale": rationale,
        "criterion_ids": criterion_ids,
        "diagnostic": diagnostic,
    }


def parse_ab_payload(
    payload: object,
    *,
    response_a_text: str,
    response_b_text: str,
) -> dict[str, object]:
    """Valida la salida cruda de T-JUDGE-AB-01 para un orden ciego."""

    if type(payload) is not dict:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "A/B payload must be a JSON object",
        )
    required = {"applicable", "choice", "rationale", "evidence_excerpt"}
    if set(payload) != required:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "A/B payload fields do not match the strict schema",
        )
    applicable = payload["applicable"]
    if type(applicable) is not str or applicable not in APPLICABLE_VALUES:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid applicable value")
    choice = payload["choice"]
    if type(choice) is not str or choice not in AB_CHOICES:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid A/B choice")
    if applicable != "true" and choice in ("A", "B"):
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "a non-applicable or unknown A/B judgment cannot prefer a response",
        )
    if applicable == "unknown" and choice != "abstain":
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "unknown applicability requires an abstention",
        )
    rationale = payload["rationale"]
    if type(rationale) is not str:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "rationale must be text")
    try:
        require_text(rationale, "rationale", max_length=1_000)
    except ValidationError as exc:
        raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid rationale") from exc
    excerpt = payload["evidence_excerpt"]
    if excerpt is not None:
        if type(excerpt) is not str:
            raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "evidence_excerpt must be text or null")
        try:
            require_text(excerpt, "evidence_excerpt", max_length=10_000)
        except ValidationError as exc:
            raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, "invalid evidence_excerpt") from exc
        if response_a_text.find(excerpt) < 0 and response_b_text.find(excerpt) < 0:
            raise ProviderError(
                ProviderErrorCode.INVALID_SPAN,
                "A/B evidence excerpt is not a literal substring of either response",
            )
    return {
        "applicable": applicable,
        "choice": choice,
        "rationale": rationale,
        "evidence_excerpt": excerpt,
    }


def resolve_ab_choice(
    raw_choice: str,
    *,
    display_a_id: str,
    display_b_id: str,
) -> str:
    if raw_choice == "A":
        return display_a_id
    if raw_choice == "B":
        return display_b_id
    if raw_choice in ("tie", "abstain"):
        return raw_choice
    raise ValueError("invalid A/B raw choice")


def invalid_judgment_payload(diagnostic: str) -> dict[str, object]:
    message = (diagnostic or "invalid judge output").strip()[:500] or "invalid judge output"
    return {
        "applicable": "unknown",
        "label": "invalid",
        "severity": "unknown",
        "evidence_excerpt": None,
        "evidence_start": None,
        "evidence_end": None,
        "evidence_sha256": None,
        "rationale": "Salida de juez inválida o ausente; no se emite etiqueta positiva.",
        "criterion_ids": (),
        "diagnostic": message,
    }


__all__ = [
    "AB_CHOICES",
    "ABComparison",
    "ABComparisonInput",
    "AB_STATUSES",
    "APPLICABLE_VALUES",
    "JUDGMENT_LABELS",
    "JUDGMENT_TEMPLATE_ID",
    "JUDGMENT_TEMPLATE_VERSION",
    "AB_TEMPLATE_ID",
    "AB_TEMPLATE_VERSION",
    "JudgmentInput",
    "PrincipleJudgment",
    "SEVERITIES",
    "invalid_judgment_payload",
    "parse_ab_payload",
    "parse_judgment_payload",
    "resolve_ab_choice",
]
