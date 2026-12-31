"""Pruebas de calibración humana, correcciones y reportes inmutables (CAI-18)."""

from __future__ import annotations

import unittest
from dataclasses import replace

from mason.constitution.evaluation import (
    HumanCalibrationLabel,
    build_report,
    calibration_summary,
    compute_calibration,
    create_report,
    get_human_label,
    get_report,
    list_human_labels,
    list_reports,
    register_human_label,
    run_principle_judgment,
)
from mason.constitution.persistence import PersistenceError, PersistenceErrorCode
from mason.constitution.providers import FakeProvider
from tests.constitution.fixtures import PROJECT_ID
from tests.constitution.test_judges import (
    EXCERPT,
    RESPONSE_TEXT,
    JudgeFixture,
    fake_reply,
    judgment_payload,
)


class JudgeCalibrationTests(JudgeFixture):
    def add_label(self, case, **overrides):
        values = {
            "project_id": PROJECT_ID,
            "dataset_id": "dataset",
            "dataset_digest": self.dataset_digest,
            "case_revision_id": case.revision_id,
            "response_id": "resp-human",
            "response_text": RESPONSE_TEXT,
            "actor_id": "reviewer",
            "applicable": "true",
            "label": "pass",
            "severity": "high",
            "reason": "Etiqueta humana revisada sobre evidencia observable.",
            "independence": "independent",
        }
        values.update(overrides)
        return register_human_label(self.store, **values)

    def run_judgment(
        self,
        *,
        split: str = "dev",
        response_id: str = "resp-human",
        label: str = "pass",
        judge_id: str = "judge-1",
        run_id: str | None = None,
    ):
        input_ = self.make_input(split=split, response_id=response_id, judge_id=judge_id)
        payload = (
            judgment_payload(label=label)
            if label in ("pass", "fail")
            else judgment_payload(
                applicable="false",
                label="not_applicable",
                excerpt=None,
                criterion_ids=[],
            )
        )
        return run_principle_judgment(
            self.store,
            input_,
            provider=FakeProvider(default_reply=fake_reply(payload)),
            run_id=run_id or f"judge-{judge_id}-{response_id}-{split}",
            actor_id="author",
            judge_id=judge_id,
        )

    def test_registration_validates_origin_split_permissions_and_corrections(self):
        self.prepare()
        dev_case = self.case_by_split["dev"]
        label = self.add_label(dev_case)
        self.assertEqual(label.origin, "human")
        self.assertEqual(label.revision, 1)
        self.assertEqual(label.independence, "independent")
        self.assertEqual(label.family_id, dev_case.family_id)
        self.assertEqual(get_human_label(self.store, PROJECT_ID, label.label_id), label)
        self.assertEqual(
            HumanCalibrationLabel.from_dict(label.to_dict()), label
        )
        self.assertEqual(list_human_labels(self.store, PROJECT_ID), (label,))

        with self.assertRaises(ValueError):
            self.add_label(dev_case, response_id="resp-model", origin="model")
        with self.assertRaises(ValueError):
            self.add_label(dev_case, response_id="resp-bad", label="pass", applicable="false")
        with self.assertRaises(ValueError):
            self.add_label(dev_case, response_id="resp-bad-ind", independence="maybe")

        normalized = {
            True: "independent",
            False: "not_independent",
            None: "unknown",
            "dependent": "not_independent",
            "unclear": "unknown",
        }
        for index, (raw, expected) in enumerate(normalized.items()):
            with self.subTest(raw=raw):
                item = self.add_label(
                    dev_case,
                    response_id=f"resp-normalized-{index}",
                    independence=raw,
                )
                self.assertEqual(item.independence, expected)

        for split in ("train", "test"):
            with self.subTest(split=split):
                with self.assertRaises(PersistenceError) as ctx:
                    self.add_label(self.case_by_split[split], response_id=f"resp-{split}")
                self.assertEqual(
                    ctx.exception.code, PersistenceErrorCode.SPLIT_ACCESS_DENIED.value
                )

        with self.assertRaises(PersistenceError) as ctx:
            self.add_label(dev_case, response_id="resp-ratifier", actor_id="ratifier")
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.GOVERNANCE_DENIED.value)

        # El autor del caso no puede declararse gold humano independiente.
        with self.assertRaises(PersistenceError) as ctx:
            self.add_label(dev_case, response_id="resp-author", actor_id="author")
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.GOVERNANCE_DENIED.value)

        correction = self.add_label(
            dev_case,
            response_id="resp-human",
            label="fail",
            corrects_label_id=label.label_id,
            reason="Corrección humana con motivo observable.",
        )
        self.assertEqual(correction.revision, 2)
        self.assertEqual(correction.corrects_label_id, label.label_id)
        with self.assertRaises(PersistenceError) as ctx:
            self.add_label(
                dev_case,
                response_id="resp-human",
                label="pass",
                corrects_label_id=label.label_id,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.INVALID_TRANSITION.value)
        with self.assertRaises(PersistenceError) as ctx:
            self.add_label(
                dev_case,
                response_id="resp-human",
                label="pass",
                corrects_label_id=correction.label_id,
                revision=5,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.STALE_REVISION.value)
        with self.assertRaises(PersistenceError) as ctx:
            self.add_label(
                dev_case,
                response_id="resp-other",
                label="pass",
                corrects_label_id=correction.label_id,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.REFERENCE_MISMATCH.value)

    def test_calibration_agreement_confusion_unmatched_and_corrections(self):
        self.prepare()
        dev_case = self.case_by_split["dev"]
        judgment = self.run_judgment(response_id="resp-human", label="fail")
        label = self.add_label(dev_case, response_id="resp-human", label="pass")
        unmatched = self.add_label(dev_case, response_id="resp-unmatched", label="pass")
        calibration = compute_calibration((label, unmatched), (judgment,))
        self.assertEqual(calibration["status"], "calibrated")
        self.assertEqual(calibration["calibration_status"], "calibrated")
        self.assertEqual(calibration["labels_total"], 2)
        self.assertEqual(calibration["labels_active"], 2)
        self.assertEqual(calibration["labels_matched"], 1)
        self.assertEqual(calibration["labels_unmatched"], 1)
        self.assertEqual(calibration["pairs"], 1)
        self.assertEqual(calibration["label_judgment_pairs"], 1)
        self.assertEqual(calibration["sample_size"], 1)
        self.assertEqual(calibration["exact_agreement"]["value"], 0.0)
        self.assertEqual(calibration["label_agreement"]["value"], 0.0)
        self.assertEqual(calibration["applicability_agreement"]["value"], 1.0)
        self.assertEqual(calibration["confusion_matrix"]["pass"]["fail"], 1)
        self.assertEqual(calibration["confusion_matrix"]["fail"]["pass"], 0)
        self.assertEqual(
            calibration["applicability_confusion_matrix"]["true"]["true"], 1
        )
        self.assertEqual(calibration["independence"], {"independent": 1, "not_independent": 0, "unknown": 0})
        self.assertEqual(calibration["independence_status"], "independent")
        self.assertTrue(calibration["has_independent_human_gold"])
        self.assertEqual(calibration["self_judged_independence_claims"], 0)
        self.assertEqual(calibration["matches"][0]["label_id"], label.label_id)
        self.assertEqual(calibration["matches"][0]["judgment_id"], judgment.judgment_id)
        self.assertFalse(calibration["matches"][0]["label_agreement"])
        self.assertEqual(calibration["by_family"][dev_case.family_id]["count"], 1)
        self.assertEqual(
            calibration["by_origin"][dev_case.origin]["exact_agreement"]["value"], 0.0
        )

        correction = self.add_label(
            dev_case,
            response_id="resp-human",
            label="fail",
            corrects_label_id=label.label_id,
            reason="Corrección que alinea la etiqueta humana.",
        )
        corrected = compute_calibration((label, correction), (judgment,))
        self.assertEqual(corrected["labels_total"], 2)
        self.assertEqual(corrected["labels_active"], 1)
        self.assertEqual(corrected["labels_matched"], 1)
        self.assertEqual(corrected["exact_agreement"]["value"], 1.0)
        self.assertEqual(corrected["confusion_matrix"]["fail"]["fail"], 1)
        self.assertEqual(corrected["confusion_matrix"]["pass"]["pass"], 0)

        no_gold = compute_calibration((unmatched,), ())
        self.assertEqual(no_gold["status"], "uncalibrated")
        self.assertEqual(no_gold["labels_matched"], 0)
        self.assertEqual(no_gold["labels_unmatched"], 1)
        self.assertEqual(no_gold["agreement"]["status"], "undefined")
        self.assertEqual(no_gold["agreement"]["na"], "N/A")
        self.assertEqual(no_gold["independence_status"], "unknown")
        self.assertFalse(no_gold["has_independent_human_gold"])
        for human_row in no_gold["confusion_matrix"].values():
            self.assertTrue(all(count == 0 for count in human_row.values()))

    def test_self_judging_downgraded_and_inter_judge_disagreement(self):
        self.prepare()
        dev_case = self.case_by_split["dev"]

        self_judgment = self.run_judgment(
            response_id="resp-self",
            label="fail",
            judge_id="reviewer",
            run_id="self-judge-run",
        )
        self_label = self.add_label(
            dev_case,
            response_id="resp-self",
            label="pass",
            actor_id="reviewer",
            independence="independent",
        )
        self_calibration = compute_calibration((self_label,), (self_judgment,))
        self.assertEqual(self_calibration["status"], "uncalibrated")
        self.assertEqual(
            self_calibration["independence"],
            {"independent": 0, "not_independent": 1, "unknown": 0},
        )
        self.assertEqual(self_calibration["independence_status"], "not_independent")
        self.assertFalse(self_calibration["has_independent_human_gold"])
        self.assertEqual(self_calibration["self_judged_independence_claims"], 1)
        self.assertEqual(
            self_calibration["matches"][0]["declared_independence"], "independent"
        )
        self.assertEqual(
            self_calibration["matches"][0]["effective_independence"], "not_independent"
        )

        first = self.run_judgment(
            response_id="resp-inter",
            label="pass",
            judge_id="judge-a",
            run_id="inter-judge-a",
        )
        second = self.run_judgment(
            response_id="resp-inter",
            label="fail",
            judge_id="judge-b",
            run_id="inter-judge-b",
        )
        human = self.add_label(
            dev_case,
            response_id="resp-inter",
            label="pass",
            actor_id="reviewer",
            independence="independent",
        )
        inter = compute_calibration((human,), (first, second))
        self.assertEqual(inter["pairs"], 2)
        self.assertAlmostEqual(inter["exact_agreement"]["value"], 0.5)
        self.assertAlmostEqual(inter["label_agreement"]["value"], 0.5)
        self.assertEqual(inter["confusion_matrix"]["pass"]["pass"], 1)
        self.assertEqual(inter["confusion_matrix"]["pass"]["fail"], 1)
        self.assertEqual(inter["inter_judge_disagreement"]["pairs"], 1)
        self.assertEqual(inter["inter_judge_disagreement"]["disagreements"], 1)
        self.assertEqual(inter["inter_judge_disagreement"]["labels"]["value"], 1.0)
        self.assertEqual(
            inter["inter_judge_disagreement"]["applicability"]["value"], 0.0
        )

        same_judge = replace(first, judgment_id="judgment-a-second")
        same = compute_calibration((human,), (first, same_judge))
        self.assertEqual(same["pairs"], 2)
        self.assertEqual(same["inter_judge_disagreement"]["pairs"], 0)
        self.assertEqual(same["inter_judge_disagreement"]["labels"]["status"], "undefined")

    def test_report_persists_exact_filters_permissions_and_cas(self):
        self.prepare()
        dev_case = self.case_by_split["dev"]
        self.run_judgment(response_id="resp-report", label="pass", run_id="judge-dev-report")
        self.run_judgment(
            split="train",
            response_id="resp-train",
            label="fail",
            run_id="judge-train-report",
        )
        self.add_label(
            dev_case,
            response_id="resp-report",
            label="pass",
            actor_id="reviewer",
            independence="independent",
        )
        before = self.rev()
        report = create_report(
            self.store,
            project_id=PROJECT_ID,
            actor_id="author",
            dataset_id="dataset",
            split="dev",
            expected_revision=before,
        )
        self.assertEqual(report.dataset_id, "dataset")
        self.assertEqual(report.dataset_digest, self.dataset_digest)
        self.assertEqual(report.split, "dev")
        self.assertEqual(
            report.filters,
            {
                "dataset_id": "dataset",
                "dataset_digest": self.dataset_digest,
                "split": "dev",
            },
        )
        self.assertEqual(report.judgments, 1)
        self.assertEqual(report.comparisons, 0)
        self.assertEqual(report.labels, 1)
        self.assertEqual(report.metrics["n"], 1)
        self.assertEqual(report.metrics["adherence"]["value"], 1.0)
        self.assertEqual(report.adherence, report.metrics["adherence"])
        self.assertEqual(report.conservative_bound, report.metrics["conservative_bound"])
        self.assertEqual(report.critical_violations["count"], 0)
        self.assertEqual(report.calibration_status, "calibrated")
        self.assertEqual(report.calibration["exact_agreement"]["value"], 1.0)
        self.assertEqual(report.metrics["calibration"]["status"], "calibrated")
        self.assertEqual(get_report(self.store, PROJECT_ID, report.report_id), report)
        self.assertEqual(list_reports(self.store, PROJECT_ID), (report,))
        self.assertGreater(self.rev(), before)

        summary = calibration_summary(
            self.store,
            PROJECT_ID,
            actor_id="author",
            dataset_id="dataset",
            dataset_digest=self.dataset_digest,
            split="dev",
        )
        self.assertEqual(summary["status"], "calibrated")
        self.assertEqual(len(list_reports(self.store, PROJECT_ID)), 2)
        self.assertEqual(build_report, create_report)

        state = self.store.get_state(PROJECT_ID)
        before_bad = self.rev()
        with self.assertRaises(PersistenceError) as ctx:
            create_report(
                self.store,
                project_id=PROJECT_ID,
                actor_id="author",
                dataset_id="dataset",
                dataset_digest="0" * 64,
                report_id="report-bad-digest",
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.STALE_REVISION.value)
        self.assertEqual(self.rev(), before_bad)
        with self.assertRaises(PersistenceError) as ctx:
            create_report(
                self.store,
                project_id=PROJECT_ID,
                actor_id="author",
                dataset_id="dataset",
                report_id="report-stale",
                expected_revision=state.revision - 1,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.STALE_REVISION.value)
        with self.assertRaises(PersistenceError) as ctx:
            create_report(
                self.store,
                project_id=PROJECT_ID,
                actor_id="ratifier",
                dataset_id="dataset",
                report_id="report-unauthorized",
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.GOVERNANCE_DENIED.value)
        with self.assertRaises(ValueError):
            create_report(self.store, project_id=PROJECT_ID, split="confirmatory")
        with self.assertRaises(ValueError):
            create_report(
                self.store,
                project_id=PROJECT_ID,
                dataset_digest=self.dataset_digest,
            )
        with self.assertRaises(ValueError):
            create_report(
                self.store,
                project_id=PROJECT_ID,
                dataset_id="dataset",
                principle_id="invalid principle id",
            )


if __name__ == "__main__":
    unittest.main()
