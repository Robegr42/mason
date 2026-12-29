"""Synthetic PDF extraction, coverage, limits and pipeline tests."""
from io import BytesIO
import builtins
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from mason.contracts import (ContractError, PermissionPurpose,
                             PermissionStatus, SourcePermission, SourceRecord,
                             SourceStatus, sha256_bytes)
from mason.data import (Document, ExtractionState, InventoryRequest,
                        PdfExtractor, SnapshotStore, Source, SplitAssignment,
                        inventory, iter_jsonl_records, load_config_data,
                        load_config_yaml, load_report_entries,
                        render_document_markdown, render_document_txt,
                        run_pipeline, verify_document_view, verify_run)
from mason.data.config import ExtractionConfig, PdfExtractionConfig


def _pdf_string(text: str) -> bytes:
    raw = text.encode("cp1252")
    raw = raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
    return b"(" + raw + b")"


def _text_content(text: str, *, y: int = 100) -> bytes:
    return (b"BT /F1 12 Tf 20 " + str(y).encode("ascii") + b" Td "
            + _pdf_string(text) + b" Tj ET")


def _two_lines(first: str, second: str) -> bytes:
    return (b"BT /F1 12 Tf 20 140 Td " + _pdf_string(first) + b" Tj "
            b"0 -16 Td " + _pdf_string(second) + b" Tj ET")


def build_pdf(pages, *, info_title: str | None = None,
              version: bytes = b"1.4") -> bytes:
    """Build a minimal deterministic PDF with synthetic objects and xref."""
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_num = add(b"")
    pages_num = add(b"")
    font_num = add(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>"
    )
    info_num = None
    if info_title is not None:
        info_num = add(b"<< /Title (" + info_title.encode("ascii")
                       + b") /Author (Metadato Autor) >>")
    page_nums: list[int] = []
    for page in pages:
        content = page.get("content")
        image_num = None
        if page.get("image"):
            image_num = add(
                b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 "
                b"/ColorSpace /DeviceGray /BitsPerComponent 8 /Length 1 >>\n"
                b"stream\n\x80\nendstream"
            )
        content_num = None
        if content is not None:
            data = content
            filter_entry = b""
            if page.get("compress"):
                data = zlib.compress(content)
                filter_entry = b" /Filter /FlateDecode"
            content_num = add(
                b"<< /Length " + str(len(data)).encode("ascii")
                + filter_entry + b" >>\nstream\n" + data + b"\nendstream"
            )
        resources = b"<< /Font << /F1 " + str(font_num).encode("ascii") + b" 0 R >>"
        if image_num is not None:
            resources += (b" /XObject << /Im0 "
                          + str(image_num).encode("ascii") + b" 0 R >>")
        resources += b" >>"
        entries = [
            b"/Type /Page",
            b"/Parent " + str(pages_num).encode("ascii") + b" 0 R",
            b"/MediaBox [0 0 300 300]",
            b"/Resources " + resources,
            b"/Contents " + (str(content_num).encode("ascii") + b" 0 R"
                             if content_num is not None else b"[]"),
        ]
        if "rotate" in page:
            entries.append(b"/Rotate " + str(page["rotate"]).encode("ascii"))
        page_nums.append(add(b"<< " + b" ".join(entries) + b" >>"))
    objects[catalog_num - 1] = (
        b"<< /Type /Catalog /Pages " + str(pages_num).encode("ascii") + b" 0 R >>"
    )
    objects[pages_num - 1] = (
        b"<< /Type /Pages /Kids ["
        + b" ".join(str(number).encode("ascii") + b" 0 R"
                    for number in page_nums)
        + b"] /Count " + str(len(page_nums)).encode("ascii") + b" >>"
    )
    output = bytearray(b"%PDF-" + version + b"\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output += (str(number).encode("ascii") + b" 0 obj\n" + body
                   + b"\nendobj\n")
    xref = len(output)
    output += b"xref\n0 " + str(len(objects) + 1).encode("ascii") + b"\n"
    output += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        output += ("%010d 00000 n \n" % offset).encode("ascii")
    trailer = (
        b"trailer\n<< /Size " + str(len(objects) + 1).encode("ascii")
        + b" /Root " + str(catalog_num).encode("ascii") + b" 0 R"
    )
    if info_num is not None:
        trailer += b" /Info " + str(info_num).encode("ascii") + b" 0 R"
    trailer += (b" >>\nstartxref\n" + str(xref).encode("ascii")
                + b"\n%%EOF\n")
    output += trailer
    return bytes(output)


