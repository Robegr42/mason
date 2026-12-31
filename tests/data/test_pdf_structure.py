"""CORPUS-18 paragraph and repeated-layer decisions."""
import unittest
import tempfile
import os
from pathlib import Path
from unittest.mock import patch

from mason.data import (PdfExtractor, SnapshotStore, load_config_yaml,
                        render_document_txt, run_pipeline, verify_run)
from mason.data.config import PdfExtractionConfig
from tests.data.test_pdf import (build_pdf, make_record, make_source,
                                 training_permission, _config_yaml, _pdf_string)
from tests.data.test_pdf_repair import (_damaged_pdf, _valid_two_page_pdf,
                                       _write_fake_qpdf, _repair_config,
                                       _path_with)


def _ops(*items: tuple[int, int, str]) -> bytes:
    return b" ".join(
        b"BT /F1 12 Tf " + str(x).encode() + b" " + str(y).encode()
        + b" Td " + _pdf_string(text) + b" Tj ET"
        for x, y, text in items)


class PdfStructureTests(unittest.TestCase):
    def test_page_break_does_not_authorize_dehyphenation(self):
        raw = build_pdf([{"content": _ops((215, 40, "recupera-"))},
                         {"content": _ops((20, 240, "ción"))}])
        doc = PdfExtractor(layout=True, structure=True).extract(make_source(raw)).document
        self.assertEqual([(b.page, b.text) for b in doc.leaves()], [(1, "recupera-"), (2, "ción")])

    def test_joins_lines_and_preserves_lexical_hyphen(self):
        raw = build_pdf([{"content": _ops(
            (215, 180, "recupera-"), (20, 164, "ción"),
            (20, 100, "un guion-"), (20, 84, "léxico"))}])
        result = PdfExtractor(layout=True, structure=True).extract(
            make_source(raw))
        text = render_document_txt(result.document).text
        self.assertIn("recuperación", text)
        self.assertIn("un guion- léxico", text)
        report = result.diagnostics[0].details["coverage"]["structure"]
        self.assertEqual(report["dehyphenated"], 1)
        self.assertEqual(report["joined_lines"], 2)

    def test_repeated_margin_text_does_not_remove_body_occurrence(self):
        pages = []
        for n in range(3):
            entries = [(20, 275, "Cabecera"),
                       (20, 200, f"Cuerpo {n}"),
                       (20, 30, f"Página {n+1}")]
            if n == 1:
                entries.append((20, 150, "Cabecera"))
            pages.append({"content": _ops(*entries)})
        raw = build_pdf(pages)
        result = PdfExtractor(layout=True, structure=True).extract(
            make_source(raw))
        text = render_document_txt(result.document).text
        self.assertEqual(text.count("Cabecera"), 1)
        self.assertNotIn("Página", text)
        report = result.diagnostics[0].details["coverage"]["structure"]
        self.assertEqual(len(report["suppressed"]), 6)
        self.assertTrue(all("text_sha256" in item and "text" not in item
                            for item in report["suppressed"]))

    def test_duplicate_layer_is_removed_but_distinct_position_remains(self):
        raw = build_pdf([{"content": _ops(
            (20, 180, "Repetido"), (20, 180, "Repetido"),
            (20, 100, "Repetido"))}])
        layout = PdfExtractor(layout=True).extract(make_source(raw))
        self.assertEqual(len(layout.document.blocks[0].children), 3)
        structured = PdfExtractor(layout=True, structure=True).extract(
            make_source(raw))
        self.assertEqual(render_document_txt(structured.document).text.count(
            "Repetido"), 2)
        suppressed = structured.diagnostics[0].details["coverage"][
            "structure"]["suppressed"]
        self.assertEqual([item["reason"] for item in suppressed],
                         ["duplicate_layer"])

    def test_list_lines_and_unstable_margins_are_preserved(self):
        pages = []
        for n, y in enumerate((275, 260, 245)):
            pages.append({"content": _ops(
                (20, y, "Encabezado"),
                (20, 180, "• primer punto"),
                (20, 164, "• segundo punto"),
                (20, 100, f"Cuerpo {n}"))})
        raw = build_pdf(pages)
        result = PdfExtractor(layout=True, structure=True).extract(
            make_source(raw))
        text = render_document_txt(result.document).text
        self.assertEqual(text.count("Encabezado"), 3)
        self.assertEqual(text.count("• primer punto"), 3)
        self.assertEqual(text.count("• segundo punto"), 3)

    def test_short_verse_like_lines_keep_their_break(self):
        raw = build_pdf([{"content": _ops(
            (20, 180, "Brilla la luna"),
            (20, 164, "Calla el mar"))}])
        document = PdfExtractor(layout=True, structure=True).extract(
            make_source(raw)).document
        self.assertEqual([item.text for item in document.blocks[0].children],
                         ["Brilla la luna", "Calla el mar"])

    def test_requires_layout_and_abstains_when_layout_does(self):
        with self.assertRaises(ValueError):
            PdfExtractor(structure=True)
        with self.assertRaises(Exception):
            PdfExtractionConfig(structure=True)
        raw = build_pdf([{"content": _ops((20, 180, "Una línea"))}])
        from unittest.mock import patch
        with patch("mason.data.extractors.pdf_layout._position",
                   side_effect=ValueError("invalid_geometry")):
            result = PdfExtractor(layout=True, structure=True).extract(
                make_source(raw))
        self.assertEqual(result.document.blocks[0].text, "Una línea")
        self.assertEqual(result.diagnostics[0].details["coverage"][
            "structure"]["pages_abstained"], 1)

    def test_pipeline_snapshot_view_and_run_verification(self):
        raw = build_pdf([{"content": _ops((20, 180, "Línea primera suficientemente larga"),
                                          (20, 164, "Línea dos"))}])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "docs/structured.pdf").write_bytes(raw)
            config_path = root / "config.yaml"
            config_path.write_text(
                _config_yaml(training=False).replace(
                    "      max_pages: 100",
                    "      layout: true\n      structure: true\n      max_pages: 100"),
                encoding="utf-8")
            config = load_config_yaml(config_path, authorized_root=root)
            result = run_pipeline(
                config, run_id="pdf-structure-run",
                sources={"structured.pdf": make_record(
                    raw, "doc-structured", training_permission())})
            store = SnapshotStore(config.project.storage_root,
                                  project_id="proj1")
            snapshot = result.document_ir_manifest.documents[0].snapshot
            document = store.read(snapshot)
            self.assertEqual(document.blocks[0].children[0].kind,
                             "paragraph")
            self.assertIn("Línea primera suficientemente larga Línea dos",
                          render_document_txt(document).text)
            verify_run(result.run_dir, config.project.storage_root)

    def test_repaired_source_keeps_lineage_after_structure(self):
        raw = _damaged_pdf(_valid_two_page_pdf())
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            bin_dir = work / "bin"
            _write_fake_qpdf(bin_dir, "repair")
            root, config = _repair_config(
                work, extra="      layout: true\n      structure: true")
            (root / "docs/damaged.pdf").write_bytes(raw)
            with patch.dict(os.environ, _path_with(bin_dir)):
                result = run_pipeline(
                    config, run_id="repair-structure",
                    sources={"damaged.pdf": make_record(
                        raw, "doc-repaired-structured",
                        training_permission())})
            snapshot = result.document_ir_manifest.documents[0].snapshot
            document = SnapshotStore(config.project.storage_root,
                                     project_id="proj1").read(snapshot)
            self.assertTrue(all("source_repair" in provenance.attributes
                                for page in document.blocks
                                for leaf in page.leaves()
                                for provenance in leaf.provenance))
            verify_run(result.run_dir, config.project.storage_root)
