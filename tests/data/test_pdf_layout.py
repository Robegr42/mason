"""CORPUS-17 geometric ordering with synthetic PDF text layers."""
from io import BytesIO
import unittest
from unittest.mock import patch

from pypdf import PdfReader

from mason.data import (PdfExtractor, render_document_markdown,
                        render_document_txt)
from mason.data.config import PdfExtractionConfig
from mason.data.extractors.pdf_backends import PageAttempt
from mason.data.extractors.pdf_layout import build_layout
from tests.data.test_pdf import build_pdf, make_source, _pdf_string


def _columns() -> bytes:
    items = ((20, 220, "I1"), (170, 220, "D1"),
             (20, 190, "I2"), (170, 190, "D2"))
    return b" ".join(
        b"BT /F1 12 Tf " + str(x).encode() + b" " + str(y).encode()
        + b" Td " + _pdf_string(text) + b" Tj ET"
        for x, y, text in items)


class PdfLayoutTests(unittest.TestCase):
    def test_rotated_second_page_keeps_source_page(self):
        raw = build_pdf([{"content": _columns()}, {"content": _columns(), "rotate": 270}])
        doc = PdfExtractor(layout=True).extract(make_source(raw)).document
        for number, page in enumerate(doc.blocks, 1):
            self.assertEqual([b.text for b in page.children], ["I1", "I2", "D1", "D2"])
            self.assertEqual({b.page for b in page.children}, {number})
            self.assertTrue(all(f"page[{number}]" in b.locator for b in page.children))

    def test_two_columns_order_with_provenance_and_views(self):
        raw = build_pdf([{"content": _columns()}])
        old = PdfExtractor().extract(make_source(raw)).document
        result = PdfExtractor(layout=True).extract(make_source(raw))
        document = result.document
        self.assertEqual(old.blocks[0].kind, "pdf_page")
        self.assertIsNotNone(old.blocks[0].text)
        self.assertIsNone(document.blocks[0].text)
        children = document.blocks[0].children
        self.assertEqual([child.text for child in children],
                         ["I1", "I2", "D1", "D2"])
        self.assertEqual([child.attributes["column"] for child in children],
                         [0, 0, 1, 1])
        self.assertTrue(all(child.provenance[0].bbox_space
                            == "pdf-display-estimate-1" for child in children))
        self.assertNotEqual(old.revision.revision_id,
                            document.revision.revision_id)
        self.assertEqual(render_document_txt(document).text.count("I1"), 1)
        self.assertEqual(render_document_markdown(document).text.count("D2"), 1)
        self.assertEqual(result.diagnostics[0].details["coverage"]["layout"]
                         ["pages_ordered"], 1)

    def test_rotation_and_uncertain_geometry_abstain(self):
        raw = build_pdf([{"content": _columns(), "rotate": 90}])
        result = PdfExtractor(layout=True).extract(make_source(raw))
        self.assertEqual([item.text for item in result.document.blocks[0].children],
                         ["I1", "I2", "D1", "D2"])
        boxes = [child.provenance[0].bbox for child in
                 result.document.blocks[0].children]
        self.assertTrue(all(0 <= box[0] < 300 for box in boxes))

        page = PdfReader(BytesIO(raw)).pages[0]
        self.assertEqual(build_layout(page, "wrong", max_chars=100).reason,
                         "text_mismatch")
        single = build_pdf([{"content": b"BT /F1 12 Tf 20 100 Td "
                            + _pdf_string("Texto") + b" Tj ET"}])
        with patch("mason.data.extractors.pdf_layout._position",
                   side_effect=ValueError("unsupported_orientation")):
            uncertain = PdfExtractor(layout=True).extract(make_source(single))
        self.assertEqual(uncertain.document.blocks[0].text, "Texto")
        self.assertEqual(uncertain.diagnostics[0].details["coverage"]["layout"]
                         ["pages_abstained"], 1)

    def test_fallback_text_does_not_borrow_primary_geometry(self):
        raw = build_pdf([{"content": b"BT /F1 12 Tf ET"}])
        with patch("mason.data.extractors.pdf_backends.attempt",
                   return_value=PageAttempt("pdfminer.six", "test", 1,
                                            "text_layer", "text", "Alterno")):
            result = PdfExtractor(layout=True,
                                  fallback_backends=("pdfminer.six",)).extract(
                                      make_source(raw))
        self.assertEqual(result.document.blocks[0].text, "Alterno")
        self.assertEqual(result.diagnostics[0].details["coverage"]["layout"]
                         ["pages"][0]["reason"],
                         "selected_text_has_no_aligned_geometry")

    def test_config_opt_in_requires_boolean(self):
        self.assertFalse(PdfExtractionConfig().layout)
        with self.assertRaises(Exception):
            PdfExtractionConfig(layout="yes")