def make_record(raw: bytes, document_id: str = "doc-pdf", permissions=()):
    return SourceRecord(
        project_id="proj1",
        source_id="s-" + document_id,
        source_revision="v1",
        source_type="application",
        source_sha256=sha256_bytes(raw),
        document_id=document_id,
        permissions=permissions,
        status=SourceStatus.ACCEPTED,
    )


def make_source(raw: bytes, document_id: str = "doc-pdf", permissions=()):
    record = make_record(raw, document_id, permissions)
    return Source(record, raw)


def training_permission():
    return (SourcePermission(purpose=PermissionPurpose.TRAINING,
                             status=PermissionStatus.ALLOWED),)


def _config_yaml(*, formats='["pdf"]', include='["*.pdf"]',
                 pdf_options=True, allow_partial=False,
                 training=True, text_format="markdown",
                 max_pages=100, max_stream_bytes=1048576,
                 max_output_chars=1048576) -> str:
    pdf_block = ""
    if pdf_options:
        pdf_block = f"""    pdf:
      max_pages: {max_pages}
      max_stream_bytes: {max_stream_bytes}
      max_output_chars: {max_output_chars}
"""
    return f'''schema_version: "1.1"
project:
  id: "proj1"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: {include}
data_curation:
  extraction:
    allow_partial_documents: {str(allow_partial).lower()}
    formats: {formats}
{pdf_block}  views:
    document_ir:
      enabled: true
    training_corpus:
      enabled: {str(training).lower()}
      output:
        format: "jsonl"
        text_format: "{text_format}"
        compression: "none"
        include_metadata: true
        max_record_bytes: 33554432
'''


