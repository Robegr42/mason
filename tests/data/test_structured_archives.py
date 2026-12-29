"""Offline synthetic EPUB/DOCX regression and unsafe archive cases."""
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from mason.contracts import SourceRecord, SourceStatus, sha256_bytes
from mason.data import (DocxExtractor, EpubExtractor, ExtractionState, Source,
                        load_config_yaml, run_pipeline, render_document_txt,
                        verify_run)
from mason.data.extractors.archive import ArchiveLimits


def archive(parts):
    output = BytesIO()
    with ZipFile(output, "w") as z:
        for name, content in parts.items():
            z.writestr(name, content)
    return output.getvalue()


def source(raw):
    record = SourceRecord(project_id="project", source_id="source", source_revision="v1",
        source_type="archive", source_sha256=sha256_bytes(raw), document_id="document",
        status=SourceStatus.ACCEPTED)
    return Source(record, raw)


EPUB = {
    "mimetype": "application/epub+zip",
    "META-INF/container.xml": '<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>',
    "OPS/book.opf": '''<package><manifest>
      <item id="z" href="z.xhtml" media-type="application/xhtml+xml"/>
      <item id="a" href="a.xhtml" media-type="application/xhtml+xml"/>
      <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    </manifest><spine><itemref idref="z"/><itemref idref="nav"/>
      <itemref idref="a"/></spine></package>''',
    "OPS/z.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Primero</p></body></html>',
    "OPS/a.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Segundo</p></body></html>',
    "OPS/nav.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Índice duplicado</p></body></html>',
}

