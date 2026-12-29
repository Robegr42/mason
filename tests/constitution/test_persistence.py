from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mason.constitution import (
    CandidateStatus,
    ConflictRecord,
    ConflictStatus,
    ConstitutionSnapshot,
    Diagnostic,
    DraftStatus,
    content_digest,
    to_canonical_bytes,
    validate_snapshot,
)
from mason.constitution.persistence import (
    EntityBatch,
    PersistenceError,
    PersistenceErrorCode,
    RunCreate,
    RunOutputRef,
    RunRecord,
    RunStatus,
    RunUsage,
    SQLiteStore,
    load_run_from_json,
    run_digest,
    run_to_canonical_bytes,
)
from mason.contracts import (
    canonical_json_bytes,
    canonical_sha256,
    exact_text_sha256,
    sha256_bytes,
)
from tests.constitution.fixtures import (
    PROJECT_ID,
    make_candidate,
    make_conflict,
    make_decisions,
    make_draft,
    make_identities,
    make_project,
    make_relation,
    make_revisions,
    make_snapshot,
)
from tests.contracts.fixtures import (
    make_document_revision,
    make_evidence_span,
    make_source_record,
)

OTHER_PROJECT_ID = "proj-mason-other"
HASH_A = exact_text_sha256("input v1")
HASH_B = exact_text_sha256("config v1")
HASH_C = exact_text_sha256("policy v1")


class SequenceClock:
    def __init__(self) -> None:
        self._value = 0

    def __call__(self) -> str:
        self._value += 1
        return f"2026-12-22T12:00:00.{self._value:06d}Z"


def _other_project():
    return replace(make_project(), project_id=OTHER_PROJECT_ID)


def _other_candidate(project_id: str, candidate_id: str = "candidate-1", *, status=CandidateStatus.PROPOSED):
    return replace(
        make_candidate(),
        candidate_id=candidate_id,
        project_id=project_id,
        status=status,
    )


def _full_batch(project_id: str = PROJECT_ID) -> EntityBatch:
    if project_id == PROJECT_ID:
        snapshot = make_snapshot()
    else:
        snapshot = make_snapshot()
        snapshot = ConstitutionSnapshot(
            project=_other_project(),
            principles=tuple(
                replace(item, project_id=project_id) for item in snapshot.principles
            ),
            candidates=tuple(
                replace(item, project_id=project_id) for item in snapshot.candidates
            ),
            revisions=tuple(
                replace(item, project_id=project_id) for item in snapshot.revisions
            ),
            relations=tuple(
                replace(item, project_id=project_id) for item in snapshot.relations
            ),
            conflicts=tuple(
                replace(item, project_id=project_id) for item in snapshot.conflicts
            ),
            decisions=tuple(
                replace(item, project_id=project_id) for item in snapshot.decisions
            ),
            drafts=tuple(
                replace(item, project_id=project_id) for item in snapshot.drafts
            ),
        )
    return EntityBatch(
        sources=(make_source_record(),),
        document_revisions=(make_document_revision(),),
        evidence_spans=(make_evidence_span(), make_evidence_span(with_excerpt=False)),
        principles=snapshot.principles,
        candidates=snapshot.candidates,
        revisions=snapshot.revisions,
        relations=snapshot.relations,
        conflicts=snapshot.conflicts,
        decisions=snapshot.decisions,
        drafts=snapshot.drafts,
    )


class PersistenceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.db_path = Path(self._tempdir.name) / "store.sqlite3"

    def open_store(self, **kwargs) -> SQLiteStore:
        store = SQLiteStore(self.db_path, **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_code(self, code: PersistenceErrorCode, callable_, *args, **kwargs):
        with self.assertRaises(PersistenceError) as ctx:
            callable_(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code.value, msg=str(ctx.exception))
        return ctx.exception


class RepositoryRoundTripTests(PersistenceTestCase):
    def test_create_commit_close_reopen_preserves_canonical_bytes_digest_and_events(self) -> None:
        snapshot = make_snapshot()
        total_entities = len(_full_batch().sources) + len(_full_batch().document_revisions)
        total_entities += len(_full_batch().evidence_spans)
        total_entities += (
            len(snapshot.principles)
            + len(snapshot.candidates)
            + len(snapshot.revisions)
            + len(snapshot.relations)
            + len(snapshot.conflicts)
            + len(snapshot.decisions)
            + len(snapshot.drafts)
        )

        store = self.open_store(clock=SequenceClock())
        created = store.create_project(make_project())
        self.assertEqual(created.project_id, PROJECT_ID)
        self.assertEqual(created.revision, 1)
        self.assertRegex(created.digest_sha256, r"^[0-9a-f]{64}$")
        self.assertEqual(store.get_project(PROJECT_ID), make_project())
        self.assertEqual(store.list_projects(), (make_project(),))

        state = store.commit(
            PROJECT_ID,
            _full_batch(),
            expected_revision=created.revision,
        )
        self.assertEqual(state.revision, 2)
        self.assertNotEqual(state.digest_sha256, created.digest_sha256)
        self.assertEqual(store.get_state(PROJECT_ID), state)
        snapshot_loaded = store.load_snapshot(PROJECT_ID)
        self.assertEqual(validate_snapshot(snapshot_loaded), ())
        self.assertEqual(snapshot_loaded, snapshot)
        self.assertEqual(
            to_canonical_bytes(snapshot_loaded.project),
            to_canonical_bytes(snapshot.project),
        )
        for loaded, original in zip(snapshot_loaded.revisions, snapshot.revisions):
            self.assertEqual(to_canonical_bytes(loaded), to_canonical_bytes(original))
            self.assertEqual(content_digest(loaded), content_digest(original))

        source = make_source_record()
        loaded_source = store.get_source(PROJECT_ID, source.source_id, source.source_revision)
        self.assertEqual(loaded_source, source)
        self.assertEqual(
            canonical_json_bytes(loaded_source.to_dict()),
            canonical_json_bytes(source.to_dict()),
        )
        self.assertEqual(store.list_sources(PROJECT_ID), (source,))
        self.assertEqual(store.list_sources(PROJECT_ID, source_id=source.source_id), (source,))
        self.assertEqual(store.list_sources(PROJECT_ID, source_id="src-missing"), ())

        document = make_document_revision()
        loaded_document = store.get_document_revision(
            PROJECT_ID, document.document_id, document.revision_id
        )
        self.assertEqual(loaded_document, document)
        self.assertEqual(
            store.list_document_revisions(PROJECT_ID),
            (document,),
        )
        self.assertEqual(
            store.list_document_revisions(PROJECT_ID, document_id=document.document_id),
            (document,),
        )
        span_full = make_evidence_span()
        span_without_excerpt = make_evidence_span(with_excerpt=False)
        self.assertEqual(store.get_evidence_span(PROJECT_ID, span_full.span_id), span_full)
        self.assertEqual(
            store.get_evidence_span(PROJECT_ID, span_without_excerpt.span_id),
            span_without_excerpt,
        )
        self.assertEqual(
            store.list_evidence_spans(PROJECT_ID),
            (span_full, span_without_excerpt),
        )
        self.assertEqual(
            store.list_evidence_spans(PROJECT_ID, document_id=span_full.document_id),
            (span_full, span_without_excerpt),
        )
        self.assertEqual(
            store.list_evidence_spans(PROJECT_ID, document_id="doc-missing"),
            (),
        )

        self.assertEqual(store.get_candidate(PROJECT_ID, "candidate-1"), snapshot.candidates[0])
        self.assertEqual(store.list_candidates(PROJECT_ID), snapshot.candidates)
        self.assertEqual(
            store.get_principle_identity(PROJECT_ID, "principle-honesty"),
            snapshot.principles[0],
        )
        self.assertEqual(store.list_principle_identities(PROJECT_ID), snapshot.principles)
        self.assertEqual(
            store.list_principle_revisions(PROJECT_ID),
            snapshot.revisions,
        )
        self.assertEqual(
            store.list_principle_revisions(
                PROJECT_ID, principle_id="principle-privacy"
            ),
            (snapshot.revisions[1],),
        )
        self.assertEqual(store.get_relation(PROJECT_ID, "relation-1"), snapshot.relations[0])
        self.assertEqual(store.get_conflict(PROJECT_ID, "conflict-1"), snapshot.conflicts[0])
        self.assertEqual(
            store.get_decision(PROJECT_ID, snapshot.decisions[0].event_id),
            snapshot.decisions[0],
        )
        self.assertEqual(store.get_draft(PROJECT_ID, "draft-1"), snapshot.drafts[0])

        events = store.list_events(PROJECT_ID)
        self.assertEqual(len(events), 1 + total_entities)
        self.assertEqual(
            [event.sequence for event in events],
            list(range(1, len(events) + 1)),
        )
        self.assertEqual(events[0].action, "create")
        self.assertEqual(events[0].entity_type, "constitution_project")
        self.assertTrue(all(event.recorded_at.endswith("Z") for event in events))
        self.assertEqual(events[1].action, "append")
        self.assertEqual(events[1].revision, 2)
        self.assertEqual(
            [event.revision for event in events[1:]],
            [2] * total_entities,
        )
        store.close()
        store.close()

        reopened = self.open_store(clock=SequenceClock())
        self.assertEqual(reopened.get_project(PROJECT_ID), make_project())
        self.assertEqual(reopened.get_state(PROJECT_ID), state)
        self.assertEqual(reopened.load_snapshot(PROJECT_ID), snapshot)
        self.assertEqual(reopened.list_events(PROJECT_ID), events)
        reopened.close()
        with self.assertRaises(PersistenceError) as ctx:
            reopened.get_project(PROJECT_ID)
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.STORE_CLOSED.value)

    def test_unicode_not_normalized_and_canonical_bytes_exact(self) -> None:
        composed = replace(
            make_revisions()[0],
            revision_id="rev-unicode",
            text="caf\u00e9 sin normalizaci\u00f3n",
            review_decision_ids=(),
        )
        decomposed = replace(
            composed,
            revision_id="rev-decomposed",
            text="cafe\u0301 sin normalizacio\u0301n",
            parent_revision_id=None,
        )
        identity = make_identities()[0]
        snapshot = ConstitutionSnapshot(
            project=make_project(),
            principles=(identity,),
            revisions=(composed, decomposed),
        )
        self.assertEqual(validate_snapshot(snapshot), ())
        store = self.open_store()
        store.create_project(make_project())
        store.commit(
            PROJECT_ID,
            EntityBatch(principles=(identity,), revisions=(composed, decomposed)),
            expected_revision=1,
        )
        loaded_composed = store.get_principle_revision(PROJECT_ID, "rev-unicode")
        loaded_decomposed = store.get_principle_revision(PROJECT_ID, "rev-decomposed")
        self.assertEqual(loaded_composed.text, composed.text)
        self.assertEqual(loaded_decomposed.text, decomposed.text)
        self.assertNotEqual(loaded_composed.text, loaded_decomposed.text)
        self.assertEqual(to_canonical_bytes(loaded_composed), to_canonical_bytes(composed))
        self.assertEqual(to_canonical_bytes(loaded_decomposed), to_canonical_bytes(decomposed))
        store.close()

    def test_context_manager_and_default_utc_clock(self) -> None:
        with self.open_store() as store:
            state = store.create_project(make_project())
        self.assertEqual(state.revision, 1)
        with self.assertRaises(PersistenceError):
            store.get_state(PROJECT_ID)
        with self.open_store() as store:
            events = store.list_events(PROJECT_ID)
            self.assertEqual(len(events), 1)
            self.assertRegex(
                events[0].recorded_at,
                r"^2026-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$",
            )