class PdfExtractorTests(unittest.TestCase):
    def test_digital_pdf_pages_provenance_coverage_and_views(self):
        raw = build_pdf([
            {"content": _two_lines("Primera pagina", "Hola mundo")},
            {"content": _text_content("Segunda pagina: café € —"),
             "rotate": 90},
        ], info_title="Titulo que no es cuerpo")
        result = PdfExtractor().extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        document = result.document
        self.assertFalse(document.partial)
        self.assertEqual([block.kind for block in document.blocks],
                         ["pdf_page", "pdf_page"])
        self.assertEqual([block.page for block in document.blocks], [1, 2])
        self.assertEqual([block.locator for block in document.blocks],
                         ["pdf:page[1]", "pdf:page[2]"])
        self.assertIn("Primera pagina", document.blocks[0].text)
        self.assertIn("Hola mundo", document.blocks[0].text)
        self.assertIn("Segunda pagina: café € —", document.blocks[1].text)
        self.assertEqual(document.blocks[1].attributes["rotation"], 90)
        for block in document.blocks:
            provenance = block.provenance[0]
            self.assertEqual(provenance.page, block.page)
            self.assertEqual(provenance.locator, block.locator)
            self.assertEqual(provenance.extractor, "pdf")
            self.assertEqual(provenance.extractor_version, "1.0")
            self.assertEqual(provenance.attributes["engine"], "pypdf")
            self.assertEqual(provenance.attributes["mode"], "plain")
            self.assertEqual(block.attributes["engine"], "pypdf")
            self.assertIn("engine_version", block.attributes)
        coverage_diag = next(d for d in result.diagnostics
                             if d.code == "PDF_COVERAGE")
        coverage = coverage_diag.details["coverage"]
        self.assertEqual(coverage["total_pages"], 2)
        self.assertEqual(coverage["pages_with_text"], 2)
        self.assertTrue(coverage["complete"])
        self.assertFalse(coverage["partial"])
        self.assertEqual([p["status"] for p in coverage["pages"]],
                         ["text", "text"])
        self.assertEqual(coverage["engine"], "pypdf")
        self.assertEqual(coverage["engine_version"],
                         __import__("pypdf").__version__)
        rendered_txt = render_document_txt(document)
        rendered_md = render_document_markdown(document)
        verify_document_view(document, rendered_txt)
        verify_document_view(document, rendered_md)
        self.assertNotIn("Titulo que no es cuerpo", rendered_txt.text)
        self.assertNotIn("Metadato Autor", rendered_md.text)
        restored = Document.from_snapshot(document.snapshot())
        self.assertEqual(restored, document)
        # Different parser engine version or limits change the revision config.
        changed = PdfExtractor(max_pages=3).extract(make_source(raw))
        self.assertNotEqual(result.document.revision.config_sha256,
                            changed.document.revision.config_sha256)
        self.assertNotEqual(result.document.revision.revision_id,
                            changed.document.revision.revision_id)

    def test_existing_text_layer_over_image_is_read_without_recognition(self):
        raw = build_pdf([
            {"content": _text_content("Capa textual existente") + b" "
             + b"q 100 0 0 100 0 0 cm /Im0 Do Q", "image": True},
        ])
        result = PdfExtractor().extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(result.document.blocks[0].text,
                         "Capa textual existente")
        self.assertFalse(any(d.code in {"PDF_NO_TEXT_LAYER", "OCR_USED"}
                             for d in result.diagnostics))
        coverage = next(d for d in result.diagnostics
                        if d.code == "PDF_COVERAGE").details["coverage"]
        self.assertEqual(coverage["pages_with_text"], 1)
        self.assertEqual(coverage["pages_image_only"], 0)
        self.assertTrue(coverage["complete"])

    def test_image_only_vector_blank_and_mixed_coverage(self):
        image_only = build_pdf([
            {"content": b"q 100 0 0 100 0 0 cm /Im0 Do Q", "image": True},
        ])
        image_result = PdfExtractor().extract(make_source(image_only))
        self.assertEqual(image_result.state, ExtractionState.FAILED)
        self.assertEqual(image_result.diagnostics[0].code,
                         "PDF_NO_TEXT_LAYER")
        self.assertIn("PDF_PAGE_IMAGE_ONLY",
                      {d.code for d in image_result.diagnostics})
        self.assertIsNone(image_result.document)

        vector_only = build_pdf([{"content": b"0 0 1 1 re f"}])
        vector_result = PdfExtractor().extract(make_source(vector_only))
        self.assertEqual(vector_result.state, ExtractionState.FAILED)
        self.assertEqual(vector_result.diagnostics[0].code,
                         "PDF_NO_TEXT_LAYER")
        self.assertIn("PDF_PAGE_VECTOR_ONLY",
                      {d.code for d in vector_result.diagnostics})

        blank_only = build_pdf([{"content": b""}])
        blank_result = PdfExtractor().extract(make_source(blank_only))
        self.assertEqual(blank_result.state, ExtractionState.FAILED)
        self.assertEqual(blank_result.diagnostics[0].code,
                         "PDF_NO_TEXT_LAYER")
        self.assertIn("PDF_PAGE_EMPTY",
                      {d.code for d in blank_result.diagnostics})

        text_plus_blank = build_pdf([
            {"content": _text_content("Pagina con texto")},
            {"content": b""},
        ])
        complete = PdfExtractor().extract(make_source(text_plus_blank))
        self.assertEqual(complete.state, ExtractionState.COMPLETE)
        self.assertFalse(complete.document.partial)
        self.assertEqual(len(complete.document.blocks), 1)
        coverage = next(d for d in complete.diagnostics
                        if d.code == "PDF_COVERAGE").details["coverage"]
        self.assertEqual(coverage["pages_with_text"], 1)
        self.assertEqual(coverage["pages_empty"], 1)
        self.assertTrue(coverage["complete"])
        empty_diag = next(d for d in complete.diagnostics
                          if d.code == "PDF_PAGE_EMPTY")
        self.assertEqual(empty_diag.locator, "pdf:page[2]")
        self.assertEqual(empty_diag.severity.value, "info")

        unused_image = build_pdf([
            {"content": _text_content("Pagina con texto")},
            {"content": b"", "image": True},
        ])
        unused_result = PdfExtractor().extract(make_source(unused_image))
        self.assertEqual(unused_result.state, ExtractionState.COMPLETE)
        unused_coverage = next(
            d for d in unused_result.diagnostics if d.code == "PDF_COVERAGE"
        ).details["coverage"]
        self.assertEqual(unused_coverage["pages_empty"], 1)
        self.assertEqual(unused_coverage["pages_image_only"], 0)
        self.assertEqual(unused_coverage["pages"][1]["has_images"], False)

        unresolved_xobject = build_pdf([
            {"content": _text_content("Pagina con texto")},
            {"content": b"/Unknown Do", "image": True},
        ])
        unresolved_result = PdfExtractor().extract(make_source(unresolved_xobject))
        self.assertEqual(unresolved_result.state, ExtractionState.PARTIAL)
        unresolved_coverage = next(
            d for d in unresolved_result.diagnostics if d.code == "PDF_COVERAGE"
        ).details["coverage"]
        self.assertEqual(unresolved_coverage["pages_uncertain"], 1)
        self.assertEqual(unresolved_coverage["pages_image_only"], 0)

        mixed = build_pdf([
            {"content": _text_content("Parte legible")},
            {"content": b"q 100 0 0 100 0 0 cm /Im0 Do Q", "image": True},
        ])
        partial = PdfExtractor().extract(make_source(mixed))
        self.assertEqual(partial.state, ExtractionState.PARTIAL)
        self.assertTrue(partial.document.partial)
        self.assertEqual(len(partial.document.blocks), 2)
        self.assertEqual(partial.document.blocks[0].text, "Parte legible")
        self.assertFalse(partial.document.blocks[0].partial)
        self.assertIsNone(partial.document.blocks[1].text)
        self.assertTrue(partial.document.blocks[1].partial)
        self.assertEqual(partial.document.blocks[1].page, 2)
        self.assertEqual(partial.document.blocks[1].attributes["status"],
                         "image_only")
        codes = {d.code for d in partial.diagnostics}
        self.assertIn("PDF_PARTIAL_EXTRACTION", codes)
        self.assertIn("PDF_PAGE_IMAGE_ONLY", codes)
        coverage = next(d for d in partial.diagnostics
                        if d.code == "PDF_COVERAGE").details["coverage"]
        self.assertEqual(coverage["pages_with_text"], 1)
        self.assertEqual(coverage["pages_image_only"], 1)
        self.assertEqual(coverage["pages_without_text"], 1)
        self.assertFalse(coverage["complete"])
        self.assertTrue(coverage["partial"])
        restored = Document.from_snapshot(partial.document.snapshot())
        self.assertEqual(restored, partial.document)
        verify_document_view(partial.document,
                             render_document_txt(partial.document))
        verify_document_view(partial.document,
                             render_document_markdown(partial.document))

        uncertain = build_pdf([
            {"content": _text_content("Texto disponible")},
            {"content": b"BT /F1 12 Tf 20 100 Td () Tj ET"},
        ])
        uncertain_result = PdfExtractor().extract(make_source(uncertain))
        self.assertEqual(uncertain_result.state, ExtractionState.PARTIAL)
        self.assertIn("PDF_PAGE_UNCERTAIN",
                      {d.code for d in uncertain_result.diagnostics})
        self.assertEqual(uncertain_result.document.blocks[1].attributes["reason"],
                         "text_operators_without_text")

    def test_encrypted_corrupt_truncated_and_wrong_signature(self):
        from pypdf import PdfReader, PdfWriter
        raw = build_pdf([{"content": _text_content("Texto claro")}])
        writer = PdfWriter()
        writer.clone_document_from_reader(PdfReader(BytesIO(raw)))
        writer.encrypt("secreto")
        buffer = BytesIO()
        writer.write(buffer)
        encrypted = buffer.getvalue()
        self.assertEqual(PdfExtractor().extract(make_source(encrypted))
                         .diagnostics[0].code, "DOCUMENT_ENCRYPTED")
        truncated = raw[:len(raw) // 2]
        self.assertEqual(PdfExtractor().extract(make_source(truncated))
                         .diagnostics[0].code, "DOCUMENT_CORRUPTED")
        garbage = b"%PDF-1.4\nnot a real pdf\n"
        self.assertEqual(PdfExtractor().extract(make_source(garbage))
                         .diagnostics[0].code, "DOCUMENT_CORRUPTED")
        self.assertEqual(PdfExtractor().extract(make_source(b"no pdf"))
                         .diagnostics[0].code, "FORMAT_MISMATCH")
        no_id = SourceRecord(
            project_id="proj1", source_id="s-x", source_revision="v1",
            source_type="application", source_sha256=sha256_bytes(raw),
            status=SourceStatus.ACCEPTED,
        )
        self.assertEqual(PdfExtractor().extract(Source(no_id, raw))
                         .diagnostics[0].code, "DOCUMENT_ID_REQUIRED")

    def test_resource_limits_pages_stream_output_and_size(self):
        multi = build_pdf([
            {"content": _text_content("Uno")},
            {"content": _text_content("Dos")},
            {"content": _text_content("Tres")},
        ])
        limited = PdfExtractor(max_pages=2).extract(make_source(multi))
        self.assertEqual(limited.state, ExtractionState.FAILED)
        self.assertEqual(limited.diagnostics[0].code, "RESOURCE_LIMIT")
        self.assertEqual(limited.diagnostics[0].details["total_pages"], 3)

        bomb_content = (b"BT /F1 12 Tf 20 100 Td ("
                        + b"A" * 100_000 + b") Tj ET")
        bomb = build_pdf([{"content": bomb_content, "compress": True}])
        bomb_result = PdfExtractor(
            max_stream_bytes=4096, max_output_chars=2_000_000
        ).extract(make_source(bomb))
        self.assertEqual(bomb_result.state, ExtractionState.FAILED)
        self.assertEqual(bomb_result.diagnostics[0].code, "RESOURCE_LIMIT")

        raw = build_pdf([{"content": _text_content("Hola mundo")}])
        output_result = PdfExtractor(max_output_chars=5).extract(
            make_source(raw))
        self.assertEqual(output_result.diagnostics[0].code, "RESOURCE_LIMIT")
        size_result = PdfExtractor(max_bytes=10).extract(make_source(raw))
        self.assertEqual(size_result.diagnostics[0].code, "DOCUMENT_TOO_LARGE")

    def test_inventory_preflight_pdf_security_and_originals(self):
        raw = build_pdf([{"content": _text_content("Valido")}])
        truncated = raw[:len(raw) // 2]
        multi = build_pdf([
            {"content": _text_content("Uno")},
            {"content": _text_content("Dos")},
        ])
        from pypdf import PdfReader, PdfWriter
        writer = PdfWriter()
        writer.clone_document_from_reader(PdfReader(BytesIO(raw)))
        writer.encrypt("secreto")
        buffer = BytesIO()
        writer.write(buffer)
        encrypted = buffer.getvalue()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {"ok.pdf": raw, "bad.pdf": truncated,
                     "enc.pdf": encrypted, "multi.pdf": multi}
            for name, data in files.items():
                (root / name).write_bytes(data)
            entries = {e.path: e for e in inventory(InventoryRequest(root))}
            self.assertEqual(entries["ok.pdf"].state, "admissible")
            self.assertEqual(entries["ok.pdf"].format, "pdf")
            self.assertEqual(entries["bad.pdf"].state, "rejected")
            self.assertEqual(entries["bad.pdf"].diagnostics[0].code,
                             "DOCUMENT_CORRUPTED")
            self.assertEqual(entries["enc.pdf"].diagnostics[0].code,
                             "DOCUMENT_ENCRYPTED")
            limited = {e.path: e for e in inventory(
                InventoryRequest(root, include=("multi.pdf",),
                                 max_pdf_pages=1))}
            self.assertEqual(limited["multi.pdf"].diagnostics[0].code,
                             "RESOURCE_LIMIT")
            for name, data in files.items():
                self.assertEqual((root / name).read_bytes(), data)

    def test_no_ocr_vision_render_network_or_external_processes(self):
        raw = build_pdf([{"content": _text_content("Texto normal")}])
        image = build_pdf([
            {"content": b"q 100 0 0 100 0 0 cm /Im0 Do Q", "image": True},
        ])
        mixed = build_pdf([
            {"content": _text_content("Texto normal")},
            {"content": b"q 100 0 0 100 0 0 cm /Im0 Do Q", "image": True},
        ])
        forbidden = {
            "pytesseract", "easyocr", "paddleocr", "ocrmypdf", "pypdfium2",
            "pdfminer", "fitz", "pymupdf", "requests", "urllib3", "httpx",
            "aiohttp",
        }
        attempted = []
        real_import = builtins.__import__

        def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
            root = name.split(".")[0]
            if root in forbidden:
                attempted.append(root)
                raise ModuleNotFoundError(f"blocked {root}")
            return real_import(name, globals, locals, fromlist, level)

        with patch("builtins.__import__", side_effect=guarded_import), \
                patch("subprocess.run", side_effect=AssertionError("process")), \
                patch("subprocess.Popen", side_effect=AssertionError("process")), \
                patch("os.system", side_effect=AssertionError("process")), \
                patch("os.popen", side_effect=AssertionError("process")), \
                patch("socket.create_connection",
                      side_effect=AssertionError("network")):
            for payload in (raw, image, mixed):
                PdfExtractor().extract(make_source(payload))
            PdfExtractor().extract(make_source(b"%PDF-1.4\ntruncated"))
        self.assertEqual(attempted, [])
        self.assertFalse(forbidden & set(sys.modules))

    def test_config_options_validation_digest_and_forbidden_ocr(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            cfg = root / "config.yaml"
            cfg.write_text(_config_yaml(), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            self.assertEqual(config.extraction.formats, ("pdf",))
            self.assertEqual(config.extraction.pdf,
                             PdfExtractionConfig(max_pages=100,
                                                 max_stream_bytes=1048576,
                                                 max_output_chars=1048576))
            extraction = config.effective_dict()["data_curation"]["extraction"]
            self.assertEqual(extraction["pdf"]["max_pages"], 100)
            changed = root / "changed.yaml"
            changed.write_text(_config_yaml(max_pages=101),
                               encoding="utf-8")
            self.assertNotEqual(
                config.effective_sha256,
                load_config_yaml(changed, authorized_root=root).effective_sha256)
            txt_cfg = root / "txt.yaml"
            txt_cfg.write_text(_config_yaml(formats='["txt"]',
                                            include='["*.txt"]',
                                            pdf_options=False),
                               encoding="utf-8")
            txt_config = load_config_yaml(txt_cfg, authorized_root=root)
            txt_extraction = txt_config.effective_dict()[
                "data_curation"]["extraction"]
            self.assertNotIn("pdf", txt_extraction)
            self.assertNotIn("formats", txt_extraction)

            for text, expected in (
                (_config_yaml(formats='["txt"]', include='["*.txt"]',
                              pdf_options=True), "CONFIG_INVALID"),
                (_config_yaml().replace('      max_pages: 100',
                                        '      max_pages: 0'), "CONFIG_INVALID"),
                (_config_yaml().replace('      max_pages: 100',
                                        '      unknown: 1'), "CONFIG_INVALID"),
                (_config_yaml(formats='["pdf", "pdf"]'), "CONFIG_INVALID"),
                (_config_yaml().replace('    formats: ["pdf"]',
                                        '    formats: ["pdf"]\n    pdf_ocr: true'),
                 "OCR_FORBIDDEN"),
                (_config_yaml().replace('    formats: ["pdf"]',
                                        '    formats: ["pdf"]\n    mode: "vision"'),
                 "OCR_FORBIDDEN"),
            ):
                bad = root / "bad.yaml"
                bad.write_text(text, encoding="utf-8")
                with self.assertRaises(ContractError) as ctx:
                    load_config_yaml(bad, authorized_root=root)
                self.assertEqual(ctx.exception.code, expected)
            with self.assertRaises(ContractError) as ctx:
                ExtractionConfig(formats=("txt",),
                                 pdf=PdfExtractionConfig(max_pages=2))
            self.assertEqual(ctx.exception.code, "CONFIG_INVALID")
            with self.assertRaises(ValueError):
                PdfExtractor(max_pages=0)
            with self.assertRaises(ValueError):
                PdfExtractor(max_stream_bytes=0)

    def test_pipeline_pdf_views_permissions_rejection_and_partial_gate(self):
        digital_raw = build_pdf([
            {"content": _text_content("Documento digital primero")},
            {"content": _text_content("Segunda pagina digital")},
        ], info_title="No es texto")
        denied_raw = build_pdf([{"content": _text_content("No exportar")}])
        mixed_raw = build_pdf([
            {"content": _text_content("Texto mixto aceptado")},
            {"content": b"q 100 0 0 100 0 0 cm /Im0 Do Q", "image": True},
        ])
        image_raw = build_pdf([
            {"content": b"q 100 0 0 100 0 0 cm /Im0 Do Q", "image": True},
        ])
        truncated_raw = digital_raw[:len(digital_raw) // 2]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            files = {
                "digital.pdf": digital_raw,
                "denied.pdf": denied_raw,
                "mixed.pdf": mixed_raw,
                "image.pdf": image_raw,
                "truncated.pdf": truncated_raw,
            }
            for name, data in files.items():
                (docs / name).write_bytes(data)
            cfg = root / "config.yaml"
            cfg.write_text(_config_yaml(), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            permission = training_permission()
            sources = {
                "digital.pdf": make_record(digital_raw, "doc-digital", permission),
                "denied.pdf": make_record(denied_raw, "doc-denied"),
                "mixed.pdf": make_record(mixed_raw, "doc-mixed", permission),
                "image.pdf": make_record(image_raw, "doc-image", permission),
                "truncated.pdf": make_record(truncated_raw, "doc-truncated",
                                             permission),
            }
            result = run_pipeline(
                config, run_id="pdf-run", sources=sources,
                splits={"digital.pdf": SplitAssignment(split=None)},
            )
            report = result.report
            self.assertEqual(report.extractor_name, "pdf")
            self.assertEqual(result.document_ir_manifest.extractor_name, "pdf")
            entries = {item["path"]: item for item in
                       load_report_entries(result.run_dir /
                                           "reports/documents.jsonl")}
            self.assertEqual(entries["digital.pdf"]["status"], "accepted")
            self.assertIsNone(entries["digital.pdf"]["split"])
            self.assertEqual(entries["denied.pdf"]["status"], "not_assigned")
            self.assertEqual(entries["denied.pdf"]["reason_code"],
                             "TRAINING_NOT_AUTHORIZED")
            self.assertEqual(entries["mixed.pdf"]["status"], "rejected")
            self.assertEqual(entries["mixed.pdf"]["reason_code"],
                             "PARTIAL_DOCUMENT")
            self.assertEqual(entries["image.pdf"]["status"], "rejected")
            self.assertEqual(entries["image.pdf"]["reason_code"],
                             "PDF_NO_TEXT_LAYER")
            self.assertEqual(entries["truncated.pdf"]["status"], "rejected")
            self.assertEqual(entries["truncated.pdf"]["reason_code"],
                             "DOCUMENT_CORRUPTED")
            store = SnapshotStore(config.project.storage_root,
                                  project_id="proj1")
            snapshots = {item.snapshot.document_id: item.snapshot
                         for item in result.document_ir_manifest.documents}
            self.assertEqual(set(snapshots), {"doc-digital", "doc-denied"})
            digital_doc = store.read(snapshots["doc-digital"])
            verify_document_view(digital_doc, render_document_txt(digital_doc))
            verify_document_view(digital_doc,
                                 render_document_markdown(digital_doc))
            training = result.training_corpus_manifest
            self.assertEqual(len(training.shards), 1)
            records = list(iter_jsonl_records(
                result.run_dir / "artifacts/training_corpus"
                / training.shards[0].path))
            self.assertEqual([record["id"] for record in records],
                             ["doc-digital"])
            self.assertIn("Documento digital primero", records[0]["text"])
            self.assertNotIn("No exportar", json.dumps(records))
            self.assertNotIn("Texto mixto aceptado", json.dumps(records))
            verify_run(result.run_dir, config.project.storage_root)

            # allow_partial_documents conserva la revisión parcial auditable,
            # pero nunca la asigna al corpus de entrenamiento.
            partial_cfg = root / "partial.yaml"
            partial_cfg.write_text(_config_yaml(allow_partial=True),
                                   encoding="utf-8")
            partial_config = load_config_yaml(partial_cfg, authorized_root=root)
            partial_result = run_pipeline(
                partial_config, run_id="pdf-partial",
                sources={"mixed.pdf": make_record(mixed_raw, "doc-mixed",
                                                  permission)},
                splits={"mixed.pdf": SplitAssignment(split="train",
                                                     split_group_id="g1")},
            )
            partial_entries = {item["path"]: item for item in
                               load_report_entries(
                                   partial_result.run_dir /
                                   "reports/documents.jsonl")}
            self.assertEqual(partial_entries["mixed.pdf"]["status"],
                             "not_assigned")
            self.assertEqual(partial_entries["mixed.pdf"]["reason_code"],
                             "PARTIAL_DOCUMENT")
            self.assertEqual(len(partial_result.document_ir_manifest.documents),
                             1)
            self.assertTrue(
                partial_result.document_ir_manifest.documents[0].snapshot.partial)
            self.assertFalse(partial_result.report.complete)
            verify_run(partial_result.run_dir,
                       partial_config.project.storage_root)

    def test_lightweight_import_does_not_load_pypdf(self):
        code = (
            "import sys\n"
            "import mason.data\n"
            "assert 'pypdf' not in sys.modules, 'pypdf imported eagerly'\n"
            "print('pdf-light-ok')\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(Path(__file__).resolve().parents[2]),
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("pdf-light-ok", completed.stdout)


if __name__ == "__main__":
    unittest.main()
