"""Synthetic FB2, field-selected XML and JSON/JSONL/CSV/TSV tests."""
import builtins
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import urllib.request

from mason.contracts import (ContractError, PermissionPurpose, PermissionStatus,
                             SourcePermission, SourceRecord, SourceStatus,
                             sha256_bytes)
from mason.data import (Document, ExtractionState,
                        Fb2Extractor, InventoryRequest, RecordsExtractor,
                        SnapshotStore, Source, SplitAssignment, XmlExtractor,
                        inventory, load_config_data, load_config_yaml,
                        load_report_entries, render_document_markdown,
                        render_document_txt, run_pipeline, verify_document_view,
                        verify_run)
from mason.data.config import ALLOWED_EXTRACTION_FORMATS


def make_record(raw, document_id="doc", permissions=(), source_type="text"):
    return SourceRecord(
        project_id="proj1", source_id="s-" + document_id,
        source_revision="v1", source_type=source_type,
        source_sha256=sha256_bytes(raw), document_id=document_id,
        permissions=permissions, status=SourceStatus.ACCEPTED)


def source(raw, document_id="doc", permissions=()):
    return Source(make_record(raw, document_id, permissions), raw)


def training():
    return (SourcePermission(purpose=PermissionPurpose.TRAINING,
                             status=PermissionStatus.ALLOWED),)


FB2 = '''<?xml version="1.0" encoding="UTF-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0"
 xmlns:l="http://www.w3.org/1999/xlink">
 <description><title-info><book-title>Libro <emphasis>uno</emphasis></book-title></title-info></description>
 <body>
  <section id="s1">
   <title><p>Capítulo primero</p></title>
   <p>Texto con <emphasis>énfasis</emphasis> y <a l:href="#n1" type="note">1</a>.</p>
   <empty-line/>
  </section>
  <section><title><p>Capítulo segundo</p></title><p>Final.</p></section>
 </body>
 <body name="notes">
  <title><p>Notas</p></title>
  <section id="n1"><title><p>1</p></title><p>Nota real única</p></section>
 </body>
 <binary id="img" content-type="image/png">AAAA</binary>
</FictionBook>'''

XML = '''<catalog>
 <book><title>Alpha</title><secret>NO-SECRET</secret>
  <body><p>Uno</p><p>Dos</p></body></book>
 <book><title>Beta &amp; Gamma</title><secret>OTRO-SECRETO</secret>
  <body><p>Tres</p></body></book>
</catalog>'''

JSON_DATA = '''[
 {"title": "Primero \\"citado\\" 😀", "body": "Línea uno\\nLínea dos", "secret": "NO-ENTRA"},
 {"title": "Segundo", "body": null, "secret": "TAMPOCO"},
 {"title": null, "body": "Solo cuerpo con espacios  dobles", "secret": "X"}
]'''

JSONL_DATA = '''{"title": "Uno", "body": "Cuerpo uno", "secret": "SECRETO"}

{"title": "Dos", "body": null, "secret": "SECRETO2"}
{"title": "Tres", "body": "Cuerpo tres", "secret": "SECRETO3"}
'''

CSV_DATA = '''title,body,secret
"Primero, con coma","Texto con ""comillas"" y 😀","NO-ENTRA"
"Segundo
multilínea",,SEGUNDO-SECRETO
Tercero,Otro texto,OTRO
'''

TSV_DATA = "title\tbody\tsecret\nUno\tCuerpo uno\tSECRETO\nDos\tNA\tSECRETO2\n"


