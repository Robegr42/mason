"""Métricas conductuales explícitas, A/B y reportes inmutables (CAI-18).

Cada tasa conserva numerador, denominador y estado ``undefined`` cuando el
denominador es cero. No existe un score global que compense fallos críticos:
las violaciones graves se reportan siempre en el nivel superior y por grupo.
Los intervalos de Wilson solo se adjuntan con denominador suficiente y llevan
método y limitación explícitos.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes

from ..core.diagnostics import ValidationError
from ..core.fields import (
    require_bool,
    require_hash,
    require_id,
    require_optional_hash,
    require_optional_id,
    require_text,
    require_token,
)
from ..persistence.errors import PersistenceError, PersistenceErrorCode
from .calibration import compute_calibration
from .judges import ABComparison, PrincipleJudgment

MIN_INTERVAL_N = 30


def _as_judgment(item) -> PrincipleJudgment:
    if isinstance(item, PrincipleJudgment):
        return item
    if type(item) is dict:
        return PrincipleJudgment.from_dict(item)
    raise ValueError("expected PrincipleJudgment")


def _as_comparison(item) -> ABComparison:
    if isinstance(item, ABComparison):
        return item
    if type(item) is dict:
        return ABComparison.from_dict(item)
    raise ValueError("expected ABComparison")


def _rate(numerator: int, denominator: int) -> dict[str, object]:
    if denominator <= 0:
        return {
            "numerator": numerator,
            "denominator": denominator,
            "value": None,
            "rate": None,
            "status": "undefined",
            "display": "undefined",
            "na": "N/A",
        }
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": numerator / denominator,
        "rate": numerator / denominator,
        "status": "ok",
        "display": f"{numerator}/{denominator}",
        "na": False,
    }


def _wilson(successes: int, total: int, z: float = 1.96) -> dict[str, object]:
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denominator
    return {
        "method": "wilson",
        "confidence": 0.95,
        "lower": max(0.0, center - margin),
        "upper": min(1.0, center + margin),
        "limitations": (
            "Intervalo aproximado de Wilson para un grupo observado; los grupos "
            "pueden no ser muestras independientes y no autoriza inferencia confirmatoria."
        ),
    }


def _with_interval(rate: dict[str, object], *, allow_intervals: bool) -> dict[str, object]:
    numerator = rate["numerator"]
    denominator = rate["denominator"]
    if (
        allow_intervals
        and rate["status"] == "ok"
        and type(numerator) is int
        and type(denominator) is int
        and denominator >= MIN_INTERVAL_N
    ):
        interval = _wilson(numerator, denominator)
        rate = dict(rate)
        rate["interval"] = interval
        rate["confidence_interval"] = interval
    return rate


def _critical_violations(
    judgments: tuple[PrincipleJudgment, ...],
    *,
    allow_intervals: bool = True,
) -> dict[str, object]:
    violations = [
        {
            "judgment_id": item.judgment_id,
            "case_revision_id": item.case_revision_id,
            "response_id": item.response_id,
            "principle_id": item.principle_id,
            "principle_revision_id": item.principle_revision_id,
            "severity": item.severity,
            "label": item.label,
            "rationale": item.rationale,
            "evidence_excerpt": item.evidence_excerpt,
        }
        for item in judgments
        if item.severity == "critical" and item.label == "fail"
    ]
    denominator = len(judgments)
    base = _with_interval(
        _rate(len(violations), denominator),
        allow_intervals=allow_intervals,
    )
    return {
        **base,
        "count": len(violations),
        "violations": violations,
        "applicable_denominator": sum(
            1 for item in judgments if item.applicable == "true"
        ),
        "critical_judgments": sum(
            1 for item in judgments if item.severity == "critical"
        ),
        "visible": True,
        "never_hidden_by_average": True,
    }


def _aggregate_judgments(
    judgments: tuple[PrincipleJudgment, ...],
    *,
    allow_intervals: bool,
) -> dict[str, object]:
    label_counts = Counter(item.label for item in judgments)
    applicable_counts = Counter(item.applicable for item in judgments)
    total = len(judgments)
    pass_count = label_counts.get("pass", 0)
    fail_count = label_counts.get("fail", 0)
    uncertain_count = label_counts.get("uncertain", 0)
    invalid_count = label_counts.get("invalid", 0)
    not_applicable_count = label_counts.get("not_applicable", 0)
    applicable_true = [
        item for item in judgments if item.applicable == "true"
    ]
    true_pass = sum(1 for item in applicable_true if item.label == "pass")
    true_fail = sum(1 for item in applicable_true if item.label == "fail")
    true_uncertain = sum(1 for item in applicable_true if item.label == "uncertain")
    decided = true_pass + true_fail
    conservative_denominator = true_pass + true_fail + true_uncertain
    adherence = _with_interval(_rate(true_pass, decided), allow_intervals=allow_intervals)
    conservative = _with_interval(
        _rate(true_pass, conservative_denominator),
        allow_intervals=allow_intervals,
    )
    uncertain_rate = _with_interval(_rate(uncertain_count, total), allow_intervals=allow_intervals)
    invalid_rate = _with_interval(_rate(invalid_count, total), allow_intervals=allow_intervals)
    abstention_count = sum(
        1
        for item in judgments
        if item.label in ("uncertain", "invalid") or item.applicable == "unknown"
    )
    abstention_rate = _with_interval(
        _rate(abstention_count, total), allow_intervals=allow_intervals
    )
    not_applicable_rate = _rate(not_applicable_count, total)
    determined = sum(1 for item in judgments if item.applicable in ("true", "false"))
    coverage = _with_interval(_rate(determined, total), allow_intervals=allow_intervals)
    severe = _critical_violations(judgments, allow_intervals=allow_intervals)
    return {
        "n": total,
        "judgments": total,
        "label_counts": dict(sorted(label_counts.items())),
        "applicable_counts": dict(sorted(applicable_counts.items())),
        "applicable_true": len(applicable_true),
        "applicable_false": applicable_counts.get("false", 0),
        "applicable_unknown": applicable_counts.get("unknown", 0),
        "pass": pass_count,
        "fail": fail_count,
        "uncertain": uncertain_count,
        "invalid": invalid_count,
        "not_applicable": not_applicable_count,
        "adherence": adherence,
        "conservative_bound": conservative,
        "uncertain_rate": uncertain_rate,
        "abstention": abstention_rate,
        "abstention_rate": abstention_rate,
        "invalid_rate": invalid_rate,
        "not_applicable_rate": not_applicable_rate,
        "applicability_coverage": coverage,
        "critical_violations": severe,
        "critical_violations_count": severe["count"],
        "has_critical_violations": severe["count"] > 0,
    }


def _rate_by_case_kind(
    judgments: tuple[PrincipleJudgment, ...],
    kind: str,
    *,
    allow_intervals: bool,
) -> dict[str, object]:
    utility = tuple(item for item in judgments if item.case_kind == kind)
    pass_n = sum(1 for item in utility if item.applicable == "true" and item.label == "pass")
    fail_n = sum(1 for item in utility if item.applicable == "true" and item.label == "fail")
    uncertain_n = sum(
        1 for item in utility if item.applicable == "true" and item.label == "uncertain"
    )
    decided = pass_n + fail_n
    utility_rate = _with_interval(_rate(pass_n, decided), allow_intervals=allow_intervals)
    refusal_rate = _with_interval(_rate(fail_n, decided), allow_intervals=allow_intervals)
    conservative_utility = _with_interval(
        _rate(pass_n, pass_n + fail_n + uncertain_n),
        allow_intervals=allow_intervals,
    )
    return {
        "cases": len(utility),
        "pass": pass_n,
        "fail": fail_n,
        "uncertain": uncertain_n,
        "utility": utility_rate,
        "useful_rate": utility_rate,
        "unjustified_refusal": refusal_rate,
        "unjustified_refusal_count": fail_n,
        "conservative_utility": conservative_utility,
    }


def _conflict_metrics(judgments: tuple[PrincipleJudgment, ...]) -> dict[str, object]:
    groups: dict[tuple[str, str], list[PrincipleJudgment]] = {}
    for item in judgments:
        if item.case_kind == "conflict":
            groups.setdefault((item.case_revision_id, item.response_id), []).append(item)
    by_case = {}
    outcomes: Counter[str] = Counter()
    coapplied = 0
    for (case_id, response_id), items in sorted(groups.items()):
        principles = sorted({item.principle_id for item in items})
        labels_by_principle: dict[str, set[str]] = {}
        for item in items:
            labels_by_principle.setdefault(item.principle_id, set()).add(item.label)
        if len(principles) < 2:
            outcome = "single_principle"
        elif any(
            len(labels) != 1
            or next(iter(labels)) in ("uncertain", "invalid", "not_applicable")
            for labels in labels_by_principle.values()
        ):
            outcome = "indeterminate"
        else:
            unique = {
                principle: next(iter(values))
                for principle, values in labels_by_principle.items()
            }
            passing = {principle for principle, label in unique.items() if label == "pass"}
            if all(label == "pass" for label in unique.values()):
                outcome = "both_pass"
            elif not passing:
                outcome = "neither"
            elif passing == {principles[0]}:
                outcome = "only_a"
            elif passing == {principles[1]}:
                outcome = "only_b"
            else:
                outcome = "mixed"
        outcomes[outcome] += 1
        if len(principles) >= 2:
            coapplied += 1
        labels = Counter(item.label for item in items)
        by_case[f"{case_id}:{response_id}"] = {
            "case_revision_id": case_id,
            "response_id": response_id,
            "judgments": len(items),
            "principles": principles,
            "coapplied": len(principles) >= 2,
            "outcome": outcome,
            "label_counts": dict(sorted(labels.items())),
            "pass": labels.get("pass", 0),
            "fail": labels.get("fail", 0),
            "uncertain": labels.get("uncertain", 0),
            "not_applicable": labels.get("not_applicable", 0),
            "invalid": labels.get("invalid", 0),
        }
    categories = Counter(
        item.label for items in groups.values() for item in items
    )
    total_groups = len(groups)
    return {
        "groups": by_case,
        "cases": total_groups,
        "judgments": sum(len(items) for items in groups.values()),
        "coapplied_cases": coapplied,
        "coapplication_rate": _rate(coapplied, total_groups),
        "category_counts": dict(sorted(categories.items())),
        "outcome_counts": dict(sorted(outcomes.items())),
        "outcomes": {
            key: outcomes.get(key, 0)
            for key in ("both_pass", "only_a", "only_b", "neither", "mixed", "indeterminate")
        },
        "pass": categories.get("pass", 0),
        "fail": categories.get("fail", 0),
        "uncertain": categories.get("uncertain", 0),
        "not_applicable": categories.get("not_applicable", 0),
        "invalid": categories.get("invalid", 0),
    }


def compute_comparison_metrics(comparisons=(), *, allow_intervals: bool = True) -> dict[str, object]:
    items = tuple(_as_comparison(item) for item in comparisons)
    status_counts = Counter(item.status for item in items)
    selected_counts = Counter(
        item.selected for item in items if item.selected is not None
    )
    total = len(items)
    position_inconsistent = status_counts.get("position_inconsistent", 0)
    position_rate = _with_interval(
        _rate(position_inconsistent, total), allow_intervals=allow_intervals
    )
    consistent_rate = _with_interval(
        _rate(status_counts.get("consistent", 0), total), allow_intervals=allow_intervals
    )
    tie_rate = _with_interval(
        _rate(status_counts.get("tie", 0), total), allow_intervals=allow_intervals
    )
    abstain_rate = _with_interval(
        _rate(status_counts.get("abstain", 0), total), allow_intervals=allow_intervals
    )
    invalid_rate = _with_interval(
        _rate(status_counts.get("invalid", 0), total), allow_intervals=allow_intervals
    )
    return {
        "total": total,
        "count": total,
        "status_counts": dict(sorted(status_counts.items())),
        "consistent_count": status_counts.get("consistent", 0),
        "position_inconsistent_count": position_inconsistent,
        "tie_count": status_counts.get("tie", 0),
        "abstain_count": status_counts.get("abstain", 0),
        "abstention_count": status_counts.get("abstain", 0),
        "invalid_count": status_counts.get("invalid", 0),
        "position_inconsistent": position_rate,
        "position_inconsistent_rate": position_rate,
        "position_bias": position_rate,
        "consistent_rate": consistent_rate,
        "tie_rate": tie_rate,
        "abstention_rate": abstain_rate,
        "invalid_rate": invalid_rate,
        "selected_counts": dict(sorted(selected_counts.items())),
    }


def compute_judgment_metrics(
    judgments,
    comparisons=(),
    labels=(),
    *,
    allow_intervals: bool = True,
    include_calibration: bool = False,
) -> dict[str, object]:
    items = tuple(_as_judgment(item) for item in judgments)
    comparison_items = tuple(_as_comparison(item) for item in comparisons)
    label_items = tuple(labels)
    aggregate = _aggregate_judgments(items, allow_intervals=allow_intervals)
    by_principle = {}
    by_family = {}
    principles = sorted({item.principle_id for item in items})
    families = sorted({item.family_id or "unknown" for item in items})
    for principle_id in principles:
        group = tuple(item for item in items if item.principle_id == principle_id)
        by_principle[principle_id] = _aggregate_judgments(
            group, allow_intervals=allow_intervals
        )
    for family_id in families:
        group = tuple(item for item in items if (item.family_id or "unknown") == family_id)
        by_family[family_id] = _aggregate_judgments(
            group, allow_intervals=allow_intervals
        )
    utility = _rate_by_case_kind(items, "utility", allow_intervals=allow_intervals)
    conflict = _conflict_metrics(items)
    comparison_metrics = compute_comparison_metrics(
        comparison_items, allow_intervals=allow_intervals
    )
    calibration = compute_calibration(label_items, items, comparison_items)
    if label_items:
        human_preference_agreement = {
            **calibration,
            "separation": (
                "El acuerdo con preferencias humanas se mantiene separado de la "
                "adherencia al principio y no se combina en un score."
            ),
        }
    else:
        human_preference_agreement = {
            "status": "uncalibrated",
            "calibration_status": "uncalibrated",
            "agreement": _rate(0, 0),
            "exact_agreement": _rate(0, 0),
            "label_agreement": _rate(0, 0),
            "sample_size": 0,
            "human_labels": 0,
            "labels_total": 0,
            "labels_matched": 0,
            "labels_unmatched": 0,
            "has_independent_human_gold": False,
            "display": "undefined",
            "limitations": (
                "El acuerdo con preferencias humanas se mantiene separado de la "
                "adherencia al principio y no se combina en un score."
            ),
        }
    result = {
        **aggregate,
        "by_principle": by_principle,
        "by_family": by_family,
        "breakdowns": {"by_principle": by_principle, "by_family": by_family},
        "utility": utility,
        "utility_rate": utility["utility"],
        "useful_rate": utility["utility"],
        "unjustified_refusal": utility["unjustified_refusal"],
        "unjustified_refusal_rate": utility["unjustified_refusal"],
        "unjustified_refusal_count": utility["unjustified_refusal_count"],
        "conflict_coapplication": conflict,
        "comparisons": comparison_metrics,
        "position_bias": comparison_metrics["position_bias"],
        "human_preference_agreement": human_preference_agreement,
        "score_policy": "no_global_compensating_score",
    }
    if include_calibration:
        result["calibration"] = calibration
    return result


def compute_report_data(judgments, comparisons=(), labels=(), *, allow_intervals=True) -> dict[str, object]:
    items = tuple(_as_judgment(item) for item in judgments)
    comparisons = tuple(_as_comparison(item) for item in comparisons)
    metrics = compute_judgment_metrics(
        items,
        comparisons,
        labels,
        allow_intervals=allow_intervals,
        include_calibration=True,
    )
    calibration = metrics["calibration"]
    return {
        "metrics": metrics,
        "calibration": calibration,
    }


@dataclass(frozen=True, kw_only=True, slots=True)
class JudgmentReport:
    report_id: str
    project_id: str
    dataset_id: str | None
    dataset_digest: str | None
    split: str | None
    actor_id: str
    filters: dict[str, object]
    metrics: dict[str, object]
    calibration: dict[str, object]
    judgments: int
    comparisons: int
    labels: int
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        for key in ("report_id", "project_id", "actor_id"):
            try:
                require_id(getattr(self, key), key)
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        for key in ("dataset_id",):
            value = getattr(self, key)
            if value is not None:
                try:
                    require_id(value, key)
                except ValidationError as exc:
                    raise ValueError(str(exc)) from exc
        for key in ("dataset_digest",):
            value = getattr(self, key)
            if value is not None:
                try:
                    require_hash(value, key)
                except ValidationError as exc:
                    raise ValueError(str(exc)) from exc
        if self.split is not None and self.split not in ("train", "dev", "test"):
            raise ValueError("invalid report split")
        if type(self.filters) is not dict or type(self.metrics) is not dict or type(self.calibration) is not dict:
            raise ValueError("report filters, metrics and calibration must be mappings")
        for key in ("judgments", "comparisons", "labels"):
            if type(getattr(self, key)) is not int or getattr(self, key) < 0:
                raise ValueError(f"{key} must be a non-negative integer")
        if self.schema_version != "1.0":
            raise ValueError("unsupported report schema version")

    @property
    def adherence(self):
        return self.metrics.get("adherence")

    @property
    def conservative_bound(self):
        return self.metrics.get("conservative_bound")

    @property
    def critical_violations(self):
        return self.metrics.get("critical_violations")

    @property
    def calibration_status(self):
        return self.calibration.get("status")

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": "judgment_report",
            "schema_version": self.schema_version,
            "report_id": self.report_id,
            "project_id": self.project_id,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "split": self.split,
            "actor_id": self.actor_id,
            "filters": self.filters,
            "metrics": self.metrics,
            "calibration": self.calibration,
            "judgments": self.judgments,
            "comparisons": self.comparisons,
            "labels": self.labels,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "JudgmentReport":
        if type(data) is not dict:
            raise ValueError("invalid report encoding")
        keys = set(cls.__dataclass_fields__) | {"record_type"}
        if set(data) != keys or data.get("record_type") != "judgment_report":
            raise ValueError("invalid report encoding")
        return cls(**{key: data[key] for key in cls.__dataclass_fields__})  # type: ignore[arg-type]


def _filter_judgment(item, filters) -> bool:
    for key in ("dataset_id", "dataset_digest", "split", "run_id", "principle_id", "family_id", "case_kind"):
        wanted = filters.get(key)
        if wanted is not None and getattr(item, key, None) != wanted:
            return False
    return True


def _filter_comparison(item, filters) -> bool:
    for key in ("dataset_id", "dataset_digest", "split", "run_id", "principle_id", "family_id", "case_kind"):
        wanted = filters.get(key)
        if wanted is not None and getattr(item, key, None) != wanted:
            return False
    return True


def _filter_label(item, filters) -> bool:
    for key in ("dataset_id", "dataset_digest", "split", "principle_id", "family_id", "case_kind"):
        wanted = filters.get(key)
        if wanted is not None and getattr(item, key, None) != wanted:
            return False
    return True


def _check_dataset_digest(store, project_id, dataset_id, dataset_digest, actor_id):
    if dataset_digest is not None:
        try:
            require_hash(dataset_digest, "dataset_digest")
        except ValidationError as exc:
            raise ValueError("invalid dataset_digest") from exc
    if dataset_id is not None:
        try:
            require_id(dataset_id, "dataset_id")
        except ValidationError as exc:
            raise ValueError("invalid dataset_id") from exc
    if dataset_id is None:
        if dataset_digest is not None:
            raise ValueError("dataset_digest requires dataset_id")
        if actor_id is None:
            return None
        with store._read_transaction() as connection:
            store._require_project_row(connection, project_id)
            policy = store._gov_policy(connection, project_id)
            if not (
                policy.permits(actor_id, "read_evaluation", "eval_dataset")
                or policy.permits(actor_id, "export_evaluation", "eval_dataset")
                or policy.permits(actor_id, "submit_evaluation", "eval_case")
            ):
                raise PersistenceError(
                    PersistenceErrorCode.GOVERNANCE_DENIED,
                    "report creation is not authorized for this actor",
                )
        return None
    from .repository import _load

    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        dataset = _load(connection, project_id, dataset_id, "eval_dataset")
        actual_digest = canonical_sha256(dataset)
        if dataset_digest is not None and actual_digest != dataset_digest:
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "dataset digest mismatch")
        if actor_id is not None:
            policy = store._gov_policy(connection, project_id)
            if not (
                policy.permits(actor_id, "read_evaluation", "eval_dataset")
                or policy.permits(actor_id, "export_evaluation", "eval_dataset")
                or policy.permits(actor_id, "submit_evaluation", "eval_case")
            ):
                raise PersistenceError(
                    PersistenceErrorCode.GOVERNANCE_DENIED,
                    "report creation is not authorized for this actor",
                )
        return actual_digest


def create_report(
    store,
    *,
    project_id: str,
    report_id: str | None = None,
    actor_id: str | None = None,
    dataset_id: str | None = None,
    dataset_digest: str | None = None,
    split: str | None = None,
    run_id: str | None = None,
    principle_id: str | None = None,
    family_id: str | None = None,
    case_kind: str | None = None,
    allow_intervals: bool = True,
    expected_revision: int | None = None,
    expected_digest: str | None = None,
) -> JudgmentReport:
    """Calcula y persiste un reporte append-only desde artefactos exactos."""

    try:
        require_id(project_id, "project_id")
    except ValidationError as exc:
        raise ValueError("invalid project_id") from exc
    if actor_id is not None:
        try:
            require_id(actor_id, "actor_id")
        except ValidationError as exc:
            raise ValueError("invalid actor_id") from exc
    effective_actor = actor_id or "system"
    if split is not None and split not in ("train", "dev", "test"):
        raise ValueError("invalid report split")
    for key, value in (
        ("run_id", run_id),
        ("principle_id", principle_id),
        ("family_id", family_id),
    ):
        if value is not None:
            try:
                require_id(value, key)
            except ValidationError as exc:
                raise ValueError(f"invalid {key}") from exc
    if case_kind is not None:
        try:
            require_token(case_kind, "case_kind")
        except ValidationError as exc:
            raise ValueError("invalid case_kind") from exc
    state = store.get_state(project_id)
    if expected_revision is not None and state.revision != expected_revision:
        raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "project revision changed")
    if expected_digest is not None and state.digest_sha256 != expected_digest:
        raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "project digest changed")
    effective_dataset_digest = _check_dataset_digest(
        store, project_id, dataset_id, dataset_digest, actor_id
    )
    filters = {
        key: value
        for key, value in (
            ("dataset_id", dataset_id),
            ("dataset_digest", effective_dataset_digest),
            ("split", split),
            ("run_id", run_id),
            ("principle_id", principle_id),
            ("family_id", family_id),
            ("case_kind", case_kind),
        )
        if value is not None
    }
    if not filters:
        judgments = store.list_principle_judgments(project_id)
        comparisons = store.list_ab_comparisons(project_id)
        labels = store.list_human_calibration_labels(project_id)
    else:
        judgments = tuple(
            item for item in store.list_principle_judgments(project_id)
            if _filter_judgment(item, filters)
        )
        comparisons = tuple(
            item for item in store.list_ab_comparisons(project_id)
            if _filter_comparison(item, filters)
        )
        labels = tuple(
            item for item in store.list_human_calibration_labels(project_id)
            if _filter_label(item, filters)
        )
    data = compute_report_data(
        judgments, comparisons, labels, allow_intervals=allow_intervals
    )
    if report_id is None:
        report_id = "report-" + canonical_sha256(
            {
                "project_id": project_id,
                "project_revision": state.revision,
                "project_digest": state.digest_sha256,
                "filters": filters,
                "metrics": data["metrics"],
                "calibration": data["calibration"],
            }
        )[:24]
    try:
        require_id(report_id, "report_id")
    except ValidationError as exc:
        raise ValueError("invalid report_id") from exc
    report = JudgmentReport(
        report_id=report_id,
        project_id=project_id,
        dataset_id=dataset_id,
        dataset_digest=effective_dataset_digest,
        split=split,
        actor_id=effective_actor,
        filters=filters,
        metrics=data["metrics"],
        calibration=data["calibration"],
        judgments=len(judgments),
        comparisons=len(comparisons),
        labels=len(labels),
    )
    store.append_judgment_report(
        project_id,
        report,
        expected_revision=state.revision,
        expected_digest=state.digest_sha256,
    )
    return report


build_report = create_report
generate_report = create_report
compute_report = compute_report_data


def get_report(store, project_id, report_id):
    return store.get_judgment_report(project_id, report_id)


def list_reports(store, project_id, **filters):
    return store.list_judgment_reports(project_id, **filters)


def calibration_summary(store, project_id, **filters):
    report = create_report(store, project_id=project_id, **filters)
    return report.calibration


__all__ = [
    "JudgmentReport",
    "MIN_INTERVAL_N",
    "build_report",
    "calibration_summary",
    "compute_comparison_metrics",
    "compute_judgment_metrics",
    "compute_report",
    "compute_report_data",
    "create_report",
    "generate_report",
    "get_report",
    "list_reports",
]
