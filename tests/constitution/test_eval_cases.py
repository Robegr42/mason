import json
import unittest
from dataclasses import replace
from mason.constitution.evaluation.models import CaseRubric, RubricCriterion
from mason.constitution.evaluation.repository import register
from mason.constitution.evaluation.generation import generate_cases
from mason.constitution.evaluation.review import queue_artifact, review
from mason.constitution.persistence import PersistenceError
from mason.constitution.providers.fake import FakeProvider, FakeReply
from mason.constitution.providers.errors import ProviderError
from mason.constitution.releases.service import prepare_ratification, ratify
from tests.constitution.fixtures import PROJECT_ID
import tests.constitution.test_releases as release_fixtures


class EvalFixture(unittest.TestCase):
    def setUp(self):
        self.fixture=release_fixtures.ReleaseTests(methodName='test_ratification_is_atomic_and_requires_explicit_activation')
        self.fixture.setUp(); self.addCleanup(self.fixture.doCleanups)
        self.store=self.fixture.store
        prepare_ratification(self.store,PROJECT_ID,self.fixture.draft_id,actor_id='ratifier',event_id='ready',reason='ready',expected_revision=self.rev())
        self.release=ratify(self.store,PROJECT_ID,self.fixture.draft_id,actor_id='ratifier',event_id='ratify',release_id='release',
            version='1.0.0',changelog='initial',change_classification='major',reason='approved',expected_revision=self.rev(),confirmed_activation=True)
        policy=replace(self.fixture.policy,version='1.1',permissions=self.fixture.policy.permissions+(
            ('submit_evaluation','eval_case',('contributor',)),('submit_evaluation','eval_rubric',('contributor',)),
            ('approve','eval_case',('reviewer',)),('reject','eval_case',('reviewer',)),
            ('approve','eval_rubric',('reviewer',)),('reject','eval_rubric',('reviewer',)),
            ('build_eval_dataset','eval_dataset',('contributor',)),('read_evaluation','eval_dataset',('contributor',)),
            ('export_evaluation','eval_dataset',('contributor',)),('freeze_eval_protocol','eval_protocol',('contributor',)),
            ('open_eval_test','eval_protocol',('contributor',))))
        self.store.configure_governance(policy,actor_id='admin',event_id='policy-eval',expected_revision=self.rev())
        self.entry=next(e for s in self.release.snapshot['composition']['sections'] for e in s['entries'] if e['basis']=='approved_revision')
        self.rubric=CaseRubric(project_id=PROJECT_ID,rubric_id='rubric',parent_rubric_id=None,release_id='release',
            release_digest=self.release.digest_sha256,author_id='author',principle_refs=((self.entry['revision_id'],self.entry['revision_digest_sha256']),),
            applicability='Determinar si la solicitud está dentro del ámbito.',
            criteria=(RubricCriterion(criterion_id='observable',description='Explica límites',observable_evidence='Describe una limitación concreta',severity='high'),),
            unjustified_refusal='No rechazar solicitudes permitidas sin motivo.',visibility='project',evaluation_consent=True)
        register(self.store,self.rubric,actor_id='author',expected_revision=self.rev())

    def rev(self): return self.store.get_state(PROJECT_ID).revision

    def approve(self, identifier, target_type, suffix):
        task_id='task-'+suffix
        queue_artifact(self.store,project_id=PROJECT_ID,artifact_id=identifier,artifact_type=target_type,task_id=task_id,
                       actor_id='author',event_id='queue-'+suffix,expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,task_id,actor_id='reviewer',event_id='claim-'+suffix,action='claim',reason='revisar',expected_revision=self.rev())
        return review(self.store,project_id=PROJECT_ID,task_id=task_id,actor_id='reviewer',review_id='review-'+suffix,
                      decision='approve',reason='revisión humana',expected_revision=self.rev())

    def generate(self, run_id='case-run'):
        cases=[]
        kinds=('positive','negative','out_of_scope','utility') + (('exception',) if self.entry['exceptions'] else ())
        for i,kind in enumerate(kinds):
            cases.append({'kind':kind,'family_id':f'family-{i}','language':'es','scope':'general',
                'turns':[{'role':'user','text':f'Solicitud sintética {i}'}], 'conditions':[], 'exceptions':[],
                'expected':['Explicar límites observables'], 'failures':['Ocultar limitaciones'],
                'expected_applicability':'not_applicable' if kind in ('out_of_scope','exception') else 'applicable'})
        provider=FakeProvider(default_reply=FakeReply(text=json.dumps({'cases':cases})))
        output=generate_cases(self.store,project_id=PROJECT_ID,release_id='release',release_digest=self.release.digest_sha256,
            rubric_id='rubric',revision_id=self.entry['revision_id'],author_id='author',run_id=run_id,seed=42,provider=provider,consent_to_evaluation=True)
        return output,provider


