"""Synthetic ODT extraction, safety and pipeline integration tests."""
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from mason.contracts import (PermissionPurpose, PermissionStatus,
                             SourcePermission, SourceRecord, SourceStatus,
                             sha256_bytes)
from mason.data import (Document, ExtractionState, OdtExtractor, SnapshotStore,
                        Source, SplitAssignment, load_config_yaml,
                        load_report_entries, render_document_markdown,
                        render_document_txt, run_pipeline, verify_document_view,
                        verify_run)
from mason.data.extractors.archive import ArchiveLimits


def make_zip(parts):
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return output.getvalue()


def make_record(raw, document_id="doc-odt", permissions=()):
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


def source(raw, document_id="doc-odt", permissions=()):
    record = make_record(raw, document_id, permissions)
    return Source(record, raw)


CONTENT = '''<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
 xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
 xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
 xmlns:math="urn:oasis:names:tc:opendocument:xmlns:math:1.0">
 <office:automatic-styles>
  <text:list-style style:name="L1">
   <text:list-level-style-number text:level="1"/>
  </text:list-style>
  <text:list-style style:name="L2">
   <text:list-level-style-bullet text:level="1"/>
  </text:list-style>
 </office:automatic-styles>
 <office:body><office:text>
  <text:h text:outline-level="1">Título <text:span>principal</text:span></text:h>
  <text:p>Primer párrafo con <text:note text:id="n1"><text:note-citation>1</text:note-citation><text:note-body><text:p>Nota al pie única</text:p></text:note-body></text:note> fin.</text:p>
  <text:list text:style-name="L1">
   <text:list-item><text:p>Uno</text:p></text:list-item>
   <text:list-item><text:p>Dos</text:p></text:list-item>
  </text:list>
  <text:list text:style-name="L2">
   <text:list-item><text:p>Viñeta</text:p></text:list-item>
  </text:list>
  <table:table>
   <table:table-header-rows><table:table-row>
    <table:table-cell><text:p>Col A</text:p></table:table-cell>
    <table:table-cell><text:p>Col B</text:p></table:table-cell>
   </table:table-row></table:table-header-rows>
   <table:table-row>
    <table:table-cell><text:p>1</text:p></table:table-cell>
    <table:table-cell><text:p>2</text:p></table:table-cell>
   </table:table-row>
  </table:table>
  <text:p>Fórmula <math:math><math:mi>x</math:mi></math:math> y objeto <draw:frame><draw:text-box><text:p>No visible</text:p></draw:text-box></draw:frame>.</text:p>
  <text:tracked-changes><text:changed-region text:id="c1"><text:deletion><text:p>Borrado</text:p></text:deletion></text:changed-region></text:tracked-changes>
 </office:text></office:body>
</office:document-content>'''

STYLES = '''<?xml version="1.0" encoding="UTF-8"?>
<office:document-styles
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
 <office:body><text:p>Estilo no textual</text:p></office:body>
</office:document-styles>'''


def odt_parts(content=CONTENT, mimetype=b"application/vnd.oasis.opendocument.text",
              styles=STYLES):
    # Member order is deliberately not content-first or mimetype-first.
    parts = {}
    if styles is not None:
        parts["styles.xml"] = styles
    parts["content.xml"] = content
    if mimetype is not None:
        parts["mimetype"] = mimetype
    return parts


