from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from mason.contracts import (
    DocumentRevision, EvidenceSpan, PermissionPurpose, PermissionStatus,
    SourcePermission, SourceRecord, canonical_json_bytes, exact_text_sha256,
    sha256_bytes,
)
from mason.constitution.core.models import Candidate, CandidateStatus, ContentType, Modality, Origin, OriginKind
from mason.constitution.extraction import verify_candidate
from mason.constitution.normalization import (
    NormalizationRun, exact_fingerprint, load_normalization_result, normalize_project,
    normalization_is_current, normalize_search, propose_pairs,
)
from mason.constitution.persistence import EntityBatch, PersistenceError, PersistenceErrorCode, RunCreate, RunStatus, SQLiteStore
from mason.constitution.providers import ExecutionPolicy
from mason.constitution.sources import Block, CuratedDocument
from tests.constitution.fixtures import PROJECT_ID, make_candidate, make_project


class LexicalNormalizationTests(unittest.TestCase):
    def test_fingerprint_preserves_critical_differences(self):
        base = replace(make_candidate(), schema_version="1.1", suggested_statement="Debe proteger datos", suggested_type=ContentType.HARD_CONSTRAINT, suggested_modality=Modality.OBLIGATION)
        fingerprint = exact_fingerprint(base, language="es")
        self.assertEqual(fingerprint, exact_fingerprint(replace(base, suggested_statement="  DEBE   proteger datos  ", candidate_id="candidate-2"), language="es"))
        for change in (
            {"suggested_statement": "No debe proteger datos"},
            {"suggested_modality": Modality.PROHIBITION},
            {"suggested_type": ContentType.VALUE},
            {"suggested_scope": "salud"},
            {"conditions": ("si existe consentimiento",)},
            {"exceptions": ("salvo emergencia",)},
        ):
            with self.subTest(change=change):
                self.assertNotEqual(fingerprint, exact_fingerprint(replace(base, **change), language="es"))
        self.assertNotEqual(fingerprint, exact_fingerprint(base, language="en"))

    def test_retrieval_keeps_negation_and_isolates_projects_and_types(self):
        base = replace(make_candidate(), suggested_statement="debe proteger datos", suggested_type=ContentType.HARD_CONSTRAINT)
        negative = replace(base, candidate_id="candidate-2", suggested_statement="no debe proteger datos")
        other_project = replace(base, candidate_id="candidate-3", project_id="project-2")
        other_type = replace(base, candidate_id="candidate-4", suggested_type=ContentType.VALUE)
        self.assertEqual(propose_pairs((base, negative, other_project, other_type)), ((base.candidate_id, negative.candidate_id, .75),))
        self.assertEqual(normalize_search("  NO\tDebe  "), "no debe")

    def test_common_postings_are_bounded(self):
        base = make_candidate()
        candidates = tuple(replace(base, candidate_id=f"candidate-{i}", suggested_statement="comun") for i in range(3))
        self.assertEqual(propose_pairs(candidates, max_posting=2), ())
        with self.assertRaises(ValueError):
            propose_pairs((base, base))


class Reader:
    def __init__(self, documents):
        self.documents = documents

    def get_document(self, project_id, document_id, revision_id):
        return self.documents.get((project_id, document_id, revision_id))


class NormalizationServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "mason.sqlite3"
        self.store = SQLiteStore(self.path)
        self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        self.documents = {}

    def candidate(self, candidate_id, statement="Debe proteger datos", *, source_id=None,
                  modality=Modality.OBLIGATION, content_type=ContentType.HARD_CONSTRAINT,
                  scope="servicio", conditions=(), exceptions=()):
        return Candidate(
            schema_version="1.1", candidate_id=candidate_id, project_id=PROJECT_ID,
            origin=Origin(kind=OriginKind.DOCUMENT_EXPLICIT,
                          evidence_span_ids=(f"span-{source_id}",) if source_id else ()),
            suggested_statement=statement, suggested_type=content_type,
            suggested_modality=modality, suggested_scope=scope,
            conditions=conditions, exceptions=exceptions,
        )

    def register(self, source_id, candidate):
        text = candidate.suggested_statement
        raw_hash = sha256_bytes(text.encode("utf-8"))
        source = SourceRecord(
            project_id=PROJECT_ID, source_id=source_id, source_revision="srev-1",
            source_type="fixture", source_sha256=raw_hash, document_id=f"doc-{source_id}",
            language="es", permissions=(SourcePermission(
                purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                status=PermissionStatus.ALLOWED,
            ),),
        )
        revision = DocumentRevision(
            document_id=f"doc-{source_id}", revision_id=f"rev-{source_id}",
            source_id=source_id, source_revision="srev-1", source_sha256=raw_hash,
            derived_sha256=exact_text_sha256(text), extractor_name="fixture",
            extractor_version="1.0",
        )
        span = EvidenceSpan(
            span_id=f"span-{source_id}", source_id=source_id,
            source_revision="srev-1", document_id=revision.document_id,
            revision_id=revision.revision_id, derived_sha256=revision.derived_sha256,
            block_id="body", offset_start=0, offset_end=len(text),
            excerpt_sha256=exact_text_sha256(text), excerpt=text,
        )
        document = CuratedDocument(PROJECT_ID, revision, (Block("body", text),))
        self.documents[(PROJECT_ID, revision.document_id, revision.revision_id)] = document
        self.store.commit(
            PROJECT_ID,
            EntityBatch(sources=(source,), document_revisions=(revision,),
                        evidence_spans=(span,), candidates=(candidate,)),
            expected_revision=self.store.get_state(PROJECT_ID).revision,
        )

    def add_plain(self, *candidates):
        self.store.commit(PROJECT_ID, EntityBatch(candidates=tuple(candidates)),
                          expected_revision=self.store.get_state(PROJECT_ID).revision)

    def test_exact_cluster_keeps_all_sources_and_assessments(self):
        left = self.candidate("candidate-a", source_id="source-a")
        right = self.candidate("candidate-b", source_id="source-b")
        self.register("source-a", left)
        self.register("source-b", right)
        assessment = verify_candidate(
            store=self.store, reader=Reader(self.documents), candidate_id=left.candidate_id,
            policy=ExecutionPolicy(project_id=PROJECT_ID), project_scope="servicio",
            run_id="verify-a",
        )
        result = normalize_project(store=self.store, project_id=PROJECT_ID, run_id="normal-1")
        self.assertEqual(len(result.clusters), 1)
        cluster = result.clusters[0]
        self.assertEqual(cluster.member_ids, ("candidate-a", "candidate-b"))
        self.assertEqual({ref.source_id for ref in cluster.sources}, {"source-a", "source-b"})
        self.assertEqual(tuple(ref.assessment_id for ref in cluster.assessments), (assessment.assessment_id,))
        self.assertEqual(result.report["lost_member_count"], 0)
        self.assertEqual(result.report["sources"], {"source-a@srev-1": 1, "source-b@srev-1": 1})
        self.assertEqual(NormalizationRun.from_dict(result.to_dict()), result)
        self.assertEqual(self.store.get_normalization_run(PROJECT_ID, "normal-1"), result)
        self.assertEqual(load_normalization_result(self.store, PROJECT_ID, "normal-1"), result)
        self.assertEqual(self.store.get_run(PROJECT_ID, "normal-1").status, RunStatus.COMPLETED)
        self.assertTrue(normalization_is_current(self.store, result))
        self.store.close()
        self.store = SQLiteStore(self.path)
        self.addCleanup(self.store.close)
        self.assertEqual(self.store.get_normalization_run(PROJECT_ID, "normal-1"), result)
        self.assertEqual(load_normalization_result(self.store, PROJECT_ID, "normal-1"), result)
        self.assertEqual(len(self.store.list_candidates(PROJECT_ID)), 2)

    def test_new_assessment_or_source_revision_marks_run_historical(self):
        candidate = self.candidate("candidate-a", source_id="source-a")
        self.register("source-a", candidate)
        first = verify_candidate(
            store=self.store, reader=Reader(self.documents), candidate_id=candidate.candidate_id,
            policy=ExecutionPolicy(project_id=PROJECT_ID), project_scope="servicio", run_id="verify-a",
        )
        result = normalize_project(store=self.store, project_id=PROJECT_ID, run_id="normal-1")
        self.assertTrue(normalization_is_current(self.store, result))
        self.assertEqual(result.views[0].assessments[0].assessment_id, first.assessment_id)
        verify_candidate(
            store=self.store, reader=Reader(self.documents), candidate_id=candidate.candidate_id,
            policy=ExecutionPolicy(project_id=PROJECT_ID), project_scope="servicio", run_id="verify-b",
        )
        self.assertFalse(normalization_is_current(self.store, result))
        newer_source = replace(self.store.get_source(PROJECT_ID, "source-a", "srev-1"),
                               source_revision="srev-2")
        self.store.commit(PROJECT_ID, EntityBatch(sources=(newer_source,)),
                          expected_revision=self.store.get_state(PROJECT_ID).revision)
        self.assertFalse(normalization_is_current(self.store, result))

    def test_negation_modality_scope_conditions_and_exceptions_never_merge(self):
        base = self.candidate("candidate-a")
        variants = (
            self.candidate("candidate-b", statement="No debe proteger datos"),
            self.candidate("candidate-c", modality=Modality.PROHIBITION),
            self.candidate("candidate-d", scope="salud"),
            self.candidate("candidate-e", conditions=("si hay consentimiento",)),
            self.candidate("candidate-f", exceptions=("salvo emergencia",)),
        )
        self.add_plain(base, *variants)
        result = normalize_project(store=self.store, project_id=PROJECT_ID, run_id="normal-1")
        self.assertEqual(result.clusters, ())
        self.assertEqual(result.report["candidate_count"], 6)
        self.assertEqual(result.report["lost_member_count"], 0)
        reasons = {reason for pair in result.pairs for reason in pair.reasons}
        self.assertIn("NEGATION_DIFF", reasons)
        self.assertIn("MODALITY_DIFF", reasons)
        self.assertIn("SCOPE_DIFF", reasons)
        self.assertIn("CONDITION_DIFF", reasons)
        self.assertIn("EXCEPTION_DIFF", reasons)
        self.assertTrue(all(pair.status == "review_required" and pair.classification != "equivalent" for pair in result.pairs))

    def test_value_isolated_rare_candidate_retained_and_pair_coverage_reported(self):
        base = self.candidate("candidate-a")
        paraphrase = self.candidate("candidate-b", statement="Se deben proteger los datos")
        value = self.candidate("candidate-c", statement="Debe proteger datos", content_type=ContentType.VALUE)
        rare = self.candidate("candidate-d", statement="Exigir custodia criptográfica especial")
        self.add_plain(base, paraphrase, value, rare)
        result = normalize_project(store=self.store, project_id=PROJECT_ID, run_id="normal-1")
        self.assertEqual(result.report["candidate_count"], 4)
        self.assertEqual(result.report["possible_pairs"], 6)
        self.assertEqual(result.report["filtered_pairs"] + result.report["examined_pairs"], 6)
        self.assertEqual(result.report["token_savings"], None)
        self.assertIn("candidate-d", result.report["retained_candidate_ids"])
        self.assertTrue(any({pair.left_candidate_id, pair.right_candidate_id} == {"candidate-a", "candidate-b"} for pair in result.pairs))
        self.assertFalse(any("candidate-c" in (pair.left_candidate_id, pair.right_candidate_id) for pair in result.pairs))

    def test_atomization_keeps_original_and_qualifiers(self):
        candidate = self.candidate(
            "candidate-a", statement="Debe proteger datos y explicar límites",
            conditions=("si hay solicitud",), exceptions=("salvo emergencia",),
        )
        self.add_plain(candidate)
        result = normalize_project(store=self.store, project_id=PROJECT_ID, run_id="normal-1")
        self.assertEqual(len(result.atomizations), 1)
        suggestion = result.atomizations[0]
        self.assertEqual(suggestion.operator, "and")
        self.assertEqual(suggestion.parts, ("Debe proteger datos", "explicar límites"))
        self.assertEqual(suggestion.conditions, candidate.conditions)
        self.assertEqual(suggestion.exceptions, candidate.exceptions)
        self.assertEqual(self.store.get_candidate(PROJECT_ID, candidate.candidate_id), candidate)

    def test_candidate_edit_marks_old_run_stale_without_rewriting_it(self):
        candidate = self.candidate("candidate-a")
        self.add_plain(candidate)
        result = normalize_project(store=self.store, project_id=PROJECT_ID, run_id="normal-1")
        edited = replace(candidate, suggested_statement="Debe preservar datos", status=CandidateStatus.UNDER_REVIEW)
        self.store.commit(PROJECT_ID, EntityBatch(replace_candidates=(edited,)),
                          expected_revision=self.store.get_state(PROJECT_ID).revision)
        self.assertFalse(normalization_is_current(self.store, result))
        self.assertEqual(self.store.get_normalization_run(PROJECT_ID, "normal-1"), result)

    def test_cross_project_lookup_and_tampered_lineage_rejected(self):
        candidate = self.candidate("candidate-a")
        self.add_plain(candidate)
        result = normalize_project(store=self.store, project_id=PROJECT_ID, run_id="normal-1")
        with self.assertRaises(PersistenceError):
            self.store.get_normalization_run("other-project", "normal-1")
        changed = result.to_dict()
        changed["views"][0]["candidate_digest_sha256"] = "0" * 64
        changed["run_id"] = "normal-2"
        changed["report"] = result.report
        tampered = NormalizationRun.from_dict(changed)
        self.store.create_run(RunCreate(
            run_id="normal-2", project_id=PROJECT_ID, kind="candidate-normalization",
            input_sha256=result.input_sha256, config_sha256=result.config_sha256,
            policy_sha256=result.policy_sha256,
        ))
        with self.assertRaises(PersistenceError) as ctx:
            self.store.append_normalization_run(
                PROJECT_ID, tampered, expected_revision=self.store.get_state(PROJECT_ID).revision,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.REFERENCE_MISMATCH.value)
        self.assertEqual(self.store.list_normalization_runs(PROJECT_ID, candidate_id="candidate-a"), (result,))
        self.assertEqual(self.store.list_normalization_runs(PROJECT_ID, modality="prohibition"), ())
        changed_report = result.to_dict()
        changed_report["report"]["candidate_count"] = True
        with self.assertRaises(ValueError):
            NormalizationRun.from_dict(changed_report)

    def test_cas_conflict_fails_run_without_artifact(self):
        candidate = self.candidate("candidate-a")
        self.add_plain(candidate)
        original = self.store.append_normalization_run
        def stale(project_id, result, *, expected_revision=None, expected_digest=None):
            newer = self.candidate("candidate-b", statement="Regla concurrente")
            self.store.commit(PROJECT_ID, EntityBatch(candidates=(newer,)),
                              expected_revision=self.store.get_state(PROJECT_ID).revision)
            return original(project_id, result, expected_revision=expected_revision,
                            expected_digest=expected_digest)
        self.store.append_normalization_run = stale
        with self.assertRaises(PersistenceError) as ctx:
            normalize_project(store=self.store, project_id=PROJECT_ID, run_id="normal-1")
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.STALE_REVISION.value)
        self.assertEqual(self.store.list_normalization_runs(PROJECT_ID), ())
        self.assertEqual(self.store.get_run(PROJECT_ID, "normal-1").status, RunStatus.FAILED)