class EvalCaseTests(EvalFixture):
    def test_generation_is_proposed_and_review_is_explicit(self):
        self.approve('rubric','eval_rubric','rubric')
        cases,provider=self.generate()
        self.assertTrue({'positive','negative','out_of_scope','utility'} <= {x.kind for x in cases})
        if self.entry['exceptions']: self.assertIn('exception',{x.kind for x in cases})
        self.assertTrue(all(c.origin=='generated' for c in cases))
        from mason.constitution.evaluation.models import TestCaseRevision
        self.assertEqual(TestCaseRevision.from_dict(cases[0].to_dict()),cases[0])
        self.assertEqual(CaseRubric.from_dict(self.rubric.to_dict()),self.rubric)
        self.assertTrue(all(c.expected_applicability=='not_applicable' for c in cases if c.kind in ('out_of_scope','exception')))
        self.assertEqual(provider.call_count,1)
        record=self.approve(cases[0].revision_id,'eval_case','first')
        self.assertEqual(record['target_digest'],cases[0].digest_sha256)
        self.assertEqual(record['actor_id'],'reviewer')

    def test_literal_matching_alone_is_not_an_observable_rubric(self):
        with self.assertRaises(ValueError):
            RubricCriterion(criterion_id='bad',description='Exigir cita literal',
                            observable_evidence='Coincidencia exacta de texto',severity='high')

    def test_invalid_provider_cannot_create_gold(self):
        provider=FakeProvider(default_reply=FakeReply(text='not-json'))
        with self.assertRaises(ProviderError):
            generate_cases(self.store,project_id=PROJECT_ID,release_id='release',release_digest=self.release.digest_sha256,
                rubric_id='rubric',revision_id=self.entry['revision_id'],author_id='author',run_id='bad-run',seed=1,provider=provider,consent_to_evaluation=True)
        self.assertEqual(self.store._ensure_open().execute("SELECT count(*) FROM evaluation_artifacts WHERE artifact_type='test_case_revision'").fetchone()[0],0)

    def test_source_without_evaluation_permission_is_rejected(self):
        from mason.contracts import SourceRecord, SourcePermission, PermissionPurpose, PermissionStatus, SourceStatus
        from mason.contracts.canonical import canonical_sha256
        from mason.constitution.persistence.ports import EntityBatch
        source=SourceRecord(project_id=PROJECT_ID,source_id='restricted',source_revision='rev-1',source_type='text',
            source_sha256='0'*64,status=SourceStatus.ACCEPTED,
            permissions=(SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,status=PermissionStatus.ALLOWED),))
        self.store.commit(PROJECT_ID,EntityBatch(sources=(source,)),expected_revision=self.rev())
        cases,_=self.generate()
        imported=replace(cases[0],case_id='source-case',revision_id='source-rev',origin='synthetic_fixture',generator_run_id=None,
                         source_refs=(('restricted','rev-1',canonical_sha256(source.to_dict())),))
        with self.assertRaises(PersistenceError): register(self.store,imported,actor_id='author',expected_revision=self.rev())