class ConcurrencyAndAtomicityTests(PersistenceTestCase):
    def test_cas_by_revision_allows_one_writer(self) -> None:
        store = self.open_store()
        store.create_project(make_project())
        candidate_a = _other_candidate(PROJECT_ID, "candidate-a")
        candidate_b = _other_candidate(PROJECT_ID, "candidate-b")

        state = store.commit(
            PROJECT_ID,
            EntityBatch(candidates=(candidate_a,)),
            expected_revision=1,
        )
        self.assertEqual(state.revision, 2)
        events_before = store.list_events(PROJECT_ID)

        self.assert_code(
            PersistenceErrorCode.STALE_REVISION,
            store.commit,
            PROJECT_ID,
            EntityBatch(candidates=(candidate_b,)),
            expected_revision=1,
        )
        self.assertEqual(store.get_state(PROJECT_ID), state)
        self.assertEqual(store.list_events(PROJECT_ID), events_before)
        self.assertEqual(store.list_candidates(PROJECT_ID), (candidate_a,))
        self.assert_code(
            PersistenceErrorCode.ENTITY_NOT_FOUND,
            store.get_candidate,
            PROJECT_ID,
            "candidate-b",
        )

    def test_cas_by_digest_allows_one_writer(self) -> None:
        store = self.open_store()
        created = store.create_project(make_project())
        candidate_a = _other_candidate(PROJECT_ID, "candidate-a")
        candidate_b = _other_candidate(PROJECT_ID, "candidate-b")

        state = store.commit(
            PROJECT_ID,
            EntityBatch(candidates=(candidate_a,)),
            expected_digest=created.digest_sha256,
        )
        self.assert_code(
            PersistenceErrorCode.STALE_REVISION,
            store.commit,
            PROJECT_ID,
            EntityBatch(candidates=(candidate_b,)),
            expected_digest=created.digest_sha256,
        )
        self.assertEqual(store.get_state(PROJECT_ID), state)
        self.assertEqual(store.list_candidates(PROJECT_ID), (candidate_a,))
        self.assert_code(
            PersistenceErrorCode.ENTITY_NOT_FOUND,
            store.get_candidate,
            PROJECT_ID,
            "candidate-b",
        )

    def test_interruption_between_entity_and_event_rolls_back_everything(self) -> None:
        store = self.open_store()
        store.create_project(make_project())
        before = store.get_state(PROJECT_ID)
        events_before = store.list_events(PROJECT_ID)
        store.close()

        raw = sqlite3.connect(self.db_path)
        try:
            raw.execute(
                """
                CREATE TRIGGER fail_append_events
                BEFORE INSERT ON project_events
                WHEN NEW.action = 'append'
                BEGIN
                    SELECT RAISE(ABORT, 'simulated interruption');
                END
                """
            )
            raw.commit()
        finally:
            raw.close()

        store = self.open_store()
        candidate = make_candidate()
        self.assert_code(
            PersistenceErrorCode.STORE_ERROR,
            store.commit,
            PROJECT_ID,
            EntityBatch(candidates=(candidate,)),
            expected_revision=1,
        )
        self.assertEqual(store.get_state(PROJECT_ID), before)
        self.assertEqual(store.list_events(PROJECT_ID), events_before)
        self.assertEqual(store.list_candidates(PROJECT_ID), ())
        self.assert_code(
            PersistenceErrorCode.ENTITY_NOT_FOUND,
            store.get_candidate,
            PROJECT_ID,
            "candidate-1",
        )
        store.close()

        raw = sqlite3.connect(self.db_path)
        try:
            raw.execute("DROP TRIGGER fail_append_events")
            raw.commit()
        finally:
            raw.close()

        reopened = self.open_store()
        self.assertEqual(reopened.get_state(PROJECT_ID), before)
        self.assertEqual(reopened.list_events(PROJECT_ID), events_before)
        state = reopened.commit(
            PROJECT_ID,
            EntityBatch(candidates=(candidate,)),
            expected_revision=1,
        )
        self.assertEqual(state.revision, 2)
        self.assertEqual(reopened.get_candidate(PROJECT_ID, "candidate-1"), candidate)
        reopened.close()

    def test_invalid_aggregate_rolls_back_and_writes_nothing(self) -> None:
        store = self.open_store()
        store.create_project(make_project())
        before = store.get_state(PROJECT_ID)
        events_before = store.list_events(PROJECT_ID)
        orphan_revision = replace(
            make_revisions()[0],
            review_decision_ids=(),
        )
        self.assert_code(
            PersistenceErrorCode.INVALID_AGGREGATE,
            store.commit,
            PROJECT_ID,
            EntityBatch(revisions=(orphan_revision,)),
            expected_revision=1,
        )
        self.assertEqual(store.get_state(PROJECT_ID), before)
        self.assertEqual(store.list_events(PROJECT_ID), events_before)
        self.assertEqual(store.list_principle_revisions(PROJECT_ID), ())


class IsolationTests(PersistenceTestCase):
    def test_projects_are_strictly_isolated(self) -> None:
        store = self.open_store()
        store.create_project(make_project())
        store.create_project(_other_project())

        candidate_a = _other_candidate(PROJECT_ID, "candidate-shared")
        candidate_b = _other_candidate(
            OTHER_PROJECT_ID,
            "candidate-shared",
            status=CandidateStatus.UNDER_REVIEW,
        )
        store.commit(PROJECT_ID, EntityBatch(candidates=(candidate_a,)), expected_revision=1)
        store.commit(
            OTHER_PROJECT_ID,
            EntityBatch(candidates=(candidate_b,)),
            expected_revision=1,
        )
        self.assertEqual(
            store.get_candidate(PROJECT_ID, "candidate-shared"),
            candidate_a,
        )
        self.assertEqual(
            store.get_candidate(OTHER_PROJECT_ID, "candidate-shared"),
            candidate_b,
        )

        source_b = replace(make_source_record(), project_id=OTHER_PROJECT_ID)
        store.append_source(OTHER_PROJECT_ID, source_b, expected_revision=2)
        self.assertEqual(store.list_sources(PROJECT_ID), ())
        self.assertEqual(store.list_sources(OTHER_PROJECT_ID), (source_b,))
        self.assert_code(
            PersistenceErrorCode.ENTITY_NOT_FOUND,
            store.get_source,
            PROJECT_ID,
            source_b.source_id,
            source_b.source_revision,
        )
        self.assert_code(
            PersistenceErrorCode.PROJECT_MISMATCH,
            store.commit,
            PROJECT_ID,
            EntityBatch(sources=(source_b,)),
            expected_revision=2,
        )
        self.assertEqual(store.load_snapshot(PROJECT_ID).principles, ())
        self.assertEqual(store.load_snapshot(OTHER_PROJECT_ID).principles, ())
        self.assertEqual(len(store.list_events(PROJECT_ID)), 2)
        self.assertEqual(
            [event.project_id for event in store.list_events(PROJECT_ID)],
            [PROJECT_ID, PROJECT_ID],
        )

        # El mismo run_id puede existir en ambos proyectos sin colisión.
        command_a = RunCreate(
            run_id="run-shared",
            project_id=PROJECT_ID,
            kind="draft_generation",
            input_sha256=HASH_A,
            config_sha256=HASH_B,
            policy_sha256=HASH_C,
        )
        command_b = replace(command_a, project_id=OTHER_PROJECT_ID)
        run_a = store.create_run(command_a)
        run_b = store.create_run(command_b)
        self.assertEqual(store.get_run(PROJECT_ID, "run-shared"), run_a)
        self.assertEqual(store.get_run(OTHER_PROJECT_ID, "run-shared"), run_b)
        self.assertEqual(store.list_runs(PROJECT_ID), (run_a,))
        self.assert_code(
            PersistenceErrorCode.RUN_NOT_FOUND,
            store.get_run,
            PROJECT_ID,
            "run-only-other",
        )
        store.create_run(replace(command_b, run_id="run-only-other"))
        self.assert_code(
            PersistenceErrorCode.RUN_NOT_FOUND,
            store.get_run,
            PROJECT_ID,
            "run-only-other",
        )
        self.assert_code(
            PersistenceErrorCode.RUN_NOT_FOUND,
            store.update_run,
            PROJECT_ID,
            "run-only-other",
            expected_version=1,
            status=RunStatus.RUNNING,
        )
        self.assert_code(
            PersistenceErrorCode.PROJECT_NOT_FOUND,
            store.get_state,
            "proj-missing",
        )
        self.assert_code(
            PersistenceErrorCode.PROJECT_MISMATCH,
            store.commit,
            PROJECT_ID,
            EntityBatch(candidates=(replace(candidate_a, project_id=OTHER_PROJECT_ID),)),
            expected_revision=2,
        )
        self.assert_code(
            PersistenceErrorCode.PROJECT_ALREADY_EXISTS,
            store.create_project,
            make_project(),
        )


