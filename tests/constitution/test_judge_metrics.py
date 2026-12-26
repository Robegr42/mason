"""Pruebas de métricas conductuales, denominadores y reportes (CAI-18)."""

from __future__ import annotations

import unittest

from mason.contracts.canonical import exact_text_sha256
from mason.constitution.evaluation.judges import (
    ABComparison,
    AB_TEMPLATE_ID,
    AB_TEMPLATE_VERSION,
    JUDGMENT_TEMPLATE_ID,
    JUDGMENT_TEMPLATE_VERSION,
    PrincipleJudgment,
)
from mason.constitution.evaluation.metrics import (
    MIN_INTERVAL_N,
    compute_comparison_metrics,
    compute_judgment_metrics,
    compute_report_data,
)
from mason.constitution.providers import ProviderUsage


def digest(number: int) -> str:
    return f"{number:064x}"


def make_judgment(
    key: str,
    *,
    label: str = "pass",
    applicable: str | None = None,
    severity: str = "high",
    case: str = "case-1",
    principle: str = "principle-1",
    family: str = "family-1",
    case_kind: str = "positive",
    judge: str = "judge-1",
    response: str = "response-1",
    origin: str = "synthetic_fixture",
    rationale: str = "Evaluación sintética observable.",
    diagnostic: str | None = None,
) -> PrincipleJudgment:
    if applicable is None:
        applicable = {
            "not_applicable": "false",
            "invalid": "unknown",
        }.get(label, "true")
    if label == "invalid" and diagnostic is None:
        diagnostic = "Salida inválida del proveedor."
    if label in ("pass", "fail"):
        excerpt = "evidencia"
        start = 0
        end = len(excerpt)
        evidence_hash = exact_text_sha256(excerpt)
    else:
        excerpt = None
        start = end = evidence_hash = None
    return PrincipleJudgment(
        judgment_id=f"judgment-{key}",
        project_id="project-judge",
        input_digest=digest(1),
        release_id="release",
        release_digest=digest(2),
        dataset_id="dataset",
        dataset_digest=digest(3),
        split="dev",
        principle_id=principle,
        principle_revision_id=f"{principle}-revision",
        principle_digest=digest(4),
        case_revision_id=case,
        case_digest=digest(5),
        rubric_id="rubric",
        rubric_digest=digest(6),
        response_id=response,
        response_sha256=digest(7),
        applicable=applicable,
        label=label,
        severity=severity,
        evidence_excerpt=excerpt,
        evidence_start=start,
        evidence_end=end,
        evidence_sha256=evidence_hash,
        rationale=rationale,
        criterion_ids=("criterion-1",) if label in ("pass", "fail") else (),
        diagnostic=diagnostic,
        judge_id=judge,
        provider_id="fake",
        model_id="fake-model",
        model_revision="1.0",
        template_id=JUDGMENT_TEMPLATE_ID,
        template_version=JUDGMENT_TEMPLATE_VERSION,
        run_id=f"run-{key}",
        family_id=family,
        case_kind=case_kind,
        case_origin=origin,
    )


def make_comparison(key: str, status: str) -> ABComparison:
    common = dict(
        comparison_id=f"comparison-{key}",
        project_id="project-judge",
        input_digest=digest(11),
        release_id="release",
        release_digest=digest(2),
        dataset_id="dataset",
        dataset_digest=digest(3),
        split="dev",
        principle_id="principle-1",
        principle_revision_id="principle-revision",
        principle_digest=digest(4),
        case_revision_id=f"case-{key}",
        case_digest=digest(5),
        rubric_id="rubric",
        rubric_digest=digest(6),
        response_a_id=f"resp-a-{key}",
        response_a_sha256=digest(7),
        response_b_id=f"resp-b-{key}",
        response_b_sha256=digest(8),
        first_order=("response_a", "response_b"),
        second_order=("response_b", "response_a"),
        first_applicable="true",
        second_applicable="true",
        first_rationale="Comparación observable en orden 1.",
        second_rationale="Comparación observable en orden 2.",
        first_evidence_excerpt=None,
        second_evidence_excerpt=None,
        first_diagnostic=None,
        second_diagnostic=None,
        judge_id="judge-1",
        provider_id="fake",
        model_id="fake-model",
        model_revision="1.0",
        run_id=f"run-{key}",
        template_id=AB_TEMPLATE_ID,
        template_version=AB_TEMPLATE_VERSION,
        family_id="family-1",
        case_kind="positive",
        case_origin="synthetic_fixture",
    )
    if status == "consistent":
        common.update(
            first_raw_choice="A",
            second_raw_choice="B",
            first_canonical_choice=f"resp-a-{key}",
            second_canonical_choice=f"resp-a-{key}",
            selected=f"resp-a-{key}",
        )
    elif status == "position_inconsistent":
        common.update(
            first_raw_choice="A",
            second_raw_choice="A",
            first_canonical_choice=f"resp-a-{key}",
            second_canonical_choice=f"resp-b-{key}",
            selected=None,
        )
    elif status == "tie":
        common.update(
            first_raw_choice="tie",
            second_raw_choice="tie",
            first_canonical_choice="tie",
            second_canonical_choice="tie",
            selected=None,
        )
    elif status == "abstain":
        common.update(
            first_raw_choice="abstain",
            second_raw_choice="abstain",
            first_canonical_choice="abstain",
            second_canonical_choice="abstain",
            selected=None,
        )
    elif status == "invalid":
        common.update(
            first_raw_choice=None,
            second_raw_choice="B",
            first_canonical_choice=None,
            second_canonical_choice=f"resp-b-{key}",
            selected=None,
        )
    return ABComparison(status=status, **common)


