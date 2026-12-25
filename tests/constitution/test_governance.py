from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from mason.constitution import CandidateStatus, DecisionAction, DecisionTargetType, DraftStatus, ReviewDecision
from mason.constitution.governance import GovernancePolicy, ReviewTask
from mason.constitution.persistence import EntityBatch, PersistenceError, SQLiteStore
from mason.contracts.canonical import canonical_sha256
from tests.constitution.fixtures import PROJECT_ID, make_candidate, make_project, make_snapshot


class GovernanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'governance.sqlite'
        self.store = SQLiteStore(self.path)
        self.addCleanup(lambda: self.store.close())
        self.store.create_project(make_project())
        self.candidate = replace(make_candidate(),status=CandidateStatus.UNDER_REVIEW)
        self.store.commit(PROJECT_ID,EntityBatch(candidates=(self.candidate,)),expected_revision=1)
        self.policy = GovernancePolicy(project_id=PROJECT_ID,policy_id='policy-local',version='1.0',
            configured_by='actor-maintainer',assignments=(('actor-maintainer',('maintainer',)),
                ('actor-author',('contributor',)),('actor-reviewer',('reviewer',)),('actor-observer',('observer',))),
            permissions=(('approve','candidate',('reviewer',)),('reject','candidate',('reviewer',)),('approve','normalization_suggestion',('reviewer',)),('reject','normalization_suggestion',('reviewer',))))
        self.store.configure_governance(self.policy,actor_id='actor-maintainer',event_id='bootstrap',expected_revision=2)

    def revision(self): return self.store.get_state(PROJECT_ID).revision

    def task(self):
        task=ReviewTask(project_id=PROJECT_ID,task_id='task-1',target_type='candidate',
            target_id=self.candidate.candidate_id,target_digest=canonical_sha256(self.candidate.to_dict()),
            policy_digest=self.policy.digest_sha256,created_by='actor-author',reason='revisar evidencia',snapshot_digest=self.store.get_state(PROJECT_ID).digest_sha256)
        self.store.create_review_task(task,event_id='created',expected_revision=self.revision())
        return task

    def transition(self,action,event='event-claim',actor='actor-reviewer'):
        return self.store.transition_review_task(PROJECT_ID,'task-1',actor_id=actor,event_id=event,
            action=action,reason='revisión local',expected_revision=self.revision())

    def test_claim_defer_resume_and_atomic_approval(self):
        self.task()
        self.transition('claim')
        self.transition('defer','event-defer')
        self.store.close()
        self.store=SQLiteStore(self.path)
        self.assertEqual(self.store.get_review_task(PROJECT_ID,'task-1')[1],'deferred')
        self.transition('resume','event-resume')
        self.store.submit_review(PROJECT_ID,'task-1',actor_id='actor-reviewer',event_id='decision-1',
            action='approve',justification='evidencia revisada',expected_revision=self.revision())
        self.assertEqual(self.store.get_candidate(PROJECT_ID,self.candidate.candidate_id).status,CandidateStatus.APPROVED)
        self.assertEqual(self.store.get_decision(PROJECT_ID,'decision-1').actor_role,'reviewer')
        self.assertEqual(self.store.get_review_task(PROJECT_ID,'task-1')[1],'decided')
        self.assertEqual(len(self.store.list_governance_events(PROJECT_ID,task_id='task-1')),5)

    def test_proposed_candidate_has_governed_preparation_path(self):
        proposed = replace(self.candidate, candidate_id='candidate-proposed', status=CandidateStatus.PROPOSED)
        self.store.commit(PROJECT_ID, EntityBatch(candidates=(proposed,)), expected_revision=self.revision())
        with self.assertRaises(PersistenceError):
            self.store.begin_candidate_review(PROJECT_ID, proposed.candidate_id,
                actor_id='actor-observer', event_id='bad-start', expected_revision=self.revision())
        self.store.begin_candidate_review(PROJECT_ID, proposed.candidate_id,
            actor_id='actor-reviewer', event_id='review-start', expected_revision=self.revision())
        prepared = self.store.get_candidate(PROJECT_ID, proposed.candidate_id)
        self.assertEqual(prepared.status, CandidateStatus.UNDER_REVIEW)
        from mason.constitution.governance.review import queue_review
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='prepared-task',
            target_type='candidate', target_id=prepared.candidate_id, actor_id='actor-author',
            event_id='prepared-queue', reason='revisar', expected_revision=self.revision())
        self.store.transition_review_task(PROJECT_ID, 'prepared-task', actor_id='actor-reviewer',
            event_id='prepared-claim', action='claim', reason='revisar', expected_revision=self.revision())
        self.store.submit_review(PROJECT_ID, 'prepared-task', actor_id='actor-reviewer',
            event_id='prepared-approve', action='approve', justification='aprobado',
            expected_revision=self.revision())
        self.assertEqual(self.store.get_candidate(PROJECT_ID, proposed.candidate_id).status, CandidateStatus.APPROVED)

    def test_direct_write_cannot_approve_or_forge_decision(self):
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID,EntityBatch(replace_candidates=(replace(self.candidate,status=CandidateStatus.APPROVED),)),expected_revision=self.revision())
        forged=ReviewDecision(event_id='forged',project_id=PROJECT_ID,actor_id='actor-observer',actor_role='reviewer',timestamp_utc='2026-12-24T00:00:00Z',target_type=DecisionTargetType.CANDIDATE,target_id=self.candidate.candidate_id,action=DecisionAction.APPROVE,justification='forged')
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID,EntityBatch(decisions=(forged,)),expected_revision=self.revision())
        self.assertEqual(self.store.get_candidate(PROJECT_ID,self.candidate.candidate_id).status,CandidateStatus.UNDER_REVIEW)
        self.assertEqual(self.store.list_decisions(PROJECT_ID),())

    def test_governed_legacy_validated_draft_cannot_be_downgraded_directly(self):
        snapshot = make_snapshot()
        with SQLiteStore(self.path.parent / 'legacy.sqlite') as legacy:
            legacy.create_project(snapshot.project)
            legacy.commit(PROJECT_ID, EntityBatch(principles=snapshot.principles,
                candidates=snapshot.candidates, revisions=snapshot.revisions,
                relations=snapshot.relations, conflicts=snapshot.conflicts,
                decisions=snapshot.decisions, drafts=snapshot.drafts), expected_revision=1)
            legacy.configure_governance(self.policy, actor_id='actor-maintainer',
                event_id='legacy-bootstrap', expected_revision=2)
            draft = snapshot.drafts[0]
            with self.assertRaises(PersistenceError):
                legacy.commit(PROJECT_ID, EntityBatch(replace_drafts=(replace(draft,
                    status=DraftStatus.WORKING, decision_ids=()),)), expected_revision=3)
            self.assertEqual(legacy.get_draft(PROJECT_ID, draft.draft_id), draft)

    def test_wrong_actor_or_stale_policy_does_not_write(self):
        self.task()
        with self.assertRaises(PersistenceError): self.transition('claim',actor='actor-observer')
        self.transition('claim')
        before=self.revision()
        with self.assertRaises(PersistenceError):
            self.store.submit_review(PROJECT_ID,'task-1',actor_id='actor-observer',event_id='bad-decision',action='approve',justification='no',expected_revision=before)
        self.assertEqual(self.revision(),before)
        new=replace(self.policy,version='1.1')
        self.store.configure_governance(new,actor_id='actor-maintainer',event_id='policy-2',expected_revision=before)
        with self.assertRaises(PersistenceError):
            self.store.submit_review(PROJECT_ID,'task-1',actor_id='actor-reviewer',event_id='bad-decision',action='approve',justification='stale',expected_revision=self.revision())
        self.assertEqual(self.store.list_decisions(PROJECT_ID),())

    def test_normalization_suggestion_review_does_not_create_relation(self):
        from mason.constitution.normalization import normalize_project
        from mason.constitution.governance.review import queue_normalization
        other=replace(self.candidate,candidate_id='candidate-2',status=CandidateStatus.PROPOSED)
        self.store.commit(PROJECT_ID,EntityBatch(candidates=(other,)),expected_revision=self.revision())
        normalized=normalize_project(store=self.store,project_id=PROJECT_ID,run_id='normal-1')
        cluster,=normalized.clusters
        task=queue_normalization(store=self.store,project_id=PROJECT_ID,run_id=normalized.run_id,
            suggestion_id=cluster.cluster_id,task_id='task-1',actor_id='actor-author',event_id='created',
            expected_revision=self.revision(),policy_sha256=normalized.policy_sha256)
        self.assertEqual(task.target_type,'normalization_suggestion')
        self.transition('claim')
        self.store.submit_review(PROJECT_ID,'task-1',actor_id='actor-reviewer',event_id='decision-1',
            action='approve',justification='revisado',expected_revision=self.revision())
        self.assertEqual(self.store.get_decision(PROJECT_ID,'decision-1').target_type.value,'normalization_suggestion')
        self.assertEqual(self.store.list_relations(PROJECT_ID),())
        queue_normalization(store=self.store,project_id=PROJECT_ID,run_id=normalized.run_id,
            suggestion_id=cluster.cluster_id,task_id='task-2',actor_id='actor-author',event_id='created-2',
            expected_revision=self.revision(),policy_sha256=normalized.policy_sha256)
        self.store.transition_review_task(PROJECT_ID,'task-2',actor_id='actor-reviewer',event_id='claim-2',
            action='claim',reason='corregir',expected_revision=self.revision())
        self.store.submit_review(PROJECT_ID,'task-2',actor_id='actor-reviewer',event_id='decision-2',
            action='reject',justification='corrección',parent_decision_id='decision-1',expected_revision=self.revision())
        self.assertEqual(self.store.get_decision(PROJECT_ID,'decision-2').parent_event_id,'decision-1')
        self.assertEqual(self.store.get_decision(PROJECT_ID,'decision-1').action,DecisionAction.APPROVE)

    def test_normalization_task_is_stale_when_candidate_changes(self):
        from mason.constitution.normalization import normalize_project
        from mason.constitution.governance.review import queue_normalization
        other=replace(self.candidate,candidate_id='candidate-2',status=CandidateStatus.PROPOSED)
        self.store.commit(PROJECT_ID,EntityBatch(candidates=(other,)),expected_revision=self.revision())
        normalized=normalize_project(store=self.store,project_id=PROJECT_ID,run_id='normal-1')
        cluster,=normalized.clusters
        queue_normalization(store=self.store,project_id=PROJECT_ID,run_id=normalized.run_id,
            suggestion_id=cluster.cluster_id,task_id='task-1',actor_id='actor-author',event_id='created',
            expected_revision=self.revision(),policy_sha256=normalized.policy_sha256)
        self.store.commit(PROJECT_ID,EntityBatch(replace_candidates=(replace(self.candidate,status=CandidateStatus.DEFERRED),)),expected_revision=self.revision())
        with self.assertRaises(PersistenceError): self.transition('claim')
        self.assertEqual(self.store.list_decisions(PROJECT_ID),())

    def test_stale_target_and_cas_block_review(self):
        self.task()
        self.transition('claim')
        before=self.revision()
        updated=replace(self.candidate,rationale='texto modificado',status=CandidateStatus.DEFERRED)
        self.store.commit(PROJECT_ID,EntityBatch(replace_candidates=(updated,)),expected_revision=before)
        with self.assertRaises(PersistenceError):
            self.store.submit_review(PROJECT_ID,'task-1',actor_id='actor-reviewer',event_id='bad-cas',action='approve',justification='stale',expected_revision=before)
        with self.assertRaises(PersistenceError):
            self.store.submit_review(PROJECT_ID,'task-1',actor_id='actor-reviewer',event_id='bad-target',action='approve',justification='stale',expected_revision=self.revision())
        self.assertEqual(self.store.list_decisions(PROJECT_ID),())