class Fb2Tests(unittest.TestCase):
    def test_fb2_order_structure_notes_and_views(self):
        result = Fb2Extractor().extract(source(FB2.encode("utf-8")))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        document = result.document
        self.assertEqual([b.kind for b in document.blocks], [
            "heading", "heading", "paragraph", "heading", "paragraph",
            "heading", "heading", "paragraph",
        ])
        texts = [b.text for b in document.blocks]
        self.assertEqual(texts[0], "Libro uno")
        self.assertLess(texts.index("Capítulo primero"), texts.index("Capítulo segundo"))
        self.assertLess(texts.index("Final."), texts.index("Nota real única"))
        self.assertIn("FB2_BINARY_OMITTED", {d.code for d in result.diagnostics})
        note = document.blocks[-1]
        self.assertEqual(note.attributes.get("role"), "notes")
        self.assertTrue(note.provenance[0].locator.startswith("fb2:body[2]"))
        restored = Document.from_snapshot(document.snapshot())
        self.assertEqual(restored, document)
        txt = render_document_txt(document)
        md = render_document_markdown(document)
        verify_document_view(document, txt)
        verify_document_view(document, md)
        self.assertIn("# Capítulo primero", md.text)
        self.assertIn("Texto con énfasis y 1.", txt.text)

    def test_fb2_malformed_and_xml_safety(self):
        self.assertEqual(
            Fb2Extractor().extract(source(b"<root><p>x</p></root>")).diagnostics[0].code,
            "FORMAT_MISMATCH")
        self.assertEqual(
            Fb2Extractor().extract(source(b"<FictionBook><body>")).diagnostics[0].code,
            "DOCUMENT_CORRUPTED")
        dtd = b'<!DOCTYPE FictionBook [<!ENTITY e SYSTEM "file:///etc/passwd">]><FictionBook/>'
        self.assertEqual(Fb2Extractor().extract(source(dtd)).diagnostics[0].code,
                         "XML_UNSAFE")
        xinclude = b'''<FictionBook xmlns:xi="http://www.w3.org/2001/XInclude">
          <xi:include href="file:///etc/passwd"/></FictionBook>'''
        self.assertEqual(Fb2Extractor().extract(source(xinclude)).diagnostics[0].code,
                         "XML_UNSAFE")
        self.assertEqual(
            Fb2Extractor().extract(source(b"<FictionBook><binary>x</binary></FictionBook>"))
            .diagnostics[0].code, "EMPTY_TEXT")

    def test_fb2_no_network_execution_or_external_open(self):
        raw = FB2.encode("utf-8")
        with patch.object(urllib.request, "urlopen",
                          side_effect=AssertionError("network disabled")), \
             patch.object(socket, "create_connection",
                          side_effect=AssertionError("network disabled")), \
             patch.object(builtins, "open",
                          side_effect=AssertionError("file access disabled")):
            result = Fb2Extractor().extract(source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)


