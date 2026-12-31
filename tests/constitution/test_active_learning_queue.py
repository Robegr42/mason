import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from mason.constitution.active_learning.models import SelectionPolicy
from mason.constitution.active_learning.pool import create_pool
from mason.constitution.active_learning.rounds import freeze_round
from mason.constitution.active_learning.service import queue_round, respond
from mason.constitution.governance import GovernancePolicy
from mason.constitution.persistence import SQLiteStore, PersistenceError
from mason.constitution.preferences.service import register_batch
from mason.constitution.preferences.splits import create_dataset
from tests.constitution.fixtures import PROJECT_ID, make_project
from tests.constitution.test_preferences import pair, annotation


class ActivePreferenceFixture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store=SQLiteStore(Path(self.temp.name)/'active.db'); self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        policy=GovernancePolicy(project_id=PROJECT_ID,policy_id='policy',version='1.0',configured_by='admin',
            assignments=(('admin',('maintainer',)),('actor-1',('contributor','reviewer')),('reviewer',('reviewer',))),
            permissions=(('answer_inquiry','active_inquiry',('reviewer',)),))
        self.store.configure_governance(policy,actor_id='admin',event_id='bootstrap',expected_revision=1)
        pairs=tuple(pair(i) for i in range(1,8))
        votes=tuple(annotation(p,i,visibility='project') for i,p in enumerate(pairs,1))
        register_batch(self.store,PROJECT_ID,pairs,votes,expected_revision=self.rev())
        self.dataset=create_dataset(self.store,PROJECT_ID,'dataset',seed='seed',actor_id='actor-1',expected_revision=self.rev())
        self.pairs={p.pair_id:p for p in pairs}

    def rev(self): return self.store.get_state(PROJECT_ID).revision


class ActivePreferenceTests(ActivePreferenceFixture):
    def test_test_excluded_and_response_records_new_evidence(self):
        pool=create_pool(self.store,project_id=PROJECT_ID,pool_id='pool',actor_id='admin',dataset_id='dataset',
                         dataset_digest=self.dataset.digest_sha256,expected_revision=self.rev())
        test_ids={entry[0] for entry in self.dataset.entries if entry[3]=='test'}
        selected=freeze_round(self.store,project_id=PROJECT_ID,pool_id='pool',round_id='round',actor_id='admin',
            policy=SelectionPolicy(max_questions=4,control_quota=2,max_per_family=1,max_rounds=2),seed='x',expected_revision=self.rev())
        self.assertNotIn('test',str(selected).lower())
        self.assertFalse(any(identifier in str(selected) for identifier in test_ids))
        task=queue_round(self.store,project_id=PROJECT_ID,round_id='round',actor_id='admin',expected_revision=self.rev())[0]
        inquiry=self.store._ensure_open().execute('SELECT canonical_json FROM active_inquiries WHERE project_id=? AND inquiry_id=?',(PROJECT_ID,task.target_id)).fetchone()
        from mason.contracts.canonical import parse_json_object
        target=parse_json_object(bytes(inquiry[0]))['target_id']
        with self.assertRaises(PersistenceError):
            self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='actor-1',event_id='self-claim',action='claim',reason='revisar',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='reviewer',event_id='claim',action='claim',reason='revisar',expected_revision=self.rev())
        vote=annotation(self.pairs[target],99,actor='reviewer',visibility='project',choice='abstain')
        respond(self.store,project_id=PROJECT_ID,task_id=task.task_id,actor_id='reviewer',event_id='response',
                reason='registrar respuesta',expected_revision=self.rev(),annotation=vote)
        self.assertEqual(self.store.get_review_task(PROJECT_ID,task.task_id)[1],'decided')
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM preference_annotations WHERE project_id=? AND annotation_id=?',(PROJECT_ID,vote.annotation_id)).fetchone()[0],1)
        from mason.constitution.preferences.models import ConsentEvent
        from mason.constitution.preferences.service import record_consent
        from mason.constitution.active_learning.report import report_round
        withdrawal=ConsentEvent(project_id=PROJECT_ID,event_id='withdraw-response',annotation_id=vote.annotation_id,
            actor_pseudonym='reviewer',timestamp_utc='2026-12-25T01:00:00Z',purposes=(),visibility='private',withdrawn=True)
        record_consent(self.store,withdrawal,expected_revision=self.rev())
        report=report_round(self.store,project_id=PROJECT_ID,round_id='round',actor_id='admin')
        self.assertTrue(report['historical_or_hidden_responses'])
        self.assertEqual(sum(arm['answered'] for arm in report['arms'].values()),0)

    def test_participant_and_type_caps_are_enforced(self):
        create_pool(self.store,project_id=PROJECT_ID,pool_id='pool',actor_id='admin',dataset_id='dataset',
                    dataset_digest=self.dataset.digest_sha256,expected_revision=self.rev())
        result=freeze_round(self.store,project_id=PROJECT_ID,pool_id='pool',round_id='round',actor_id='admin',
            policy=SelectionPolicy(max_questions=4,control_quota=2,max_per_family=1,max_rounds=2,max_per_actor=1,max_per_kind=2),
            seed='x',expected_revision=self.rev())
        self.assertEqual(len(result['selected']),1)

    def test_new_preference_evidence_can_revisit_deferred_question(self):
        from mason.contracts.canonical import parse_json_object
        create_pool(self.store,project_id=PROJECT_ID,pool_id='pool',actor_id='admin',dataset_id='dataset',
                    dataset_digest=self.dataset.digest_sha256,expected_revision=self.rev())
        policy=SelectionPolicy(max_questions=4,control_quota=2,max_per_family=1,max_rounds=3)
        freeze_round(self.store,project_id=PROJECT_ID,pool_id='pool',round_id='first',actor_id='admin',
                     policy=policy,seed='x',expected_revision=self.rev())
        task=queue_round(self.store,project_id=PROJECT_ID,round_id='first',actor_id='admin',expected_revision=self.rev())[0]
        target=parse_json_object(bytes(self.store._ensure_open().execute('SELECT canonical_json FROM active_inquiries WHERE project_id=? AND inquiry_id=?',(PROJECT_ID,task.target_id)).fetchone()[0]))['target_id']
        self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='reviewer',event_id='claim',action='claim',reason='revisar',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='reviewer',event_id='defer',action='defer',reason='falta evidencia',expected_revision=self.rev())
        vote=annotation(self.pairs[target],99,actor='reviewer',visibility='project',choice='tie')
        register_batch(self.store,PROJECT_ID,(),(vote,),expected_revision=self.rev())
        new=create_dataset(self.store,PROJECT_ID,'new-dataset',seed='seed',actor_id='admin',expected_revision=self.rev())
        create_pool(self.store,project_id=PROJECT_ID,pool_id='new-pool',actor_id='admin',dataset_id='new-dataset',
                    dataset_digest=new.digest_sha256,expected_revision=self.rev())
        result=freeze_round(self.store,project_id=PROJECT_ID,pool_id='new-pool',round_id='second',actor_id='admin',
            policy=SelectionPolicy(max_questions=20,control_quota=1,max_per_family=1,max_rounds=3),seed='x',expected_revision=self.rev())
        revisit=next(entry for entry in result['selected'] if entry['revisit_of']==task.task_id)
        self.assertEqual(revisit['revisit_basis'],'new_evidence')
        self.assertTrue(any(entry['reason']=='already_selected' for entry in result['excluded']))
