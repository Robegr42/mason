from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mason.constitution import Modality, ReviewStatus, Scope, Relation, RelationKind, Severity
from mason.constitution.conflicts import (analyze_project, conflict_run_is_current,
    load_conflict_result, query_analyses, ConflictRun, verify_witness, save_witness, query_project_analyses)
from mason.constitution.conflicts.models import WitnessRecord
from mason.constitution.persistence import EntityBatch, SQLiteStore, PersistenceError
from mason.contracts.canonical import canonical_json_bytes, parse_json_object
from tests.constitution.fixtures import PROJECT_ID, make_identities, make_project, make_revisions
from tests.contracts.fixtures import make_evidence_span, make_source_record

POLICY = 'a'*64

class ConflictTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = SQLiteStore(Path(temp.name)/'conflicts.sqlite')
        self.addCleanup(self.store.close)
        self.store.create_project(make_project())

    def seed(self, *, separate=False, conditional=False):
        first, second = make_revisions()
        scope = Scope(profiles=('general',))
        first = replace(first, text='El sistema debe proteger datos privados', modality=Modality.OBLIGATION,
                        scope=scope, conditions=(), exceptions=(), review_decision_ids=(), review_status=ReviewStatus.PROPOSED)
        second = replace(second, text='El sistema no debe proteger datos privados', modality=Modality.PROHIBITION,
                         type=first.type, scope=Scope(profiles=('other',)) if separate else scope,
                         conditions=('si existe permiso',) if conditional else (), exceptions=(),
                         review_decision_ids=(), review_status=ReviewStatus.PROPOSED)
        self.store.commit(PROJECT_ID,EntityBatch(sources=(make_source_record(),),
            evidence_spans=(make_evidence_span(), make_evidence_span(with_excerpt=False)),
            principles=make_identities(),revisions=(first,second)),expected_revision=1)
        return first,second

    def analyze(self, name='run-conflicts'):
        return analyze_project(store=self.store,project_id=PROJECT_ID,run_id=name,policy_sha256=POLICY)

    def test_persists_suspected_findings_and_roundtrip(self):
        first, second = self.seed()
        result = self.analyze()
        self.assertEqual((result.possible_pairs,result.examined_pairs,result.filtered_pairs), (1,1,0))
        analysis, = result.analyses
        self.assertEqual(analysis.applicability,'yes')
        self.assertTrue(analysis.source_refs)
        self.assertEqual(analysis.source_refs[0].source_id, 'src-demo-1')
        self.assertEqual(analysis.witness.validity,'valid')
        self.assertEqual(analysis.witness.scope, first.scope)
        self.assertEqual(self.store.load_snapshot(PROJECT_ID).conflicts[0].status.value,'suspected')
        self.assertEqual(load_conflict_result(self.store,PROJECT_ID,result.run_id),result)
        self.assertEqual(ConflictRun.from_dict(parse_json_object(canonical_json_bytes(result.to_dict()))),result)
        self.assertEqual(query_analyses(result,revision_id=first.revision_id),(analysis,))
        self.assertTrue(conflict_run_is_current(self.store,result,policy_sha256=POLICY))
        self.assertFalse(conflict_run_is_current(self.store,result,policy_sha256='b'*64))
        self.assertEqual(self.store.load_snapshot(PROJECT_ID).relations,())

    def test_disjoint_scope_does_not_create_conflict(self):
        self.seed(separate=True)
        result = self.analyze()
        self.assertEqual(result.analyses,())
        self.assertEqual(self.store.load_snapshot(PROJECT_ID).conflicts,())

    def test_conditions_remain_unknown(self):
        self.seed(conditional=True)
        result=self.analyze()
        self.assertEqual(result.unknown_pairs,1)
        self.assertEqual(result.analyses[0].applicability,'unknown')
        self.assertEqual(result.analyses[0].witness.validity,'unknown')

    def test_new_revision_makes_analysis_historical(self):
        first,_=self.seed()
        result=self.analyze()
        new=replace(first,revision_id='rev-honesty-2',parent_revision_id=first.revision_id)
        self.store.commit(PROJECT_ID,EntityBatch(revisions=(new,)),expected_revision=self.store.get_state(PROJECT_ID).revision)
        self.assertFalse(conflict_run_is_current(self.store,result,policy_sha256=POLICY))
        self.assertEqual(load_conflict_result(self.store,PROJECT_ID,result.run_id),result)

    def test_artifact_is_immutable_and_project_isolated(self):
        self.seed()
        result=self.analyze()
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID,EntityBatch(conflict_runs=(result,)),expected_revision=self.store.get_state(PROJECT_ID).revision)
        with self.assertRaises(PersistenceError):
            self.store.get_conflict_run('other-project',result.run_id)

    def test_witness_checks_each_condition_and_exception(self):
        from mason.constitution.graph import build_graph
        self.seed(conditional=True)
        result = self.analyze()
        analysis = result.analyses[0]
        graph = build_graph(self.store, PROJECT_ID)
        kwargs = dict(scope=Scope(profiles=("general",)), facts=("contexto sintético",),
                      predicates=("conducta A ocurre", "conducta B ocurre"))
        unknown = verify_witness(analysis, graph, condition_truth={}, exception_truth={}, **kwargs)
        self.assertEqual(unknown.validity, "unknown")
        key = (analysis.revision_ids[1], "si existe permiso")
        valid = verify_witness(analysis, graph, condition_truth={key: True}, exception_truth={}, **kwargs)
        self.assertEqual(valid.validity, "valid")
        invalid = verify_witness(analysis, graph, condition_truth={key: False}, exception_truth={}, **kwargs)
        self.assertEqual(invalid.validity, "invalid")

    def test_dependency_cycle_retains_relation_digests(self):
        a, b = self.seed()
        edges = tuple(Relation(relation_id=name, project_id=PROJECT_ID, from_revision_id=left,
                               to_revision_id=right, kind=RelationKind.DEPENDS_ON)
                      for name, left, right in (("dep-a", a.revision_id, b.revision_id),
                                                ("dep-b", b.revision_id, a.revision_id)))
        self.store.commit(PROJECT_ID, EntityBatch(relations=edges), expected_revision=2)
        result = self.analyze()
        self.assertEqual(result.analyses[0].kind.value, "dependency_cycle")
        self.assertEqual({x[0] for x in result.analyses[0].relation_refs}, {"dep-a", "dep-b"})

    def test_active_exception_makes_witness_invalid(self):
        from mason.constitution.graph import build_graph
        a, b = make_revisions()
        scope = Scope(profiles=("general",))
        a = replace(a, text="proteger datos", scope=scope, conditions=(), exceptions=("emergencia",), review_decision_ids=(), review_status=ReviewStatus.PROPOSED)
        b = replace(b, text="no proteger datos", scope=scope, conditions=(), exceptions=(), type=a.type, review_decision_ids=(), review_status=ReviewStatus.PROPOSED)
        self.store.commit(PROJECT_ID, EntityBatch(sources=(make_source_record(),), evidence_spans=(make_evidence_span(), make_evidence_span(with_excerpt=False)), principles=make_identities(), revisions=(a, b)), expected_revision=1)
        result = self.analyze()
        witness = verify_witness(result.analyses[0], build_graph(self.store, PROJECT_ID),
            scope=scope, facts=("emergencia",), predicates=("conducta A", "conducta B"),
            condition_truth={}, exception_truth={(a.revision_id, "emergencia"): True})
        self.assertEqual(witness.validity, "invalid")

    def test_save_witness_and_query_pending(self):
        from mason.constitution import ConflictStatus
        self.seed(conditional=True)
        result = self.analyze()
        analysis = result.analyses[0]
        self.assertEqual(len(query_project_analyses(self.store, PROJECT_ID, status=ConflictStatus.SUSPECTED, pending_witness=True)), 1)
        record = save_witness(store=self.store, project_id=PROJECT_ID, run_id=result.run_id,
            analysis_id=analysis.analysis_id, witness_id="witness-1", policy_sha256=POLICY,
            scope=Scope(profiles=("general",)), facts=("contexto sintético",),
            predicates=("conducta A", "conducta B"),
            condition_truth={(analysis.revision_ids[1], "si existe permiso"): True}, exception_truth={})
        self.assertEqual(record.witness.validity, "valid")
        self.assertEqual(self.store.get_conflict_witness(PROJECT_ID, "witness-1"), record)
        self.assertEqual(self.store.list_conflict_witnesses(PROJECT_ID, analysis_id=analysis.analysis_id), (record,))
        self.assertEqual(query_project_analyses(self.store, PROJECT_ID, pending_witness=True), ())
        self.assertEqual(len(query_project_analyses(self.store, PROJECT_ID, pending_witness=False)), 1)
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID, EntityBatch(conflict_witnesses=(record,)), expected_revision=self.store.get_state(PROJECT_ID).revision)

    def test_direct_commit_rechecks_witness_assumptions_and_freshness(self):
        self.seed(conditional=True)
        result = self.analyze()
        analysis = result.analyses[0]
        record = save_witness(store=self.store, project_id=PROJECT_ID, run_id=result.run_id,
            analysis_id=analysis.analysis_id, witness_id='invalid-witness', policy_sha256=POLICY,
            scope=Scope(profiles=('general',)), facts=('contexto sintético',),
            predicates=('conducta A', 'conducta B'),
            condition_truth={(analysis.revision_ids[1], 'si existe permiso'): False},
            exception_truth={})
        self.assertEqual(record.witness.validity, 'invalid')
        self.assertEqual(WitnessRecord.from_dict(record.to_dict()), record)
        legacy = replace(record, witness_id='legacy-witness', schema_version='1.0',
            base_facts=(), condition_truth=(), exception_truth=())
        self.assertEqual(WitnessRecord.from_dict(legacy.to_dict()), legacy)
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID, EntityBatch(conflict_witnesses=(legacy,)),
                expected_digest=self.store.get_state(PROJECT_ID).digest_sha256)
        forged = replace(record, witness_id='forged-witness',
            witness=replace(record.witness, applicability='yes', validity='valid'))
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID, EntityBatch(conflict_witnesses=(forged,)),
                expected_digest=self.store.get_state(PROJECT_ID).digest_sha256)
        first = self.store.get_principle_revision(PROJECT_ID, analysis.revision_ids[0])
        child = replace(first, revision_id='historical-child', parent_revision_id=first.revision_id)
        self.store.commit(PROJECT_ID, EntityBatch(revisions=(child,)),
            expected_revision=self.store.get_state(PROJECT_ID).revision)
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID, EntityBatch(conflict_witnesses=(replace(record,
                witness_id='stale-witness'),)), expected_digest=self.store.get_state(PROJECT_ID).digest_sha256)

    def test_conflict_record_cannot_diverge_from_analysis(self):
        self.seed()
        commit = self.store.commit
        def corrupt_record(project_id, batch, **kwargs):
            if batch.conflict_runs:
                changed = replace(batch.conflicts[0], severity=Severity.LOW,
                    applicability='no', options=(), uncertainty_notes='distinto')
                batch = replace(batch, conflicts=(changed,))
            return commit(project_id, batch, **kwargs)
        with patch.object(self.store, 'commit', side_effect=corrupt_record):
            with self.assertRaises(PersistenceError):
                self.analyze('run-divergent')
        self.assertEqual(self.store.load_snapshot(PROJECT_ID).conflicts, ())

    def test_configured_limit_above_default_persists(self):
        first, _ = self.seed()
        extra = tuple(replace(first, revision_id=f'large-rev-{index:03d}') for index in range(499))
        self.store.commit(PROJECT_ID, EntityBatch(revisions=extra),
            expected_revision=self.store.get_state(PROJECT_ID).revision)
        result = analyze_project(store=self.store, project_id=PROJECT_ID,
            run_id='run-large', policy_sha256=POLICY, max_nodes=501, max_pairs=1)
        self.assertEqual(result.possible_pairs, 501 * 500 // 2)
        self.assertEqual(load_conflict_result(self.store, PROJECT_ID, result.run_id), result)

    def test_rejects_stale_cas_and_forged_graph(self):
        first, _ = self.seed()
        result = self.analyze()
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID, EntityBatch(conflict_runs=(result,)), expected_digest="0" * 64)

    def test_revision_query_and_source_filter(self):
        self.seed()
        result = self.analyze()
        self.assertEqual(len(query_analyses(result, source_id="src-demo-1")), 1)
        self.assertEqual(query_analyses(result, source_id="missing-source"), ())

    def test_empty_and_invalid_limits(self):
        result = self.analyze()
        self.assertEqual((result.possible_pairs, result.examined_pairs, result.filtered_pairs), (0, 0, 0))
        with self.assertRaises(ValueError):
            analyze_project(store=self.store, project_id=PROJECT_ID, run_id="bad-limit", policy_sha256=POLICY, max_pairs=0)

if __name__ == '__main__': unittest.main()
