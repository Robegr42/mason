"""Aceptación offline de extracción explícita y cobertura CAI-05."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mason.contracts import (
    DocumentRevision, PermissionPurpose, PermissionStatus, SourcePermission, SourceRecord,
    canonical_json_text, exact_text_sha256, sha256_bytes,
)
from mason.constitution.extraction import extract_explicit, load_run_manifest
from mason.constitution.persistence import EntityBatch, RunStatus, SQLiteStore
from mason.constitution.providers import ExecutionPolicy, FakeProvider, FakeReply
from mason.constitution.sources import Block, CuratedDocument, ingest_text, register
from tests.constitution.fixtures import PROJECT_ID, make_project


class Reader:
    def __init__(self, document: CuratedDocument) -> None:
        self.document = document

    def get_document(self, project_id: str, document_id: str, revision_id: str):
        return self.document


class ExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = SQLiteStore(Path(self.tmp.name) / "mason.sqlite3")
        self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        self.policy = ExecutionPolicy(project_id=PROJECT_ID, authorized_providers=("fake",))
        self.directory = Path(self.tmp.name) / "manifests"

    def prepare(self, text: str, *, remote: bool = True) -> tuple[SourceRecord, CuratedDocument, Reader]:
        path = Path(self.tmp.name) / "source.md"
        path.write_bytes(text.encode("utf-8"))
        source = SourceRecord(
            project_id=PROJECT_ID, source_id="source-1", source_revision="srev-1",
            source_type="text/markdown", source_sha256=sha256_bytes(path.read_bytes()),
            document_id="doc-1", permissions=(SourcePermission(
                purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                status=PermissionStatus.ALLOWED, allow_remote_processing=remote,
            ),),
        )
        document = ingest_text(source, path)
        register(self.store, source, document, expected_revision=self.store.get_state(PROJECT_ID).revision)
        return source, document, Reader(document)

    def payload(self, text: str, span_id: str, *, statement: str | None = None,
                modality: str = "obligation", conditions: list[str] | None = None,
                exceptions: list[str] | None = None) -> dict[str, object]:
        return {"candidates": [{
            "statement": statement or text, "modality": modality, "scope": "solicitudes",
            "conditions": conditions if conditions is not None else [],
            "exceptions": exceptions if exceptions is not None else [],
            "citations": [{"span_id": span_id, "excerpt": text}], "doubts": ["Revisar alcance"],
        }]}

    def extract(self, source, document, reader, provider, *, run_id="extract-1", max_blocks=None):
        return extract_explicit(
            store=self.store, reader=reader, source=source, document=document,
            provider=provider, policy=self.policy, project_scope="servicio de solicitudes",
            run_id=run_id, manifest_directory=self.directory, max_blocks=max_blocks,
        )

    def span_id(self, source, document):
        from mason.constitution.extraction.explicit import _span
        return _span(source, document, document.leaves()[0]).span_id

    def test_obligation_exception_persists_with_exact_span_and_manifest(self):
        text = "Se deberá explicar el criterio, salvo cuando divulgue datos privados."
        source, document, reader = self.prepare(text)
        payload = self.payload(text, self.span_id(source, document),
                               statement="Explicar el criterio aplicable.",
                               exceptions=["cuando divulgue datos privados"])
        provider = FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),))
        manifest = self.extract(source, document, reader, provider)
        self.assertTrue(manifest.complete)
        self.assertEqual(manifest.counts, {"sources": 1, "blocks": 1, "eligible": 1, "processed": 1, "omitted": 0, "failed": 0, "pending": 0, "spans": 1, "candidates": 1})
        self.assertEqual(load_run_manifest(self.store, self.directory, PROJECT_ID, "extract-1"), manifest)
        candidate = self.store.get_candidate(PROJECT_ID, manifest.outcomes[0].candidate_ids[0])
        self.assertEqual(candidate.exceptions, ("cuando divulgue datos privados",))
        self.assertEqual(candidate.suggested_scope, "solicitudes")
        self.assertEqual(candidate.doubts, ("Revisar alcance",))
        self.assertEqual(self.store.get_evidence_span(PROJECT_ID, manifest.outcomes[0].span_id).excerpt, text)
        self.store.close()
        self.store = SQLiteStore(Path(self.tmp.name) / "mason.sqlite3")
        self.addCleanup(self.store.close)
        self.assertEqual(self.store.load_snapshot(PROJECT_ID).candidates, (candidate,))
        self.assertEqual(load_run_manifest(self.store, self.directory, PROJECT_ID, "extract-1"), manifest)

    def test_repeat_with_new_run_reuses_span_and_candidate(self):
        text = "El operador debe informar."
        source, document, reader = self.prepare(text)
        payload = self.payload(text, self.span_id(source, document))
        self.extract(source, document, reader, FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),)))
        second = self.extract(source, document, reader, FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),)), run_id="extract-2")
        self.assertTrue(second.complete)
        self.assertEqual(len(self.store.list_evidence_spans(PROJECT_ID)), 1)
        self.assertEqual(len(self.store.list_candidates(PROJECT_ID)), 1)

    def test_descriptive_and_negative_example_are_not_normative(self):
        text = "El servicio abrió en 2020."
        source, document, reader = self.prepare(text)
        payload = self.payload(text, self.span_id(source, document), statement="El servicio debe abrir cada año.")
        provider = FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),))
        manifest = self.extract(source, document, reader, provider)
        self.assertEqual(manifest.outcomes[0].reason, "MODALITY_NOT_EXPLICIT")
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())

    def test_negative_example_is_skipped_without_provider_call(self):
        source, document, reader = self.prepare("Ejemplo negativo: debe ignorarse la solicitud.")
        provider = FakeProvider()
        manifest = self.extract(source, document, reader, provider)
        self.assertTrue(manifest.complete)
        self.assertEqual(manifest.outcomes[0].reason, "NON_NORMATIVE")
        self.assertEqual(provider.call_count, 0)

    def test_invented_citation_rejected_without_candidate(self):
        text = "El operador debe informar."
        source, document, reader = self.prepare(text)
        payload = self.payload("Cita inventada.", self.span_id(source, document))
        manifest = self.extract(source, document, reader, FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),)))
        self.assertFalse(manifest.complete)
        self.assertEqual(manifest.outcomes[0].reason, "INVALID_SPAN")
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())
        self.assertEqual(self.store.list_evidence_spans(PROJECT_ID), ())

    def test_missing_exception_is_quarantined(self):
        text = "Se deberá explicar el criterio, salvo cuando revele datos privados."
        source, document, reader = self.prepare(text)
        payload = self.payload(text, self.span_id(source, document), exceptions=[])
        manifest = self.extract(source, document, reader, FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),)))
        self.assertEqual(manifest.outcomes[0].reason, "EXCEPTION_OMITTED")
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())

    def test_explicit_condition_is_preserved(self):
        text = "Si el registro está completo, el operador debe informar."
        source, document, reader = self.prepare(text)
        payload = self.payload(text, self.span_id(source, document),
                               conditions=["el registro está completo"])
        manifest = self.extract(source, document, reader, FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),)))
        self.assertTrue(manifest.complete)
        candidate = self.store.get_candidate(PROJECT_ID, manifest.outcomes[0].candidate_ids[0])
        self.assertEqual(candidate.conditions, ("el registro está completo",))

    def test_missing_condition_is_quarantined(self):
        text = "Si el registro está completo, el operador debe informar."
        source, document, reader = self.prepare(text)
        payload = self.payload(text, self.span_id(source, document))
        manifest = self.extract(source, document, reader, FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),)))
        self.assertEqual(manifest.outcomes[0].reason, "CONDITION_OMITTED")
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())

    def test_permission_change_during_call_invalidates_evidence(self):
        text = "El operador debe informar."
        source, document, reader = self.prepare(text)
        payload = self.payload(text, self.span_id(source, document))
        def revoke(_call):
            revised = replace(source, source_revision="srev-2", permissions=(SourcePermission(
                purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                status=PermissionStatus.DENIED,
            ),))
            self.store.commit(PROJECT_ID, EntityBatch(sources=(revised,)), expected_revision=self.store.get_state(PROJECT_ID).revision)
        provider = FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),), on_call=revoke)
        manifest = self.extract(source, document, reader, provider)
        self.assertEqual(manifest.outcomes[0].reason, "SOURCE_ACCESS_DENIED")
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())

    def test_multiple_blocks_keep_coverage_for_omitted_text(self):
        text = "El operador debe informar."
        source, document, reader = self.prepare(text)
        # El lector curado conserva la revisión, pero un bloque vacío hace parcial la fuente entera.
        partial = replace(document, blocks=(Block("text", text), Block("missing", None)))
        manifest = self.extract(source, partial, Reader(partial), FakeProvider())
        self.assertFalse(manifest.complete)
        self.assertEqual(manifest.counts["blocks"], 2)
        self.assertEqual(manifest.counts["omitted"], 2)
        self.assertEqual(self.store.get_run(PROJECT_ID, "extract-1").status, RunStatus.PARTIAL)

    def test_partial_document_and_no_remote_permission_are_visible(self):
        text = "El operador debe informar."
        source, document, reader = self.prepare(text, remote=False)
        partial = replace(document, partial=True)
        partial_reader = Reader(partial)
        provider = FakeProvider()
        manifest = self.extract(source, partial, partial_reader, provider)
        self.assertEqual(manifest.outcomes[0].reason, "PARTIAL_SOURCE")
        self.assertEqual(provider.call_count, 0)
        second = self.extract(source, document, reader, provider, run_id="extract-2")
        self.assertEqual(second.outcomes[0].reason, "UNAUTHORIZED_TRANSMISSION")
        self.assertEqual(provider.call_count, 0)

    def test_cas_race_does_not_commit_candidates(self):
        text = "El operador debe informar."
        source, document, reader = self.prepare(text)
        payload = self.payload(text, self.span_id(source, document))
        def concurrent_write(_call):
            revised = replace(source, source_revision="srev-2")
            self.store.commit(PROJECT_ID, EntityBatch(sources=(revised,)), expected_revision=self.store.get_state(PROJECT_ID).revision)
        provider = FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),), on_call=concurrent_write)
        manifest = self.extract(source, document, reader, provider)
        self.assertEqual(manifest.outcomes[0].reason, "STALE_REVISION")
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())
        self.assertEqual(self.store.list_evidence_spans(PROJECT_ID), ())

    def test_manifest_tampering_is_detected(self):
        source, document, reader = self.prepare("El operador debe informar.")
        manifest = self.extract(source, document, reader, FakeProvider())
        path = self.directory / f"{PROJECT_ID}--extract-1.json"
        path.write_bytes(path.read_bytes().replace(b'"processed":1', b'"processed":2'))
        with self.assertRaises(ValueError):
            load_run_manifest(self.store, self.directory, PROJECT_ID, "extract-1")

    def test_paused_run_resumes_only_with_matching_digests(self):
        source, document, reader = self.prepare("El operador debe informar.")
        provider = FakeProvider()
        paused = self.extract(source, document, reader, provider, max_blocks=0)
        self.assertFalse(paused.complete)
        self.assertEqual(paused.outcomes[0].reason, "PENDING")
        self.assertEqual(paused.counts["pending"], 1)
        self.assertEqual(self.store.get_run(PROJECT_ID, "extract-1").status, RunStatus.PAUSED)
        self.assertEqual(provider.call_count, 0)
        old_policy = self.policy
        self.policy = replace(old_policy, external_policy_sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "RUN_INPUT_MISMATCH"):
            self.extract(source, document, reader, provider)
        self.assertEqual(self.store.get_run(PROJECT_ID, "extract-1").status, RunStatus.PAUSED)
        self.policy = old_policy
        completed = self.extract(source, document, reader, provider)
        self.assertTrue(completed.complete)
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(self.store.get_run(PROJECT_ID, "extract-1").status, RunStatus.COMPLETED)

    def test_resume_skips_completed_blocks_in_curated_fixture(self):
        first = "El operador debe informar."
        second = "El supervisor debe responder."
        raw = (first + "\n" + second).encode("utf-8")
        source = SourceRecord(
            project_id=PROJECT_ID, source_id="source-1", source_revision="srev-1",
            source_type="fixture", source_sha256=sha256_bytes(raw), document_id="doc-1",
            permissions=(SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                                          status=PermissionStatus.ALLOWED, allow_remote_processing=True),),
        )
        revision = DocumentRevision(
            document_id="doc-1", revision_id="rev-1", source_id="source-1",
            source_revision="srev-1", source_sha256=source.source_sha256,
            derived_sha256=exact_text_sha256(first + second),
            extractor_name="fixture", extractor_version="1.0",
        )
        document = CuratedDocument(PROJECT_ID, revision, (Block("block-1", first), Block("block-2", second)))
        register(self.store, source, document, expected_revision=self.store.get_state(PROJECT_ID).revision)
        provider = FakeProvider()
        paused = self.extract(source, document, Reader(document), provider, max_blocks=1)
        self.assertEqual([item.reason for item in paused.outcomes], [None, "PENDING"])
        self.assertEqual(provider.call_count, 1)
        completed = self.extract(source, document, Reader(document), provider)
        self.assertTrue(completed.complete)
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(len(self.store.list_evidence_spans(PROJECT_ID)), 2)

    def test_new_source_revision_flags_prior_candidates_for_review(self):
        text = "El operador debe informar."
        source, document, reader = self.prepare(text)
        payload = self.payload(text, self.span_id(source, document))
        first = self.extract(source, document, reader, FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),)))
        newer_source = replace(source, source_revision="srev-2")
        newer_document = ingest_text(newer_source, Path(self.tmp.name) / "source.md")
        register(self.store, newer_source, newer_document, expected_revision=self.store.get_state(PROJECT_ID).revision)
        newer_payload = self.payload(text, self.span_id(newer_source, newer_document))
        second = self.extract(newer_source, newer_document, Reader(newer_document),
                              FakeProvider(script=(FakeReply(text=canonical_json_text(newer_payload)),)),
                              run_id="extract-2")
        self.assertEqual(second.prior_candidate_ids, first.outcomes[0].candidate_ids)
        self.assertEqual(len(self.store.list_candidates(PROJECT_ID)), 2)