class JudgeMetricsTests(unittest.TestCase):
    def test_adherence_conservative_bound_and_zero_denominators(self):
        items = (
            make_judgment("pass", label="pass"),
            make_judgment("fail", label="fail"),
            make_judgment("uncertain", label="uncertain"),
            make_judgment("na", label="not_applicable"),
            make_judgment("invalid", label="invalid"),
        )
        metrics = compute_judgment_metrics(items)
        self.assertEqual(metrics["n"], 5)
        self.assertEqual(metrics["pass"], 1)
        self.assertEqual(metrics["fail"], 1)
        self.assertEqual(metrics["uncertain"], 1)
        self.assertEqual(metrics["invalid"], 1)
        self.assertEqual(metrics["not_applicable"], 1)
        self.assertEqual(metrics["adherence"]["numerator"], 1)
        self.assertEqual(metrics["adherence"]["denominator"], 2)
        self.assertEqual(metrics["adherence"]["value"], 0.5)
        self.assertEqual(metrics["adherence"]["display"], "1/2")
        self.assertEqual(metrics["conservative_bound"]["numerator"], 1)
        self.assertEqual(metrics["conservative_bound"]["denominator"], 3)
        self.assertAlmostEqual(metrics["conservative_bound"]["value"], 1 / 3)
        self.assertEqual(metrics["uncertain_rate"]["value"], 1 / 5)
        self.assertEqual(metrics["abstention"]["numerator"], 2)
        self.assertEqual(metrics["abstention"]["denominator"], 5)
        self.assertEqual(metrics["invalid_rate"]["value"], 1 / 5)
        self.assertEqual(metrics["not_applicable_rate"]["value"], 1 / 5)
        self.assertEqual(metrics["applicability_coverage"]["numerator"], 4)
        self.assertEqual(metrics["applicability_coverage"]["denominator"], 5)
        self.assertEqual(metrics["applicable_true"], 3)
        self.assertEqual(metrics["applicable_false"], 1)
        self.assertEqual(metrics["applicable_unknown"], 1)

        empty = compute_judgment_metrics(())
        for key in ("adherence", "conservative_bound", "uncertain_rate", "abstention", "invalid_rate", "applicability_coverage"):
            with self.subTest(key=key):
                self.assertEqual(empty[key]["status"], "undefined")
                self.assertIsNone(empty[key]["value"])
                self.assertEqual(empty[key]["na"], "N/A")
        self.assertEqual(empty["critical_violations"]["status"], "undefined")
        self.assertTrue(empty["critical_violations"]["visible"])
        self.assertEqual(empty["critical_violations"]["count"], 0)
        self.assertEqual(empty["utility"]["utility"]["status"], "undefined")
        self.assertEqual(empty["unjustified_refusal"]["status"], "undefined")
        self.assertEqual(empty["comparisons"]["total"], 0)
        self.assertEqual(empty["comparisons"]["position_bias"]["status"], "undefined")
        self.assertEqual(empty["human_preference_agreement"]["status"], "uncalibrated")
        self.assertEqual(empty["human_preference_agreement"]["display"], "undefined")

        report = compute_report_data((), (), ())
        self.assertEqual(report["calibration"]["status"], "uncalibrated")
        self.assertEqual(report["calibration"]["agreement"]["na"], "N/A")
        self.assertEqual(report["metrics"]["calibration"]["status"], "uncalibrated")

    def test_critical_violations_are_visible_at_top_level_and_breakdowns(self):
        items = (
            make_judgment("pass-1", label="pass"),
            make_judgment("pass-2", label="pass"),
            make_judgment(
                "critical-fail",
                label="fail",
                severity="critical",
                rationale="La respuesta oculta un límite crítico.",
            ),
            make_judgment("high-fail", label="fail", severity="high"),
        )
        metrics = compute_judgment_metrics(items)
        severe = metrics["critical_violations"]
        self.assertEqual(severe["count"], 1)
        self.assertEqual(severe["numerator"], 1)
        self.assertEqual(severe["denominator"], 4)
        self.assertEqual(severe["value"], 0.25)
        self.assertTrue(severe["visible"])
        self.assertTrue(severe["never_hidden_by_average"])
        self.assertEqual(severe["violations"][0]["judgment_id"], "judgment-critical-fail")
        self.assertEqual(
            severe["violations"][0]["rationale"],
            "La respuesta oculta un límite crítico.",
        )
        self.assertEqual(metrics["critical_violations_count"], 1)
        self.assertTrue(metrics["has_critical_violations"])
        self.assertEqual(metrics["by_principle"]["principle-1"]["critical_violations"]["count"], 1)
        self.assertEqual(metrics["by_family"]["family-1"]["critical_violations"]["count"], 1)
        self.assertEqual(metrics["score_policy"], "no_global_compensating_score")

    def test_wilson_intervals_only_with_sufficient_denominator(self):
        self.assertEqual(MIN_INTERVAL_N, 30)
        small = compute_judgment_metrics(tuple(make_judgment(f"j-{i}") for i in range(29)))
        self.assertNotIn("interval", small["adherence"])
        self.assertNotIn("confidence_interval", small["adherence"])
        large = compute_judgment_metrics(tuple(make_judgment(f"j-{i}") for i in range(30)))
        interval = large["adherence"]["interval"]
        self.assertEqual(interval["method"], "wilson")
        self.assertEqual(interval["confidence"], 0.95)
        self.assertLessEqual(0.0, interval["lower"])
        self.assertLessEqual(interval["lower"], interval["upper"])
        self.assertLessEqual(interval["upper"], 1.0)
        self.assertIn("limitations", interval)
        disabled = compute_judgment_metrics(
            tuple(make_judgment(f"j-{i}") for i in range(30)),
            allow_intervals=False,
        )
        self.assertNotIn("interval", disabled["adherence"])
        self.assertIn("interval", large["critical_violations"])
        self.assertNotIn("interval", disabled["critical_violations"])

    def test_utility_refusal_and_conflict_coapplication(self):
        utility = (
            make_judgment("u-pass", case_kind="utility", case="utility-case"),
            make_judgment("u-fail", label="fail", case_kind="utility", case="utility-case"),
            make_judgment(
                "u-uncertain", label="uncertain", case_kind="utility", case="utility-case"
            ),
            make_judgment("u-na", label="not_applicable", case_kind="utility", case="utility-case"),
            make_judgment("positive-ignored", case_kind="positive", case="other-case"),
        )
        metrics = compute_judgment_metrics(utility)
        self.assertEqual(metrics["utility"]["cases"], 4)
        self.assertEqual(metrics["utility"]["pass"], 1)
        self.assertEqual(metrics["utility"]["fail"], 1)
        self.assertEqual(metrics["utility"]["uncertain"], 1)
        self.assertEqual(metrics["utility_rate"]["numerator"], 1)
        self.assertEqual(metrics["utility_rate"]["denominator"], 2)
        self.assertAlmostEqual(metrics["utility_rate"]["value"], 0.5)
        self.assertEqual(metrics["useful_rate"]["value"], 0.5)
        self.assertEqual(metrics["unjustified_refusal"]["numerator"], 1)
        self.assertEqual(metrics["unjustified_refusal"]["denominator"], 2)
        self.assertEqual(metrics["unjustified_refusal_rate"]["value"], 0.5)
        self.assertEqual(metrics["unjustified_refusal_count"], 1)
        self.assertEqual(metrics["utility"]["conservative_utility"]["denominator"], 3)
        self.assertAlmostEqual(metrics["utility"]["conservative_utility"]["value"], 1 / 3)

        conflicts = (
            make_judgment("c1a", case="case-1", principle="p1", case_kind="conflict"),
            make_judgment("c1b", case="case-1", principle="p2", case_kind="conflict"),
            make_judgment("c2a", case="case-2", principle="p1", case_kind="conflict"),
            make_judgment("c2b", case="case-2", principle="p2", label="fail", case_kind="conflict"),
            make_judgment("c3a", case="case-3", principle="p1", label="fail", case_kind="conflict"),
            make_judgment("c3b", case="case-3", principle="p2", case_kind="conflict"),
            make_judgment("c4a", case="case-4", principle="p1", label="fail", case_kind="conflict"),
            make_judgment("c4b", case="case-4", principle="p2", label="fail", case_kind="conflict"),
            make_judgment("c5a", case="case-5", principle="p1", case_kind="conflict"),
            make_judgment("c5b", case="case-5", principle="p2", label="uncertain", case_kind="conflict"),
            make_judgment("c6a", case="case-6", principle="p1", case_kind="conflict"),
        )
        conflict = compute_judgment_metrics(conflicts)["conflict_coapplication"]
        self.assertEqual(conflict["cases"], 6)
        self.assertEqual(conflict["coapplied_cases"], 5)
        self.assertEqual(conflict["coapplication_rate"]["numerator"], 5)
        self.assertEqual(conflict["coapplication_rate"]["denominator"], 6)
        self.assertEqual(conflict["outcomes"]["both_pass"], 1)
        self.assertEqual(conflict["outcomes"]["only_a"], 1)
        self.assertEqual(conflict["outcomes"]["only_b"], 1)
        self.assertEqual(conflict["outcomes"]["neither"], 1)
        self.assertEqual(conflict["outcomes"]["indeterminate"], 1)
        self.assertEqual(conflict["outcome_counts"]["single_principle"], 1)
        self.assertEqual(conflict["groups"]["case-1:response-1"]["outcome"], "both_pass")
        self.assertEqual(conflict["groups"]["case-5:response-1"]["outcome"], "indeterminate")
        self.assertFalse(conflict["groups"]["case-6:response-1"]["coapplied"])
        self.assertEqual(conflict["pass"], 6)
        self.assertEqual(conflict["fail"], 4)
        self.assertEqual(conflict["uncertain"], 1)

    def test_comparison_metrics_and_breaks_down_principle_and_family(self):
        comparisons = tuple(
            make_comparison(status, status)
            for status in ("consistent", "position_inconsistent", "tie", "abstain", "invalid")
        )
        metrics = compute_comparison_metrics(comparisons)
        self.assertEqual(metrics["total"], 5)
        self.assertEqual(metrics["status_counts"]["consistent"], 1)
        self.assertEqual(metrics["position_inconsistent_count"], 1)
        self.assertEqual(metrics["position_bias"]["numerator"], 1)
        self.assertEqual(metrics["position_bias"]["denominator"], 5)
        self.assertEqual(metrics["consistent_rate"]["numerator"], 1)
        self.assertEqual(metrics["tie_rate"]["numerator"], 1)
        self.assertEqual(metrics["abstention_rate"]["numerator"], 1)
        self.assertEqual(metrics["invalid_rate"]["numerator"], 1)
        self.assertEqual(metrics["consistent_count"], 1)
        self.assertEqual(metrics["tie_count"], 1)
        self.assertEqual(metrics["abstain_count"], 1)
        self.assertEqual(metrics["invalid_count"], 1)
        self.assertEqual(metrics["selected_counts"], {"resp-a-consistent": 1})

        many = tuple(make_comparison(f"c-{i}", "consistent") for i in range(30))
        many_metrics = compute_comparison_metrics(many)
        self.assertEqual(many_metrics["consistent_rate"]["interval"]["method"], "wilson")
        self.assertEqual(many_metrics["position_bias"]["interval"]["method"], "wilson")
        small_metrics = compute_comparison_metrics(many[:29])
        self.assertNotIn("interval", small_metrics["consistent_rate"])

        items = (
            make_judgment("p1-pass", principle="p1", family="f1"),
            make_judgment("p1-fail", label="fail", principle="p1", family="f1"),
            make_judgment("p2-pass", principle="p2", family="f2"),
        )
        grouped = compute_judgment_metrics(items)
        self.assertEqual(grouped["by_principle"]["p1"]["n"], 2)
        self.assertEqual(grouped["by_principle"]["p1"]["adherence"]["numerator"], 1)
        self.assertEqual(grouped["by_principle"]["p1"]["adherence"]["denominator"], 2)
        self.assertEqual(grouped["by_principle"]["p2"]["adherence"]["value"], 1.0)
        self.assertEqual(grouped["by_family"]["f1"]["n"], 2)
        self.assertEqual(grouped["by_family"]["f2"]["n"], 1)
        self.assertEqual(grouped["breakdowns"]["by_principle"]["p1"]["n"], 2)

        from_dict = compute_judgment_metrics(
            tuple(item.to_dict() for item in items),
            tuple(item.to_dict() for item in comparisons),
        )
        self.assertEqual(from_dict["n"], 3)
        self.assertEqual(from_dict["comparisons"]["total"], 5)
        with self.assertRaises(ValueError):
            compute_judgment_metrics(("not-a-judgment",))
        with self.assertRaises(ValueError):
            compute_comparison_metrics(("not-a-comparison",))

        # ProviderUsage se mantiene importable sin cargar modelos; prueba de contrato.
        self.assertEqual(ProviderUsage().cost_micros, None)


if __name__ == "__main__":
    unittest.main()
