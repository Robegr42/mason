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
        # Fixtures exercise the reader contract; production adapters are still pending.
        tree = Block('parent', 'duplicate', children=(Block('heading', 'Título', page=1, locator='p1', kind='heading'), Block('text', 'Árbol 🌱 y paz', page=2, locator='p2'), Block('definition', 'Definición'), Block('exception', 'Excepción'), Block('table', 'Celda')))
        fixture = CuratedDocument(PROJECT_ID, revision, (tree,))
        self.assertEqual([x.block_id for x in fixture.leaves()], ['heading', 'text', 'definition', 'exception', 'table'])
        self.assertEqual(inventory(self.source, fixture).blocks[1][2:], (2, 'p2'))
        register(self.store, self.source, fixture, expected_revision=self.state.revision)
        span = replace(self.span(), page=2, locator='p2')
        self.assertEqual(verify_span(self.store, Reader(fixture), PROJECT_ID, span), '🌱')
