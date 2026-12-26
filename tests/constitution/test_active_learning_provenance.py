import unittest
from mason.constitution.active_learning.pool import create_pool
from mason.constitution.gcai.candidates import materialize
from tests.constitution.fixtures import PROJECT_ID
import tests.constitution.test_gcai_comparison as gcai_fixtures


class ActiveProvenanceTests(unittest.TestCase):
    def test_private_gcai_feedback_does_not_enter_pool(self):
        fixture=gcai_fixtures.GCAIComparisonTests(methodName='test_one_shared_opening_and_metrics')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        fixture.prepare_comparison()
        materialize(fixture.store,project_id=PROJECT_ID,protocol_id='protocol',expected_digest=fixture.store.get_state(PROJECT_ID).digest_sha256)
        candidates=fixture.store.list_candidates(PROJECT_ID)
        pool=create_pool(fixture.store,project_id=PROJECT_ID,pool_id='active-pool',actor_id='actor-1',
                         targets=tuple(('candidate',c.candidate_id) for c in candidates),expected_revision=fixture.rev())
        self.assertEqual(pool['inquiries'],[])
        self.assertEqual(pool['excluded']['feedback_unavailable_or_private'],2)

    def test_project_visible_gcai_provenance_is_verified_and_revoked(self):
        from dataclasses import replace
        from pathlib import Path
        from mason.constitution.governance import GovernancePolicy
        from mason.constitution.persistence import SQLiteStore, PersistenceError
        from mason.constitution.preferences.service import register_batch
        from mason.constitution.preferences.splits import create_dataset
        from mason.constitution.gcai.permissions import record_permission
        from mason.constitution.active_learning.rounds import freeze_round
        from mason.constitution.active_learning.models import SelectionPolicy
        from tests.constitution.fixtures import make_project
        from tests.constitution.test_preferences import pair, annotation
        fixture=gcai_fixtures.GCAIComparisonTests(methodName='test_one_shared_opening_and_metrics')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        store=SQLiteStore(Path(fixture.temp.name)/'public.db'); fixture.addCleanup(store.close); fixture.store=store
        store.create_project(make_project())
        policy=GovernancePolicy(project_id=PROJECT_ID,policy_id='policy',version='1.0',configured_by='admin',
            assignments=(('admin',('maintainer',)),('actor-1',('contributor',)),('reviewer',('reviewer',))),
            permissions=(('submit_statement','statement',('contributor',)),('answer_inquiry','active_inquiry',('reviewer',))))
        store.configure_governance(policy,actor_id='admin',event_id='bootstrap',expected_revision=1)
        fixture.statement=replace(fixture.statement,visibility='project')
        store.record_statement(fixture.statement,actor_id='actor-1',event_id='statement-event',expected_revision=fixture.rev())
        fixture.pairs=tuple(pair(i) for i in range(1,7))
        fixture.votes=tuple(replace(annotation(p,i,visibility='project'),reason='Prefiero claridad') for i,p in enumerate(fixture.pairs,1))
        register_batch(store,PROJECT_ID,fixture.pairs,fixture.votes,expected_revision=fixture.rev())
        fixture.dataset=create_dataset(store,PROJECT_ID,'dataset',seed='s',actor_id='actor-1',expected_revision=fixture.rev())
        fixture.prepare_comparison()
        materialize(store,project_id=PROJECT_ID,protocol_id='protocol',expected_digest=store.get_state(PROJECT_ID).digest_sha256)
        candidates=store.list_candidates(PROJECT_ID)
        pool=create_pool(store,project_id=PROJECT_ID,pool_id='active-pool',actor_id='admin',
                         targets=tuple(('candidate',c.candidate_id) for c in candidates),expected_revision=fixture.rev())
        self.assertEqual(len(pool['inquiries']),2)
        record_permission(store,fixture.permission('revoke',purposes=(),revoked=True),expected_revision=fixture.rev())
        with self.assertRaises(PersistenceError):
            freeze_round(store,project_id=PROJECT_ID,pool_id='active-pool',round_id='round',actor_id='admin',
                         policy=SelectionPolicy(max_questions=2,control_quota=1,max_per_family=1,max_rounds=1),
                         seed='seed',expected_revision=fixture.rev())