DOCX = {
    "[Content_Types].xml": '<Types/>',
    "_rels/.rels": '<Relationships><Relationship Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
    "word/document.xml": '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body><w:p><w:r><w:t>Antes</w:t></w:r></w:p>
      <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Celda</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
      <w:p><w:del><w:r><w:delText>Viejo</w:delText></w:r></w:del>
        <w:ins><w:r><w:t>Nuevo</w:t></w:r></w:ins></w:p></w:body></w:document>''',
}


class StructuredArchiveTests(unittest.TestCase):
    def test_epub_spine_order_and_nav(self):
        result = EpubExtractor().extract(source(archive(EPUB)))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        text = render_document_txt(result.document).text
        self.assertLess(text.index("Primero"), text.index("Segundo"))
        self.assertNotIn("Índice", text)
        self.assertTrue(all("OPS/" in p.locator for b in result.document.blocks for p in b.provenance))

    def test_epub_textual_encryption_and_image_only(self):
        encrypted = dict(EPUB)
        encrypted["META-INF/encryption.xml"] = '<Encryption><EncryptedData><CipherData><CipherReference URI="OPS/z.xhtml"/></CipherData></EncryptedData></Encryption>'
        self.assertEqual(EpubExtractor().extract(source(archive(encrypted))).diagnostics[0].code,
                         "DOCUMENT_ENCRYPTED")
        font_only = dict(EPUB)
        font_only["META-INF/encryption.xml"] = '<Encryption><EncryptedData><CipherData><CipherReference URI="../OPS/font.otf"/></CipherData></EncryptedData></Encryption>'
        font_only["OPS/font.otf"] = b"obfuscated font not read"
        self.assertEqual(EpubExtractor().extract(source(archive(font_only))).state,
                         ExtractionState.COMPLETE)
        image_only = dict(EPUB)
        image_only["OPS/book.opf"] = '<package><manifest><item id="i" href="image.png" media-type="image/png"/></manifest><spine><itemref idref="i"/></spine></package>'
        image_only["OPS/image.png"] = b"not an image decoder"
        self.assertEqual(EpubExtractor().extract(source(archive(image_only))).diagnostics[0].code,
                         "EMPTY_TEXT")

    def test_docx_document_order_and_final_view(self):
        result = DocxExtractor().extract(source(archive(DOCX)))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        text = render_document_txt(result.document).text
        self.assertLess(text.index("Antes"), text.index("Celda"))
        self.assertLess(text.index("Celda"), text.index("Nuevo"))
        self.assertNotIn("Viejo", text)

    def test_docx_numbered_list_and_footnote(self):
        parts = dict(DOCX)
        parts["word/document.xml"] = '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
          <w:p><w:pPr><w:numPr><w:numId w:val="7"/></w:numPr></w:pPr><w:r><w:t>Uno</w:t></w:r></w:p>
          <w:p><w:pPr><w:numPr><w:numId w:val="7"/></w:numPr></w:pPr><w:r><w:t>Dos</w:t></w:r>
          <w:r><w:footnoteReference w:id="2"/><w:endnoteReference w:id="4"/></w:r></w:p>
          </w:body></w:document>'''
        parts["word/numbering.xml"] = '''<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:abstractNum w:abstractNumId="3"><w:lvl><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>
          <w:num w:numId="7"><w:abstractNumId w:val="3"/></w:num></w:numbering>'''
        parts["word/footnotes.xml"] = '''<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:footnote w:id="2"><w:p><w:r><w:t>Nota única</w:t></w:r></w:p></w:footnote></w:footnotes>'''
        parts["word/endnotes.xml"] = '''<w:endnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:endnote w:id="4"><w:p><w:r><w:t>Nota final</w:t></w:r></w:p></w:endnote></w:endnotes>'''
        parts["word/vbaProject.bin"] = b"macro bytes never executed"
        result = DocxExtractor().extract(source(archive(parts)))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(result.document.blocks[0].kind, "list")
        self.assertEqual(len(result.document.blocks[0].children), 2)
        text = render_document_txt(result.document).text
        self.assertIn("1. Uno", text)
        self.assertIn("2. Dos", text)
        self.assertEqual(text.count("Nota única"), 1)
        self.assertEqual(text.count("Nota final"), 1)
        self.assertIn("DOCX_MACRO_PRESENT", {d.code for d in result.diagnostics})

    def test_archive_limits_and_unsafe_path(self):
        too_small = ArchiveLimits(max_uncompressed=10)
        self.assertEqual(DocxExtractor(too_small).extract(source(archive(DOCX))).diagnostics[0].code,
                         "ARCHIVE_LIMIT_EXCEEDED")
        unsafe = dict(DOCX)
        unsafe["../escape"] = "bad"
        self.assertEqual(DocxExtractor().extract(source(archive(unsafe))).diagnostics[0].code,
                         "UNSAFE_ARCHIVE_PATH")

    def test_external_xml_entity_rejected(self):
        unsafe = dict(EPUB)
        unsafe["OPS/book.opf"] = '<!DOCTYPE package [<!ENTITY x SYSTEM "file:///tmp/private">]><package/>'
        self.assertEqual(EpubExtractor().extract(source(archive(unsafe))).diagnostics[0].code,
                         "XML_UNSAFE")

    def test_pipeline_routes_both_archives_and_verifies_snapshots(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            docs = root / "docs"
            docs.mkdir()
            inputs = {"book.epub": archive(EPUB), "book.docx": archive(DOCX)}
            records = {}
            for name, raw in inputs.items():
                (docs / name).write_bytes(raw)
                records[name] = replace(source(raw).record, document_id=name.replace(".", "-"),
                                        source_id="source-" + name.replace(".", "-"))
            cfg = root / "config.yaml"
            cfg.write_text('''schema_version: "1.1"
project:
  id: "project"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: ["*.epub", "*.docx"]
data_curation:
  extraction:
    formats: ["docx", "epub"]
  views:
    document_ir:
      enabled: true
    training_corpus:
      enabled: false
''', encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            result = run_pipeline(config, run_id="archive-run", sources=records)
            self.assertEqual(result.report.counts["not_assigned"], 2)
            self.assertEqual(result.document_ir_manifest.extractor_name, "mixed")
            self.assertEqual({x.snapshot.extractor_name for x in result.document_ir_manifest.documents},
                             {"epub", "docx"})
            verify_run(result.run_dir, config.project.storage_root)


if __name__ == "__main__":
    unittest.main()
