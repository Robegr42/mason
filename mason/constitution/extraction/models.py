"""Contratos inmutables de verificación de evidencia y vacíos (CAI-06)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from mason.contracts.canonical import canonical_sha256

from ..core.fields import (
    require_bool,
    require_hash,
    require_id,
    require_optional_hash,
    require_optional_id,
    require_optional_text,
    require_optional_token,
    require_schema_version,
    require_text,
    require_timestamp,
    require_token,
    require_tuple,
    require_unique,
    require_version,
)


class AssessmentVerdict(str, Enum):
    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    CONTRADICTORY = "contradictory"
    INSUFFICIENT = "insufficient"
    REQUIRES_CONTEXT = "requires_context"


class AssessmentMethod(str, Enum):
    DETERMINISTIC = "deterministic"
    SEMANTIC = "semantic"
    COMBINED = "combined"


class CheckOutcome(str, Enum):
    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    CONTRADICTORY = "contradictory"
    OMITTED = "omitted"
    INSUFFICIENT = "insufficient"
    NOT_APPLICABLE = "not_applicable"


class GapCoverage(str, Enum):
    KNOWN = "known"
    PARTIAL = "partial"
    UNKNOWN = "unknown"


def _fields(value: object, expected: frozenset[str], label: str) -> dict[str, object]:
    if type(value) is not dict or set(value) != expected:
        raise ValueError(f"invalid {label} fields")
    return value


def _enum(value: object, cls: type[Enum], label: str):
    if type(value) is not str:
        raise ValueError(f"invalid {label}")
    try:
        return cls(value)
    except ValueError as exc:
        raise ValueError(f"invalid {label}") from exc


@dataclass(frozen=True, kw_only=True, slots=True)
class CheckResults:
    modality: CheckOutcome
    scope: CheckOutcome
    conditions: CheckOutcome
    exceptions: CheckOutcome

    def __post_init__(self) -> None:
        for name in ("modality", "scope", "conditions", "exceptions"):
            if not isinstance(getattr(self, name), CheckOutcome):
                raise ValueError(f"{name} must be CheckOutcome")

    def to_dict(self) -> dict[str, object]:
        return {
            "modality": self.modality.value,
            "scope": self.scope.value,
            "conditions": self.conditions.value,
            "exceptions": self.exceptions.value,
        }

    @classmethod
    def from_dict(cls, value: object) -> CheckResults:
        data = _fields(
            value,
            frozenset({"modality", "scope", "conditions", "exceptions"}),
            "check results",
        )
        return cls(
            modality=_enum(data["modality"], CheckOutcome, "modality check"),
            scope=_enum(data["scope"], CheckOutcome, "scope check"),
            conditions=_enum(data["conditions"], CheckOutcome, "conditions check"),
            exceptions=_enum(data["exceptions"], CheckOutcome, "exceptions check"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class SpanReference:
    span_id: str
    span_digest_sha256: str
    source_id: str
    source_revision: str
    document_id: str
    revision_id: str
    revision_digest_sha256: str

    def __post_init__(self) -> None:
        for name in (
            "span_id", "source_id", "source_revision",
            "document_id", "revision_id",
        ):
            require_id(getattr(self, name), name)
        require_hash(self.span_digest_sha256, "span_digest_sha256")
        require_hash(self.revision_digest_sha256, "revision_digest_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "span_id": self.span_id,
            "span_digest_sha256": self.span_digest_sha256,
            "source_id": self.source_id,
            "source_revision": self.source_revision,
            "document_id": self.document_id,
            "revision_id": self.revision_id,
            "revision_digest_sha256": self.revision_digest_sha256,
        }

    @classmethod
    def from_dict(cls, value: object) -> SpanReference:
        data = _fields(
            value,
            frozenset({
                "span_id", "span_digest_sha256", "source_id",
                "source_revision", "document_id", "revision_id",
                "revision_digest_sha256",
            }),
            "span reference",
        )
        return cls(**data)  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class EvidenceAssessment:
    assessment_id: str
    project_id: str
    run_id: str
    candidate_id: str
    candidate_digest_sha256: str
    spans: tuple[SpanReference, ...]
    verdict: AssessmentVerdict
    method: AssessmentMethod
    checks: CheckResults
    reason: str
    uncertainty: str
    template_id: str | None = None
    template_version: str | None = None
    template_sha256: str | None = None
    provider_id: str | None = None
    model_id: str | None = None
    model_revision: str | None = None
    provider_run_id: str | None = None
    shares_extractor_provider_model: bool | None = None
    created_at: str
    schema_version: str = "1.0"

    RECORD_TYPE: ClassVar[str] = "evidence_assessment"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("assessment_id", "project_id", "run_id", "candidate_id"):
            require_id(getattr(self, name), name)
        require_hash(self.candidate_digest_sha256, "candidate_digest_sha256")
        spans = require_tuple(self.spans, "spans")
        if not spans or any(not isinstance(item, SpanReference) for item in spans):
            raise ValueError("assessment requires verified span references")
        require_unique(tuple(item.span_id for item in spans), "span_id")
        if not isinstance(self.verdict, AssessmentVerdict):
            raise ValueError("invalid verdict")
        if not isinstance(self.method, AssessmentMethod):
            raise ValueError("invalid assessment method")
        if not isinstance(self.checks, CheckResults):
            raise ValueError("invalid checks")
        require_text(self.reason, "reason", max_length=2_000)
        require_text(self.uncertainty, "uncertainty", max_length=2_000)
        require_timestamp(self.created_at, "created_at")

        template_id = require_optional_token(self.template_id, "template_id")
        template_version = None if self.template_version is None else require_version(
            self.template_version, "template_version"
        )
        template_sha = require_optional_hash(self.template_sha256, "template_sha256")
        provider_id = require_optional_token(self.provider_id, "provider_id")
        model_id = require_optional_token(self.model_id, "model_id")
        model_revision = require_optional_token(self.model_revision, "model_revision")
        provider_run_id = require_optional_id(self.provider_run_id, "provider_run_id")
        if self.shares_extractor_provider_model is not None:
            require_bool(
                self.shares_extractor_provider_model,
                "shares_extractor_provider_model",
            )

        semantic_fields = (
            template_id, template_version, template_sha, provider_id,
            model_id, model_revision, provider_run_id,
            self.shares_extractor_provider_model,
        )
        if self.method is AssessmentMethod.DETERMINISTIC:
            if any(item is not None for item in semantic_fields):
                raise ValueError("deterministic assessment cannot carry semantic provenance")
        elif any(
            item is None
            for item in (
                template_id, template_version, template_sha, provider_id,
                model_id, provider_run_id,
            )
        ):
            raise ValueError("semantic assessment requires template, provider, run and independence")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "assessment_id": self.assessment_id,
            "project_id": self.project_id,
            "run_id": self.run_id,
            "candidate_id": self.candidate_id,
            "candidate_digest_sha256": self.candidate_digest_sha256,
            "spans": [item.to_dict() for item in self.spans],
            "verdict": self.verdict.value,
            "method": self.method.value,
            "checks": self.checks.to_dict(),
            "reason": self.reason,
            "uncertainty": self.uncertainty,
            "template_id": self.template_id,
            "template_version": self.template_version,
            "template_sha256": self.template_sha256,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "model_revision": self.model_revision,
            "provider_run_id": self.provider_run_id,
            "shares_extractor_provider_model": self.shares_extractor_provider_model,
            "created_at": self.created_at,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, value: object) -> EvidenceAssessment:
        data = _fields(
            value,
            frozenset({
                "record_type", "schema_version", "assessment_id", "project_id",
                "run_id", "candidate_id", "candidate_digest_sha256", "spans",
                "verdict", "method", "checks", "reason", "uncertainty",
                "template_id", "template_version", "template_sha256",
                "provider_id", "model_id", "model_revision", "provider_run_id",
                "shares_extractor_provider_model", "created_at",
            }),
            "evidence assessment",
        )
        if data["record_type"] != cls.RECORD_TYPE or type(data["spans"]) is not list:
            raise ValueError("invalid evidence assessment record")
        independence = data["shares_extractor_provider_model"]
        if independence is not None and type(independence) is not bool:
            raise ValueError("invalid independence flag")
        return cls(
            schema_version=data["schema_version"],  # type: ignore[arg-type]
            assessment_id=data["assessment_id"],  # type: ignore[arg-type]
            project_id=data["project_id"],  # type: ignore[arg-type]
            run_id=data["run_id"],  # type: ignore[arg-type]
            candidate_id=data["candidate_id"],  # type: ignore[arg-type]
            candidate_digest_sha256=data["candidate_digest_sha256"],  # type: ignore[arg-type]
            spans=tuple(SpanReference.from_dict(item) for item in data["spans"]),
            verdict=_enum(data["verdict"], AssessmentVerdict, "verdict"),
            method=_enum(data["method"], AssessmentMethod, "method"),
            checks=CheckResults.from_dict(data["checks"]),
            reason=data["reason"],  # type: ignore[arg-type]
            uncertainty=data["uncertainty"],  # type: ignore[arg-type]
            template_id=data["template_id"],  # type: ignore[arg-type]
            template_version=data["template_version"],  # type: ignore[arg-type]
            template_sha256=data["template_sha256"],  # type: ignore[arg-type]
            provider_id=data["provider_id"],  # type: ignore[arg-type]
            model_id=data["model_id"],  # type: ignore[arg-type]
            model_revision=data["model_revision"],  # type: ignore[arg-type]
            provider_run_id=data["provider_run_id"],  # type: ignore[arg-type]
            shares_extractor_provider_model=independence,
            created_at=data["created_at"],  # type: ignore[arg-type]
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class GapSource:
    source_id: str
    source_revision: str
    source_digest_sha256: str
    document_id: str
    revision_id: str
    revision_digest_sha256: str
    coverage: GapCoverage

    def __post_init__(self) -> None:
        for name in ("source_id", "source_revision", "document_id", "revision_id"):
            require_id(getattr(self, name), name)
        require_hash(self.source_digest_sha256, "source_digest_sha256")
        require_hash(self.revision_digest_sha256, "revision_digest_sha256")
        if not isinstance(self.coverage, GapCoverage):
            raise ValueError("invalid source coverage")

    def to_dict(self) -> dict[str, object]:
        return {
            "source_id": self.source_id,
            "source_revision": self.source_revision,
            "source_digest_sha256": self.source_digest_sha256,
            "document_id": self.document_id,
            "revision_id": self.revision_id,
            "revision_digest_sha256": self.revision_digest_sha256,
            "coverage": self.coverage.value,
        }

    @classmethod
    def from_dict(cls, value: object) -> GapSource:
        data = _fields(
            value,
            frozenset({
                "source_id", "source_revision", "source_digest_sha256",
                "document_id", "revision_id", "revision_digest_sha256",
                "coverage",
            }),
            "gap source",
        )
        return cls(
            source_id=data["source_id"],  # type: ignore[arg-type]
            source_revision=data["source_revision"],  # type: ignore[arg-type]
            source_digest_sha256=data["source_digest_sha256"],  # type: ignore[arg-type]
            document_id=data["document_id"],  # type: ignore[arg-type]
            revision_id=data["revision_id"],  # type: ignore[arg-type]
            revision_digest_sha256=data["revision_digest_sha256"],  # type: ignore[arg-type]
            coverage=_enum(data["coverage"], GapCoverage, "source coverage"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class GapSuggestion:
    gap_id: str
    project_id: str
    run_id: str
    topic: str
    scope: str
    question: str
    coverage: GapCoverage
    reason: str
    inspected_sources: tuple[GapSource, ...]
    matrix_version: str
    created_at: str
    schema_version: str = "1.0"

    RECORD_TYPE: ClassVar[str] = "gap_suggestion"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        for name in ("gap_id", "project_id", "run_id"):
            require_id(getattr(self, name), name)
        require_token(self.topic, "topic")
        require_text(self.scope, "scope", max_length=500)
        require_text(self.question, "question", max_length=1_000)
        require_text(self.reason, "reason", max_length=500)
        if not isinstance(self.coverage, GapCoverage):
            raise ValueError("invalid gap coverage")
        require_version(self.matrix_version, "matrix_version")
        require_timestamp(self.created_at, "created_at")
        sources = require_tuple(self.inspected_sources, "inspected_sources")
        if any(not isinstance(item, GapSource) for item in sources):
            raise ValueError("invalid inspected source")
        require_unique(
            tuple((item.source_id, item.source_revision) for item in sources),
            "inspected_sources",
        )
        if not sources:
            expected = GapCoverage.UNKNOWN
            require_text(self.reason, "reason")
        elif any(item.coverage is GapCoverage.UNKNOWN for item in sources):
            expected = GapCoverage.UNKNOWN
        elif any(item.coverage is GapCoverage.PARTIAL for item in sources):
            expected = GapCoverage.PARTIAL
        else:
            expected = GapCoverage.KNOWN
        if self.coverage is GapCoverage.KNOWN and expected is not GapCoverage.KNOWN:
            raise ValueError("gap cannot claim known coverage")
        if self.coverage is GapCoverage.PARTIAL and expected is GapCoverage.UNKNOWN:
            raise ValueError("gap with unknown sources cannot claim partial coverage")
        if not sources and self.coverage is not GapCoverage.UNKNOWN:
            raise ValueError("gap without inspected sources must be unknown")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "gap_id": self.gap_id,
            "project_id": self.project_id,
            "run_id": self.run_id,
            "topic": self.topic,
            "scope": self.scope,
            "question": self.question,
            "coverage": self.coverage.value,
            "reason": self.reason,
            "inspected_sources": [item.to_dict() for item in self.inspected_sources],
            "matrix_version": self.matrix_version,
            "created_at": self.created_at,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, value: object) -> GapSuggestion:
        data = _fields(
            value,
            frozenset({
                "record_type", "schema_version", "gap_id", "project_id",
                "run_id", "topic", "scope", "question", "coverage", "reason",
                "inspected_sources", "matrix_version", "created_at",
            }),
            "gap suggestion",
        )
        if data["record_type"] != cls.RECORD_TYPE or type(data["inspected_sources"]) is not list:
            raise ValueError("invalid gap suggestion record")
        return cls(
            schema_version=data["schema_version"],  # type: ignore[arg-type]
            gap_id=data["gap_id"],  # type: ignore[arg-type]
            project_id=data["project_id"],  # type: ignore[arg-type]
            run_id=data["run_id"],  # type: ignore[arg-type]
            topic=data["topic"],  # type: ignore[arg-type]
            scope=data["scope"],  # type: ignore[arg-type]
            question=data["question"],  # type: ignore[arg-type]
            coverage=_enum(data["coverage"], GapCoverage, "coverage"),
            reason=data["reason"],  # type: ignore[arg-type]
            inspected_sources=tuple(
                GapSource.from_dict(item) for item in data["inspected_sources"]
            ),
            matrix_version=data["matrix_version"],  # type: ignore[arg-type]
            created_at=data["created_at"],  # type: ignore[arg-type]
        )


def candidate_digest(candidate: object) -> str:
    return canonical_sha256(candidate.to_dict())  # type: ignore[attr-defined]


def span_reference(span: object, revision: object) -> SpanReference:
    return SpanReference(
        span_id=span.span_id,  # type: ignore[attr-defined]
        span_digest_sha256=canonical_sha256(span.to_dict()),  # type: ignore[attr-defined]
        source_id=span.source_id,  # type: ignore[attr-defined]
        source_revision=span.source_revision,  # type: ignore[attr-defined]
        document_id=span.document_id,  # type: ignore[attr-defined]
        revision_id=span.revision_id,  # type: ignore[attr-defined]
        revision_digest_sha256=canonical_sha256(revision.to_dict()),  # type: ignore[attr-defined]
    )
