from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from mason.contracts import (SourceRecord, SourcePermission, PermissionPurpose, PermissionStatus,
    EvidenceSpan, exact_text_sha256, sha256_bytes)
from mason.constitution.persistence import SQLiteStore, PersistenceError
from mason.constitution.sources import Block, CuratedDocument, SourceError, ingest_text, inventory, register, verify_span, commit_span
from tests.constitution.fixtures import PROJECT_ID, make_project


class Reader:
    def __init__(self, doc): self.doc = doc
    def get_document(self, project_id, document_id, revision_id): return self.doc


class SourcesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'source.md'
        self.path.write_bytes('Árbol 🌱 y paz'.encode())
        self.source = SourceRecord(project_id=PROJECT_ID, source_id='source-1', source_revision='srev-1', source_type='text', source_sha256=sha256_bytes(self.path.read_bytes()), document_id='doc-1', permissions=(SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES, status=PermissionStatus.ALLOWED),))
        self.doc = ingest_text(self.source, self.path)
        self.store = SQLiteStore(':memory:')
        self.addCleanup(self.store.close)
        self.state = self.store.create_project(make_project())

    def span(self):
        return EvidenceSpan(span_id='span-1', source_id='source-1', source_revision='srev-1', document_id='doc-1', revision_id=self.doc.revision.revision_id, derived_sha256=self.doc.revision.derived_sha256, block_id='text', offset_start=6, offset_end=7, excerpt='🌱', excerpt_sha256=exact_text_sha256('🌱'))

    def test_unicode_and_mismatch(self):
        register(self.store, self.source, self.doc, expected_revision=self.state.revision)
        self.assertEqual(verify_span(self.store, Reader(self.doc), PROJECT_ID, self.span()), '🌱')
        for span in (replace(self.span(), block_id='other'), replace(self.span(), offset_start=7, offset_end=8, excerpt=None), replace(self.span(), derived_sha256='0'*64)):
            with self.subTest(span=span), self.assertRaises(SourceError) as e:
                verify_span(self.store, Reader(self.doc), PROJECT_ID, span)
            self.assertEqual(e.exception.code, 'SOURCE_SPAN_MISMATCH')

    def test_denied_partial_and_format(self):
        for status in (PermissionStatus.UNKNOWN, PermissionStatus.DENIED, PermissionStatus.REVIEW_REQUIRED):
            source = replace(self.source, permissions=(SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES, status=status),))
            with self.assertRaises(SourceError): ingest_text(source, self.path)
        with self.assertRaises(SourceError) as e: ingest_text(self.source, self.path.with_suffix('.pdf'))
        self.assertEqual(e.exception.code, 'CURATION_ADAPTER_REQUIRED')
        register(self.store, self.source, self.doc, expected_revision=self.state.revision)
        partial = replace(self.doc, blocks=(Block('parent', 'ignored', children=(Block('text', 'Árbol 🌱 y paz', page=2), Block('table', None))),))
        self.assertEqual(inventory(self.source, partial).state, 'partial')
        with self.assertRaises(SourceError) as e: verify_span(self.store, Reader(partial), PROJECT_ID, self.span())
        self.assertEqual(e.exception.code, 'PARTIAL_SOURCE')

    def test_stale_atomic_and_isolation(self):
        with self.assertRaises(PersistenceError): register(self.store, self.source, self.doc, expected_revision=self.state.revision + 1)
        self.assertEqual(self.store.list_sources(PROJECT_ID), ())
        with self.assertRaises(SourceError) as e: verify_span(self.store, Reader(self.doc), 'other', self.span())
        self.assertEqual(e.exception.code, 'SOURCE_REVISION_UNAVAILABLE')

    def test_commit_span_and_tampered_text(self):
        state = register(self.store, self.source, self.doc, expected_revision=self.state.revision)
        commit_span(self.store, Reader(self.doc), PROJECT_ID, self.span(), expected_revision=state.revision)
        self.assertEqual(self.store.get_evidence_span(PROJECT_ID, 'span-1'), self.span())
        tampered = replace(self.doc, blocks=(Block('text', 'Árbol 🌱 y otra cosa'),))
        with self.assertRaises(SourceError) as e:
            verify_span(self.store, Reader(tampered), PROJECT_ID, self.span())
        self.assertEqual(e.exception.code, 'SOURCE_SPAN_MISMATCH')

    def test_curated_fixture_preserves_leaves_and_locations(self):
        revision = replace(self.doc.revision, extractor_name='fixture')
        # Exercise nested leaves independently of the on-disk view adapter.
        tree = Block('parent', 'duplicate', children=(Block('heading', 'Título', page=1, locator='p1', kind='heading'), Block('text', 'Árbol 🌱 y paz', page=2, locator='p2'), Block('definition', 'Definición'), Block('exception', 'Excepción'), Block('table', 'Celda')))
        fixture = CuratedDocument(PROJECT_ID, revision, (tree,))
        self.assertEqual([x.block_id for x in fixture.leaves()], ['heading', 'text', 'definition', 'exception', 'table'])
        self.assertEqual(inventory(self.source, fixture).blocks[1][2:], (2, 'p2'))
        register(self.store, self.source, fixture, expected_revision=self.state.revision)
        span = replace(self.span(), page=2, locator='p2')
        self.assertEqual(verify_span(self.store, Reader(fixture), PROJECT_ID, span), '🌱')