class XmlFieldTests(unittest.TestCase):
    fields = (("title", ("book", "title")), ("body", ("book", "body")))

    def test_xml_explicit_fields_document_order_and_unselected_omitted(self):
        result = XmlExtractor(fields=self.fields, root="catalog",
                              profile="fields-1").extract(
            source(XML.encode("utf-8")))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        document = result.document
        self.assertEqual([b.text for b in document.blocks],
                         ["Alpha", "Uno Dos", "Beta & Gamma", "Tres"])
        self.assertEqual([b.kind for b in document.blocks],
                         ["xml_field"] * 4)
        self.assertEqual([b.attributes["field"] for b in document.blocks],
                         ["title", "body", "title", "body"])
        self.assertEqual([b.locator for b in document.blocks], [
            "xml:field[1]/match[1]", "xml:field[2]/match[1]",
            "xml:field[1]/match[2]", "xml:field[2]/match[2]",
        ])
        text = render_document_txt(document).text
        self.assertNotIn("NO-SECRET", text)
        self.assertNotIn("OTRO-SECRETO", text)
        restored = Document.from_snapshot(document.snapshot())
        self.assertEqual(restored, document)
        verify_document_view(document, render_document_markdown(document))

    def test_fields_2_direct_text_and_exact_namespaces(self):
        raw = b'''<a:catalog xmlns:a="urn:books" xmlns:b="urn:other">
          <a:book><a:title>Public</a:title><b:title>SECRET-B</b:title>
            <a:body>Visible <b:private>SECRET-CHILD</b:private> tail</a:body>
          </a:book>
          <b:book><a:title>SECRET-BOOK</a:title></b:book>
        </a:catalog>'''
        fields = (("title", ("a:book", "a:title")),
                  ("body", ("a:book", "a:body")))
        extractor = XmlExtractor(
            fields=fields, root="a:catalog",
            namespaces=(("a", "urn:books"), ("b", "urn:other")))
        result = extractor.extract(source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual([block.text for block in result.document.blocks],
                         ["Public", "Visible tail"])
        self.assertNotIn("SECRET", render_document_txt(result.document).text)
        self.assertEqual(extractor.configuration()["profile"], "fields-2")

        descendants = XmlExtractor(
            fields=(("body", ("a:book", "a:body"), True),),
            root="a:catalog", namespaces=(("a", "urn:books"),))
        opted_in = descendants.extract(source(raw))
        self.assertEqual(opted_in.document.blocks[0].text,
                         "Visible SECRET-CHILD tail")
        self.assertNotEqual(result.document.revision.config_sha256,
                            opted_in.document.revision.config_sha256)

        no_namespace = XmlExtractor(fields=(("title", ("book", "title")),))
        self.assertEqual(no_namespace.extract(source(raw)).diagnostics[0].code,
                         "EMPTY_TEXT")
        legacy = XmlExtractor(fields=(("title", ("book", "title")),),
                              profile="fields-1")
        legacy_result = legacy.extract(source(raw))
        self.assertEqual([block.text for block in legacy_result.document.blocks],
                         ["Public", "SECRET-B", "SECRET-BOOK"])
        self.assertEqual(legacy.configuration()["policy"], "explicit-fields-1")
        self.assertNotIn("namespaces", legacy.configuration())
        with self.assertRaises(ValueError):
            XmlExtractor(fields=fields, root="a:catalog")

    def test_xml_profile_schema_and_safety(self):
        self.assertEqual(
            XmlExtractor(fields=self.fields, root="other").extract(
                source(XML.encode())).diagnostics[0].code,
            "XML_PROFILE_MISMATCH")
        missing = XmlExtractor(fields=(("only", ("book", "missing")),)).extract(
            source(XML.encode()))
        self.assertEqual(missing.diagnostics[0].code, "EMPTY_TEXT")
        partial = XmlExtractor(fields=(("title", ("book", "title")),
                                       ("only", ("book", "missing")))).extract(
            source(XML.encode()))
        self.assertEqual(partial.state, ExtractionState.COMPLETE)
        self.assertIn("XML_FIELD_MISSING", {d.code for d in partial.diagnostics})
        dtd = b'<!DOCTYPE catalog [<!ENTITY x SYSTEM "file:///tmp/x">]><catalog/>'
        self.assertEqual(XmlExtractor(fields=self.fields).extract(
            source(dtd)).diagnostics[0].code, "XML_UNSAFE")
        self.assertEqual(XmlExtractor(fields=self.fields).extract(
            source(b"<catalog><book>")).diagnostics[0].code,
            "DOCUMENT_CORRUPTED")
        self.assertEqual(
            XmlExtractor(fields=self.fields, max_output_chars=2).extract(
                source(XML.encode())).diagnostics[0].code,
            "RESOURCE_LIMIT")
        with self.assertRaises(ValueError):
            XmlExtractor()
        with self.assertRaises(ValueError):
            XmlExtractor(fields=(("bad name", ("book",)),))


class RecordsTests(unittest.TestCase):
    def test_json_explicit_fields_nulls_order_and_views(self):
        extractor = RecordsExtractor(format="json", fields=("title", "body"))
        result = extractor.extract(source(JSON_DATA.encode("utf-8")))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        document = result.document
        self.assertEqual([b.text for b in document.blocks], [
            'Primero "citado" 😀', "Línea uno\nLínea dos", "Segundo",
            "Solo cuerpo con espacios  dobles",
        ])
        self.assertEqual([(b.attributes["record_index"], b.attributes["field"])
                          for b in document.blocks], [
            (1, "title"), (1, "body"), (2, "title"), (3, "body"),
        ])
        self.assertEqual([b.locator for b in document.blocks], [
            "records:json/record[1]/field[1]",
            "records:json/record[1]/field[2]",
            "records:json/record[2]/field[1]",
            "records:json/record[3]/field[2]",
        ])
        text = render_document_txt(document).text
        for secret in ("NO-ENTRA", "TAMPOCO"):
            self.assertNotIn(secret, text)
        self.assertIn("Línea uno", text)
        restored = Document.from_snapshot(document.snapshot())
        self.assertEqual(restored, document)
        verify_document_view(document, render_document_markdown(document))

    def test_jsonl_null_and_schema_errors(self):
        extractor = RecordsExtractor(format="jsonl", fields=("title", "body"))
        result = extractor.extract(source(JSONL_DATA.encode("utf-8")))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual([b.text for b in result.document.blocks], [
            "Uno", "Cuerpo uno", "Dos", "Tres", "Cuerpo tres"])
        self.assertNotIn("SECRETO", render_document_txt(result.document).text)
        bad = RecordsExtractor(format="jsonl", fields=("title",)).extract(
            source(b'{"title": "ok"}\n[1, 2]\n'))
        self.assertEqual(bad.diagnostics[0].code, "RECORD_SCHEMA_ERROR")
        malformed = RecordsExtractor(format="jsonl", fields=("title",)).extract(
            source(b'{"title": "ok"}\n{"title": }\n'))
        self.assertEqual(malformed.diagnostics[0].code, "RECORD_PARSE_ERROR")
        duplicate = RecordsExtractor(format="json", fields=("title",)).extract(
            source(b'{"title": "a", "title": "b"}'))
        self.assertEqual(duplicate.diagnostics[0].code, "RECORD_PARSE_ERROR")
        nontext = RecordsExtractor(format="json", fields=("title",)).extract(
            source(b'{"title": 4}'))
        self.assertEqual(nontext.diagnostics[0].code, "RECORD_SCHEMA_ERROR")
        missing = RecordsExtractor(format="json", fields=("title",)).extract(
            source(b'{"other": "x"}'))
        self.assertEqual(missing.diagnostics[0].code, "RECORD_SCHEMA_ERROR")
        nulls = RecordsExtractor(format="json", fields=("title",)).extract(
            source(b'{"title": null}'))
        self.assertEqual(nulls.diagnostics[0].code, "EMPTY_TEXT")

    def test_csv_quotes_unicode_newlines_nulls_headers_and_errors(self):
        extractor = RecordsExtractor(format="csv", fields=("title", "body"))
        result = extractor.extract(source(CSV_DATA.encode("utf-8")))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual([b.text for b in result.document.blocks], [
            "Primero, con coma", 'Texto con "comillas" y 😀',
            "Segundo\nmultilínea", "Tercero", "Otro texto",
        ])
        text = render_document_txt(result.document).text
        self.assertNotIn("NO-ENTRA", text)
        self.assertNotIn("SEGUNDO-SECRETO", text)
        missing_header = RecordsExtractor(format="csv", fields=("title", "nope")).extract(
            source(CSV_DATA.encode("utf-8")))
        self.assertEqual(missing_header.diagnostics[0].code, "RECORD_SCHEMA_ERROR")
        dup_header = RecordsExtractor(format="csv", fields=("title",)).extract(
            source(b"title,title\na,b\n"))
        self.assertEqual(dup_header.diagnostics[0].code, "RECORD_SCHEMA_ERROR")
        width = RecordsExtractor(format="csv", fields=("title",)).extract(
            source(b"title,body\na,b,c\n"))
        self.assertEqual(width.diagnostics[0].code, "RECORD_SCHEMA_ERROR")
        quotes = RecordsExtractor(format="csv", fields=("title",)).extract(
            source(b'title\n"unterminated\n'))
        self.assertEqual(quotes.diagnostics[0].code, "RECORD_PARSE_ERROR")
        self.assertEqual(
            RecordsExtractor(format="csv", fields=("title",)).extract(
                source(b"")).diagnostics[0].code, "EMPTY_TEXT")

    def test_tsv_delimiter_nulls_and_limits(self):
        extractor = RecordsExtractor(format="tsv", fields=("title", "body"),
                                     null_values=("", "NA"))
        result = extractor.extract(source(TSV_DATA.encode("utf-8")))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual([b.text for b in result.document.blocks],
                         ["Uno", "Cuerpo uno", "Dos"])
        self.assertNotIn("SECRETO", render_document_txt(result.document).text)
        semicolon = RecordsExtractor(format="csv", fields=("title",),
                                     delimiter=";").extract(
            source(b"title;secret\nUno;NO\n"))
        self.assertEqual(semicolon.state, ExtractionState.COMPLETE)
        self.assertEqual(render_document_txt(semicolon.document).text.strip(), "Uno")
        self.assertEqual(
            RecordsExtractor(format="csv", fields=("title",), max_records=1).extract(
                source(b"title\na\nb\n")).diagnostics[0].code,
            "RESOURCE_LIMIT")
        self.assertEqual(
            RecordsExtractor(format="csv", fields=("title",), max_output_chars=1).extract(
                source(b"title\nabc\n")).diagnostics[0].code,
            "RESOURCE_LIMIT")
        self.assertEqual(
            RecordsExtractor(format="json", fields=("title",), max_field_chars=1).extract(
                source(b'{"title":"abc"}')).diagnostics[0].code,
            "RESOURCE_LIMIT")
        self.assertEqual(
            RecordsExtractor(format="json", fields=("title",), encoding="utf-8").extract(
                source(b'{"title":"\xff"}')).diagnostics[0].code,
            "DECODE_ERROR")
        bom = RecordsExtractor(format="json", fields=("title",),
                               encoding="utf-8-sig").extract(
            source(b'\xef\xbb\xbf{"title":"Bom"}'))
        self.assertEqual(bom.state, ExtractionState.COMPLETE)
        self.assertEqual(bom.document.blocks[0].text, "Bom")


class ConfigAndIngestionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def config(self, formats, extra=None, include=("*",)):
        extraction = {"formats": formats}
        if extra:
            extraction.update(extra)
        return {
            "schema_version": "1.1",
            "project": {"id": "proj1", "storage_root": "storage"},
            "knowledge_source": {"type": "local", "path": "docs", "include": list(include)},
            "data_curation": {
                "extraction": extraction,
                "views": {"document_ir": {"enabled": True}},
            },
        }

    def test_config_requires_explicit_selection_and_rejects_rtf(self):
        config = load_config_data(self.config(["json", "csv"], {
            "records": {"fields": ["title", "body"], "encoding": "utf-8",
                        "null_values": ["", "NA"], "delimiter": ",",
                        "header": True},
        }), base_dir=self.root, authorized_root=self.root)
        self.assertEqual(config.extraction.formats, ("csv", "json"))
        self.assertEqual(config.extraction.records.fields, ("title", "body"))
        self.assertIn("records", config.effective_dict()["data_curation"]["extraction"])
        for bad in (
            {"formats": ["json"]},
            {"formats": ["csv"], "records": {"fields": ["t"], "delimiter": "xx"}},
            {"formats": ["csv"], "records": {"fields": ["t"], "header": False}},
            {"formats": ["json"], "records": {"fields": ["t"], "encoding": "latin-1"}},
            {"formats": ["xml"]},
            {"formats": ["xml"], "xml": {"fields": [{"name": "a", "path": "../x"}]}},
            {"formats": ["xml"], "xml": {"fields": [{"name": "a", "path": "a"},
                                                     {"name": "a", "path": "b"}]}},
            {"formats": ["fb2"], "xml": {"fields": [{"name": "a", "path": "a"}]}},
            {"formats": ["rtf"]},
        ):
            with self.subTest(bad=bad):
                extra = {key: value for key, value in bad.items()
                         if key != "formats"}
                with self.assertRaises(ContractError) as ctx:
                    load_config_data(self.config(bad["formats"], extra),
                                     base_dir=self.root, authorized_root=self.root)
                self.assertEqual(ctx.exception.code, "CONFIG_INVALID")
        self.assertNotIn("rtf", ALLOWED_EXTRACTION_FORMATS)
        xml_config = load_config_data(self.config(["xml"], {
            "xml": {"profile": "fields-1", "root": "catalog",
                    "fields": [{"name": "title", "path": "book/title"}]},
        }), base_dir=self.root, authorized_root=self.root)
        self.assertEqual(xml_config.extraction.xml.root, "catalog")
        self.assertIn("xml", xml_config.effective_dict()["data_curation"]["extraction"])
        safe_config = load_config_data(self.config(["xml"], {
            "xml": {"root": "a:catalog", "namespaces": {"a": "urn:books"},
                    "fields": [{"name": "body", "path": "a:book/a:body",
                                "include_descendants": False}]},
        }), base_dir=self.root, authorized_root=self.root)
        self.assertEqual(safe_config.extraction.xml.profile, "fields-2")
        self.assertEqual(safe_config.extraction.xml.namespaces,
                         (("a", "urn:books"),))
        self.assertNotEqual(safe_config.effective_sha256,
                            xml_config.effective_sha256)
        for bad_xml in (
            {"fields": [{"name": "x", "path": "a:book"}]},
            {"profile": "fields-1", "namespaces": {"a": "urn:books"},
             "fields": [{"name": "x", "path": "a:book"}]},
            {"fields": [{"name": "x", "path": "book",
                         "include_descendants": "yes"}]},
        ):
            with self.subTest(xml=bad_xml), self.assertRaises(ContractError):
                load_config_data(self.config(["xml"], {"xml": bad_xml}),
                                 base_dir=self.root, authorized_root=self.root)

    def test_ingestion_extensions_signatures_preflight_and_encoding(self):
        docs = self.root / "docs"
        docs.mkdir()
        files = {
            "ok.fb2": FB2.encode("utf-8"),
            "wrongroot.fb2": b"<catalog/>",
            "bad.fb2": b'<!DOCTYPE FictionBook [<!ENTITY x "y">]><FictionBook>&x;</FictionBook>',
            "xinclude.fb2": b'<FictionBook xmlns:xi="http://www.w3.org/2001/XInclude"><xi:include href="file:///x"/></FictionBook>',
            "ok.json": JSON_DATA.encode("utf-8"),
            "notjson.json": b"not json at all",
            "cp1252.json": '{"title":"\xe9"}'.encode("latin-1"),
            "ok.jsonl": JSONL_DATA.encode("utf-8"),
            "array.jsonl": b"[1,2]\n",
            "ok.csv": CSV_DATA.encode("utf-8"),
            "badenc.csv": "title\n\xe9\n".encode("latin-1"),
            "ok.tsv": TSV_DATA.encode("utf-8"),
            "fake.odt": b"not a zip",
            "bad.zip": b"PK\x03\x04garbage",
        }
        for name, data in files.items():
            (docs / name).write_bytes(data)
        result = {e.path: e for e in inventory(InventoryRequest(docs))}
        for name in ("ok.fb2", "ok.json", "ok.jsonl", "ok.csv", "ok.tsv"):
            with self.subTest(name=name):
                self.assertEqual(result[name].state, "admissible")
                self.assertEqual(result[name].format, "text")
        self.assertEqual(result["wrongroot.fb2"].diagnostics[0].code,
                         "XML_ROOT_MISMATCH")
        self.assertEqual(result["bad.fb2"].diagnostics[0].code,
                         "XML_FORBIDDEN_DECLARATION")
        self.assertEqual(result["xinclude.fb2"].diagnostics[0].code, "XML_UNSAFE")
        self.assertEqual(result["notjson.json"].diagnostics[0].code, "FORMAT_MISMATCH")
        self.assertEqual(result["cp1252.json"].diagnostics[0].code,
                         "ENCODING_UNDETERMINED")
        self.assertEqual(result["array.jsonl"].diagnostics[0].code, "FORMAT_MISMATCH")
        self.assertEqual(result["badenc.csv"].diagnostics[0].code,
                         "ENCODING_UNDETERMINED")
        self.assertEqual(result["fake.odt"].diagnostics[0].code, "FORMAT_MISMATCH")
        self.assertEqual(result["bad.zip"].diagnostics[0].code, "ZIP_INVALID")


class PipelineLightFormatsTests(unittest.TestCase):
    def test_pipeline_uses_safe_xml_profile_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = (b'<a:catalog xmlns:a="urn:books" xmlns:b="urn:other">'
                   b'<a:book><a:body>Public <b:secret>PRIVATE</b:secret>'
                   b' tail</a:body></a:book>'
                   b'<b:book><b:body>WRONG-NS</b:body></b:book></a:catalog>')
            (docs / "catalog.xml").write_bytes(raw)
            config = load_config_data({
                "schema_version": "1.1",
                "project": {"id": "proj1", "storage_root": "storage"},
                "knowledge_source": {"type": "local", "path": "docs",
                                     "include": ["*.xml"]},
                "data_curation": {
                    "extraction": {"formats": ["xml"], "xml": {
                        "root": "a:catalog",
                        "namespaces": {"a": "urn:books"},
                        "fields": [
                            {"name": "body", "path": "a:book/a:body"}]}},
                    "views": {"document_ir": {"enabled": True}},
                },
            }, base_dir=root, authorized_root=root)
            result = run_pipeline(
                config, run_id="safe-xml",
                sources={"catalog.xml": make_record(raw, "safe-xml")})
            item = result.document_ir_manifest.documents[0]
            document = SnapshotStore(config.project.storage_root,
                                     project_id="proj1").read(item.snapshot)
            self.assertEqual(document.blocks[0].text, "Public tail")
            self.assertNotIn("PRIVATE", render_document_txt(document).text)
            self.assertNotIn("WRONG-NS", render_document_txt(document).text)
            verify_run(result.run_dir, config.project.storage_root)

    def test_pipeline_routes_all_light_formats_views_permissions_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            clean_fb2 = '''<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
              <description><title-info><book-title>Libro limpio</book-title></title-info></description>
              <body><section><title><p>Capítulo</p></title><p>Texto del libro.</p></section></body>
            </FictionBook>'''
            inputs = {
                "book.fb2": clean_fb2.encode("utf-8"),
                "catalog.xml": XML.encode("utf-8"),
                "data.json": JSON_DATA.encode("utf-8"),
                "data.jsonl": JSONL_DATA.encode("utf-8"),
                "data.csv": CSV_DATA.encode("utf-8"),
                "data.tsv": TSV_DATA.encode("utf-8"),
            }
            records = {}
            for name, raw in inputs.items():
                (docs / name).write_bytes(raw)
                permissions = training() if name != "data.tsv" else ()
                records[name] = make_record(raw, name.replace(".", "-"), permissions)
            cfg = root / "config.yaml"
            cfg.write_text('''schema_version: "1.1"
project:
  id: "proj1"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: ["*"]
data_curation:
  extraction:
    allow_partial_documents: false
    max_bytes: 16777216
    formats: ["csv", "fb2", "json", "jsonl", "tsv", "xml"]
    records:
      fields: ["title", "body"]
      encoding: "utf-8"
      null_values: [""]
      delimiter: null
      header: true
    xml:
      profile: "fields-1"
      root: "catalog"
      fields:
        - name: "title"
          path: "book/title"
        - name: "body"
          path: "book/body"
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
            result = run_pipeline(config, run_id="light-run", sources=records,
                                  splits={"data.json": SplitAssignment(split=None)})
            entries = {item["path"]: item for item in
                       load_report_entries(result.run_dir / "reports/documents.jsonl")}
            for name in ("book.fb2", "catalog.xml", "data.json",
                         "data.jsonl", "data.csv"):
                with self.subTest(name=name):
                    self.assertEqual(entries[name]["status"], "accepted")
                    self.assertIsNone(entries[name]["split"])
            self.assertEqual(entries["data.tsv"]["status"], "not_assigned")
            self.assertEqual(entries["data.tsv"]["reason_code"],
                             "TRAINING_NOT_AUTHORIZED")
            self.assertIsNone(entries["data.tsv"]["split"])
            self.assertEqual(result.document_ir_manifest.extractor_name, "mixed")
            self.assertEqual(
                {item.snapshot.extractor_name
                 for item in result.document_ir_manifest.documents},
                {"fb2", "xml", "json", "jsonl", "csv", "tsv"})
            verify_run(result.run_dir, config.project.storage_root)
            store = SnapshotStore(config.project.storage_root, project_id="proj1")
            for item in result.document_ir_manifest.documents:
                document = store.read(item.snapshot)
                self.assertEqual(Document.from_snapshot(document.snapshot()), document)
                txt = render_document_txt(document)
                md = render_document_markdown(document)
                verify_document_view(document, txt)
                verify_document_view(document, md)

    def test_rtf_is_not_announced_and_reports_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = b"{\\rtf1\\ansi Texto RTF}"
            (docs / "doc.rtf").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text('''schema_version: "1.1"
project:
  id: "proj1"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: ["*.rtf"]
data_curation:
  extraction:
    formats: ["txt"]
  views:
    document_ir:
      enabled: true
''', encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            result = run_pipeline(config, run_id="rtf-run",
                                  sources={"doc.rtf": make_record(raw, "doc-rtf")})
            entry = load_report_entries(result.run_dir / "reports/documents.jsonl")[0]
            self.assertEqual(entry["status"], "rejected")
            self.assertEqual(entry["reason_code"], "UNSUPPORTED_FORMAT")
            verify_run(result.run_dir, config.project.storage_root)

    def test_light_import_does_not_load_heavy_or_optional_modules(self):
        code = (
            "import sys\n"
            "import mason.data as data\n"
            "forbidden = {'torch', 'transformers', 'peft', 'mason.cli',\n"
            "             'mason.constitution', 'yaml', 'markdown_it',\n"
            "             'lxml', 'docx', 'ebooklib'}\n"
            "assert not (forbidden & set(sys.modules)), forbidden & set(sys.modules)\n"
            "assert data.OdtExtractor and data.Fb2Extractor and data.XmlExtractor\n"
            "assert data.RecordsExtractor\n"
            "print('light-ok')\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(Path(__file__).resolve().parents[2]),
            capture_output=True, text=True, timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("light-ok", completed.stdout)


if __name__ == "__main__":
    unittest.main()