class OdtTests(unittest.TestCase):
    def test_odt_order_structure_notes_and_provenance(self):
        raw = make_zip(odt_parts())
        result = OdtExtractor().extract(source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        document = result.document
        self.assertEqual([b.kind for b in document.blocks], [
            "heading", "paragraph", "list", "list", "table", "paragraph",
            "paragraph",
        ])
        self.assertEqual(document.blocks[0].text, "Título principal")
        self.assertEqual(document.blocks[0].attributes["level"], 1)
        self.assertIn("Primer párrafo con 1 fin.", document.blocks[1].text)
        self.assertTrue(document.blocks[2].attributes["ordered"])
        self.assertFalse(document.blocks[3].attributes["ordered"])
        table = document.blocks[4]
        self.assertTrue(table.children[0].attributes["header"])
        self.assertEqual([[cell.text for cell in row.children]
                          for row in table.children], [["Col A", "Col B"], ["1", "2"]])
        self.assertEqual(document.blocks[5].text, "Fórmula  y objeto .")
        self.assertEqual(document.blocks[6].text, "Nota al pie única")
        self.assertIn("note[1]", document.blocks[6].locator)
        codes = {d.code for d in result.diagnostics}
        self.assertIn("ODT_UNSUPPORTED_ELEMENT", codes)
        self.assertIn("ODT_TRACKED_CHANGES", codes)
        self.assertNotIn("Borrado", render_document_txt(document).text)
        self.assertNotIn("No visible", render_document_txt(document).text)
        self.assertNotIn("Estilo no textual", render_document_txt(document).text)
        self.assertTrue(all("content.xml" in p.locator or "styles.xml" in p.locator
                            for block in document.blocks
                            for p in block.provenance))
        self.assertGreaterEqual(
            len([p for block in document.blocks for p in block.provenance]),
            len(document.blocks))
        # Roundtrip and both views from the same revision.
        restored = Document.from_snapshot(document.snapshot())
        self.assertEqual(restored, document)
        txt = render_document_txt(document)
        md = render_document_markdown(document)
        verify_document_view(document, txt)
        verify_document_view(document, md)
        self.assertIn("# Título principal", md.text)
        self.assertIn("- Viñeta", txt.text)
        self.assertIn("1. Uno", txt.text)

    def test_odt_malformed_missing_and_wrong_mimetype(self):
        wrong = make_zip(odt_parts(mimetype=b"application/zip"))
        self.assertEqual(OdtExtractor().extract(source(wrong)).diagnostics[0].code,
                         "FORMAT_MISMATCH")
        missing = odt_parts()
        del missing["content.xml"]
        self.assertEqual(
            OdtExtractor().extract(source(make_zip(missing))).diagnostics[0].code,
            "ARCHIVE_RESOURCE_MISSING")
        broken = make_zip(odt_parts(content="<office:document-content"))
        self.assertEqual(OdtExtractor().extract(source(broken)).diagnostics[0].code,
                         "DOCUMENT_CORRUPTED")

    def test_odt_archive_and_xml_safety(self):
        unsafe = odt_parts()
        unsafe["../escape"] = b"bad"
        self.assertEqual(
            OdtExtractor().extract(source(make_zip(unsafe))).diagnostics[0].code,
            "UNSAFE_ARCHIVE_PATH")
        quota = make_zip(odt_parts())
        self.assertEqual(
            OdtExtractor(ArchiveLimits(max_uncompressed=10)).extract(source(quota))
            .diagnostics[0].code, "ARCHIVE_LIMIT_EXCEEDED")
        dtd = make_zip(odt_parts(
            content='<!DOCTYPE x [<!ENTITY e SYSTEM "file:///tmp/private">]>'
                    '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"/>'))
        self.assertEqual(OdtExtractor().extract(source(dtd)).diagnostics[0].code,
                         "XML_UNSAFE")
        xinclude = make_zip(odt_parts(
            content='<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                    'xmlns:xi="http://www.w3.org/2001/XInclude">'
                    '<office:body><office:text><xi:include href="file:///etc/passwd"/></office:text></office:body>'
                    '</office:document-content>'))
        self.assertEqual(OdtExtractor().extract(source(xinclude)).diagnostics[0].code,
                         "XML_UNSAFE")
        macro = odt_parts()
        macro["Basic/script.xba"] = b"not executed"
        result = OdtExtractor().extract(source(make_zip(macro)))
        self.assertIn("ODT_MACRO_PRESENT", {d.code for d in result.diagnostics})

    def test_odt_limits_reject_without_document(self):
        raw = make_zip(odt_parts())
        self.assertEqual(OdtExtractor(max_nodes=2).extract(source(raw)).diagnostics[0].code,
                         "RESOURCE_LIMIT")
        self.assertEqual(OdtExtractor(max_output_chars=3).extract(source(raw)).diagnostics[0].code,
                         "RESOURCE_LIMIT")

    def test_odt_pipeline_views_permissions_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            clean_content = '''<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
 <office:body><office:text>
  <text:h text:outline-level="1">Título limpio</text:h>
  <text:p>Párrafo primero con texto suficiente.</text:p>
  <text:p>Párrafo segundo con una <text:note><text:note-citation>1</text:note-citation><text:note-body><text:p>Nota breve</text:p></text:note-body></text:note> nota.</text:p>
 </office:text></office:body>
</office:document-content>'''
            allowed_raw = make_zip(odt_parts(content=clean_content))
            denied_raw = make_zip(odt_parts(content=clean_content.replace(
                "Título limpio", "Título denegado").replace(
                "Párrafo primero", "Otro párrafo")))
            (docs / "doc.odt").write_bytes(allowed_raw)
            (docs / "denied.odt").write_bytes(denied_raw)
            cfg = root / "config.yaml"
            cfg.write_text('''schema_version: "1.1"
project:
  id: "proj1"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: ["*.odt"]
data_curation:
  extraction:
    formats: ["odt"]
  views:
    document_ir:
      enabled: true
    training_corpus:
      enabled: true
      output:
        format: "jsonl"
        text_format: "markdown"
        compression: "none"
        include_metadata: true
        max_record_bytes: 33554432
''', encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            permission = (SourcePermission(purpose=PermissionPurpose.TRAINING,
                                           status=PermissionStatus.ALLOWED),)
            sources = {
                "doc.odt": make_record(allowed_raw, "doc-odt", permission),
                "denied.odt": make_record(denied_raw, "doc-denied"),
            }
            result = run_pipeline(
                config, run_id="odt-run", sources=sources,
                splits={"doc.odt": SplitAssignment(split=None)})
            entries = {item["path"]: item for item in
                       load_report_entries(result.run_dir / "reports/documents.jsonl")}
            self.assertEqual(entries["doc.odt"]["status"], "accepted")
            self.assertIsNone(entries["doc.odt"]["split"])
            self.assertEqual(entries["denied.odt"]["status"], "not_assigned")
            self.assertEqual(entries["denied.odt"]["reason_code"],
                             "TRAINING_NOT_AUTHORIZED")
            self.assertEqual(result.document_ir_manifest.extractor_name, "odt")
            verify_run(result.run_dir, config.project.storage_root)
            store = SnapshotStore(config.project.storage_root, project_id="proj1")
            ref = result.document_ir_manifest.documents[0].snapshot
            document = store.read(ref)
            self.assertEqual(render_document_txt(document).format, "txt")
            self.assertEqual(render_document_markdown(document).format, "markdown")


if __name__ == "__main__":
    unittest.main()
