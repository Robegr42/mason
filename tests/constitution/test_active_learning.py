import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from mason.constitution.active_learning.models import SelectionPolicy
from mason.constitution.active_learning.pool import create_pool
from mason.constitution.active_learning.ranking import select
from mason.constitution.active_learning.rounds import freeze_round
from mason.constitution.active_learning.service import queue_round, respond, authorize_revisit
from mason.constitution.governance import GovernancePolicy
from mason.constitution.persistence import SQLiteStore, PersistenceError
from mason.constitution.persistence.ports import EntityBatch
from tests.constitution.fixtures import PROJECT_ID, make_project, make_candidate


class ActiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store=SQLiteStore(Path(self.temp.name)/'active.db'); self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        self.candidates=tuple(replace(make_candidate(),candidate_id=f'candidate-{i}') for i in range(1,7))
        self.store.commit(PROJECT_ID,EntityBatch(candidates=self.candidates),expected_revision=1)
        policy=GovernancePolicy(project_id=PROJECT_ID,policy_id='policy',version='1.0',configured_by='admin',
            assignments=(('admin',('maintainer',)),('reviewer',('reviewer',)),('reviewer-2',('reviewer',))),
            permissions=(('answer_inquiry','active_inquiry',('reviewer',)),('approve','candidate',('reviewer',))))
        self.store.configure_governance(policy,actor_id='admin',event_id='bootstrap',expected_revision=self.rev())
        self.pool=create_pool(self.store,project_id=PROJECT_ID,pool_id='pool',actor_id='admin',
            targets=tuple(('candidate',c.candidate_id) for c in self.candidates),expected_revision=self.rev())

    def rev(self): return self.store.get_state(PROJECT_ID).revision
    def policy(self): return SelectionPolicy(max_questions=4,control_quota=2,max_per_family=1,max_rounds=4)
    def round(self,identifier):
        return freeze_round(self.store,project_id=PROJECT_ID,pool_id='pool',round_id=identifier,actor_id='admin',
                            policy=self.policy(),seed='seed',expected_revision=self.rev())

    def test_round_queue_defer_and_explicit_revisit(self):
        result=self.round('round-1')
        self.assertEqual(len(result['selected']),4)
        self.assertEqual(sum(x['arm']=='control' for x in result['selected']),2)
        tasks=queue_round(self.store,project_id=PROJECT_ID,round_id='round-1',actor_id='admin',expected_revision=self.rev())
        self.assertEqual(queue_round(self.store,project_id=PROJECT_ID,round_id='round-1',actor_id='admin',expected_revision=self.rev()),tasks)
        task=tasks[0]
        self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='reviewer',event_id='claim',action='claim',reason='revisar',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='reviewer',event_id='defer',action='defer',reason='falta evidencia',expected_revision=self.rev())
        later=self.round('round-2')
        self.assertNotIn(task.target_id,{x['inquiry_id'] for x in later['selected']})
        authorize_revisit(self.store,project_id=PROJECT_ID,task_id=task.task_id,actor_id='admin',event_id='allow',reason='nueva revisión autorizada',expected_revision=self.rev())
        retried=self.round('round-3')
        entry=next(x for x in retried['selected'] if x['inquiry_id']==task.target_id)
        self.assertEqual(entry['revisit_of'],task.task_id)

    def test_explicit_decline_closes_without_approval(self):
        self.round('round-1')
        task=queue_round(self.store,project_id=PROJECT_ID,round_id='round-1',actor_id='admin',expected_revision=self.rev())[0]
        self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='reviewer',event_id='claim',action='claim',reason='revisar',expected_revision=self.rev())
        respond(self.store,project_id=PROJECT_ID,task_id=task.task_id,actor_id='reviewer',event_id='answer',
                reason='no puedo responder',expected_revision=self.rev(),decline=True)
        self.assertEqual(self.store.get_review_task(PROJECT_ID,task.task_id)[1],'decided')
        with self.assertRaises(PersistenceError):
            respond(self.store,project_id=PROJECT_ID,task_id=task.task_id,actor_id='reviewer',event_id='again',
                    reason='repetida',expected_revision=self.rev(),decline=True)


    def test_status_change_requires_explicit_revisit(self):
        self.round('round-1')
        task=queue_round(self.store,project_id=PROJECT_ID,round_id='round-1',actor_id='admin',expected_revision=self.rev())[0]
        self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='reviewer',event_id='claim',action='claim',reason='revisar',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='reviewer',event_id='defer',action='defer',reason='falta evidencia',expected_revision=self.rev())
        from mason.constitution.active_learning.pool import _load
        with self.store._read_transaction() as connection:
            inquiry=_load(connection,'active_inquiries','inquiry_id',PROJECT_ID,task.target_id)
        candidate=self.store.get_candidate(PROJECT_ID,inquiry['target_id'])
        self.store.begin_candidate_review(PROJECT_ID,candidate.candidate_id,actor_id='reviewer-2',event_id='new-evidence',expected_revision=self.rev())
        create_pool(self.store,project_id=PROJECT_ID,pool_id='new-pool',actor_id='admin',
                    targets=(('candidate',candidate.candidate_id),),expected_revision=self.rev())
        later=freeze_round(self.store,project_id=PROJECT_ID,pool_id='new-pool',round_id='round-new',actor_id='admin',
                           policy=self.policy(),seed='seed',expected_revision=self.rev())
        self.assertEqual(later['selected'],[])
        self.assertEqual(later['excluded'][0]['reason'],'deferred_without_new_evidence')
        new_id=later['excluded'][0]['inquiry_id']
        authorize_revisit(self.store,project_id=PROJECT_ID,task_id=task.task_id,actor_id='admin',event_id='allow-new',
                          reason='solicito reconsideración',expected_revision=self.rev(),new_inquiry_id=new_id)
        revised=freeze_round(self.store,project_id=PROJECT_ID,pool_id='new-pool',round_id='round-after',actor_id='admin',
                             policy=self.policy(),seed='seed',expected_revision=self.rev())
        self.assertEqual(revised['selected'][0]['revisit_of'],task.task_id)
        self.assertEqual(revised['selected'][0]['revisit_basis'],'explicit')

    def test_reviewed_outcome_requires_separate_reviewer_and_counts_declines(self):
        from mason.constitution.active_learning.service import record_outcome
        from mason.constitution.active_learning.report import report_round
        self.round('round-outcome')
        task=queue_round(self.store,project_id=PROJECT_ID,round_id='round-outcome',actor_id='admin',expected_revision=self.rev())[0]
        self.store.transition_review_task(PROJECT_ID,task.task_id,actor_id='reviewer',event_id='claim',action='claim',reason='revisar',expected_revision=self.rev())
        respond(self.store,project_id=PROJECT_ID,task_id=task.task_id,actor_id='reviewer',event_id='answer',
                reason='declino',expected_revision=self.rev(),decline=True)
        with self.assertRaises(PersistenceError):
            record_outcome(self.store,project_id=PROJECT_ID,task_id=task.task_id,actor_id='reviewer',event_id='self-review',
                           outcome='unresolved',reason='revisión',expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            record_outcome(self.store,project_id=PROJECT_ID,task_id=task.task_id,actor_id='reviewer-2',event_id='invalid-review',
                           outcome='resolved',reason='revisión',expected_revision=self.rev())
        record_outcome(self.store,project_id=PROJECT_ID,task_id=task.task_id,actor_id='reviewer-2',event_id='review',
                       outcome='unresolved',reason='revisión',expected_revision=self.rev(),effort_seconds=12)
        report=report_round(self.store,project_id=PROJECT_ID,round_id='round-outcome',actor_id='admin')
        self.assertEqual(report['arms']['control']['declined'],1)
        self.assertEqual(report['arms']['control']['resolved_rate'],0)
        self.assertEqual(report['arms']['control']['known_effort_seconds'],12)

    def test_cancellation_stops_open_tasks_and_reenqueue(self):
        from mason.constitution.active_learning.service import cancel_round
        self.round('round-cancel')
        tasks=queue_round(self.store,project_id=PROJECT_ID,round_id='round-cancel',actor_id='admin',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,tasks[0].task_id,actor_id='reviewer',event_id='claim-before-cancel',
                                          action='claim',reason='revisar',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,tasks[0].task_id,actor_id='reviewer',event_id='defer-before-cancel',
                                          action='defer',reason='esperar',expected_revision=self.rev())
        cancel_round(self.store,project_id=PROJECT_ID,round_id='round-cancel',actor_id='admin',
                     event_id='cancel',reason='suspender',expected_revision=self.rev())
        self.assertTrue(all(self.store.get_review_task(PROJECT_ID,t.task_id)[1]=='cancelled' for t in tasks))
        with self.assertRaises(PersistenceError):
            queue_round(self.store,project_id=PROJECT_ID,round_id='round-cancel',actor_id='admin',expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            self.store.transition_review_task(PROJECT_ID,tasks[0].task_id,actor_id='reviewer',event_id='claim-cancelled',
                                              action='claim',reason='revisar',expected_revision=self.rev())

    def test_gap_without_evidence_keeps_coverage_unknown(self):
        from mason.constitution.extraction.models import GapCoverage, GapSuggestion
        from mason.constitution.persistence.runs import RunCreate
        self.store.create_run(RunCreate(project_id=PROJECT_ID,run_id='gap-run',kind='gap-analysis',
            input_sha256='0'*64,config_sha256='1'*64,policy_sha256='2'*64))
        gap=GapSuggestion(project_id=PROJECT_ID,gap_id='gap-1',run_id='gap-run',topic='tema',scope='general',
            question='¿Hay cobertura?',coverage=GapCoverage.UNKNOWN,reason='sin fuentes',inspected_sources=(),
            matrix_version='1.0',created_at='2026-12-25T00:00:00Z')
        self.store.append_gap_suggestion(PROJECT_ID,gap,expected_revision=self.rev())
        pool=create_pool(self.store,project_id=PROJECT_ID,pool_id='gap-pool',actor_id='admin',targets=(('gap','gap-1'),),expected_revision=self.rev())
        from mason.constitution.active_learning.pool import _load
        with self.store._read_transaction() as connection:
            inquiry=_load(connection,'active_inquiries','inquiry_id',PROJECT_ID,pool['inquiries'][0][0])
        self.assertIsNone(inquiry['signals']['coverage'])
        self.assertEqual(inquiry['kind'],'scope')

    def test_report_marks_unknown_outcomes_and_equal_budget(self):
        from mason.constitution.active_learning.report import report_round
        result=self.round('round-report')
        report=report_round(self.store,project_id=PROJECT_ID,round_id='round-report',actor_id='admin')
        self.assertTrue(report['equal_declared_budget'])
        self.assertTrue(report['equal_selected_count'])
        self.assertEqual(report['arms']['control']['selected'],2)
        self.assertIsNone(report['arms']['control']['resolved_rate'])


class RankingTests(unittest.TestCase):
    def test_seed_control_and_critical_priority_are_reproducible(self):
        from mason.constitution.active_learning.models import ActiveInquiry
        items=[]
        for i in range(8):
            signals={'severity':'critical' if i==0 else None,'uncertainty':None,'low_support':False,
                     'coverage':None,'disagreement':False,'abstention':False,'minority':False}
            items.append(ActiveInquiry(project_id=PROJECT_ID,inquiry_id=f'inquiry-{i}',kind='conflict',target_type='conflict',
                target_id=f'conflict-{i}',target_digest='0'*64,family_id=f'family-{i//2}',scope='general',
                signals=tuple(sorted(signals.items())),actor_id='admin'))
        control,prioritized=select(tuple(items),seed='same',max_questions=4,control_quota=2,max_per_family=1)
        self.assertEqual((control,prioritized),select(tuple(items),seed='same',max_questions=4,control_quota=2,max_per_family=1))
        self.assertFalse({x.inquiry_id for x in control}&{x.inquiry_id for x in prioritized})
        self.assertEqual(len({x.family_id for x in control+prioritized}),len(control+prioritized))
        if items[0] not in control and items[0].family_id not in {x.family_id for x in control}:
            self.assertEqual(prioritized[0],items[0])
