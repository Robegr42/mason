"""Synthetic regression gate and local evaluation trust boundary."""
from dataclasses import replace
import json
import sys
import unittest
from unittest.mock import Mock, patch

from mason.contracts import PermissionPurpose, PermissionStatus, SourcePermission
from mason.data import ExtractionState, Source
from tests.data.benchmarks.__main__ import review, synthetic
from tests.data.benchmarks.engines import engine
from tests.data.benchmarks.fixtures import archive, inputs, references
from tests.data.benchmarks.metrics import regressions, score
from tests.data.benchmarks.references import MAX_CHARS, load, validate
from tests.data.benchmarks.report import evaluate, shared
from tests.data.curation_benchmark import benchmark
from tests.data.test_pdf import build_pdf, make_source, _text_content


class BenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = inputs()
        cls.refs = {r.key: r for r in references(cls.files)}
        cls.ref = cls.refs["spine.epub"]
        cls.result = engine("epub", "structure").extract(
            Source(cls.ref.source, cls.files[cls.ref.key]))

    def test_frozen_cases_and_deterministic_replay_without_external_tools(self):
        forbidden = {"torch", "transformers", "unsloth", "pytesseract", "easyocr"}
        before = set(sys.modules)
        with (patch("socket.socket.connect", side_effect=AssertionError("network")),
              patch("socket.getaddrinfo", side_effect=AssertionError("dns")),
              patch("subprocess.Popen", side_effect=AssertionError("process"))):
            first = synthetic()
            second = synthetic()
        self.assertFalse((set(sys.modules) - before) & forbidden)
        self.assertEqual(review(first), [])
        self.assertEqual(first["summary"]["evaluated"], [24, 24])
        for report in (first, second):
            del report["seconds"]
        self.assertEqual(first, second)
        first["cases"]["spine.epub"]["structure"]["counts"]["anchor_recall"][0] = 0
        self.assertIn("frozen_cases_changed", review(first))

    def test_legacy_reference(self):
        result = benchmark()
        self.assertEqual(result["dataset"], "synthetic-1")
        self.assertEqual(len(result["results"]["layout"]["edits"]), 5)
        self.assertEqual(result["results"]["structure"]["cer"], 0)
        self.assertEqual(result["results"]["structure"]["wer"], 0)

    def test_order_omission_anchor_and_literal_whitespace(self):
        ref, result = self.ref, self.result
        base = score(ref, result)
        a, b = ref.leaves
        for variant, metric in [
            (replace(ref, leaves=(b, a)), "block_order"),
            (replace(ref, leaves=(a, b, b)), "block_recall"),
            (replace(ref, leaves=(a, replace(b, locator="wrong"))), "anchor_precision"),
            (replace(ref, leaves=(a, replace(b, page=3))), "anchor_recall"),
            (replace(ref, text=ref.text + " extra"), "normalized_wer"),
        ]:
            with self.subTest(metric=metric):
                self.assertIn(metric, regressions(base, score(variant, result)))
        changed = score(replace(ref, text=ref.text.replace("\n\n", " ")), result)
        self.assertEqual(changed["normalized_cer"][0], 0)
        self.assertGreater(changed["literal_cer"][0], 0)

    def test_abstention_failure_and_wrong_reason(self):
        ref = self.refs["image.pdf"]
        failed = engine("pdf", "layout").extract(Source(ref.source, self.files[ref.key]))
        self.assertEqual(score(ref, failed)["decision_accuracy"], [1, 1])
        self.assertEqual(score(self.refs["truncated.epub"], failed)["decision_accuracy"], [0, 1])
        self.assertEqual(score(ref, self.result)["false_accept"], [1, 1])
        loss = score(self.ref, failed)
        self.assertEqual(loss["literal_cer"], [len(self.ref.text)] * 2)
        self.assertEqual(loss["anchor_precision"], [0, 0])
        self.assertEqual(loss["coverage"], [0, 1])
        raw = build_pdf([{"content": _text_content("Uno")},
                         {"image": True, "content": b"/Im0 Do"}])
        partial = engine("pdf", "layout").extract(make_source(raw))
        self.assertIs(partial.state, ExtractionState.PARTIAL)
        metrics = score(self.refs["columns.pdf"], partial)
        self.assertEqual(metrics["abstention"], [1, 1])
        self.assertEqual(metrics["coverage"], [0, 1])
        self.assertIn("coverage", regressions(score(self.ref, self.result), metrics))

    def test_no_authority_from_other_purposes_or_stale_record(self):
        read = Mock()
        ref = self.ref
        training = SourcePermission(purpose=PermissionPurpose.TRAINING, status=PermissionStatus.ALLOWED)
        denied = replace(ref.source, permissions=(training,))
        for record, reason in ((denied, "denied"), (None, "missing"),
                               (replace(ref.source, license=None), "denied")):
            r = replace(ref, source=record or ref.source)
            self.assertEqual(load(r, lambda _: record, read), (None, reason))
        self.assertEqual(load(ref, lambda _: denied, read), (None, "stale"))
        read.assert_not_called()
        self.assertEqual(load(ref, lambda _: ref.source, lambda _: b"other")[1], "hash_mismatch")

    def test_no_private_diagnostics_or_success_for_unavailable_material(self):
        ref = replace(self.ref, key="private-key-label", profile="private-category")
        failed = Mock(side_effect=RuntimeError("sensitive detail"))
        report = evaluate("private-version", [ref], failed, self.files.get)
        self.assertEqual(report["summary"]["evaluated"], [0, 1])
        self.assertEqual(report["summary"]["metrics"]["layout"], {})
        self.assertNotIn("sensitive detail", json.dumps(report))
        self.assertNotIn("private", json.dumps(shared(report)))
        self.assertEqual(shared(report)["excluded"], {"unavailable": 1})

    def test_validation_precedes_io_and_only_selected_split_is_read(self):
        other = self.refs["verse.txt"]
        dev = replace(other, split="dev")
        for bad in (replace(dev, group=self.ref.group),
                    replace(dev, source=self.ref.source), replace(dev, key=self.ref.key),
                    replace(dev, text="x" * (MAX_CHARS + 1))):
            with self.assertRaises(ValueError):
                validate([self.ref, bad])
        resolver = Mock(return_value=dev.source)
        report = evaluate("trial", [self.ref, dev], resolver, self.files.get, split="dev")
        resolver.assert_called_once_with(dev.key)
        self.assertEqual(report["summary"]["evaluated"], [1, 1])

    def test_selector_abstention_and_failed_backend_are_distinct(self):
        from mason.data.extractors.pdf_backends import PageAttempt
        from tests.data.benchmarks.engines import POLICIES
        ref = self.refs["compound.pdf"]
        opts = {**POLICIES["structure"], "fallback_backends": ("pypdfium2",),
                "compare_pages": True}
        for attempt, expected in [
            (PageAttempt("pypdfium2", "test", 1, "text_layer", "failed", reason="timeout"), 0),
            (PageAttempt("pypdfium2", "test", 1, "text_layer", "text", "Other"), 1),
        ]:
            with (patch("tests.data.benchmarks.report.comparisons", return_value={"alt": opts}),
                  patch("mason.data.extractors.pdf_backends.attempt", return_value=attempt)):
                report = evaluate("trial", [ref], lambda _: ref.source, self.files.get, backends=True)
            alt = report["cases"][ref.key]["alt"]
            self.assertEqual(alt["counts"]["selector_abstentions"], [expected, 1])
            self.assertEqual(alt["counts"]["backend_failures"], [1 - expected, 1])
            self.assertEqual(alt["backend_errors"], {} if expected else {"timeout": 1})
            self.assertNotIn("Other", json.dumps(report))

    def test_archive_quotas_traversal_and_active_content(self):
        from mason.data import EpubExtractor
        from mason.data.extractors.archive import ArchiveLimits
        from tests.data.test_structured_archives import EPUB
        with (patch("socket.socket.connect", side_effect=AssertionError("network")),
              patch("subprocess.Popen", side_effect=AssertionError("process"))):
            for raw in (archive({**EPUB, "../outside": "restricted-marker"}),
                        self.files["truncated.epub"]):
                result = EpubExtractor().extract(make_source(raw))
                self.assertIs(result.state, ExtractionState.FAILED)
                self.assertNotIn("restricted-marker", str(result.diagnostics))
            result = EpubExtractor(limits=ArchiveLimits(max_entries=1)).extract(
                make_source(self.files["spine.epub"]))
            self.assertIs(result.state, ExtractionState.FAILED)
            html = b'<script>restricted-marker</script><p>Hello</p><img src="https://example.invalid/">'
            result = engine("html", "layout").extract(make_source(html))
            self.assertEqual([b.text for b in result.document.leaves()], ["Hello"])
            self.assertNotIn("restricted-marker", str(result.diagnostics))
