import json
import subprocess
import sys
import unittest
from dataclasses import replace

from mason.contracts import (ContractError, DocumentRevision, EvidenceSpan, PermissionPurpose,
    PermissionStatus, SourcePermission, SourceRecord, SpanCoverage, exact_text_sha256, sha256_bytes)
from mason.data import (Block, Diagnostic, Document, ExtractionResult, ExtractionState,
    ExtractorRegistry, FakeExtractor, Provenance, Severity, Source, derived_digest, resolve_span, stable_block_id)


def fixture(partial=False):
    provenance = (Provenance("src", "s1", "page:1"), Provenance("src", "s1", "table:1"))
    blocks = (Block("heading", "heading", "Título", provenance, page=1),
              Block("para", "paragraph", "Cafe\u0301 😀 fin", provenance, page=1, locator="page:1"),
              Block("table", "table", None, provenance, children=(Block("cell", "table_cell", "dato", provenance),)),
              Block("uncertain", "paragraph", None if partial else "legible", provenance, partial=partial))
    rev = DocumentRevision(document_id="doc", revision_id="rev1", source_id="src", source_revision="s1",
        source_sha256=sha256_bytes(b"original"), derived_sha256=derived_digest(blocks), extractor_name="fake", extractor_version="1.0")
    doc = Document("project", rev, blocks, (Diagnostic("EXTRACTION_NOTE", "synthetic"),), partial)
    source = SourceRecord(project_id="project", source_id="src", source_revision="s1", source_type="fake", source_sha256=rev.source_sha256,
        document_id="doc", permissions=(SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES, status=PermissionStatus.ALLOWED),))
    return doc, source


def span(doc):
    text = doc.blocks[1].text[3:7]
    return EvidenceSpan(span_id="sp", source_id="src", source_revision="s1", document_id="doc", revision_id="rev1",
        derived_sha256=doc.revision.derived_sha256, block_id="para", offset_start=3, offset_end=7,
        excerpt_sha256=exact_text_sha256(text), excerpt=text, coverage=SpanCoverage.PARTIAL_BLOCK, page=1, locator="page:1")


