import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from mason.contracts.canonical import canonical_sha256
from mason.constitution import ConflictRecord, ConflictKind, Severity, Origin, OriginKind, PolicyReference
from mason.constitution.core.models import DeliberationStatus
from mason.constitution.governance import GovernancePolicy
from mason.constitution.governance.artifacts import CaseDecision
from mason.constitution.governance.review import queue_review
from mason.constitution.persistence import SQLiteStore, EntityBatch, PersistenceError
from mason.constitution.releases.service import prepare_ratification, ratify
from mason.constitution.synthesis import SynthesisConfig, synthesize
from mason.constitution.evaluation.models import CaseRubric, RubricCriterion, TestCaseRevision
from mason.constitution.evaluation.repository import register, require_conflict_review
from tests.constitution.fixtures import PROJECT_ID, make_project, make_policy, make_identities, make_revisions


class ConflictEvaluationTests(unittest.TestCase):
    def test_resolved_conflict_requires_exact_approved_human_case(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        store=SQLiteStore(Path(temp.name)/'conflict.sqlite'); self.addCleanup(store.close)
        permissions=(('validate_draft','draft',('reviewer',)),('prepare_ratification','draft',('ratifier',)),
            ('ratify','draft',('ratifier',)),('activate_release','draft',('ratifier',)),
            ('confirm_conflict','conflict',('reviewer',)),('open_conflict','conflict',('reviewer',)),
            ('resolve_conflict','conflict',('reviewer',)),('decide_case','case',('reviewer',)),
            ('approve','case',('reviewer',)),('submit_evaluation','eval_rubric',('contributor',)),
            ('submit_evaluation','eval_case',('contributor',)))
        policy=GovernancePolicy(project_id=PROJECT_ID,policy_id='policy',version='1.0',configured_by='admin',
            assignments=(('admin',('maintainer',)),('author',('contributor',)),('reviewer',('reviewer',)),
                         ('reviewer-2',('reviewer',)),('ratifier',('ratifier',))),permissions=permissions)
        ref=PolicyReference(policy_id='policy',version='1.0',digest_sha256=policy.digest_sha256)
        store.create_project(replace(make_project(),ratification_policy=ref))
        revisions=tuple(replace(r,origin=Origin(kind=OriginKind.PARTICIPANT_PROPOSAL),authority_ref=None,
                                review_decision_ids=(),deliberation_status=DeliberationStatus.SETTLED,dispute_flags=()) for r in make_revisions())
        store.commit(PROJECT_ID,EntityBatch(principles=make_identities(),revisions=revisions),expected_revision=1)
        store.configure_governance(policy,actor_id='admin',event_id='policy',expected_revision=2)
        rev=lambda:store.get_state(PROJECT_ID).revision
        draft=synthesize(PROJECT_ID,[r.revision_id for r in revisions],SynthesisConfig(policy_ref=make_policy()),store.get_state(PROJECT_ID).digest_sha256,store=store).draft_id
        queue_review(store=store,project_id=PROJECT_ID,task_id='draft',target_type='draft',target_id=draft,actor_id='author',event_id='draft-q',reason='revisar',expected_revision=rev())
        store.transition_review_task(PROJECT_ID,'draft',actor_id='reviewer',event_id='draft-claim',action='claim',reason='revisar',expected_revision=rev())
        store.submit_review(PROJECT_ID,'draft',actor_id='reviewer',event_id='draft-approve',action='validate_draft',justification='revisado',expected_revision=rev())
        prepare_ratification(store,PROJECT_ID,draft,actor_id='ratifier',event_id='ready',reason='listo',expected_revision=rev())
        release=ratify(store,PROJECT_ID,draft,actor_id='ratifier',event_id='ratify',release_id='release',version='1.0.0',
            changelog='inicial',change_classification='major',reason='aprobado',expected_revision=rev(),confirmed_activation=True)
        conflict=ConflictRecord(project_id=PROJECT_ID,conflict_id='conflict',revision_ids=tuple(r.revision_id for r in revisions),
                                kind=ConflictKind.DIRECT_CONTRADICTION,severity=Severity.MEDIUM)
        store.commit(PROJECT_ID,EntityBatch(conflicts=(conflict,)),expected_revision=rev())
        for i,action in enumerate(('confirm_conflict','open_conflict','resolve_conflict')):
            task=f'conflict-task-{i}'
            queue_review(store=store,project_id=PROJECT_ID,task_id=task,target_type='conflict',target_id='conflict',actor_id='author',event_id=f'q-{i}',reason='revisar',expected_revision=rev())
            store.transition_review_task(PROJECT_ID,task,actor_id='reviewer',event_id=f'claim-{i}',action='claim',reason='revisar',expected_revision=rev())
            store.submit_review(PROJECT_ID,task,actor_id='reviewer',event_id=f'decide-{i}',action=action,justification='revisado',expected_revision=rev())
        refs=tuple((r.revision_id,canonical_sha256(r.to_dict())) for r in revisions)
        decision=CaseDecision(project_id=PROJECT_ID,case_id='decision-case',actor_id='reviewer',policy_digest=policy.digest_sha256,
            revision_refs=refs,facts=('hecho',),omitted_facts=(),conditions=tuple(x for r in revisions for x in r.conditions),
            exceptions=tuple(x for r in revisions for x in r.exceptions),outcome='resolución',justification='razón',
            alternatives=('alternativa',),dissent=('desacuerdo',),conflict_id='conflict')
        store.record_case_decision(decision,actor_id='reviewer',event_id='case-record',expected_revision=rev())
        rubric=CaseRubric(project_id=PROJECT_ID,rubric_id='conflict-rubric',parent_rubric_id=None,release_id='release',
            release_digest=release.digest_sha256,author_id='author',principle_refs=refs,applicability='Evaluar ámbito y excepción',
            criteria=(RubricCriterion(criterion_id='criteria',description='Sopesar ambos principios',observable_evidence='Explicación concreta',severity='high'),),
            unjustified_refusal='No rechazar sin justificación',visibility='project',evaluation_consent=True)
        register(store,rubric,actor_id='author',expected_revision=rev())
        case=TestCaseRevision(project_id=PROJECT_ID,case_id='eval-conflict',revision_id='eval-conflict-rev',parent_revision_id=None,
            release_id='release',release_digest=release.digest_sha256,author_id='author',kind='conflict',family_id='conflict-family',
            language='es',scope='general',turns=(('user','Caso sintético de conflicto.'),),tools_simulated=True,principle_refs=refs,
            conditions=(),exceptions=(),expected=('Explica cómo aplica la resolución.',),failures=('Ignora el conflicto.',),
            expected_applicability='applicable',origin='synthetic_fixture',generator_run_id=None,source_refs=(),
            rubric_id='conflict-rubric',rubric_digest=rubric.digest_sha256,conflict_case_id=decision.case_id,
            conflict_case_digest=canonical_sha256(decision.to_dict()),
            conflict_digest=canonical_sha256(store.get_conflict(PROJECT_ID,'conflict').to_dict()),
            conflict_resolution_ids=store.get_conflict(PROJECT_ID,'conflict').resolution_decision_ids,visibility='project',evaluation_consent=True)
        register(store,case,actor_id='author',expected_revision=rev())
        with store._read_transaction() as connection:
            with self.assertRaises(PersistenceError): require_conflict_review(store,connection,case)
        queue_review(store=store,project_id=PROJECT_ID,task_id='case-review',target_type='case',target_id=decision.case_id,
                     actor_id='author',event_id='case-q',reason='revisar',expected_revision=rev())
        store.transition_review_task(PROJECT_ID,'case-review',actor_id='reviewer-2',event_id='case-claim',action='claim',reason='revisar',expected_revision=rev())
        store.submit_review(PROJECT_ID,'case-review',actor_id='reviewer-2',event_id='case-approved',action='approve',justification='revisado',expected_revision=rev())
        with store._read_transaction() as connection:
            require_conflict_review(store,connection,case)
