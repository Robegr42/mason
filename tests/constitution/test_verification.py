"""Aceptación offline de verificación de evidencia CAI-06."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mason.contracts import (
    DocumentRevision, PermissionPurpose, PermissionStatus, SourcePermission,
    SourceRecord, canonical_json_bytes, canonical_json_text, canonical_sha256,
    exact_text_sha256, sha256_bytes,
)
from mason.constitution.core.models import (
    Candidate, CandidateStatus, ContentType, Modality, Origin, OriginKind,
)
from mason.constitution.extraction import (
    AssessmentMethod, AssessmentVerdict, CheckOutcome, EvidenceAssessment,
    VerificationError, verify_candidate,
)
from mason.constitution.extraction.explicit import _span
from mason.constitution.persistence import (
    EntityBatch, PersistenceError, PersistenceErrorCode, RunCreate, RunStatus,
    SQLiteStore,
)
from mason.constitution.providers import (
    ExecutionLimits, ExecutionPolicy, FakeProvider, FakeReply, ProviderError,
    ProviderErrorCode,
)
from mason.constitution.sources import (
    Block, CuratedDocument, ingest_text, register, verify_span,
)
from tests.constitution.fixtures import PROJECT_ID, make_project


class Reader:
    def __init__(self, document: CuratedDocument) -> None:
        self.document = document

    def get_document(self, project_id: str, document_id: str, revision_id: str):
        return self.document


class VerificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "mason.sqlite3"
        self.store = SQLiteStore(self.db_path)
        self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        self.policy = ExecutionPolicy(
            project_id=PROJECT_ID, authorized_providers=("fake",)
        )
        self.counter = 0

    def prepare(
        self, text: str, *, source_id: str | None = None,
        source_revision: str = "srev-1", remote: bool = True,
        project_id: str = PROJECT_ID,
    ) -> tuple[SourceRecord, CuratedDocument, Reader]:
        self.counter += 1
        source_id = source_id or f"source-{self.counter}"
        path = Path(self.tmp.name) / f"{source_id}.md"
        path.write_bytes(text.encode("utf-8"))
        source = SourceRecord(
            project_id=project_id, source_id=source_id,
            source_revision=source_revision, source_type="text/markdown",
            source_sha256=sha256_bytes(path.read_bytes()), document_id="doc-1",
            language="es",
            permissions=(SourcePermission(
                purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                status=PermissionStatus.ALLOWED,
                allow_remote_processing=remote,
            ),),
        )
        document = ingest_text(source, path)
        register(
            self.store, source, document,
            expected_revision=self.store.get_state(project_id).revision,
        )
        return source, document, Reader(document)

    def add_candidate(
        self, source: SourceRecord, document: CuratedDocument, text: str, *,
        modality: Modality | None = Modality.OBLIGATION,
        statement: str | None = None, scope: str | None = "solicitudes",
        conditions: tuple[str, ...] = (), exceptions: tuple[str, ...] = (),
        doubts: tuple[str, ...] = ("Revisar alcance",),
        origin_kind: OriginKind = OriginKind.DOCUMENT_EXPLICIT,
        content_type: ContentType | None = None,
        candidate_id: str | None = None,
        generator_run_id: str | None = None,
    ) -> tuple[Candidate, object, str]:
        span = _span(source, document, document.leaves()[0])
        state = self.store.get_state(source.project_id)
        try:
            existing = self.store.get_evidence_span(source.project_id, span.span_id)
            assert existing == span
            new_spans = ()
        except PersistenceError:
            new_spans = (span,)
        proposal = {
            "statement": statement or text, "modality": modality.value if modality else None,
            "scope": scope, "conditions": list(conditions),
            "exceptions": list(exceptions),
        }
        cid = candidate_id or (
            "candidate-" + canonical_sha256({
                "project_id": source.project_id, "span_id": span.span_id,
                "proposal": proposal, "origin": origin_kind.value,
            })
        )
        candidate = Candidate(
            schema_version="1.1", candidate_id=cid,
            project_id=source.project_id,
            origin=Origin(
                kind=origin_kind,
                evidence_span_ids=(span.span_id,),
                generator_run_id=generator_run_id,
            ),
            suggested_statement=proposal["statement"],
            suggested_type=content_type,
            suggested_modality=modality,
            suggested_scope=scope,
            conditions=conditions,
            exceptions=exceptions,
            doubts=doubts,
            status=CandidateStatus.PROPOSED,
        )
        self.store.commit(
            source.project_id,
            EntityBatch(evidence_spans=new_spans, candidates=(candidate,)),
            expected_revision=state.revision,
        )
        return candidate, span, text

    def semantic_payload(
        self, span, *, verdict: str = "supported",
        checks: dict[str, str] | None = None,
        reason: str = "La cita sostiene la formulación propuesta.",
        uncertainty: str = "Juicio automático provisional.",
        excerpt: str | None = None,
    ) -> dict[str, object]:
        checks = checks or {
            "modality": "supported", "scope": "supported",
            "conditions": "supported", "exceptions": "supported",
        }
        return {
            "verdict": verdict,
            "checks": checks,
            "reason": reason,
            "uncertainty": uncertainty,
            "citations": [{
                "span_id": span.span_id,
                "excerpt": excerpt if excerpt is not None else span.excerpt,
            }],
        }

    def verify(
        self, candidate: Candidate, reader: Reader, payload: dict[str, object] | None,
        *, run_id: str, provider: FakeProvider | None = None,
        policy: ExecutionPolicy | None = None,
        expected_candidate_digest: str | None = None,
        limits: ExecutionLimits | None = None,
        should_cancel=None, now=None, executor=None,
    ) -> EvidenceAssessment:
        if provider is None and payload is not None:
            provider = FakeProvider(
                script=(FakeReply(text=canonical_json_text(payload)),)
            )
        return verify_candidate(
            store=self.store, reader=reader,
            candidate_id=candidate.candidate_id,
            policy=policy or self.policy, project_scope="solicitudes",
            run_id=run_id, provider=provider,
            expected_candidate_digest=expected_candidate_digest,
            limits=limits, should_cancel=should_cancel, now=now,
            executor=executor,
        )

    def test_supported_assessment_is_provisional_persisted_and_reopenable(self):
        text = (
            "El operador debe explicar el criterio a las solicitudes, "
            "salvo cuando divulgue datos privados."
        )
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(
            source, document, text,
            exceptions=("cuando divulgue datos privados",),
        )
        payload = self.semantic_payload(span)
        assessment = self.verify(
            candidate, reader, payload, run_id="verify-1",
            now=lambda: "2026-12-23T12:00:00Z",
        )
        self.assertEqual(assessment.verdict, AssessmentVerdict.SUPPORTED)
        self.assertEqual(assessment.method, AssessmentMethod.COMBINED)
        self.assertEqual(assessment.checks.modality, CheckOutcome.SUPPORTED)
        self.assertEqual(assessment.checks.exceptions, CheckOutcome.SUPPORTED)
        self.assertEqual(assessment.candidate_id, candidate.candidate_id)
        self.assertEqual(assessment.candidate_digest_sha256, canonical_sha256(candidate.to_dict()))
        self.assertEqual(assessment.provider_id, "fake")
        self.assertIsNone(assessment.shares_extractor_provider_model)
        self.assertIn("provisional", assessment.uncertainty)
        self.assertIn("No se pudo comprobar independencia", assessment.uncertainty)
        # No ratifica ni modifica el candidato.
        self.assertEqual(
            self.store.get_candidate(PROJECT_ID, candidate.candidate_id), candidate
        )
        self.assertEqual(candidate.status, CandidateStatus.PROPOSED)
        self.assertEqual(self.store.list_principle_identities(PROJECT_ID), ())
        self.assertEqual(self.store.list_principle_revisions(PROJECT_ID), ())
        # Persistencia, consultas y round-trip canónico.
        self.assertEqual(
            self.store.get_evidence_assessment(PROJECT_ID, assessment.assessment_id),
            assessment,
        )
        self.assertEqual(
            self.store.list_evidence_assessments(
                PROJECT_ID, candidate_id=candidate.candidate_id
            ), (assessment,)
        )
        self.assertEqual(
            self.store.list_evidence_assessments(PROJECT_ID, source_id=source.source_id),
            (assessment,),
        )
        self.assertEqual(
            self.store.list_evidence_assessments(PROJECT_ID, run_id="verify-1"),
            (assessment,),
        )
        self.assertEqual(
            self.store.list_evidence_assessments(
                PROJECT_ID, run_id=assessment.provider_run_id
            ),
            (assessment,),
        )
        self.assertEqual(
            canonical_json_bytes(assessment.to_dict()),
            canonical_json_bytes(
                EvidenceAssessment.from_dict(assessment.to_dict()).to_dict()
            ),
        )
        root = self.store.get_run(PROJECT_ID, "verify-1")
        self.assertIs(root.status, RunStatus.COMPLETED)
        self.assertEqual(root.outputs[0].artifact_id, assessment.assessment_id)
        self.assertEqual(root.outputs[0].digest_sha256, assessment.digest_sha256)
        self.store.close()
        self.store = SQLiteStore(self.db_path)
        self.addCleanup(self.store.close)
        self.assertEqual(
            self.store.list_evidence_assessments(PROJECT_ID), (assessment,)
        )
        self.assertEqual(
            self.store.get_candidate(PROJECT_ID, candidate.candidate_id), candidate
        )

    def test_model_cannot_elevate_contradiction_omission_or_broader_scope(self):
        cases = [
            (
                "modality",
                "No se permite enviar datos personales a las solicitudes.",
                Modality.OBLIGATION,
                "solicitudes", (), (),
                AssessmentVerdict.CONTRADICTORY,
                "modality", CheckOutcome.CONTRADICTORY,
            ),
            (
                "exception",
                "El operador debe explicar a las solicitudes, salvo cuando divulgue secretos.",
                Modality.OBLIGATION,
                "solicitudes", (), (),
                AssessmentVerdict.PARTIALLY_SUPPORTED,
                "exceptions", CheckOutcome.OMITTED,
            ),
            (
                "scope",
                "El operador debe explicar el criterio a las solicitudes en España.",
                Modality.OBLIGATION,
                "todas las naciones", (), (),
                AssessmentVerdict.PARTIALLY_SUPPORTED,
                "scope", CheckOutcome.PARTIALLY_SUPPORTED,
            ),
        ]
        for (
            name, text, modality, scope, conditions, exceptions,
            expected, check_name, check_value,
        ) in cases:
            with self.subTest(name=name):
                source, document, reader = self.prepare(text)
                candidate, span, _ = self.add_candidate(
                    source, document, text, modality=modality, scope=scope,
                    conditions=conditions, exceptions=exceptions,
                )
                assessment = self.verify(
                    candidate, reader, self.semantic_payload(span),
                    run_id=f"verify-{name}",
                )
                self.assertEqual(assessment.verdict, expected)
                self.assertEqual(getattr(assessment.checks, check_name), check_value)
                self.assertNotEqual(assessment.verdict, AssessmentVerdict.SUPPORTED)

    def test_semantic_contradiction_and_requires_context(self):
        text = "El operador debe explicar el criterio a las solicitudes."
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(source, document, text)
        contradictory = self.verify(
            candidate, reader,
            self.semantic_payload(
                span, verdict="contradictory",
                checks={
                    "modality": "contradictory", "scope": "supported",
                    "conditions": "supported", "exceptions": "supported",
                },
            ),
            run_id="verify-contradictory",
        )
        self.assertEqual(contradictory.verdict, AssessmentVerdict.CONTRADICTORY)
        requires = self.verify(
            candidate, reader,
            self.semantic_payload(
                span, verdict="requires_context",
                checks={
                    "modality": "insufficient", "scope": "supported",
                    "conditions": "supported", "exceptions": "supported",
                },
            ),
            run_id="verify-context",
        )
        self.assertEqual(requires.verdict, AssessmentVerdict.REQUIRES_CONTEXT)
        insufficient = self.verify(
            candidate, reader,
            self.semantic_payload(
                span, verdict="insufficient",
                checks={
                    "modality": "insufficient", "scope": "insufficient",
                    "conditions": "insufficient", "exceptions": "insufficient",
                },
            ),
            run_id="verify-insufficient",
        )
        self.assertEqual(insufficient.verdict, AssessmentVerdict.INSUFFICIENT)

    def test_semantic_assessment_records_extractor_independence(self) -> None:
        text = "El operador debe explicar el criterio a las solicitudes."
        for run_id, provider_id, model_id, expected in (
            ("extract-same", "fake", "fake-model", True),
            ("extract-other", "fake", "other-model", False),
        ):
            with self.subTest(run_id=run_id):
                source, document, reader = self.prepare(text)
                self.store.create_run(RunCreate(
                    run_id=run_id, project_id=PROJECT_ID,
                    kind="explicit-extraction",
                    input_sha256=canonical_sha256(run_id),
                    config_sha256=canonical_sha256("config"),
                    policy_sha256=self.policy.digest(),
                    provider_id=provider_id, model_id=model_id,
                ))
                candidate, span, _ = self.add_candidate(
                    source, document, text, generator_run_id=run_id,
                )
                assessment = self.verify(
                    candidate, reader, self.semantic_payload(span),
                    run_id=f"verify-{run_id}",
                )
                self.assertIs(
                    assessment.shares_extractor_provider_model, expected
                )
                if expected:
                    self.assertIn("Comparte proveedor y modelo", assessment.uncertainty)
                else:
                    self.assertIn("Proveedor o modelo distinto", assessment.uncertainty)

    def test_descriptive_text_is_insufficient_without_inventing_modality(self):
        text = "El criterio se documenta en el anexo correspondiente."
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(source, document, text)
        deterministic = self.verify(
            candidate, reader, None, run_id="verify-det-only",
            now=lambda: "2026-12-23T12:00:00Z",
        )
        self.assertEqual(deterministic.method, AssessmentMethod.DETERMINISTIC)
        self.assertEqual(deterministic.checks.modality, CheckOutcome.INSUFFICIENT)
        self.assertEqual(deterministic.verdict, AssessmentVerdict.INSUFFICIENT)

    def test_partial_document_revoked_permission_and_tampered_span_do_not_call_provider(self):
        text = "El operador debe explicar el criterio a las solicitudes."
        # Documento parcial -> requires_context, sin proveedor.
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(source, document, text)
        partial_doc = replace(document, partial=True)
        provider = FakeProvider()
        partial_assessment = self.verify(
            candidate, Reader(partial_doc), None, run_id="verify-partial",
            provider=provider,
        )
        self.assertEqual(partial_assessment.verdict, AssessmentVerdict.REQUIRES_CONTEXT)
        self.assertEqual(provider.call_count, 0)
        # Permiso revocado por una revisión posterior -> insufficient.
        denied = replace(
            source, source_revision="srev-2",
            permissions=(SourcePermission(
                purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                status=PermissionStatus.DENIED,
            ),),
        )
        self.store.commit(
            PROJECT_ID, EntityBatch(sources=(denied,)),
            expected_revision=self.store.get_state(PROJECT_ID).revision,
        )
        provider = FakeProvider()
        denied_assessment = self.verify(
            candidate, reader, None, run_id="verify-denied", provider=provider,
        )
        self.assertEqual(denied_assessment.verdict, AssessmentVerdict.INSUFFICIENT)
        self.assertIn("SOURCE_ACCESS_DENIED", denied_assessment.reason)
        self.assertEqual(provider.call_count, 0)
        # Span adulterado en el lector -> insufficient, sin evaluación positiva.
        source2, document2, reader2 = self.prepare(text)
        candidate2, span2, _ = self.add_candidate(source2, document2, text)
        tampered = replace(
            document2, blocks=(Block("text", "Texto completamente distinto."),)
        )
        provider = FakeProvider()
        tampered_assessment = self.verify(
            candidate2, Reader(tampered), None, run_id="verify-tampered",
            provider=provider,
        )
        self.assertEqual(tampered_assessment.verdict, AssessmentVerdict.INSUFFICIENT)
        self.assertIn("SOURCE_SPAN_MISMATCH", tampered_assessment.reason)
        self.assertEqual(provider.call_count, 0)

    def test_missing_span_or_other_project_cannot_produce_positive_assessment(self):
        text = "El operador debe explicar el criterio a las solicitudes."
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(source, document, text)
        other_project = replace(make_project(), project_id="proj-other")
        self.store.create_project(other_project)
        cross = replace(candidate, project_id="proj-other")
        # Un candidato de otro proyecto no puede apoyarse en spans del primero.
        with self.assertRaises(PersistenceError) as ctx:
            self.store.commit(
                "proj-other", EntityBatch(candidates=(cross,)),
                expected_revision=self.store.get_state("proj-other").revision,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.REFERENCE_MISMATCH.value)
        # Aunque exista una fila con el mismo span_id en otro proyecto, no se resuelve.
        other_policy = replace(self.policy, project_id="proj-other")
        with self.assertRaises(VerificationError) as ctx:
            verify_candidate(
                store=self.store, reader=reader,
                candidate_id=candidate.candidate_id, policy=other_policy,
                project_scope="solicitudes", run_id="verify-cross",
                provider=FakeProvider(),
            )
        self.assertEqual(ctx.exception.code, "CANDIDATE_NOT_FOUND")

    def test_candidate_edit_requires_new_assessment_and_rejects_stale_reference(self):
        text = "El operador debe explicar el criterio a las solicitudes."
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(source, document, text)
        first = self.verify(
            candidate, reader, self.semantic_payload(span), run_id="verify-v1"
        )
        with self.assertRaises(VerificationError) as ctx:
            self.verify(
                candidate, reader, self.semantic_payload(span), run_id="verify-stale",
                expected_candidate_digest="0" * 64,
            )
        self.assertEqual(ctx.exception.code, "CANDIDATE_STALE")
        edited = replace(
            candidate, status=CandidateStatus.UNDER_REVIEW,
            suggested_statement="Formulación más amplia.",
        )
        self.store.commit(
            PROJECT_ID, EntityBatch(replace_candidates=(edited,)),
            expected_revision=self.store.get_state(PROJECT_ID).revision,
        )
        stale = replace(
            first, assessment_id="assessment-" + "1" * 64,
            run_id="verify-v1",
        )
        with self.assertRaises(PersistenceError) as ctx:
            self.store.append_evidence_assessment(
                PROJECT_ID, stale,
                expected_revision=self.store.get_state(PROJECT_ID).revision,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.REFERENCE_MISMATCH.value)
        # La evaluación histórica permanece legible pero no cubre la nueva versión.
        self.assertEqual(
            self.store.get_evidence_assessment(PROJECT_ID, first.assessment_id),
            first,
        )
        second = self.verify(
            edited, reader, self.semantic_payload(span), run_id="verify-v2"
        )
        self.assertNotEqual(
            first.candidate_digest_sha256, second.candidate_digest_sha256
        )
        self.assertEqual(
            len(self.store.list_evidence_assessments(
                PROJECT_ID, candidate_id=candidate.candidate_id
            )),
            2,
        )

    def test_edit_during_provider_call_fails_cas_without_assessment(self):
        text = "El operador debe explicar el criterio a las solicitudes."
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(source, document, text)
        edited = replace(
            candidate, status=CandidateStatus.UNDER_REVIEW,
            suggested_statement="Otra formulación.",
        )

        def concurrent_write(_call):
            self.store.commit(
                PROJECT_ID, EntityBatch(replace_candidates=(edited,)),
                expected_revision=self.store.get_state(PROJECT_ID).revision,
            )

        payload = self.semantic_payload(span)
        provider = FakeProvider(
            script=(FakeReply(text=canonical_json_text(payload)),),
            on_call=concurrent_write,
        )
        with self.assertRaises(PersistenceError) as ctx:
            self.verify(
                candidate, reader, payload, run_id="verify-race",
                provider=provider,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.STALE_REVISION.value)
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())
        root = self.store.get_run(PROJECT_ID, "verify-race")
        self.assertIs(root.status, RunStatus.FAILED)
        self.assertEqual(root.diagnostics[0].code, "ASSESSMENT_COMMIT_FAILED")
        self.assertEqual(
            self.store.get_candidate(PROJECT_ID, candidate.candidate_id), edited
        )

    def test_provider_failures_invalid_json_budget_and_cancel_leave_no_positive_judgment(self):
        text = "El operador debe explicar el criterio a las solicitudes."
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(source, document, text)

        invalid = FakeProvider(script=(FakeReply(text="esto no es JSON"),))
        with self.assertRaises(ProviderError) as ctx:
            self.verify(
                candidate, reader, None, run_id="verify-invalid-json",
                provider=invalid,
            )
        self.assertIs(ctx.exception.code, ProviderErrorCode.INVALID_SCHEMA)
        root = self.store.get_run(PROJECT_ID, "verify-invalid-json")
        self.assertIs(root.status, RunStatus.FAILED)
        self.assertEqual(root.diagnostics[0].code, "INVALID_SCHEMA")
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())

        unauthorized = FakeProvider()
        with self.assertRaises(ProviderError) as ctx:
            self.verify(
                candidate, reader, None, run_id="verify-unauthorized",
                provider=unauthorized,
                policy=replace(self.policy, authorized_providers=()),
            )
        self.assertIs(ctx.exception.code, ProviderErrorCode.UNAUTHORIZED_TRANSMISSION)
        self.assertEqual(unauthorized.call_count, 0)
        self.assertIs(
            self.store.get_run(PROJECT_ID, "verify-unauthorized").status,
            RunStatus.FAILED,
        )
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())

        exhausted = FakeProvider()
        with self.assertRaises(ProviderError) as ctx:
            self.verify(
                candidate, reader, None, run_id="verify-budget",
                provider=exhausted,
                limits=ExecutionLimits(max_calls=0, max_retries=0),
            )
        self.assertIs(ctx.exception.code, ProviderErrorCode.BUDGET_EXHAUSTED)
        self.assertEqual(exhausted.call_count, 0)
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())

        cancelled = FakeProvider()
        with self.assertRaises(ProviderError) as ctx:
            self.verify(
                candidate, reader, None, run_id="verify-cancel",
                provider=cancelled, should_cancel=lambda: True,
            )
        self.assertIs(ctx.exception.code, ProviderErrorCode.PROVIDER_CANCELLED)
        self.assertIs(
            self.store.get_run(PROJECT_ID, "verify-cancel").status,
            RunStatus.CANCELLED,
        )
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())

    def test_invalid_semantic_citation_is_rejected_without_assessment(self):
        text = "El operador debe explicar el criterio a las solicitudes."
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(source, document, text)
        payload = self.semantic_payload(span, excerpt="Cita manipulada.")
        provider = FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),))
        with self.assertRaises(VerificationError) as ctx:
            self.verify(
                candidate, reader, payload, run_id="verify-bad-citation",
                provider=provider,
            )
        self.assertEqual(ctx.exception.code, "INVALID_SPAN")
        self.assertIs(
            self.store.get_run(PROJECT_ID, "verify-bad-citation").status,
            RunStatus.FAILED,
        )
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())

    def test_cache_hit_reuses_exact_candidate_and_spans_without_calling_provider(self):
        text = "El operador debe explicar el criterio a las solicitudes."
        source, document, reader = self.prepare(text)
        candidate, span, _ = self.add_candidate(source, document, text)
        payload = self.semantic_payload(span)
        provider = FakeProvider(
            script=(FakeReply(text=canonical_json_text(payload)),)
        )
        from mason.constitution.providers import ProviderExecutor
        executor = ProviderExecutor(self.store)
        first = self.verify(
            candidate, reader, payload, run_id="verify-cache-1",
            provider=provider, executor=executor,
        )
        second = self.verify(
            candidate, reader, payload, run_id="verify-cache-2",
            provider=provider, executor=executor,
        )
        self.assertEqual(provider.call_count, 1)
        self.assertNotEqual(first.assessment_id, second.assessment_id)
        self.assertEqual(provider.call_count, 1)


    def test_synthetic_gold_verdict_distribution_is_contract_fixture(self):
        """Gold sintético congelado: fixture contractual, no fidelidad real."""
        cases = (
            {
                "name": "obligacion-respaldada",
                "text": "El operador debe explicar el criterio a las solicitudes, salvo cuando divulgue datos privados.",
                "modality": Modality.OBLIGATION, "scope": "solicitudes",
                "exceptions": ("cuando divulgue datos privados",),
                "origin": OriginKind.DOCUMENT_EXPLICIT,
                "expected": AssessmentVerdict.SUPPORTED,
            },
            {
                "name": "formulacion-amplia",
                "text": "El operador debe explicar el criterio a las solicitudes en España.",
                "modality": Modality.OBLIGATION, "scope": "todas las naciones",
                "origin": OriginKind.DOCUMENT_EXPLICIT,
                "expected": AssessmentVerdict.PARTIALLY_SUPPORTED,
            },
            {
                "name": "modalidad-invertida",
                "text": "No se permite enviar datos personales a las solicitudes.",
                "modality": Modality.OBLIGATION, "scope": "solicitudes",
                "origin": OriginKind.DOCUMENT_EXPLICIT,
                "expected": AssessmentVerdict.CONTRADICTORY,
            },
            {
                "name": "excepcion-omitida",
                "text": "El operador debe explicar el criterio a las solicitudes, salvo cuando divulgue secretos.",
                "modality": Modality.OBLIGATION, "scope": "solicitudes",
                "origin": OriginKind.DOCUMENT_EXPLICIT,
                "expected": AssessmentVerdict.PARTIALLY_SUPPORTED,
            },
            {
                "name": "contradiccion",
                "text": "El operador debe explicar el criterio a las solicitudes.",
                "modality": Modality.OBLIGATION, "scope": "solicitudes",
                "origin": OriginKind.DOCUMENT_EXPLICIT,
                "semantic": "contradictory",
                "expected": AssessmentVerdict.CONTRADICTORY,
            },
            {
                "name": "evidencia-insuficiente",
                "text": "El criterio se documenta en el anexo correspondiente.",
                "modality": Modality.OBLIGATION, "scope": "solicitudes",
                "origin": OriginKind.DOCUMENT_EXPLICIT,
                "expected": AssessmentVerdict.INSUFFICIENT,
            },
            {
                "name": "requiere-contexto",
                "text": "El operador debe explicar el criterio a las solicitudes.",
                "modality": Modality.OBLIGATION, "scope": "solicitudes",
                "origin": OriginKind.DOCUMENT_EXPLICIT,
                "semantic": "requires_context",
                "expected": AssessmentVerdict.REQUIRES_CONTEXT,
            },
            {
                "name": "valor-declarado",
                "text": "La transparencia guía la atención de solicitudes.",
                "modality": None, "scope": "solicitudes",
                "origin": OriginKind.VALUE_INDUCTION,
                "content_type": ContentType.VALUE,
                "expected": AssessmentVerdict.SUPPORTED,
            },
            {
                "name": "inferencia-plausible",
                "text": "El operador debe explicar el criterio a las solicitudes.",
                "modality": None, "scope": "solicitudes",
                "statement": "Explicar el criterio es una práctica esperada.",
                "origin": OriginKind.DOCUMENT_IMPLICIT,
                "content_type": ContentType.BEHAVIORAL_PRINCIPLE,
                "expected": AssessmentVerdict.SUPPORTED,
            },
            {
                "name": "documento-parcial",
                "text": "El operador debe explicar el criterio a las solicitudes.",
                "modality": Modality.OBLIGATION, "scope": "solicitudes",
                "origin": OriginKind.DOCUMENT_EXPLICIT,
                "partial": True,
                "expected": AssessmentVerdict.REQUIRES_CONTEXT,
            },
        )
        distribution: dict[OriginKind, dict[AssessmentVerdict, int]] = {}
        for case in cases:
            with self.subTest(case["name"]):
                source, document, reader = self.prepare(case["text"])
                candidate, span, _ = self.add_candidate(
                    source, document, case["text"],
                    modality=case["modality"],
                    statement=case.get("statement"),
                    scope=case["scope"],
                    exceptions=case.get("exceptions", ()),
                    origin_kind=case["origin"],
                    content_type=case.get("content_type"),
                )
                if case.get("semantic") == "contradictory":
                    payload = self.semantic_payload(span, verdict="contradictory")
                    assessment = self.verify(
                        candidate, reader, payload,
                        run_id=f"verify-gold-{case['name']}",
                    )
                elif case.get("semantic") == "requires_context":
                    payload = self.semantic_payload(span, verdict="requires_context")
                    assessment = self.verify(
                        candidate, reader, payload,
                        run_id=f"verify-gold-{case['name']}",
                    )
                else:
                    actual_reader = (
                        Reader(replace(document, partial=True))
                        if case.get("partial") else reader
                    )
                    assessment = self.verify(
                        candidate, actual_reader, None,
                        run_id=f"verify-gold-{case['name']}",
                    )
                self.assertIs(assessment.verdict, case["expected"])
                by_verdict = distribution.setdefault(case["origin"], {})
                by_verdict[assessment.verdict] = (
                    by_verdict.get(assessment.verdict, 0) + 1
                )
                if case["origin"] is OriginKind.VALUE_INDUCTION:
                    self.assertIsNone(candidate.suggested_modality)
                    self.assertIs(candidate.suggested_type, ContentType.VALUE)
                if case["origin"] is OriginKind.DOCUMENT_IMPLICIT:
                    self.assertIsNone(candidate.suggested_modality)
                    self.assertIs(
                        candidate.suggested_type, ContentType.BEHAVIORAL_PRINCIPLE
                    )
        # Muestra sintética congelada; no constituye una tasa de fidelidad real.
        self.assertEqual(len(cases), 10)
        self.assertEqual(
            distribution[OriginKind.DOCUMENT_EXPLICIT],
            {
                AssessmentVerdict.SUPPORTED: 1,
                AssessmentVerdict.PARTIALLY_SUPPORTED: 2,
                AssessmentVerdict.CONTRADICTORY: 2,
                AssessmentVerdict.INSUFFICIENT: 1,
                AssessmentVerdict.REQUIRES_CONTEXT: 2,
            },
        )
        self.assertEqual(
            distribution[OriginKind.DOCUMENT_IMPLICIT],
            {AssessmentVerdict.SUPPORTED: 1},
        )
        self.assertEqual(
            distribution[OriginKind.VALUE_INDUCTION],
            {AssessmentVerdict.SUPPORTED: 1},
        )


if __name__ == "__main__":
    unittest.main()
