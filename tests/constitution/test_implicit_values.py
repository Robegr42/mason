"""Aceptación offline de inferencia, valores y vacíos (CAI-06)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mason.contracts import (
    PermissionPurpose,
    PermissionStatus,
    SourcePermission,
    SourceRecord,
    canonical_json_bytes,
    canonical_json_text,
    canonical_sha256,
    exact_text_sha256,
    sha256_bytes,
)
from mason.constitution.core.models import (
    CandidateStatus, ContentType, Modality, OriginKind,
)
from mason.constitution.extraction import (
    AssessmentMethod,
    AssessmentVerdict,
    CheckOutcome,
    EvidenceAssessment,
    GapCoverage,
    GapError,
    GapSource,
    GapSuggestion,
    GapTopicRequest,
    ProposalOutcome,
    ProposalResult,
    VerificationError,
    extract_explicit,
    extract_implicit,
    extract_values,
    suggest_gaps,
)
from mason.constitution.extraction.explicit import _span
from mason.constitution.persistence import (
    EntityBatch,
    PersistenceError,
    PersistenceErrorCode,
    RunStatus,
    SQLiteStore,
)
from mason.constitution.providers import (
    ExecutionLimits,
    ExecutionPolicy,
    FakeProvider,
    FakeReply,
    ProviderExecutor,
)
from mason.constitution.sources import (
    CuratedDocument, ingest_text, register,
)
from tests.constitution.fixtures import PROJECT_ID, make_project


class Reader:
    def __init__(self, document: CuratedDocument) -> None:
        self.document = document

    def get_document(self, project_id: str, document_id: str, revision_id: str):
        return self.document


class ProposalAndGapTests(unittest.TestCase):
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
        self.manifests = Path(self.tmp.name) / "manifests"

    def reopen(self) -> None:
        self.store.close()
        self.store = SQLiteStore(self.db_path)
        self.addCleanup(self.store.close)

    def prepare(
        self,
        text: str = "El operador debe explicar el criterio a las solicitudes.",
        *,
        source_id: str | None = None,
        source_revision: str = "srev-1",
        remote: bool = True,
        project_id: str = PROJECT_ID,
    ) -> tuple[SourceRecord, CuratedDocument, Reader]:
        self.counter += 1
        source_id = source_id or f"source-{self.counter}"
        path = Path(self.tmp.name) / f"{source_id}.md"
        path.write_bytes(text.encode("utf-8"))
        source = SourceRecord(
            project_id=project_id,
            source_id=source_id,
            source_revision=source_revision,
            source_type="text/markdown",
            source_sha256=sha256_bytes(path.read_bytes()),
            document_id="doc-1",
            language="es",
            permissions=(
                SourcePermission(
                    purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                    status=PermissionStatus.ALLOWED,
                    allow_remote_processing=remote,
                ),
            ),
        )
        document = ingest_text(source, path)
        register(
            self.store,
            source,
            document,
            expected_revision=self.store.get_state(project_id).revision,
        )
        return source, document, Reader(document)

    def proposal_payload(
        self,
        span,
        *,
        statement: str = "Explicar el criterio es una práctica esperada.",
        scope: str = "solicitudes",
        rationale: str = "La formulación se apoya en el pasaje citado.",
        doubts: tuple[str, ...] = ("Revisar alcance",),
        conditions: tuple[str, ...] = (),
        exceptions: tuple[str, ...] = (),
        questions: tuple[str, ...] = (),
        excerpt: str | None = None,
        span_id: str | None = None,
    ) -> dict[str, object]:
        return {
            "candidates": [{
                "statement": statement,
                "scope": scope,
                "conditions": list(conditions),
                "exceptions": list(exceptions),
                "rationale": rationale,
                "citations": [{
                    "span_id": span_id if span_id is not None else span.span_id,
                    "excerpt": excerpt if excerpt is not None else span.excerpt,
                }],
                "doubts": list(doubts),
            }],
            "questions": list(questions),
        }

    def run_implicit(
        self,
        source,
        document,
        reader,
        provider: FakeProvider,
        *,
        run_id: str,
        enabled: bool = True,
        policy: ExecutionPolicy | None = None,
        limits: ExecutionLimits | None = None,
        should_cancel=None,
        executor: ProviderExecutor | None = None,
    ) -> ProposalResult:
        return extract_implicit(
            store=self.store,
            reader=reader,
            source=source,
            document=document,
            provider=provider,
            policy=policy or self.policy,
            project_scope="solicitudes",
            run_id=run_id,
            enabled=enabled,
            executor=executor,
            limits=limits,
            should_cancel=should_cancel,
            now=lambda: "2026-12-23T12:00:00Z",
        )

    def run_values(
        self,
        source,
        document,
        reader,
        provider: FakeProvider,
        *,
        run_id: str,
        enabled: bool = True,
        executor: ProviderExecutor | None = None,
    ) -> ProposalResult:
        return extract_values(
            store=self.store,
            reader=reader,
            source=source,
            document=document,
            provider=provider,
            policy=self.policy,
            project_scope="solicitudes",
            run_id=run_id,
            enabled=enabled,
            executor=executor,
            now=lambda: "2026-12-23T12:00:00Z",
        )

    def gap_request(
        self,
        topic: str,
        *,
        sources: tuple[tuple[SourceRecord, CuratedDocument], ...] = (),
        scope: str = "solicitudes",
        question: str = "¿Existe una regla documental sobre este tema?",
        scope_complete: bool = True,
    ) -> GapTopicRequest:
        return GapTopicRequest(
            topic=topic,
            scope=scope,
            question=question,
            sources=sources,
            scope_complete=scope_complete,
        )

    # ------------------------------------------------------------------
    # Opt-in y distinción de orígenes
    # ------------------------------------------------------------------
    def test_disabled_routes_make_no_provider_calls_or_records(self) -> None:
        source, document, reader = self.prepare()
        provider = FakeProvider()
        implicit = extract_implicit(
            store=self.store, reader=reader, source=source, document=document,
            provider=provider, policy=self.policy, project_scope="solicitudes",
            run_id="implicit-off", enabled=False,
        )
        values = extract_values(
            store=self.store, reader=reader, source=source, document=document,
            provider=provider, policy=self.policy, project_scope="solicitudes",
            run_id="values-off", enabled=False,
        )
        gaps = suggest_gaps(
            store=self.store, project_id=PROJECT_ID, run_id="gaps-off",
            matrix=(self.gap_request("tema", sources=((source, document),)),),
            enabled=False,
        )
        self.assertFalse(implicit.enabled)
        self.assertFalse(values.enabled)
        self.assertFalse(gaps.enabled)
        self.assertEqual(implicit.candidate_ids, ())
        self.assertEqual(values.candidate_ids, ())
        self.assertEqual(gaps.suggestions, ())
        self.assertEqual(provider.call_count, 0)
        self.assertEqual(self.store.list_runs(PROJECT_ID), ())
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())
        self.assertEqual(self.store.list_evidence_spans(PROJECT_ID), ())
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())
        self.assertEqual(self.store.list_gap_suggestions(PROJECT_ID), ())

    def test_explicit_implicit_and_value_candidates_are_distinguishable_and_persist(self) -> None:
        text = "El operador debe explicar el criterio a las solicitudes."
        source, document, reader = self.prepare(text)
        span = _span(source, document, document.leaves()[0])
        explicit_payload = {"candidates": [{
            "statement": text,
            "modality": "obligation",
            "scope": "solicitudes",
            "conditions": [],
            "exceptions": [],
            "citations": [{"span_id": span.span_id, "excerpt": span.excerpt}],
            "doubts": ["Revisar alcance"],
        }]}
        manifest = extract_explicit(
            store=self.store, reader=reader, source=source, document=document,
            provider=FakeProvider(script=(
                FakeReply(text=canonical_json_text(explicit_payload)),
            )),
            policy=self.policy, project_scope="solicitudes",
            run_id="explicit-1", manifest_directory=self.manifests,
        )
        self.assertTrue(manifest.complete)
        implicit_payload = self.proposal_payload(
            span, statement="Explicar el criterio es una práctica esperada.",
        )
        implicit_result = self.run_implicit(
            source, document, reader,
            FakeProvider(script=(
                FakeReply(text=canonical_json_text(implicit_payload)),
            )),
            run_id="implicit-1",
        )
        value_payload = self.proposal_payload(
            span,
            statement="La transparencia guía la atención de solicitudes.",
            rationale="El pasaje asocia transparencia con la atención.",
        )
        value_result = self.run_values(
            source, document, reader,
            FakeProvider(script=(
                FakeReply(text=canonical_json_text(value_payload)),
            )),
            run_id="values-1",
        )
        self.assertEqual(len(implicit_result.candidate_ids), 1)
        self.assertEqual(len(value_result.candidate_ids), 1)

        candidates = self.store.list_candidates(PROJECT_ID)
        self.assertEqual(len(candidates), 3)
        by_kind = {item.origin.kind: item for item in candidates}
        self.assertEqual(
            set(by_kind),
            {
                OriginKind.DOCUMENT_EXPLICIT,
                OriginKind.DOCUMENT_IMPLICIT,
                OriginKind.VALUE_INDUCTION,
            },
        )
        explicit = by_kind[OriginKind.DOCUMENT_EXPLICIT]
        implicit = by_kind[OriginKind.DOCUMENT_IMPLICIT]
        value = by_kind[OriginKind.VALUE_INDUCTION]
        self.assertEqual(explicit.suggested_modality, Modality.OBLIGATION)
        self.assertIsNone(implicit.suggested_modality)
        self.assertEqual(implicit.suggested_type, ContentType.BEHAVIORAL_PRINCIPLE)
        self.assertIsNone(value.suggested_modality)
        self.assertEqual(value.suggested_type, ContentType.VALUE)
        self.assertEqual(implicit.origin.kind.value, "document_implicit")
        self.assertEqual(value.origin.kind.value, "value_induction")
        self.assertEqual(len({item.candidate_id for item in candidates}), 3)
        for candidate in candidates:
            self.assertIs(candidate.status, CandidateStatus.PROPOSED)

        assessments = self.store.list_evidence_assessments(PROJECT_ID)
        self.assertEqual(len(assessments), 2)
        self.assertEqual(
            {item.candidate_id for item in assessments},
            {implicit.candidate_id, value.candidate_id},
        )
        for assessment in assessments:
            self.assertIs(assessment.method, AssessmentMethod.DETERMINISTIC)
            self.assertIs(assessment.verdict, AssessmentVerdict.SUPPORTED)
            self.assertIs(assessment.checks.modality, CheckOutcome.NOT_APPLICABLE)
            self.assertEqual(
                canonical_json_bytes(assessment.to_dict()),
                canonical_json_bytes(
                    EvidenceAssessment.from_dict(assessment.to_dict()).to_dict()
                ),
            )
        self.assertEqual(self.store.list_principle_identities(PROJECT_ID), ())
        self.assertEqual(self.store.list_principle_revisions(PROJECT_ID), ())
        snapshot = self.store.load_snapshot(PROJECT_ID)
        self.assertEqual(
            {item.candidate_id for item in snapshot.candidates},
            {item.candidate_id for item in candidates},
        )
        self.assertEqual(snapshot.principles, ())
        self.assertEqual(snapshot.revisions, ())

        self.reopen()
        reopened_candidates = self.store.list_candidates(PROJECT_ID)
        self.assertEqual(
            {item.candidate_id for item in reopened_candidates},
            {item.candidate_id for item in candidates},
        )
        self.assertEqual(
            {item.origin.kind for item in reopened_candidates},
            {
                OriginKind.DOCUMENT_EXPLICIT,
                OriginKind.DOCUMENT_IMPLICIT,
                OriginKind.VALUE_INDUCTION,
            },
        )
        self.assertEqual(
            len(self.store.list_evidence_assessments(PROJECT_ID)), 2
        )
        self.assertEqual(
            self.store.get_evidence_assessment(
                PROJECT_ID, assessments[0].assessment_id
            ),
            assessments[0],
        )

    def test_repeat_proposal_reuses_span_and_candidate_and_adds_assessment(self) -> None:
        source, document, reader = self.prepare()
        span = _span(source, document, document.leaves()[0])
        payload = self.proposal_payload(span)
        provider = FakeProvider(script=(
            FakeReply(text=canonical_json_text(payload)),
        ))
        executor = ProviderExecutor(self.store)
        first = self.run_implicit(
            source, document, reader, provider, run_id="implicit-repeat-1",
            executor=executor,
        )
        second = self.run_implicit(
            source, document, reader, provider, run_id="implicit-repeat-2",
            executor=executor,
        )
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(first.candidate_ids, second.candidate_ids)
        self.assertEqual(len(first.candidate_ids), 1)
        self.assertNotEqual(first.assessment_ids, second.assessment_ids)
        self.assertEqual(len(self.store.list_evidence_spans(PROJECT_ID)), 1)
        self.assertEqual(len(self.store.list_candidates(PROJECT_ID)), 1)
        self.assertEqual(
            len(self.store.list_evidence_assessments(PROJECT_ID)), 2
        )
        first_outcome = first.outcomes[0]
        second_outcome = second.outcomes[0]
        self.assertIsNotNone(first_outcome.provider_run_id)
        self.assertIsNotNone(second_outcome.provider_run_id)
        self.assertNotEqual(first_outcome.provider_run_id, second_outcome.provider_run_id)
        candidate = self.store.get_candidate(PROJECT_ID, first.candidate_ids[0])
        self.assertEqual(
            candidate.origin.generator_run_id, first_outcome.provider_run_id
        )
        second_child = self.store.get_run(
            PROJECT_ID, second_outcome.provider_run_id
        )
        self.assertIn("CACHE_HIT", [item.code for item in second_child.diagnostics])
        first_assessment = self.store.get_evidence_assessment(
            PROJECT_ID, first.assessment_ids[0]
        )
        second_assessment = self.store.get_evidence_assessment(
            PROJECT_ID, second.assessment_ids[0]
        )
        self.assertEqual(first_assessment.candidate_id, second_assessment.candidate_id)
        self.assertEqual(first_assessment.run_id, "implicit-repeat-1")
        self.assertEqual(second_assessment.run_id, "implicit-repeat-2")
        self.assertEqual(
            self.store.get_run(PROJECT_ID, "implicit-repeat-1").status,
            RunStatus.COMPLETED,
        )
        self.assertEqual(
            self.store.get_run(PROJECT_ID, "implicit-repeat-2").status,
            RunStatus.COMPLETED,
        )

    # ------------------------------------------------------------------
    # Respuestas sin propuesta y fallos
    # ------------------------------------------------------------------
    def test_questions_only_records_review_diagnostic_without_positive_records(self) -> None:
        source, document, reader = self.prepare()
        span = _span(source, document, document.leaves()[0])
        payload = {"candidates": [], "questions": ["¿Se aplica a solicitudes externas?"]}
        provider = FakeProvider(script=(
            FakeReply(text=canonical_json_text(payload)),
        ))
        result = self.run_implicit(
            source, document, reader, provider, run_id="implicit-questions",
        )
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(result.candidate_ids, ())
        self.assertEqual(result.assessment_ids, ())
        self.assertEqual(result.questions, ("¿Se aplica a solicitudes externas?",))
        self.assertEqual(result.outcomes[0].status, "processed")
        self.assertIsNone(result.outcomes[0].reason)
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())
        self.assertEqual(self.store.list_evidence_spans(PROJECT_ID), (span,))
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())
        root = self.store.get_run(PROJECT_ID, "implicit-questions")
        self.assertIs(root.status, RunStatus.PARTIAL)
        codes = [item.code for item in root.diagnostics]
        self.assertIn("REVIEW_QUESTION", codes)

    def test_provider_and_payload_failures_leave_partial_runs_without_records(self) -> None:
        source, document, reader = self.prepare()
        span = _span(source, document, document.leaves()[0])
        cases = (
            (
                "invalid-json", FakeProvider(script=(
                    FakeReply(text="esto no es JSON"),
                )),
                "INVALID_SCHEMA", 1, {}, None, None,
            ),
            (
                "unauthorized", FakeProvider(), "UNAUTHORIZED_TRANSMISSION", 0,
                {"policy": replace(self.policy, authorized_providers=())},
                None, None,
            ),
            (
                "budget", FakeProvider(), "BUDGET_EXHAUSTED", 0, {},
                ExecutionLimits(max_calls=0, max_retries=0), None,
            ),
            (
                "cancel", FakeProvider(), "PROVIDER_CANCELLED", 0, {},
                None, lambda: True,
            ),
            (
                "bad-excerpt", FakeProvider(script=(
                    FakeReply(text=canonical_json_text(self.proposal_payload(
                        span, excerpt="Cita adulterada.",
                    ))),
                )),
                "INVALID_SPAN", 1, {}, None, None,
            ),
        )
        for (
            name, provider, expected_code, expected_calls, kwargs,
            limits, should_cancel,
        ) in cases:
            with self.subTest(name=name):
                run_id = f"implicit-fail-{name}"
                result = self.run_implicit(
                    source, document, reader, provider, run_id=run_id,
                    limits=limits, should_cancel=should_cancel, **kwargs,
                )
                self.assertEqual(provider.call_count, expected_calls)
                self.assertEqual(result.candidate_ids, ())
                self.assertEqual(result.assessment_ids, ())
                self.assertEqual(result.outcomes[0].status, "failed")
                self.assertEqual(result.outcomes[0].reason, expected_code)
                root = self.store.get_run(PROJECT_ID, run_id)
                self.assertIs(root.status, RunStatus.PARTIAL)
                self.assertIn(
                    expected_code, [item.code for item in root.diagnostics]
                )
                self.assertEqual(self.store.list_candidates(PROJECT_ID), ())
                self.assertEqual(self.store.list_evidence_spans(PROJECT_ID), ())
                self.assertEqual(
                    self.store.list_evidence_assessments(PROJECT_ID), ()
                )

    def test_cas_conflict_during_proposal_call_leaves_partial_run(self) -> None:
        source, document, reader = self.prepare()
        span = _span(source, document, document.leaves()[0])
        payload = self.proposal_payload(span)

        def concurrent_write(_call):
            other_source = replace(
                source, source_id="source-concurrent", document_id="doc-other",
            )
            self.store.commit(
                PROJECT_ID,
                EntityBatch(sources=(other_source,)),
                expected_revision=self.store.get_state(PROJECT_ID).revision,
            )

        provider = FakeProvider(
            script=(FakeReply(text=canonical_json_text(payload)),),
            on_call=concurrent_write,
        )
        result = self.run_implicit(
            source, document, reader, provider, run_id="implicit-cas",
        )
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(result.outcomes[0].status, "failed")
        self.assertEqual(result.outcomes[0].reason, "STALE_REVISION")
        self.assertEqual(result.candidate_ids, ())
        self.assertEqual(result.assessment_ids, ())
        root = self.store.get_run(PROJECT_ID, "implicit-cas")
        self.assertIs(root.status, RunStatus.PARTIAL)
        self.assertIn("STALE_REVISION", [item.code for item in root.diagnostics])
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())
        self.assertEqual(self.store.list_evidence_spans(PROJECT_ID), ())
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())

    # ------------------------------------------------------------------
    # Sugerencias de vacío
    # ------------------------------------------------------------------
    def test_gap_suggestions_coverages_queries_reopen_and_no_normative_candidates(self) -> None:
        source_a, doc_a, _reader_a = self.prepare(
            "El operador debe explicar el criterio.", source_id="source-a",
        )
        source_b, doc_b, _reader_b = self.prepare(
            "El supervisor debe responder.", source_id="source-b",
        )
        partial_doc_b = replace(doc_b, partial=True)
        matrix = (
            self.gap_request("tema-conocido", sources=((source_a, doc_a),)),
            self.gap_request(
                "tema-parcial", sources=((source_a, doc_a),),
                scope_complete=False,
            ),
            self.gap_request("tema-sin-fuentes", sources=()),
            self.gap_request(
                "tema-fuente-parcial",
                sources=((source_b, partial_doc_b),),
            ),
        )
        result = suggest_gaps(
            store=self.store, project_id=PROJECT_ID, run_id="gaps-1",
            matrix=matrix, enabled=True, matrix_version="1.0",
            now=lambda: "2026-12-23T13:00:00Z",
        )
        self.assertTrue(result.enabled)
        self.assertEqual(len(result.suggestions), 4)
        by_topic = {item.topic: item for item in result.suggestions}
        known = by_topic["tema-conocido"]
        partial = by_topic["tema-parcial"]
        no_sources = by_topic["tema-sin-fuentes"]
        partial_source = by_topic["tema-fuente-parcial"]
        self.assertIs(known.coverage, GapCoverage.KNOWN)
        self.assertEqual(len(known.inspected_sources), 1)
        self.assertIs(known.inspected_sources[0].coverage, GapCoverage.KNOWN)
        self.assertIs(partial.coverage, GapCoverage.PARTIAL)
        self.assertIs(partial.inspected_sources[0].coverage, GapCoverage.KNOWN)
        self.assertIs(no_sources.coverage, GapCoverage.UNKNOWN)
        self.assertEqual(no_sources.inspected_sources, ())
        self.assertIs(partial_source.coverage, GapCoverage.UNKNOWN)
        self.assertIs(
            partial_source.inspected_sources[0].coverage, GapCoverage.UNKNOWN
        )
        self.assertEqual(len({item.gap_id for item in result.suggestions}), 4)
        for suggestion in result.suggestions:
            self.assertEqual(
                canonical_json_bytes(suggestion.to_dict()),
                canonical_json_bytes(
                    GapSuggestion.from_dict(suggestion.to_dict()).to_dict()
                ),
            )
            self.assertEqual(suggestion.run_id, "gaps-1")
            self.assertEqual(suggestion.matrix_version, "1.0")
            self.assertEqual(
                self.store.get_gap_suggestion(PROJECT_ID, suggestion.gap_id),
                suggestion,
            )
        root = self.store.get_run(PROJECT_ID, "gaps-1")
        self.assertIs(root.status, RunStatus.COMPLETED)
        self.assertEqual(root.kind, "gap-suggestions")
        self.assertEqual(len(root.outputs), 4)
        self.assertEqual(
            {item.artifact_id for item in root.outputs},
            {item.gap_id for item in result.suggestions},
        )
        self.assertEqual(
            {item.digest_sha256 for item in root.outputs},
            {item.digest_sha256 for item in result.suggestions},
        )
        # Las ausencias no crean candidatos ni entidades normativas.
        self.assertEqual(self.store.list_candidates(PROJECT_ID), ())
        self.assertEqual(self.store.list_evidence_assessments(PROJECT_ID), ())
        self.assertEqual(self.store.list_principle_identities(PROJECT_ID), ())
        self.assertEqual(self.store.list_principle_revisions(PROJECT_ID), ())
        self.assertEqual(self.store.load_snapshot(PROJECT_ID).candidates, ())

        self.assertEqual(len(self.store.list_gap_suggestions(PROJECT_ID)), 4)
        self.assertEqual(
            len(self.store.list_gap_suggestions(PROJECT_ID, run_id="gaps-1")), 4
        )
        self.assertEqual(
            self.store.list_gap_suggestions(PROJECT_ID, run_id="gaps-other"), ()
        )
        self.assertEqual(
            [item.gap_id for item in self.store.list_gap_suggestions(
                PROJECT_ID, topic="tema-parcial",
            )],
            [partial.gap_id],
        )
        self.assertEqual(
            len(self.store.list_gap_suggestions(
                PROJECT_ID, coverage=GapCoverage.UNKNOWN,
            )),
            2,
        )
        self.assertEqual(
            len(self.store.list_gap_suggestions(PROJECT_ID, coverage="partial")),
            1,
        )
        self.assertEqual(
            len(self.store.list_gap_suggestions(
                PROJECT_ID, source_id="source-a",
            )),
            2,
        )
        self.assertEqual(
            [item.gap_id for item in self.store.list_gap_suggestions(
                PROJECT_ID, source_id="source-b",
            )],
            [partial_source.gap_id],
        )

        self.reopen()
        reopened = self.store.list_gap_suggestions(PROJECT_ID)
        self.assertEqual(
            {item.gap_id for item in reopened},
            {item.gap_id for item in result.suggestions},
        )
        self.assertEqual(
            self.store.get_gap_suggestion(PROJECT_ID, known.gap_id), known
        )
        self.assertEqual(
            self.store.get_run(PROJECT_ID, "gaps-1").status, RunStatus.COMPLETED
        )

    def test_gap_validation_model_invariants_and_commit_failure(self) -> None:
        source, document, _reader = self.prepare()
        # Fuente no registrada.
        path = Path(self.tmp.name) / "unregistered.md"
        text = "Texto de fuente no registrada."
        path.write_bytes(text.encode("utf-8"))
        unregistered = SourceRecord(
            project_id=PROJECT_ID, source_id="source-unregistered",
            source_revision="srev-1", source_type="text/markdown",
            source_sha256=sha256_bytes(path.read_bytes()), document_id="doc-u",
            language="es", permissions=(SourcePermission(
                purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                status=PermissionStatus.ALLOWED, allow_remote_processing=True,
            ),),
        )
        unregistered_doc = ingest_text(unregistered, path)
        with self.assertRaises(GapError) as ctx:
            suggest_gaps(
                store=self.store, project_id=PROJECT_ID, run_id="gaps-invalid",
                matrix=(self.gap_request(
                    "tema", sources=((unregistered, unregistered_doc),),
                ),),
                enabled=True,
            )
        self.assertEqual(ctx.exception.code, "SOURCE_NOT_REGISTERED")
        self.assertEqual(self.store.list_runs(PROJECT_ID), ())

        # Fuente registrada en otro proyecto.
        other_project = replace(make_project(), project_id="proj-other")
        self.store.create_project(other_project)
        other_source, other_doc, _ = self.prepare(
            "El operador debe informar.", project_id="proj-other",
            source_id="source-other",
        )
        with self.assertRaises(GapError) as ctx:
            suggest_gaps(
                store=self.store, project_id=PROJECT_ID, run_id="gaps-cross",
                matrix=(self.gap_request(
                    "tema", sources=((other_source, other_doc),),
                ),),
                enabled=True,
            )
        self.assertEqual(ctx.exception.code, "PROJECT_MISMATCH")

        # Tema/ámbito duplicado y fuente duplicada dentro del tema.
        duplicate_topic = self.gap_request(
            "tema", sources=((source, document),),
        )
        with self.assertRaises(GapError) as ctx:
            suggest_gaps(
                store=self.store, project_id=PROJECT_ID, run_id="gaps-dup-topic",
                matrix=(duplicate_topic, duplicate_topic), enabled=True,
            )
        self.assertEqual(ctx.exception.code, "INVALID_MATRIX")
        with self.assertRaises(GapError) as ctx:
            suggest_gaps(
                store=self.store, project_id=PROJECT_ID, run_id="gaps-dup-source",
                matrix=(self.gap_request(
                    "tema", sources=((source, document), (source, document)),
                ),),
                enabled=True,
            )
        self.assertEqual(ctx.exception.code, "INVALID_MATRIX")

        # La fuente cambió respecto de la revisión registrada.
        changed = replace(source, language="fr")
        with self.assertRaises(GapError) as ctx:
            suggest_gaps(
                store=self.store, project_id=PROJECT_ID, run_id="gaps-changed",
                matrix=(self.gap_request(
                    "tema", sources=((changed, document),),
                ),),
                enabled=True,
            )
        self.assertEqual(ctx.exception.code, "SOURCE_CHANGED")

        # Invariantes del contrato GapSuggestion.
        source_digest = canonical_sha256(source.to_dict())
        revision_digest = canonical_sha256(document.revision.to_dict())
        inspected = GapSource(
            source_id=source.source_id,
            source_revision=source.source_revision,
            source_digest_sha256=source_digest,
            document_id=document.revision.document_id,
            revision_id=document.revision.revision_id,
            revision_digest_sha256=revision_digest,
            coverage=GapCoverage.KNOWN,
        )
        base = {
            "gap_id": "gap-" + canonical_sha256("model-gap"),
            "project_id": PROJECT_ID,
            "run_id": "gaps-model",
            "topic": "tema",
            "scope": "solicitudes",
            "question": "¿Existe una regla?",
            "reason": "Motivo breve.",
            "matrix_version": "1.0",
            "created_at": "2026-12-23T12:00:00Z",
        }
        with self.assertRaises(ValueError):
            GapSuggestion(
                **base, coverage=GapCoverage.KNOWN, inspected_sources=(),
            )
        unknown_source = replace(inspected, coverage=GapCoverage.UNKNOWN)
        with self.assertRaises(ValueError):
            GapSuggestion(
                **base, coverage=GapCoverage.KNOWN,
                inspected_sources=(unknown_source,),
            )
        with self.assertRaises(ValueError):
            GapSuggestion(
                **base, coverage=GapCoverage.PARTIAL,
                inspected_sources=(unknown_source,),
            )
        valid_model = GapSuggestion(
            **base, coverage=GapCoverage.KNOWN, inspected_sources=(inspected,),
        )
        self.assertEqual(
            GapSuggestion.from_dict(valid_model.to_dict()), valid_model
        )
        with self.assertRaises(ValueError):
            GapTopicRequest(
                topic=" ", scope="solicitudes", question="¿Pregunta?",
            )

        # Fallo del commit de gaps: el run queda failed con diagnóstico.
        self.assertEqual(self.store.list_runs(PROJECT_ID), ())
        failure = PersistenceError(
            PersistenceErrorCode.STALE_REVISION, "forced gap conflict"
        )
        with patch.object(self.store, "commit", side_effect=failure):
            with self.assertRaises(PersistenceError) as ctx:
                suggest_gaps(
                    store=self.store, project_id=PROJECT_ID,
                    run_id="gaps-commit-fail",
                    matrix=(self.gap_request(
                        "tema", sources=((source, document),),
                    ),),
                    enabled=True, now=lambda: "2026-12-23T13:00:00Z",
                )
        self.assertEqual(ctx.exception.code, "STALE_REVISION")
        self.assertEqual(self.store.list_gap_suggestions(PROJECT_ID), ())
        failed_run = self.store.get_run(PROJECT_ID, "gaps-commit-fail")
        self.assertIs(failed_run.status, RunStatus.FAILED)
        self.assertEqual(
            [item.code for item in failed_run.diagnostics],
            ["STALE_REVISION"],
        )

    # ------------------------------------------------------------------
    # Rechazo de referencias obsoletas
    # ------------------------------------------------------------------
    def test_persistence_rejects_stale_assessment_and_gap_references(self) -> None:
        source, document, reader = self.prepare()
        span = _span(source, document, document.leaves()[0])
        payload = self.proposal_payload(span)
        result = self.run_implicit(
            source, document, reader,
            FakeProvider(script=(
                FakeReply(text=canonical_json_text(payload)),
            )),
            run_id="implicit-ok",
        )
        assessment = self.store.get_evidence_assessment(
            PROJECT_ID, result.assessment_ids[0]
        )
        gap_result = suggest_gaps(
            store=self.store, project_id=PROJECT_ID, run_id="gaps-ok",
            matrix=(self.gap_request(
                "tema", sources=((source, document),),
            ),),
            enabled=True, now=lambda: "2026-12-23T13:00:00Z",
        )
        suggestion = gap_result.suggestions[0]

        stale_assessments = (
            (
                "candidate-digest",
                replace(
                    assessment,
                    assessment_id="assessment-" + "a" * 64,
                    candidate_digest_sha256="0" * 64,
                ),
            ),
            (
                "span-digest",
                replace(
                    assessment,
                    assessment_id="assessment-" + "b" * 64,
                    spans=(replace(
                        assessment.spans[0], span_digest_sha256="0" * 64,
                    ),),
                ),
            ),
            (
                "missing-run",
                replace(
                    assessment,
                    assessment_id="assessment-" + "c" * 64,
                    run_id="verify-missing",
                ),
            ),
        )
        for name, stale in stale_assessments:
            with self.subTest(name=name):
                with self.assertRaises(PersistenceError) as ctx:
                    self.store.append_evidence_assessment(
                        PROJECT_ID, stale,
                        expected_revision=self.store.get_state(PROJECT_ID).revision,
                    )
                self.assertEqual(
                    ctx.exception.code,
                    PersistenceErrorCode.REFERENCE_MISMATCH.value,
                )

        stale_suggestion = replace(
            suggestion,
            gap_id="gap-" + "d" * 64,
            inspected_sources=(replace(
                suggestion.inspected_sources[0],
                source_digest_sha256="0" * 64,
            ),),
        )
        with self.assertRaises(PersistenceError) as ctx:
            self.store.append_gap_suggestion(
                PROJECT_ID, stale_suggestion,
                expected_revision=self.store.get_state(PROJECT_ID).revision,
            )
        self.assertEqual(
            ctx.exception.code, PersistenceErrorCode.REFERENCE_MISMATCH.value
        )

        stale_revision = replace(
            suggestion,
            gap_id="gap-" + "e" * 64,
            inspected_sources=(replace(
                suggestion.inspected_sources[0],
                revision_digest_sha256="0" * 64,
            ),),
        )
        with self.assertRaises(PersistenceError) as ctx:
            self.store.append_gap_suggestion(
                PROJECT_ID, stale_revision,
                expected_revision=self.store.get_state(PROJECT_ID).revision,
            )
        self.assertEqual(
            ctx.exception.code, PersistenceErrorCode.REFERENCE_MISMATCH.value
        )

        missing_gap_run = replace(
            suggestion, gap_id="gap-" + "f" * 64, run_id="gaps-missing",
        )
        with self.assertRaises(PersistenceError) as ctx:
            self.store.append_gap_suggestion(
                PROJECT_ID, missing_gap_run,
                expected_revision=self.store.get_state(PROJECT_ID).revision,
            )
        self.assertEqual(
            ctx.exception.code, PersistenceErrorCode.REFERENCE_MISMATCH.value
        )
        self.assertEqual(
            self.store.get_evidence_assessment(
                PROJECT_ID, assessment.assessment_id
            ),
            assessment,
        )
        self.assertEqual(
            self.store.get_gap_suggestion(PROJECT_ID, suggestion.gap_id),
            suggestion,
        )


class ExtractionImportLightnessTests(unittest.TestCase):
    def test_extraction_import_is_lightweight_and_lazy(self) -> None:
        root = Path(__file__).resolve().parents[2]
        script = """
import socket
import sys

class BlockedSocket(socket.socket):
    def __init__(self, *args, **kwargs):
        raise RuntimeError("network access blocked during import test")

socket.socket = BlockedSocket
import mason.constitution.extraction as extraction
forbidden = {
    "mason.constitution.providers",
    "mason.constitution.prompts",
    "mason.constitution.persistence",
    "mason.cli", "mason.chat", "mason.merge", "mason.convert",
    "mason.data", "torch", "transformers", "peft", "llama_cpp",
    "unsloth", "lingo_ai", "openai",
}
loaded = sorted(name for name in forbidden if name in sys.modules)
assert not loaded, loaded
assert extraction.EvidenceAssessment is not None
assert extraction.GapSuggestion is not None
loaded = sorted(name for name in forbidden if name in sys.modules)
assert not loaded, loaded
print("ok")
"""
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(root)
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
