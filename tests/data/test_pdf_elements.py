"""CORPUS-19 literal PDF elements and conservative abstention."""
import unittest
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from mason.contracts import ContractError
from mason.data import (PdfExtractor, SnapshotStore, load_config_yaml,
                        render_document_markdown, render_document_txt,
                        run_pipeline, verify_run)
from mason.data.config import PdfExtractionConfig
from mason.data.extractors.pdf_elements import validate_document_elements
from tests.data.test_pdf import (build_pdf, make_record, make_source,
                                 training_permission, _config_yaml, _pdf_string)


def _ops(*items):
    return b" ".join(
        b"BT /F1 12 Tf " + str(x).encode() + b" " + str(y).encode()
        + b" Td " + _pdf_string(text) + b" Tj ET"
        for x, y, text in items)


class PdfElementTests(unittest.TestCase):
    def extract(self, *items, structure=True):
        raw = build_pdf([{"content": _ops(*items)}])
        return PdfExtractor(layout=True, elements=True,
                            structure=structure).extract(make_source(raw))

    def test_irregular_delimited_rows_preserve_cell_text(self):
        rows = ("Nombre | Precio", "Pan | 20 | USD")
        result = self.extract((20, 220, rows[0]), (20, 198, rows[1]))
        self.assertNotIn("table", [b.kind for b in result.document.blocks[0].children])
        for row in rows:
            self.assertEqual(render_document_txt(result.document).text.count(row), 1)

    def test_literal_table_consumes_rows_once(self):
        result = self.extract((20, 220, "A | B"), (20, 198, "1 | 2"))
        page = result.document.blocks[0]
        table = page.children[0]
        self.assertEqual(table.kind, "table")
        self.assertEqual([[cell.text for cell in row.children]
                          for row in table.children], [["A", "B"], ["1", "2"]])
        self.assertEqual([row.attributes["source_text"] for row in table.children],
                         ["A | B", "1 | 2"])
        self.assertEqual(render_document_txt(result.document).text.count("A"), 1)
        self.assertEqual(render_document_markdown(result.document).text.count("B"), 1)
        self.assertEqual(result.diagnostics[0].details["coverage"]["elements"]
                         ["tables"], 1)

    def test_unmarked_columns_and_single_row_abstain(self):
        columns = self.extract((20, 220, "A"), (170, 220, "B"),
                               (20, 198, "1"), (170, 198, "2"))
        self.assertFalse(any(child.kind == "table"
                             for child in columns.document.blocks[0].children))
        one = self.extract((20, 220, "A | B"))
        self.assertEqual(one.diagnostics[0].details["coverage"]["elements"]
                         ["uncertain"][0]["reason"], "table_rows_unverified")
        self.assertNotIn("A | B", str(one.diagnostics[0].details["coverage"]
                                     ["elements"]["uncertain"]))

    def test_anchored_note_caption_and_literal_formula(self):
        result = self.extract((20, 220, "See [1] and Figure 1"),
                              (20, 180, "[1] Source note"),
                              (20, 145, "Figure 1: Caption text"),
                              (20, 100, "$$x + y = z$$"))
        kinds = [child.kind for child in result.document.blocks[0].children]
        self.assertIn("footnote", kinds)
        self.assertIn("caption", kinds)
        self.assertIn("equation", kinds)
        text = render_document_txt(result.document).text
        self.assertEqual(text.count("Source note"), 1)
        self.assertEqual(text.count("x + y = z"), 1)
        for child in result.document.blocks[0].children:
            if child.kind in {"footnote", "caption"}:
                self.assertIn(child.attributes["anchor_block_id"],
                              {item.block_id for item in result.document.blocks[0].children})

    def test_unanchored_note_and_unclosed_formula_remain_text(self):
        result = self.extract((20, 220, "[1] Note without reference"),
                              (20, 180, "$$unclosed"))
        self.assertFalse(any(child.kind in {"footnote", "equation"}
                             for child in result.document.blocks[0].children))
        report = result.diagnostics[0].details["coverage"]["elements"]
        self.assertEqual(len(report["uncertain"]), 2)
        self.assertIn("$$unclosed", render_document_txt(result.document).text)

    def test_duplicate_note_destinations_and_empty_cells_abstain(self):
        result = self.extract((20, 220, "See [1]"),
                              (20, 180, "[1] First"),
                              (20, 150, "[1] Second"),
                              (20, 100, "A || B"),
                              (20, 78, "1 | 2"))
        self.assertFalse(any(item.kind in {"footnote", "table"}
                             for item in result.document.blocks[0].children))
        self.assertEqual(render_document_txt(result.document).text.count("[1]"), 3)

    def test_opt_in_requires_layout_and_preserves_old_revision(self):
        with self.assertRaises(ValueError):
            PdfExtractor(elements=True)
        with self.assertRaises(Exception):
            PdfExtractionConfig(elements=True)
        raw = build_pdf([{"content": _ops((20, 220, "A | B"),
                                         (20, 198, "1 | 2"))}])
        old = PdfExtractor(layout=True).extract(make_source(raw)).document
        new = PdfExtractor(layout=True, elements=True).extract(make_source(raw)).document
        self.assertNotEqual(old.revision.revision_id, new.revision.revision_id)

    def test_pipeline_snapshot_and_run_verifier(self):
        raw = build_pdf([{"content": _ops((20, 220, "A | B"),
                                         (20, 198, "1 | 2"))}])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "docs/elements.pdf").write_bytes(raw)
            path = root / "config.yaml"
            path.write_text(_config_yaml(training=False).replace(
                "      max_pages: 100",
                "      layout: true\n      structure: true\n"
                "      elements: true\n      max_pages: 100"), encoding="utf-8")
            config = load_config_yaml(path, authorized_root=root)
            result = run_pipeline(config, run_id="pdf-elements-run",
                                  sources={"elements.pdf": make_record(
                                      raw, "doc-elements", training_permission())})
            snapshot = result.document_ir_manifest.documents[0].snapshot
            document = SnapshotStore(config.project.storage_root,
                                     project_id="proj1").read(snapshot)
            self.assertEqual(document.blocks[0].children[0].kind, "table")
            verify_run(result.run_dir, config.project.storage_root)

    def test_receipt_validation_rejects_changed_cell(self):
        result = self.extract((20, 220, "A | B"), (20, 198, "1 | 2"))
        page = result.document.blocks[0]
        table = page.children[0]
        row = table.children[0]
        changed = replace(row.children[0], text="changed")
        changed_row = replace(row, children=(changed, *row.children[1:]))
        changed_table = replace(table, children=(changed_row, *table.children[1:]))
        changed_page = replace(page, children=(changed_table, *page.children[1:]))
        with self.assertRaises(ContractError):
            validate_document_elements(SimpleNamespace(blocks=(changed_page,)))