class DocumentTests(unittest.TestCase):
    def test_roundtrip_and_corruption(self):
        doc, _ = fixture(True)
        raw = doc.snapshot()
        self.assertEqual(Document.from_snapshot(raw).snapshot(), raw)
        self.assertEqual([x.block_id for x in doc.leaves()], ["heading", "para", "cell", "uncertain"])
        self.assertEqual(len(doc.blocks[0].provenance), 2)
        envelope = json.loads(raw)
        envelope["document"]["blocks"][0]["text"] = "changed"
        with self.assertRaises(ContractError): Document.from_snapshot(json.dumps(envelope))
        payload = doc.to_dict(); payload["ir_schema_version"] = "2.0"
        with self.assertRaises(ContractError): Document.from_dict(payload)
        payload = doc.to_dict(); payload["blocks"][0]["text"] = "changed"
        from mason.contracts import canonical_json_bytes, canonical_sha256
        with self.assertRaises(ContractError): Document.from_snapshot(canonical_json_bytes({"document": payload, "snapshot_sha256": canonical_sha256(payload)}))
        payload = doc.to_dict(); payload["unexpected"] = 1
        with self.assertRaises(ContractError): Document.from_dict(payload)

    def test_invalid_structure_and_stable_id(self):
        doc, _ = fixture()
        p = doc.blocks[0].provenance
        with self.assertRaises(ContractError): Block("p", "table", "duplicado", p, children=(doc.blocks[0],))
        with self.assertRaises(ContractError): Block("x", "paragraph", None, p)
        with self.assertRaises(ContractError): Block("x", "paragraph", "\ud800", p)
        with self.assertRaises(ContractError): replace(doc, blocks=(doc.blocks[0], doc.blocks[0]))
        with self.assertRaises(ContractError): replace(doc, revision=replace(doc.revision, extractor_name="utf8"))
        self.assertEqual(stable_block_id("doc", "page:1"), stable_block_id("doc", "page:1"))
        self.assertNotEqual(stable_block_id("doc", "page:1"), stable_block_id("doc", "page:2"))

    def test_permissions_unicode_revision_and_interop(self):
        doc, source = fixture()
        s = span(doc)
        self.assertEqual(resolve_span("project", source, doc, s, PermissionPurpose.CONSTITUTIONAL_SOURCES), "e\u0301 😀")
        with self.assertRaises(ContractError): resolve_span("project", source, doc, s, PermissionPurpose.TRAINING)
        with self.assertRaises(ContractError): resolve_span("other", source, doc, s, PermissionPurpose.CONSTITUTIONAL_SOURCES)
        with self.assertRaises(ContractError): resolve_span("project", source, replace(doc, revision=replace(doc.revision, revision_id="rev2")), s, PermissionPurpose.CONSTITUTIONAL_SOURCES)
        other = Provenance("external", "s1", "page:2")
        altered_blocks = (replace(doc.blocks[0], provenance=(other,)),) + doc.blocks[1:]
        foreign = replace(doc, blocks=altered_blocks)
        with self.assertRaises(ContractError) as error:
            resolve_span("project", source, foreign, s, PermissionPurpose.CONSTITUTIONAL_SOURCES)
        self.assertEqual(error.exception.code, "SOURCE_ACCESS_DENIED")
        partial, source = fixture(True)
        with self.assertRaises(ContractError): resolve_span("project", source, partial, span(partial), PermissionPurpose.CONSTITUTIONAL_SOURCES)
        from mason.constitution.sources import Block as CBlock, CuratedDocument
        def convert(b):
            return CBlock(b.block_id, b.text, b.page, b.section, b.locator, b.kind, tuple(convert(c) for c in b.children), b.partial)
        curated = CuratedDocument(doc.project_id, doc.revision, tuple(convert(b) for b in doc.blocks), doc.partial)
        self.assertEqual(curated.leaves()[1].text[s.offset_start:s.offset_end], s.excerpt)
        from mason.constitution.persistence import SQLiteStore
        from mason.constitution.sources import register, verify_span
        from tests.constitution.fixtures import PROJECT_ID, make_project
        curated = replace(curated, project_id=PROJECT_ID)
        source = replace(source, project_id=PROJECT_ID)
        class Reader:
            def get_document(self, project_id, document_id, revision_id):
                return curated if (project_id, document_id, revision_id) == (PROJECT_ID, "doc", "rev1") else None
        store = SQLiteStore(":memory:")
        self.addCleanup(store.close)
        state = store.create_project(make_project())
        register(store, source, curated, expected_revision=state.revision)
        self.assertEqual(verify_span(store, Reader(), PROJECT_ID, s), s.excerpt)

    def test_extended_metadata_and_legacy_compatibility(self):
        doc, _ = fixture()
        old = doc.snapshot()
        self.assertEqual(Document.from_snapshot(old).snapshot(), old)
        attributes = {"style": {"bold": True}, "columns": [1, 2]}
        provenance = Provenance("src", "s1", "page:1", page=1, section="Intro",
            bbox=(1.0, 2.0, 3.0, 4.0), bbox_space="pdf-points-top-left",
            extractor="fake", extractor_version="1.0", attributes=attributes)
        block = replace(doc.blocks[0], provenance=(provenance,), attributes={"level": 1, "tags": ["heading"]})
        blocks = (block,) + doc.blocks[1:]
        diag = Diagnostic("UNCERTAIN_TEXT", "Review", Severity.WARNING, "extract", "page:1", {"confidence": 0.3})
        with self.assertRaises(ContractError):
            replace(doc, blocks=blocks, diagnostics=(diag,))
        extended = replace(doc, revision=replace(doc.revision, ir_schema_version="1.1"), blocks=blocks, diagnostics=(diag,))
        attributes["style"]["bold"] = False
        self.assertTrue(provenance.attributes["style"]["bold"])
        raw = extended.snapshot()
        restored = Document.from_snapshot(raw)
        self.assertEqual(restored.snapshot(), raw)
        self.assertEqual(restored.blocks[0].provenance[0].bbox, (1.0, 2.0, 3.0, 4.0))
        self.assertEqual(restored.diagnostics[0].severity, Severity.WARNING)
        self.assertEqual(restored.blocks[0].attributes["level"], 1)
        self.assertNotEqual(raw, old)
        self.assertEqual(extended.revision.derived_sha256, doc.revision.derived_sha256)
        for bad in ((3, 0, 1, 2), (0, 0, float("nan"), 2), (0, 0, True, 2)):
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                replace(provenance, bbox=bad)
        with self.assertRaises(ContractError): replace(provenance, bbox_space=None)
        with self.assertRaises(ContractError): replace(provenance, page=0)
        with self.assertRaises(ContractError): replace(diag, severity="warning")
        with self.assertRaises(ContractError): replace(diag, details={"bad": float("inf")})
        with self.assertRaises(ContractError): replace(block, attributes={"bad": object()})
        with self.assertRaises(TypeError): provenance.attributes["x"] = 1
        payload = extended.to_dict(); payload["ir_schema_version"] = "1.0"
        with self.assertRaises(ContractError): Document.from_dict(payload)

    def test_registry(self):
        doc, source = fixture()
        result = ExtractionResult(ExtractionState.COMPLETE, doc)
        registry = ExtractorRegistry()
        registry.register(FakeExtractor("fake", "1.0", ("synthetic",), result))
        data = Source(source, b"original")
        self.assertEqual(registry.extract("fake", "synthetic", data), result)
        registry.register(FakeExtractor("missing", "1.0", ("synthetic",), result, False))
        self.assertEqual(registry.extract("missing", "synthetic", data).diagnostics[0].code, "DEPENDENCY_MISSING")
        with self.assertRaises(ContractError): Source(source, b"changed")

    def test_light_import(self):
        code = "import sys, mason.data; assert not any(x in sys.modules for x in ('torch','transformers','peft','unsloth'))"
        subprocess.run([sys.executable, "-c", code], check=True)