class CuratedViewTests(unittest.TestCase):
    def test_constitution_only_pdf_register_and_revoke(self):
        from mason.constitution.sources.curated import ManifestReader
        from mason.data import load_config_yaml, run_pipeline
        from tests.data.test_pdf import build_pdf, _text_content
        from tests.data.test_pipeline_txt import config_text, make_source

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            raw = build_pdf([{"content": _text_content("Primera página")},
                             {"content": _text_content("Árbol y paz")}])
            (root / "docs/book.pdf").write_bytes(raw)
            src = make_source(raw, project_id=PROJECT_ID, document_id="book", permissions=(
                SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                                 status=PermissionStatus.ALLOWED),))
            config_file = root / "config.yaml"
            config_file.write_text(config_text(training_enabled=False).replace(
                '"proj1"', f'"{PROJECT_ID}"').replace("*.txt", "*.pdf").replace(
                "  extraction:", "  extraction:\n    formats: [pdf]").replace(
                "  views:", "  views:\n    constitutional_sources: {enabled: true}"))
            config = load_config_yaml(config_file, authorized_root=root)
            result = run_pipeline(config, run_id="book-run", sources={"book.pdf": src})
            current = {(PROJECT_ID, src.source_id, src.source_revision): src}
            reader = ManifestReader(result.run_dir, root / "storage", result.report, PROJECT_ID,
                                    lambda *key: current.get(key))
            ref = result.document_ir_manifest.documents[0].snapshot
            doc = reader.get_document(PROJECT_ID, "book", ref.revision_id)
            leaf = doc.leaves()[1]
            self.assertEqual(leaf.page, 2)
            self.assertTrue(leaf.locator)
            repo = SQLiteStore(":memory:")
            self.addCleanup(repo.close)
            state = repo.create_project(make_project())
            state = register(repo, src, doc, expected_revision=state.revision)
            span = EvidenceSpan(span_id="quote", source_id=src.source_id,
                                source_revision=src.source_revision, document_id="book",
                                revision_id=ref.revision_id, derived_sha256=ref.derived_sha256,
                                block_id=leaf.block_id, offset_start=0, offset_end=5,
                                excerpt_sha256=exact_text_sha256("Árbol"),
                                page=2, locator=leaf.locator)
            self.assertEqual(verify_span(repo, reader, PROJECT_ID, span), "Árbol")
            commit_span(repo, reader, PROJECT_ID, span, expected_revision=state.revision)
            for wrong in (replace(span, page=1), replace(span, locator="wrong")):
                with self.assertRaises(SourceError):
                    verify_span(repo, reader, PROJECT_ID, wrong)
            current.clear()
            with self.assertRaises(SourceError):
                verify_span(repo, reader, PROJECT_ID, span)
