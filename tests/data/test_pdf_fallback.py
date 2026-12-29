"""Synthetic PDF fallback and selector regressions."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from mason.data.config import load_config_yaml
from mason.data.document import ExtractionState
from mason.data.extractors.pdf import PdfExtractor
from mason.data.extractors.pdf_backends import PageAttempt
from mason.data.extractors.pdf_selection import choose, signals

from tests.data.test_pdf import (build_pdf, make_source, _text_content,
                                 _config_yaml)


class PdfFallbackTests(unittest.TestCase):
    def test_legacy_accepted_page_does_not_invoke_alternative(self):
        raw = build_pdf([{"content": _text_content("Texto limpio")}])
        baseline = PdfExtractor().extract(make_source(raw))
        with patch("mason.data.extractors.pdf_backends.attempt",
                   side_effect=AssertionError("unexpected fallback")):
            enabled = PdfExtractor(
                fallback_backends=("pypdfium2",),
            ).extract(make_source(raw))
        self.assertEqual(baseline.document.blocks[0].text,
                         enabled.document.blocks[0].text)
        self.assertNotEqual(baseline.document.revision.config_sha256,
                            enabled.document.revision.config_sha256)

    def test_failed_primary_page_can_be_recovered_with_exact_provenance(self):
        raw = build_pdf([{"content": _text_content("Texto origen")},
                         {"content": _text_content("Otra página")}])
        def alternative(raw, backend, page, max_chars):
            return PageAttempt("pypdfium2", "5.16.1", page, "text_layer",
                               "text", "Texto recuperado" if page == 1
                               else "Otra página")

        with patch("mason.data.extractors.pdf_backends.attempt",
                   side_effect=alternative):
            result = PdfExtractor(
                fallback_backends=("pypdfium2",), compare_pages=True,
            ).extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.PARTIAL)
        # Divergent clean candidates cause abstention rather than replacement.
        self.assertIsNone(result.document.blocks[0].text)
        coverage = result.diagnostics[0].details["coverage"]
        self.assertEqual(coverage["fallback"]["attempted_pages"][0]["selected"],
                         None)

    def test_empty_primary_fallback_recovers_text_layer(self):
        raw = build_pdf([{"content": b"BT /F1 12 Tf ET"}])
        with patch("mason.data.extractors.pdf_backends.attempt",
                   return_value=PageAttempt(
                       "pdfminer.six", "20260107", 1, "text_layer", "text",
                       "Texto de capa")):
            result = PdfExtractor(
                fallback_backends=("pdfminer.six",),
            ).extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        block = result.document.blocks[0]
        self.assertEqual(block.text, "Texto de capa")
        self.assertEqual(block.provenance[0].attributes["engine"],
                         "pdfminer.six")

    def test_primary_page_exception_recovers_with_alternative(self):
        from pypdf._page import PageObject

        raw = build_pdf([{"content": _text_content("Texto original")}])
        with (patch.object(PageObject, "extract_text",
                           side_effect=ValueError("parser failure")),
              patch("mason.data.extractors.pdf_backends.attempt",
                    return_value=PageAttempt(
                        "pdfminer.six", "20260107", 1,
                        "text_layer", "text", "Texto alternativo"))):
            result = PdfExtractor(
                fallback_backends=("pdfminer.six",),
            ).extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(result.document.blocks[0].text, "Texto alternativo")

    def test_selector_abstains_on_divergence_and_unusable_unicode(self):
        a = PageAttempt("pypdf", "7.1", 1, "plain", "text", "(cid:12)")
        b = PageAttempt("pdfminer.six", "20260107", 1, "text_layer", "text",
                        "Texto claro")
        self.assertEqual(signals(a.text)["cid"], 1)
        self.assertEqual(choose(a, (b,)).selected, b)
        c = PageAttempt("pypdfium2", "5.16.1", 1, "text_layer", "text",
                        "Otro texto")
        self.assertEqual(choose(b, (c,)).reason, "divergent_candidates")

    def test_missing_optional_dependency_is_recorded(self):
        from mason.data.extractors.pdf_backends import attempt
        with patch("mason.data.extractors.pdf_backends.backend_version",
                   return_value=None):
            item = attempt(b"%PDF-", "pypdfium2", 1, 100)
        self.assertEqual(item.status, "missing")
        self.assertEqual(item.reason, "dependency_missing")

    def test_timeout_does_not_publish_candidate_text(self):
        from subprocess import TimeoutExpired
        from mason.data.extractors.pdf_backends import attempt
        with (patch("mason.data.extractors.pdf_backends.backend_version",
                    return_value="5.16.1"),
              patch("mason.data.extractors.pdf_backends.subprocess.run",
                    side_effect=TimeoutExpired("pdfium", 8))):
            item = attempt(b"%PDF-", "pypdfium2", 1, 100)
        self.assertEqual(item.status, "failed")
        self.assertEqual(item.reason, "timeout")
        self.assertEqual(item.text, "")

    def test_real_pdfminer_reads_existing_text_without_rendering(self):
        from mason.data.extractors.pdf_backends import attempt, backend_version
        if backend_version("pdfminer.six") is None:
            self.skipTest("optional pdfminer.six is not installed")
        raw = build_pdf([{"content": _text_content("Capa existente")}])
        item = attempt(raw, "pdfminer.six", 1, 1000)
        self.assertEqual(item.status, "text")
        self.assertIn("Capa existente", item.text)

    def test_real_pdfium_reads_empty_page_without_rendering(self):
        from io import BytesIO
        from pypdf import PdfWriter
        from mason.data.extractors.pdf_backends import attempt, backend_version

        if backend_version("pypdfium2") is None:
            self.skipTest("optional pypdfium2 is not installed")
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        output = BytesIO()
        writer.write(output)
        item = attempt(output.getvalue(), "pypdfium2", 1, 100)
        self.assertEqual(item.status, "empty")

    def test_config_activates_fallback_and_rejects_invalid_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            cfg = root / "config.yaml"
            base = _config_yaml()
            cfg.write_text(base, encoding="utf-8")
            old = load_config_yaml(cfg, authorized_root=root)
            cfg.write_text(base.replace(
                "      max_pages: 100",
                "      max_pages: 100\n"
                "      fallback_backends: [pdfminer.six]\n"
                "      max_fallback_pages: 2",
            ), encoding="utf-8")
            new = load_config_yaml(cfg, authorized_root=root)
            self.assertNotEqual(old.effective_sha256, new.effective_sha256)
            self.assertEqual(new.extraction.pdf.fallback_backends,
                             ("pdfminer.six",))
            cfg.write_text(base.replace(
                "      max_pages: 100",
                "      max_pages: 100\n"
                "      fallback_backends: [unknown]",
            ), encoding="utf-8")
            with self.assertRaises(Exception):
                load_config_yaml(cfg, authorized_root=root)

    def test_document_page_budget_abstains(self):
        raw = build_pdf([{"content": b"BT /F1 12 Tf ET"},
                         {"content": b"BT /F1 12 Tf ET"}])
        with patch("mason.data.extractors.pdf_backends.attempt",
                   return_value=PageAttempt(
                       "pdfminer.six", "20260107", 1,
                       "text_layer", "text", "Primera capa")):
            result = PdfExtractor(
                fallback_backends=("pdfminer.six",),
                max_fallback_pages=1,
            ).extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.PARTIAL)
        coverage = result.diagnostics[0].details["coverage"]
        self.assertEqual(
            coverage["fallback"]["attempted_pages"][1]["reason"],
            "page_budget_exhausted",
        )


if __name__ == "__main__":
    unittest.main()