class MigrationAndCorruptionTests(PersistenceTestCase):
    def test_v17_migrates_to_v19_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        before = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE module_artifacts")
            raw.execute("DELETE FROM store_meta WHERE key IN ('migration:18:name','migration:18:applied_at','migration:19:name','migration:19:applied_at')")
            raw.execute("UPDATE store_meta SET value='17' WHERE key='physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            store = self.open_store(clock=SequenceClock())
            self.assertEqual(store.get_state(PROJECT_ID), before)
            self.assertEqual(store._ensure_open().execute('SELECT COUNT(*) FROM formalization_results').fetchone()[0], 0)
            self.assertEqual(store._ensure_open().execute('SELECT COUNT(*) FROM module_artifacts').fetchone()[0], 0)
            store.close()

    def test_v18_migrates_to_v19_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        before = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            raw.execute("DROP TABLE module_artifacts")
            raw.execute("DELETE FROM store_meta WHERE key IN ('migration:19:name','migration:19:applied_at')")
            raw.execute("UPDATE store_meta SET value='18' WHERE key='physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            store = self.open_store(clock=SequenceClock())
            self.assertEqual(store.get_state(PROJECT_ID), before)
            self.assertEqual(store._ensure_open().execute('SELECT COUNT(*) FROM module_artifacts').fetchone()[0], 0)
            store.close()

    def test_migrations_are_idempotent_across_reopens(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        store.commit(
            PROJECT_ID,
            EntityBatch(candidates=(make_candidate(),)),
            expected_revision=1,
        )
        state = store.get_state(PROJECT_ID)
        events = store.list_events(PROJECT_ID)
        store.close()

        for _ in range(2):
            reopened = self.open_store(clock=SequenceClock())
            self.assertEqual(reopened.get_state(PROJECT_ID), state)
            self.assertEqual(reopened.list_events(PROJECT_ID), events)
            self.assertEqual(reopened.get_candidate(PROJECT_ID, "candidate-1"), make_candidate())
            reopened.close()

        raw = sqlite3.connect(self.db_path)
        try:
            meta = dict(raw.execute("SELECT key, value FROM store_meta").fetchall())
        finally:
            raw.close()
        self.assertEqual(meta["physical_schema_version"], "19")
        self.assertEqual(
            meta["migration:1:name"],
            "initial_constitution_repository_and_runs",
        )
        self.assertEqual(
            meta["migration:2:name"],
            "evidence_assessments_and_gap_suggestions",
        )
        self.assertEqual(meta["migration:3:name"], "normalization_runs")

    def test_physical_v1_store_migrates_to_v3_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        store.commit(
            PROJECT_ID,
            EntityBatch(candidates=(make_candidate(),)),
            expected_revision=1,
        )
        expected_state = store.get_state(PROJECT_ID)
        expected_events = store.list_events(PROJECT_ID)
        store.close()

        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("preference_consent_events", "preference_annotations", "preference_pairs", "preference_datasets"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("release_events", "ratification_records", "active_releases", "ratification_policy_bindings", "constitution_releases"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE draft_compositions")
            raw.execute("DROP TABLE intrinsic_validation_reports")
            raw.execute("DROP TABLE evidence_assessments")
            raw.execute("DROP TABLE gap_suggestions")
            raw.execute("DROP TABLE governance_events")
            raw.execute("DROP TABLE governance_tasks")
            raw.execute("DROP TABLE governance_policies")
            raw.execute("DROP TABLE governance_artifacts")
            raw.execute("DROP TABLE conflict_witnesses")
            raw.execute("DROP TABLE conflict_runs")
            raw.execute("DROP TABLE normalization_runs")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute(
                "DELETE FROM store_meta WHERE key IN (?, ?, ?, ?)",
                ("migration:2:name", "migration:2:applied_at",
                 "migration:3:name", "migration:3:applied_at"),
            )
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute(
                "UPDATE store_meta SET value = '1' WHERE key = 'physical_schema_version'"
            )
            raw.commit()
        finally:
            raw.close()

        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected_state)
            self.assertEqual(migrated.list_events(PROJECT_ID), expected_events)
            self.assertEqual(
                migrated.get_candidate(PROJECT_ID, "candidate-1"), make_candidate()
            )
            migrated.close()

        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("preference_consent_events", "preference_annotations", "preference_pairs", "preference_datasets"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("release_events", "ratification_records", "active_releases", "ratification_policy_bindings", "constitution_releases"):
                raw.execute(f"DROP TABLE {table}")
            tables = {
                row[0]
                for row in raw.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            meta = dict(raw.execute("SELECT key, value FROM store_meta").fetchall())
        finally:
            raw.close()
        self.assertIn("evidence_assessments", tables)
        self.assertIn("gap_suggestions", tables)
        self.assertIn("normalization_runs", tables)
        self.assertEqual(meta["physical_schema_version"], "19")
        self.assertEqual(
            meta["migration:2:name"], "evidence_assessments_and_gap_suggestions"
        )
        self.assertEqual(meta["migration:3:name"], "normalization_runs")

    def test_physical_v2_store_migrates_to_v3_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        store.commit(
            PROJECT_ID, EntityBatch(candidates=(make_candidate(),)), expected_revision=1,
        )
        expected_state = store.get_state(PROJECT_ID)
        expected_events = store.list_events(PROJECT_ID)
        store.close()

        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("preference_consent_events", "preference_annotations", "preference_pairs", "preference_datasets"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("release_events", "ratification_records", "active_releases", "ratification_policy_bindings", "constitution_releases"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE draft_compositions")
            raw.execute("DROP TABLE intrinsic_validation_reports")
            raw.execute("DROP TABLE governance_events")
            raw.execute("DROP TABLE governance_tasks")
            raw.execute("DROP TABLE governance_policies")
            raw.execute("DROP TABLE governance_artifacts")
            raw.execute("DROP TABLE conflict_witnesses")
            raw.execute("DROP TABLE conflict_runs")
            raw.execute("DROP TABLE normalization_runs")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute(
                "DELETE FROM store_meta WHERE key IN (?, ?)",
                ("migration:3:name", "migration:3:applied_at"),
            )
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute(
                "UPDATE store_meta SET value = '2' WHERE key = 'physical_schema_version'"
            )
            raw.commit()
        finally:
            raw.close()

        migrated = self.open_store(clock=SequenceClock())
        self.assertEqual(migrated.get_state(PROJECT_ID), expected_state)
        self.assertEqual(migrated.list_events(PROJECT_ID), expected_events)
        self.assertEqual(migrated.get_candidate(PROJECT_ID, "candidate-1"), make_candidate())
        self.assertEqual(migrated.list_normalization_runs(PROJECT_ID), ())
        migrated.close()

    def test_physical_v3_store_migrates_to_v4_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("preference_consent_events", "preference_annotations", "preference_pairs", "preference_datasets"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("release_events", "ratification_records", "active_releases", "ratification_policy_bindings", "constitution_releases"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE draft_compositions")
            raw.execute("DROP TABLE intrinsic_validation_reports")
            raw.execute("DROP TABLE governance_events")
            raw.execute("DROP TABLE governance_tasks")
            raw.execute("DROP TABLE governance_policies")
            raw.execute("DROP TABLE governance_artifacts")
            raw.execute("DROP TABLE conflict_witnesses")
            raw.execute("DROP TABLE conflict_runs")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '3' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated.list_conflict_runs(PROJECT_ID), ())
            migrated.close()

    def test_physical_v4_store_migrates_to_v5_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("preference_consent_events", "preference_annotations", "preference_pairs", "preference_datasets"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("release_events", "ratification_records", "active_releases", "ratification_policy_bindings", "constitution_releases"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE draft_compositions")
            raw.execute("DROP TABLE intrinsic_validation_reports")
            raw.execute("DROP TABLE governance_events")
            raw.execute("DROP TABLE governance_tasks")
            raw.execute("DROP TABLE governance_policies")
            raw.execute("DROP TABLE governance_artifacts")
            raw.execute("DROP TABLE conflict_witnesses")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '4' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated.list_conflict_witnesses(PROJECT_ID), ())
            migrated.close()

    def test_physical_v5_store_migrates_to_v6_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("preference_consent_events", "preference_annotations", "preference_pairs", "preference_datasets"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("release_events", "ratification_records", "active_releases", "ratification_policy_bindings", "constitution_releases"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("draft_compositions", "intrinsic_validation_reports", "governance_events", "governance_tasks", "governance_policies", "governance_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '5' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated.list_review_tasks(PROJECT_ID), ())
            migrated.close()

    def test_physical_v6_store_migrates_to_v7_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("preference_consent_events", "preference_annotations", "preference_pairs", "preference_datasets"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("release_events", "ratification_records", "active_releases", "ratification_policy_bindings", "constitution_releases"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE draft_compositions")
            raw.execute("DROP TABLE intrinsic_validation_reports")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '6' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated.list_draft_compositions(PROJECT_ID), ())
            self.assertEqual(migrated.list_intrinsic_reports(PROJECT_ID), ())
            migrated.close()

    def test_physical_v7_store_migrates_to_v8_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("preference_consent_events", "preference_annotations", "preference_pairs", "preference_datasets"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("release_events", "ratification_records", "active_releases", "ratification_policy_bindings", "constitution_releases"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '7' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated._ensure_open().execute("SELECT count(*) FROM constitution_releases").fetchone()[0], 0)
            migrated.close()

    def test_physical_v8_migrates_to_v9_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("preference_consent_events", "preference_annotations", "preference_pairs", "preference_datasets"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '8' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated._ensure_open().execute("SELECT count(*) FROM preference_pairs").fetchone()[0], 0)
            migrated.close()

    def test_physical_v9_migrates_to_v10_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("icai_results", "icai_test_openings", "icai_experiments", "icai_generations"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '9' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated._ensure_open().execute("SELECT count(*) FROM icai_experiments").fetchone()[0], 0)
            migrated.close()

    def test_physical_v10_migrates_to_v11_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("gcai_candidate_links", "gcai_test_openings", "gcai_artifacts", "gcai_permissions"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '10' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated._ensure_open().execute("SELECT count(*) FROM gcai_permissions").fetchone()[0], 0)
            migrated.close()

    def test_physical_v11_migrates_to_v12_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("active_events", "active_rounds", "active_pools", "active_inquiries"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '11' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated._ensure_open().execute("SELECT count(*) FROM active_rounds").fetchone()[0], 0)
            migrated.close()

    def test_physical_v12_migrates_to_v13_without_rewriting_data(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        expected = store.get_state(PROJECT_ID)
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            for table in ("training_reviews", "training_artifacts", "training_case_consents", "evaluation_fingerprints", "evaluation_test_openings", "evaluation_reviews", "evaluation_artifacts"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("judgment_reports", "human_calibration_labels", "ab_comparisons", "principle_judgments", "judgment_runs"):
                raw.execute(f"DROP TABLE {table}")
            for table in ("inference_test_bindings", "eval_runs", "reflect_steps", "inference_target_calls", "prompt_compilations", "inference_configs"):
                raw.execute(f"DROP TABLE {table}")
            raw.execute("DROP TABLE formalization_results")
            raw.execute("DROP TABLE IF EXISTS module_artifacts")
            raw.execute("UPDATE store_meta SET value = '12' WHERE key = 'physical_schema_version'")
            raw.commit()
        finally:
            raw.close()
        for _ in range(2):
            migrated = self.open_store(clock=SequenceClock())
            self.assertEqual(migrated.get_state(PROJECT_ID), expected)
            self.assertEqual(migrated._ensure_open().execute("SELECT count(*) FROM evaluation_artifacts").fetchone()[0], 0)
            migrated.close()

    def test_future_schema_version_is_rejected_explicitly(self) -> None:
        store = self.open_store()
        store.create_project(make_project())
        store.close()
        raw = sqlite3.connect(self.db_path)
        try:
            raw.execute(
                "UPDATE store_meta SET value = '99' WHERE key = 'physical_schema_version'"
            )
            raw.commit()
        finally:
            raw.close()
        self.assert_code(
            PersistenceErrorCode.UNSUPPORTED_STORE_SCHEMA,
            SQLiteStore,
            self.db_path,
        )

    def test_store_without_version_or_with_non_integer_version_is_corrupt(self) -> None:
        raw = sqlite3.connect(self.db_path)
        try:
            raw.execute("CREATE TABLE legacy_data (id TEXT PRIMARY KEY)")
            raw.commit()
        finally:
            raw.close()
        self.assert_code(
            PersistenceErrorCode.CORRUPT_STORE,
            SQLiteStore,
            self.db_path,
        )

        other_path = Path(self._tempdir.name) / "bad-version.sqlite3"
        raw = sqlite3.connect(other_path)
        try:
            raw.execute("CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            raw.execute(
                "INSERT INTO store_meta(key, value) VALUES ('physical_schema_version', 'abc')"
            )
            raw.commit()
        finally:
            raw.close()
        self.assert_code(
            PersistenceErrorCode.CORRUPT_STORE,
            SQLiteStore,
            other_path,
        )

    def test_corrupt_entity_and_corrupt_run_records_fail_explicitly(self) -> None:
        store = self.open_store()
        store.create_project(make_project())
        store.commit(
            PROJECT_ID,
            EntityBatch(candidates=(make_candidate(),)),
            expected_revision=1,
        )
        store.create_run(
            RunCreate(
                run_id="run-1",
                project_id=PROJECT_ID,
                kind="draft_generation",
                input_sha256=HASH_A,
                config_sha256=HASH_B,
                policy_sha256=HASH_C,
            )
        )
        store.close()

        raw = sqlite3.connect(self.db_path)
        try:
            row = raw.execute(
                "SELECT canonical_json FROM candidates WHERE project_id = ?",
                (PROJECT_ID,),
            ).fetchone()
            original = bytes(row[0])
            raw.execute(
                "UPDATE candidates SET canonical_json = ? WHERE project_id = ?",
                (original.replace(b"candidate", b"candidatX"), PROJECT_ID),
            )
            raw.commit()
        finally:
            raw.close()
        store = self.open_store()
        self.assert_code(
            PersistenceErrorCode.CORRUPT_RECORD,
            store.get_candidate,
            PROJECT_ID,
            "candidate-1",
        )
        store.close()

        raw = sqlite3.connect(self.db_path)
        try:
            raw.execute(
                "UPDATE candidates SET digest_sha256 = ? WHERE project_id = ?",
                ("0" * 64, PROJECT_ID),
            )
            raw.execute(
                "UPDATE runs SET digest_sha256 = ? WHERE project_id = ?",
                ("0" * 64, PROJECT_ID),
            )
            raw.commit()
        finally:
            raw.close()
        store = self.open_store()
        self.assert_code(
            PersistenceErrorCode.CORRUPT_RECORD,
            store.get_candidate,
            PROJECT_ID,
            "candidate-1",
        )
        self.assert_code(
            PersistenceErrorCode.CORRUPT_RECORD,
            store.get_run,
            PROJECT_ID,
            "run-1",
        )
        store.close()


class EntityWriteRulesTests(PersistenceTestCase):
    def test_expected_version_is_required_and_batch_is_validated(self) -> None:
        store = self.open_store()
        store.create_project(make_project())
        candidate = make_candidate()
        self.assert_code(
            PersistenceErrorCode.EXPECTED_REVISION_REQUIRED,
            store.commit,
            PROJECT_ID,
            EntityBatch(candidates=(candidate,)),
        )
        self.assert_code(
            PersistenceErrorCode.INVALID_BATCH,
            store.commit,
            PROJECT_ID,
            EntityBatch(),
            expected_revision=1,
        )
        self.assert_code(
            PersistenceErrorCode.INVALID_BATCH,
            store.commit,
            PROJECT_ID,
            EntityBatch(candidates=(candidate,)),
            expected_revision=0,
        )
        self.assert_code(
            PersistenceErrorCode.INVALID_BATCH,
            store.commit,
            PROJECT_ID,
            EntityBatch(candidates=(candidate,)),
            expected_digest="not-a-digest",
        )
        with self.assertRaises(PersistenceError) as ctx:
            EntityBatch(candidates=[candidate])  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.INVALID_BATCH.value)

        self.assert_code(
            PersistenceErrorCode.DUPLICATE_ENTITY,
            store.commit,
            PROJECT_ID,
            EntityBatch(candidates=(candidate, candidate)),
            expected_revision=1,
        )
        self.assert_code(
            PersistenceErrorCode.ENTITY_NOT_FOUND,
            store.commit,
            PROJECT_ID,
            EntityBatch(replace_candidates=(candidate,)),
            expected_revision=1,
        )
        self.assertEqual(store.get_state(PROJECT_ID).revision, 1)
        self.assertEqual(store.list_events(PROJECT_ID)[0].action, "create")
        self.assertEqual(len(store.list_events(PROJECT_ID)), 1)

    def test_immutable_entities_reject_replacement_and_duplicates(self) -> None:
        store = self.open_store()
        store.create_project(make_project())
        source = make_source_record()
        store.append_source(PROJECT_ID, source, expected_revision=1)
        state = store.get_state(PROJECT_ID)

        self.assert_code(
            PersistenceErrorCode.DUPLICATE_ENTITY,
            store.append_source,
            PROJECT_ID,
            source,
            expected_revision=2,
        )
        self.assert_code(
            PersistenceErrorCode.IMMUTABLE_ENTITY,
            store.append_source,
            PROJECT_ID,
            replace(source, title="Otro título"),
            expected_revision=2,
        )
        identity = make_identities()[0]
        revision = replace(make_revisions()[0], review_decision_ids=())
        store.commit(
            PROJECT_ID,
            EntityBatch(principles=(identity,), revisions=(revision,)),
            expected_revision=2,
        )
        state = store.get_state(PROJECT_ID)
        events = store.list_events(PROJECT_ID)
        changed_revision = replace(revision, text="Texto distinto que no reemplaza.")
        self.assert_code(
            PersistenceErrorCode.IMMUTABLE_ENTITY,
            store.commit,
            PROJECT_ID,
            EntityBatch(revisions=(changed_revision,)),
            expected_revision=3,
        )
        self.assertEqual(store.get_state(PROJECT_ID), state)
        self.assertEqual(store.list_events(PROJECT_ID), events)
        self.assertEqual(store.get_principle_revision(PROJECT_ID, revision.revision_id), revision)

        decision = make_decisions()[0]
        # Sin decisiones previas, añadir esta requiere revisión con esa decisión;
        # el rechazo de duplicado se comprueba en un snapshot completo.
        full_store_path = Path(self._tempdir.name) / "full.sqlite3"
        full_store = SQLiteStore(full_store_path)
        self.addCleanup(full_store.close)
        full_store.create_project(make_project())
        full_store.commit(
            PROJECT_ID,
            EntityBatch(
                principles=make_identities(),
                revisions=make_revisions(),
                decisions=make_decisions(),
                conflicts=(make_conflict(),),
                relations=(make_relation(),),
                drafts=(make_draft(),),
                candidates=(make_candidate(),),
            ),
            expected_revision=1,
        )
        self.assert_code(
            PersistenceErrorCode.DUPLICATE_ENTITY,
            full_store.commit,
            PROJECT_ID,
            EntityBatch(decisions=(decision,)),
            expected_revision=2,
        )
        full_store.close()

    def test_candidate_conflict_and_draft_transitions(self) -> None:
        store = self.open_store()
        store.create_project(make_project())
        identities = make_identities()
        revisions = tuple(replace(item, review_decision_ids=()) for item in make_revisions())
        candidate = make_candidate()
        conflict = replace(
            make_conflict(),
            status=ConflictStatus.SUSPECTED,
            resolution_summary=None,
            resolution_decision_ids=(),
        )
        draft = replace(
            make_draft(),
            status=DraftStatus.WORKING,
            decision_ids=(),
        )
        base_snapshot = ConstitutionSnapshot(
            project=make_project(),
            principles=identities,
            candidates=(candidate,),
            revisions=revisions,
            conflicts=(conflict,),
            drafts=(draft,),
        )
        self.assertEqual(validate_snapshot(base_snapshot), ())
        store.commit(
            PROJECT_ID,
            EntityBatch(
                principles=identities,
                revisions=revisions,
                candidates=(candidate,),
                conflicts=(conflict,),
                drafts=(draft,),
            ),
            expected_revision=1,
        )

        updated_state = store.commit(
            PROJECT_ID,
            EntityBatch(
                replace_candidates=(replace(candidate, status=CandidateStatus.UNDER_REVIEW),),
                replace_conflicts=(replace(conflict, status=ConflictStatus.CONFIRMED),),
                replace_drafts=(replace(draft, status=DraftStatus.REVIEWABLE),),
            ),
            expected_revision=2,
        )
        self.assertEqual(updated_state.revision, 3)
        self.assertEqual(
            store.get_candidate(PROJECT_ID, "candidate-1").status,
            CandidateStatus.UNDER_REVIEW,
        )
        self.assertEqual(
            store.get_conflict(PROJECT_ID, "conflict-1").status,
            ConflictStatus.CONFIRMED,
        )
        self.assertEqual(
            store.get_draft(PROJECT_ID, "draft-1").status,
            DraftStatus.REVIEWABLE,
        )

        events_before = store.list_events(PROJECT_ID)
        self.assert_code(
            PersistenceErrorCode.INVALID_TRANSITION,
            store.commit,
            PROJECT_ID,
            EntityBatch(
                replace_candidates=(replace(candidate, status=CandidateStatus.PROPOSED),)
            ),
            expected_revision=3,
        )
        self.assert_code(
            PersistenceErrorCode.INVALID_TRANSITION,
            store.commit,
            PROJECT_ID,
            EntityBatch(
                replace_conflicts=(
                    replace(
                        conflict,
                        status=ConflictStatus.RESOLVED,
                        resolution_summary="Resuelto sin pasar por OPEN.",
                    ),
                )
            ),
            expected_revision=3,
        )
        self.assert_code(
            PersistenceErrorCode.INVALID_TRANSITION,
            store.commit,
            PROJECT_ID,
            EntityBatch(
                replace_drafts=(replace(draft, status=DraftStatus.READY_FOR_RATIFICATION),)
            ),
            expected_revision=3,
        )
        self.assertEqual(store.get_state(PROJECT_ID), updated_state)
        self.assertEqual(store.list_events(PROJECT_ID), events_before)
        self.assertEqual(
            store.get_candidate(PROJECT_ID, "candidate-1").status,
            CandidateStatus.UNDER_REVIEW,
        )


class RunStoreTests(PersistenceTestCase):
    def _command(self, run_id: str = "run-1", **overrides) -> RunCreate:
        values = dict(
            run_id=run_id,
            project_id=PROJECT_ID,
            kind="draft_generation",
            input_sha256=HASH_A,
            config_sha256=HASH_B,
            policy_sha256=HASH_C,
            provider_id="provider-fake",
            model_id="model-fake",
            seed=7,
        )
        values.update(overrides)
        return RunCreate(**values)

    def test_run_lifecycle_pause_resume_and_canonical_manifest(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        created = store.create_run(self._command())
        self.assertEqual(created.status, RunStatus.PENDING)
        self.assertEqual(created.version, 1)
        self.assertEqual(created.outputs, ())
        self.assertEqual(created.diagnostics, ())
        self.assertEqual(created.usage, RunUsage())
        self.assertTrue(created.created_at.endswith("Z"))
        self.assertEqual(created.updated_at, created.created_at)
        self.assertEqual(store.get_run(PROJECT_ID, "run-1"), created)
        self.assertEqual(load_run_from_json(run_to_canonical_bytes(created)), created)
        self.assertEqual(run_digest(created), sha256_bytes(run_to_canonical_bytes(created)))

        running = store.update_run(
            PROJECT_ID,
            "run-1",
            expected_version=1,
            status=RunStatus.RUNNING,
            diagnostics=(Diagnostic(code="RUN_NOTE", message="arranque sintético"),),
        )
        self.assertEqual(running.status, RunStatus.RUNNING)
        self.assertEqual(running.version, 2)
        self.assertNotEqual(running.updated_at, created.updated_at)
        self.assertEqual(len(running.diagnostics), 1)

        output = RunOutputRef(
            artifact_type="draft",
            artifact_id="artifact-1",
            digest_sha256=HASH_A,
            locator="cas://draft-1",
        )
        usage = RunUsage(calls=2, input_tokens=30, output_tokens=12, cost_micros=45)
        paused = store.update_run(
            PROJECT_ID,
            "run-1",
            expected_version=2,
            status=RunStatus.PAUSED,
            outputs=(output,),
            usage=usage,
        )
        self.assertEqual(paused.status, RunStatus.PAUSED)
        self.assertEqual(paused.version, 3)
        self.assertEqual(paused.outputs, (output,))
        self.assertEqual(paused.usage, usage)

        self.assert_code(
            PersistenceErrorCode.INVALID_RUN_STATE,
            store.update_run,
            PROJECT_ID,
            "run-1",
            expected_version=paused.version,
            status=RunStatus.RUNNING,
        )
        self.assertEqual(store.get_run(PROJECT_ID, "run-1"), paused)

        self.assert_code(
            PersistenceErrorCode.RUN_INPUT_MISMATCH,
            store.resume_run,
            PROJECT_ID,
            "run-1",
            input_sha256=exact_text_sha256("changed input"),
            config_sha256=HASH_B,
            policy_sha256=HASH_C,
        )
        self.assertEqual(store.get_run(PROJECT_ID, "run-1"), paused)
        self.assert_code(
            PersistenceErrorCode.RUN_STALE_REVISION,
            store.resume_run,
            PROJECT_ID,
            "run-1",
            input_sha256=HASH_A,
            config_sha256=HASH_B,
            policy_sha256=HASH_C,
            expected_version=2,
        )
        resumed = store.resume_run(
            PROJECT_ID,
            "run-1",
            input_sha256=HASH_A,
            config_sha256=HASH_B,
            policy_sha256=HASH_C,
            expected_version=3,
        )
        self.assertEqual(resumed.status, RunStatus.RUNNING)
        self.assertEqual(resumed.version, 4)
        self.assertEqual(resumed.outputs, (output,))
        self.assertEqual(resumed.usage, usage)

        completed = store.update_run(
            PROJECT_ID,
            "run-1",
            expected_version=4,
            status=RunStatus.COMPLETED,
        )
        self.assertEqual(completed.status, RunStatus.COMPLETED)
        self.assertEqual(completed.version, 5)
        self.assert_code(
            PersistenceErrorCode.INVALID_RUN_STATE,
            store.update_run,
            PROJECT_ID,
            "run-1",
            expected_version=5,
            status=RunStatus.RUNNING,
        )
        self.assert_code(
            PersistenceErrorCode.INVALID_RUN_STATE,
            store.resume_run,
            PROJECT_ID,
            "run-1",
            input_sha256=HASH_A,
            config_sha256=HASH_B,
            policy_sha256=HASH_C,
        )
        self.assert_code(
            PersistenceErrorCode.RUN_STALE_REVISION,
            store.update_run,
            PROJECT_ID,
            "run-1",
            expected_version=4,
            status=RunStatus.FAILED,
        )
        self.assert_code(
            PersistenceErrorCode.RUN_ALREADY_EXISTS,
            store.create_run,
            self._command(),
        )
        self.assert_code(
            PersistenceErrorCode.INVALID_RUN_STATE,
            store.update_run,
            PROJECT_ID,
            "run-1",
            expected_version=5,
            status="unknown",  # type: ignore[arg-type]
        )
        store.close()

        reopened = self.open_store(clock=SequenceClock())
        self.assertEqual(reopened.get_run(PROJECT_ID, "run-1"), completed)
        reopened.close()

    def test_run_listing_filters_and_secret_rejection(self) -> None:
        store = self.open_store(clock=SequenceClock())
        store.create_project(make_project())
        run_a = store.create_run(self._command("run-a", kind="alpha"))
        run_b = store.create_run(self._command("run-b", kind="beta"))
        store.update_run(
            PROJECT_ID,
            "run-b",
            expected_version=1,
            status=RunStatus.RUNNING,
        )
        running_b = store.get_run(PROJECT_ID, "run-b")
        self.assertEqual(store.list_runs(PROJECT_ID), (run_a, running_b))
        self.assertEqual(store.list_runs(PROJECT_ID, kind="alpha"), (run_a,))
        self.assertEqual(store.list_runs(PROJECT_ID, kind="beta"), (running_b,))
        self.assertEqual(store.list_runs(PROJECT_ID, status=RunStatus.PENDING), (run_a,))
        self.assertEqual(store.list_runs(PROJECT_ID, status=RunStatus.RUNNING), (running_b,))
        self.assertEqual(
            store.list_runs(PROJECT_ID, kind="alpha", status=RunStatus.RUNNING),
            (),
        )
        self.assert_code(
            PersistenceErrorCode.INVALID_RUN_RECORD,
            store.list_runs,
            PROJECT_ID,
            status="unknown",
        )
        self.assert_code(
            PersistenceErrorCode.PROJECT_NOT_FOUND,
            store.create_run,
            self._command("run-missing", project_id="proj-missing"),
        )
        with self.assertRaises(TypeError):
            RunCreate(
                run_id="run-1",
                project_id=PROJECT_ID,
                kind="draft_generation",
                input_sha256=HASH_A,
                config_sha256=HASH_B,
                policy_sha256=HASH_C,
                api_key="secret-token",  # type: ignore[call-arg]
            )

        serialized = run_to_canonical_bytes(run_a).decode("utf-8")
        self.assertNotIn("api_key", serialized)
        self.assertNotIn("secret", serialized.lower())
        mapping = run_a.to_dict()
        self.assertNotIn("api_key", mapping)
        self.assertNotIn("secret", serialized.lower())
        with self.assertRaises(PersistenceError) as ctx:
            RunRecord.from_dict({**mapping, "api_key": "secret-token"})
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.INVALID_RUN_RECORD.value)
        self.assert_code(
            PersistenceErrorCode.INVALID_RUN_STATE,
            store.update_run,
            PROJECT_ID,
            "run-a",
            expected_version=1,
            status=RunStatus.COMPLETED,
        )
        self.assertEqual(store.get_run(PROJECT_ID, "run-a").status, RunStatus.PENDING)
        store.close()


class ImportLightnessTests(unittest.TestCase):
    def test_persistence_import_is_lightweight_and_isolated(self) -> None:
        root = Path(__file__).resolve().parents[2]
        script = """
import socket
import sys

class BlockedSocket(socket.socket):
    def __init__(self, *args, **kwargs):
        raise RuntimeError("network access blocked during import test")

socket.socket = BlockedSocket
import mason.constitution.persistence
from mason.constitution.persistence import SQLiteStore
forbidden = {
    "mason.cli", "mason.chat", "mason.merge", "mason.convert",
    "mason.data", "torch", "transformers", "peft", "llama_cpp",
    "unsloth", "beaver", "beaver_db",
}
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
