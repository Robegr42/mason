"""Immutable, canonical artifacts for conservative candidate normalization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from mason.contracts.canonical import canonical_sha256

from ..core.fields import require_hash, require_id, require_text, require_token
from ..core.models import CandidateStatus, ContentType, Modality, OriginKind


def _record(value: object, record_type: str, fields: set[str]) -> dict[str, object]:
    if type(value) is not dict or set(value) != fields | {"record_type", "schema_version"}:
        raise ValueError(f"invalid {record_type} fields")
    if value["record_type"] != record_type or value["schema_version"] != "1.0":
        raise ValueError(f"unsupported {record_type} record")
    return value


def _text_tuple(value: object, name: str) -> tuple[str, ...]:
    if type(value) is not list:
        raise ValueError(f"{name} must be an array")
    result = tuple(value)
    for item in result:
        require_text(item, name)
    return result


def _id_tuple(value: object, name: str) -> tuple[str, ...]:
    if type(value) is not list:
        raise ValueError(f"{name} must be an array")
    result = tuple(value)
    for item in result:
        require_id(item, name)
    if len(result) != len(set(result)):
        raise ValueError(f"duplicate {name}")
    return result


@dataclass(frozen=True, kw_only=True, slots=True)
class SourceRef:
    span_id: str
    span_digest_sha256: str
    source_id: str
    source_revision: str
    source_digest_sha256: str
    document_id: str
    revision_id: str
    revision_digest_sha256: str
    schema_version: str = "1.0"

    RECORD_TYPE: ClassVar[str] = "normalization_source_ref"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ValueError("unsupported source ref version")
        for name in ("span_id", "source_id", "source_revision", "document_id", "revision_id"):
            require_id(getattr(self, name), name)
        for name in ("span_digest_sha256", "source_digest_sha256", "revision_digest_sha256"):
            require_hash(getattr(self, name), name)

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                **{name: getattr(self, name) for name in (
                    "span_id", "span_digest_sha256", "source_id", "source_revision",
                    "source_digest_sha256", "document_id", "revision_id", "revision_digest_sha256")}}

    @classmethod
    def from_dict(cls, value: object) -> SourceRef:
        names = {"span_id", "span_digest_sha256", "source_id", "source_revision",
                 "source_digest_sha256", "document_id", "revision_id", "revision_digest_sha256"}
        data = _record(value, cls.RECORD_TYPE, names)
        return cls(**{name: data[name] for name in names})  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class AssessmentRef:
    assessment_id: str
    digest_sha256: str
    verdict: str
    schema_version: str = "1.0"

    RECORD_TYPE: ClassVar[str] = "normalization_assessment_ref"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ValueError("unsupported assessment ref version")
        require_id(self.assessment_id, "assessment_id")
        require_hash(self.digest_sha256, "digest_sha256")
        if self.verdict not in {"supported", "partially_supported", "contradictory", "insufficient", "requires_context"}:
            raise ValueError("invalid assessment verdict")

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "assessment_id": self.assessment_id, "digest_sha256": self.digest_sha256,
                "verdict": self.verdict}

    @classmethod
    def from_dict(cls, value: object) -> AssessmentRef:
        data = _record(value, cls.RECORD_TYPE, {"assessment_id", "digest_sha256", "verdict"})
        return cls(assessment_id=data["assessment_id"], digest_sha256=data["digest_sha256"],
                   verdict=data["verdict"])  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class CandidateView:
    candidate_id: str
    candidate_digest_sha256: str
    original_statement: str
    search_statement: str
    language: str
    algorithm_version: str
    fingerprint_sha256: str
    content_type: str | None
    modality: str | None
    scope: str | None
    conditions: tuple[str, ...]
    exceptions: tuple[str, ...]
    doubts: tuple[str, ...]
    origin_kind: str
    candidate_status: str
    rationale: str | None
    sources: tuple[SourceRef, ...]
    assessments: tuple[AssessmentRef, ...]
    schema_version: str = "1.0"

    RECORD_TYPE: ClassVar[str] = "normalized_candidate_view"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ValueError("unsupported view version")
        require_id(self.candidate_id, "candidate_id")
        for name in ("candidate_digest_sha256", "fingerprint_sha256"):
            require_hash(getattr(self, name), name)
        require_text(self.original_statement, "original_statement")
        require_text(self.search_statement, "search_statement")
        require_token(self.language, "language")
        require_token(self.algorithm_version, "algorithm_version")
        require_token(self.origin_kind, "origin_kind")
        if self.origin_kind not in {item.value for item in OriginKind}:
            raise ValueError("invalid origin kind")
        if self.candidate_status not in {item.value for item in CandidateStatus}:
            raise ValueError("invalid candidate status")
        if self.content_type is not None and self.content_type not in {item.value for item in ContentType}:
            raise ValueError("invalid content type")
        if self.modality is not None and self.modality not in {item.value for item in Modality}:
            raise ValueError("invalid modality")
        for name in ("content_type", "modality", "scope"):
            value = getattr(self, name)
            if value is not None:
                require_text(value, name)
        if self.rationale is not None:
            require_text(self.rationale, "rationale")
        for name in ("conditions", "exceptions", "doubts"):
            values = getattr(self, name)
            if type(values) is not tuple:
                raise ValueError(f"{name} must be a tuple")
            for item in values:
                require_text(item, name)
        if type(self.sources) is not tuple or any(not isinstance(x, SourceRef) for x in self.sources):
            raise ValueError("invalid source refs")
        if len({x.span_id for x in self.sources}) != len(self.sources):
            raise ValueError("duplicate source ref")
        if type(self.assessments) is not tuple or any(not isinstance(x, AssessmentRef) for x in self.assessments):
            raise ValueError("invalid assessment refs")
        if len({x.assessment_id for x in self.assessments}) != len(self.assessments):
            raise ValueError("duplicate assessment ref")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
            "candidate_id": self.candidate_id, "candidate_digest_sha256": self.candidate_digest_sha256,
            "original_statement": self.original_statement, "search_statement": self.search_statement,
            "language": self.language, "algorithm_version": self.algorithm_version,
            "fingerprint_sha256": self.fingerprint_sha256, "content_type": self.content_type,
            "modality": self.modality, "scope": self.scope, "conditions": list(self.conditions),
            "exceptions": list(self.exceptions), "doubts": list(self.doubts),
            "origin_kind": self.origin_kind, "candidate_status": self.candidate_status,
            "rationale": self.rationale, "sources": [x.to_dict() for x in self.sources],
            "assessments": [x.to_dict() for x in self.assessments],
        }

    @classmethod
    def from_dict(cls, value: object) -> CandidateView:
        names = {"candidate_id", "candidate_digest_sha256", "original_statement", "search_statement",
                 "language", "algorithm_version", "fingerprint_sha256", "content_type", "modality",
                 "scope", "conditions", "exceptions", "doubts", "origin_kind", "candidate_status",
                 "rationale", "sources", "assessments"}
        data = _record(value, cls.RECORD_TYPE, names)
        if type(data["sources"]) is not list or type(data["assessments"]) is not list:
            raise ValueError("view references must be arrays")
        return cls(
            candidate_id=data["candidate_id"], candidate_digest_sha256=data["candidate_digest_sha256"],
            original_statement=data["original_statement"], search_statement=data["search_statement"],
            language=data["language"], algorithm_version=data["algorithm_version"],
            fingerprint_sha256=data["fingerprint_sha256"], content_type=data["content_type"],
            modality=data["modality"], scope=data["scope"],
            conditions=_text_tuple(data["conditions"], "conditions"),
            exceptions=_text_tuple(data["exceptions"], "exceptions"),
            doubts=_text_tuple(data["doubts"], "doubts"), origin_kind=data["origin_kind"],
            candidate_status=data["candidate_status"], rationale=data["rationale"],
            sources=tuple(SourceRef.from_dict(x) for x in data["sources"]),
            assessments=tuple(AssessmentRef.from_dict(x) for x in data["assessments"]),
        )  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class PairSuggestion:
    pair_id: str
    left_candidate_id: str
    right_candidate_id: str
    score_basis_points: int
    classification: str
    reasons: tuple[str, ...]
    status: str = "review_required"
    schema_version: str = "1.0"

    RECORD_TYPE: ClassVar[str] = "pair_match_suggestion"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or self.status != "review_required":
            raise ValueError("pair suggestions require review")
        require_id(self.pair_id, "pair_id")
        require_id(self.left_candidate_id, "left_candidate_id")
        require_id(self.right_candidate_id, "right_candidate_id")
        if self.left_candidate_id >= self.right_candidate_id:
            raise ValueError("pair IDs must be distinct and ordered")
        if type(self.score_basis_points) is not int or not 0 <= self.score_basis_points <= 10_000:
            raise ValueError("invalid pair score")
        if self.classification not in {"overlaps", "uncertain"}:
            raise ValueError("lexical comparison cannot decide equivalence")
        if type(self.reasons) is not tuple or not self.reasons:
            raise ValueError("pair must explain its review status")
        for reason in self.reasons:
            require_token(reason, "reason")

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "pair_id": self.pair_id, "left_candidate_id": self.left_candidate_id,
                "right_candidate_id": self.right_candidate_id,
                "score_basis_points": self.score_basis_points,
                "classification": self.classification, "reasons": list(self.reasons),
                "status": self.status}

    @classmethod
    def from_dict(cls, value: object) -> PairSuggestion:
        names = {"pair_id", "left_candidate_id", "right_candidate_id", "score_basis_points",
                 "classification", "reasons", "status"}
        data = _record(value, cls.RECORD_TYPE, names)
        return cls(pair_id=data["pair_id"], left_candidate_id=data["left_candidate_id"],
                   right_candidate_id=data["right_candidate_id"], score_basis_points=data["score_basis_points"],
                   classification=data["classification"], reasons=_text_tuple(data["reasons"], "reasons"),
                   status=data["status"])  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class DuplicateCluster:
    cluster_id: str
    fingerprint_sha256: str
    member_ids: tuple[str, ...]
    member_digests: tuple[str, ...]
    sources: tuple[SourceRef, ...]
    assessments: tuple[AssessmentRef, ...]
    status: str = "review_required"
    schema_version: str = "1.0"

    RECORD_TYPE: ClassVar[str] = "duplicate_cluster"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or self.status != "review_required":
            raise ValueError("cluster requires review")
        require_id(self.cluster_id, "cluster_id")
        require_hash(self.fingerprint_sha256, "fingerprint_sha256")
        if type(self.member_ids) is not tuple or len(self.member_ids) < 2 or tuple(sorted(set(self.member_ids))) != self.member_ids:
            raise ValueError("cluster requires ordered distinct members")
        if type(self.member_digests) is not tuple or len(self.member_digests) != len(self.member_ids):
            raise ValueError("cluster member digests differ")
        for member_id, digest in zip(self.member_ids, self.member_digests):
            require_id(member_id, "member_id")
            require_hash(digest, "member_digest")
        if type(self.sources) is not tuple or any(not isinstance(x, SourceRef) for x in self.sources):
            raise ValueError("invalid cluster source refs")
        if type(self.assessments) is not tuple or any(not isinstance(x, AssessmentRef) for x in self.assessments):
            raise ValueError("invalid cluster assessment refs")

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "cluster_id": self.cluster_id, "fingerprint_sha256": self.fingerprint_sha256,
                "member_ids": list(self.member_ids), "member_digests": list(self.member_digests),
                "sources": [x.to_dict() for x in self.sources],
                "assessments": [x.to_dict() for x in self.assessments], "status": self.status}

    @classmethod
    def from_dict(cls, value: object) -> DuplicateCluster:
        names = {"cluster_id", "fingerprint_sha256", "member_ids", "member_digests",
                 "sources", "assessments", "status"}
        data = _record(value, cls.RECORD_TYPE, names)
        if type(data["sources"]) is not list or type(data["assessments"]) is not list or type(data["member_digests"]) is not list:
            raise ValueError("invalid cluster arrays")
        return cls(cluster_id=data["cluster_id"], fingerprint_sha256=data["fingerprint_sha256"],
                   member_ids=_id_tuple(data["member_ids"], "member_ids"),
                   member_digests=tuple(data["member_digests"]),
                   sources=tuple(SourceRef.from_dict(x) for x in data["sources"]),
                   assessments=tuple(AssessmentRef.from_dict(x) for x in data["assessments"]),
                   status=data["status"])  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class AtomizationSuggestion:
    suggestion_id: str
    candidate_id: str
    candidate_digest_sha256: str
    operator: str
    parts: tuple[str, str]
    conditions: tuple[str, ...]
    exceptions: tuple[str, ...]
    status: str = "review_required"
    schema_version: str = "1.0"

    RECORD_TYPE: ClassVar[str] = "atomization_suggestion"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or self.status != "review_required":
            raise ValueError("atomization requires review")
        require_id(self.suggestion_id, "suggestion_id")
        require_id(self.candidate_id, "candidate_id")
        require_hash(self.candidate_digest_sha256, "candidate_digest_sha256")
        if self.operator not in {"and", "or"} or type(self.parts) is not tuple or len(self.parts) != 2:
            raise ValueError("unsupported atomization")
        for part in self.parts:
            require_text(part, "part")
        for name in ("conditions", "exceptions"):
            values = getattr(self, name)
            if type(values) is not tuple:
                raise ValueError(f"{name} must be a tuple")
            for item in values:
                require_text(item, name)

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "suggestion_id": self.suggestion_id, "candidate_id": self.candidate_id,
                "candidate_digest_sha256": self.candidate_digest_sha256,
                "operator": self.operator, "parts": list(self.parts),
                "conditions": list(self.conditions), "exceptions": list(self.exceptions),
                "status": self.status}

    @classmethod
    def from_dict(cls, value: object) -> AtomizationSuggestion:
        names = {"suggestion_id", "candidate_id", "candidate_digest_sha256", "operator",
                 "parts", "conditions", "exceptions", "status"}
        data = _record(value, cls.RECORD_TYPE, names)
        parts = _text_tuple(data["parts"], "parts")
        return cls(suggestion_id=data["suggestion_id"], candidate_id=data["candidate_id"],
                   candidate_digest_sha256=data["candidate_digest_sha256"], operator=data["operator"],
                   parts=parts, conditions=_text_tuple(data["conditions"], "conditions"),
                   exceptions=_text_tuple(data["exceptions"], "exceptions"),
                   status=data["status"])  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class NormalizationRun:
    run_id: str
    project_id: str
    input_sha256: str
    config_sha256: str
    policy_sha256: str
    input_candidate_ids: tuple[str, ...]
    views: tuple[CandidateView, ...]
    pairs: tuple[PairSuggestion, ...]
    clusters: tuple[DuplicateCluster, ...]
    atomizations: tuple[AtomizationSuggestion, ...]
    examined_pairs: int
    schema_version: str = "1.0"

    RECORD_TYPE: ClassVar[str] = "normalization_run"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ValueError("unsupported normalization run version")
        require_id(self.run_id, "run_id")
        require_id(self.project_id, "project_id")
        for name in ("input_sha256", "config_sha256", "policy_sha256"):
            require_hash(getattr(self, name), name)
        if type(self.input_candidate_ids) is not tuple or tuple(sorted(set(self.input_candidate_ids))) != self.input_candidate_ids:
            raise ValueError("input candidate IDs must be ordered and unique")
        for item in self.input_candidate_ids:
            require_id(item, "input_candidate_id")
        for name, cls in (("views", CandidateView), ("pairs", PairSuggestion),
                          ("clusters", DuplicateCluster), ("atomizations", AtomizationSuggestion)):
            values = getattr(self, name)
            if type(values) is not tuple or any(not isinstance(x, cls) for x in values):
                raise ValueError(f"invalid {name}")
        views = {x.candidate_id: x for x in self.views}
        if len(views) != len(self.views) or tuple(sorted(views)) != self.input_candidate_ids:
            raise ValueError("normalization lost or duplicated candidates")
        if type(self.examined_pairs) is not int or not 0 <= self.examined_pairs <= self.possible_pairs:
            raise ValueError("invalid pair coverage")
        if len(self.pairs) > self.examined_pairs:
            raise ValueError("more pair suggestions than examined pairs")
        if len({x.pair_id for x in self.pairs}) != len(self.pairs) or len({x.cluster_id for x in self.clusters}) != len(self.clusters):
            raise ValueError("duplicate suggestion ID")
        if len({(x.left_candidate_id, x.right_candidate_id) for x in self.pairs}) != len(self.pairs):
            raise ValueError("duplicate candidate pair")
        if len({x.suggestion_id for x in self.atomizations}) != len(self.atomizations):
            raise ValueError("duplicate atomization ID")
        if any(x.left_candidate_id not in views or x.right_candidate_id not in views for x in self.pairs):
            raise ValueError("pair references unknown candidate")
        if any(views[x.left_candidate_id].fingerprint_sha256 == views[x.right_candidate_id].fingerprint_sha256 for x in self.pairs):
            raise ValueError("exact duplicates belong in clusters")
        seen_members: set[str] = set()
        for cluster in self.clusters:
            if any(member not in views or member in seen_members for member in cluster.member_ids):
                raise ValueError("cluster references unknown or repeated candidate")
            seen_members.update(cluster.member_ids)
            members = [views[member] for member in cluster.member_ids]
            if tuple(view.candidate_digest_sha256 for view in members) != cluster.member_digests:
                raise ValueError("cluster member digest mismatch")
            if any(view.fingerprint_sha256 != cluster.fingerprint_sha256 for view in members):
                raise ValueError("cluster fingerprint mismatch")
            sources = {ref.span_id: ref for view in members for ref in view.sources}
            assessments = {ref.assessment_id: ref for view in members for ref in view.assessments}
            if cluster.sources != tuple(sources[key] for key in sorted(sources)) or cluster.assessments != tuple(assessments[key] for key in sorted(assessments)):
                raise ValueError("cluster lineage lost a source or assessment")
        for suggestion in self.atomizations:
            view = views.get(suggestion.candidate_id)
            if view is None or view.candidate_digest_sha256 != suggestion.candidate_digest_sha256:
                raise ValueError("atomization references stale candidate")
            if view.conditions != suggestion.conditions or view.exceptions != suggestion.exceptions:
                raise ValueError("atomization dropped qualifiers")

    @property
    def possible_pairs(self) -> int:
        count = len(self.input_candidate_ids)
        return count * (count - 1) // 2

    @property
    def report(self) -> dict[str, object]:
        modalities: dict[str, int] = {}
        sources: dict[str, int] = {}
        for view in self.views:
            key = view.modality or "none"
            modalities[key] = modalities.get(key, 0) + 1
            for ref in view.sources:
                source_key = f"{ref.source_id}@{ref.source_revision}"
                sources[source_key] = sources.get(source_key, 0) + 1
        return {
            "candidate_count": len(self.views), "retained_candidate_ids": list(self.input_candidate_ids),
            "lost_member_count": 0, "possible_pairs": self.possible_pairs,
            "examined_pairs": self.examined_pairs, "filtered_pairs": self.possible_pairs - self.examined_pairs,
            "pair_suggestions": len(self.pairs), "exact_clusters": len(self.clusters),
            "atomization_suggestions": len(self.atomizations),
            "conditions_retained": sum(len(x.conditions) for x in self.views),
            "exceptions_retained": sum(len(x.exceptions) for x in self.views),
            "modalities": dict(sorted(modalities.items())), "sources": dict(sorted(sources.items())),
            "token_savings": None,
        }

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
            "run_id": self.run_id, "project_id": self.project_id,
            "input_sha256": self.input_sha256, "config_sha256": self.config_sha256,
            "policy_sha256": self.policy_sha256,
            "input_candidate_ids": list(self.input_candidate_ids),
            "views": [x.to_dict() for x in self.views], "pairs": [x.to_dict() for x in self.pairs],
            "clusters": [x.to_dict() for x in self.clusters],
            "atomizations": [x.to_dict() for x in self.atomizations],
            "examined_pairs": self.examined_pairs, "report": self.report,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, value: object) -> NormalizationRun:
        names = {"run_id", "project_id", "input_sha256", "config_sha256", "policy_sha256",
                 "input_candidate_ids", "views", "pairs", "clusters", "atomizations",
                 "examined_pairs", "report"}
        data = _record(value, cls.RECORD_TYPE, names)
        for name in ("views", "pairs", "clusters", "atomizations"):
            if type(data[name]) is not list:
                raise ValueError(f"{name} must be an array")
        result = cls(
            run_id=data["run_id"], project_id=data["project_id"],
            input_sha256=data["input_sha256"], config_sha256=data["config_sha256"],
            policy_sha256=data["policy_sha256"],
            input_candidate_ids=_id_tuple(data["input_candidate_ids"], "input_candidate_ids"),
            views=tuple(CandidateView.from_dict(x) for x in data["views"]),
            pairs=tuple(PairSuggestion.from_dict(x) for x in data["pairs"]),
            clusters=tuple(DuplicateCluster.from_dict(x) for x in data["clusters"]),
            atomizations=tuple(AtomizationSuggestion.from_dict(x) for x in data["atomizations"]),
            examined_pairs=data["examined_pairs"],
        )  # type: ignore[arg-type]
        expected_report = result.report
        report = data["report"]
        if (type(report) is not dict or set(report) != set(expected_report)
                or any(type(report[key]) is not type(expected_report[key]) for key in expected_report)
                or report != expected_report):
            raise ValueError("normalization report does not match its artifacts")
        return result
