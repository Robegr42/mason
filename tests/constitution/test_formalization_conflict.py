import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from mason.contracts.canonical import canonical_sha256
from mason.constitution import Modality, Scope
from mason.constitution.conflicts import analyze_project, save_witness
from mason.constitution.evaluation.review import queue_artifact, review
from mason.constitution.formalization.models import FormalizationRecord
from mason.constitution.formalization.service import register, record_analysis
from mason.constitution.governance import GovernancePolicy
from mason.constitution.persistence import EntityBatch, SQLiteStore, PersistenceError
from tests.constitution.fixtures import PROJECT_ID, make_project, make_identities, make_revisions, make_decisions
from tests.contracts.fixtures import make_evidence_span, make_source_record


class FormalConflictTests(unittest.TestCase):
    def test_exact_witness_and_shared_assumptions(self):
        with tempfile.TemporaryDirectory() as temp:
            with SQLiteStore(Path(temp)/'data.sqlite') as store:
                store.create_project(make_project())
                a,b=make_revisions()
                scope=Scope(profiles=('general',))
                a=replace(a,text='proteger datos privados',scope=scope,conditions=(),exceptions=(),modality=Modality.OBLIGATION)
                b=replace(b,text='no proteger datos privados',scope=scope,conditions=(),exceptions=(),type=a.type,modality=Modality.PROHIBITION)
                store.commit(PROJECT_ID,EntityBatch(sources=(make_source_record(),),
                    evidence_spans=(make_evidence_span(),make_evidence_span(with_excerpt=False)),
                    principles=make_identities(),revisions=(a,b),decisions=make_decisions()[:2]),expected_revision=1)
                run=analyze_project(store=store,project_id=PROJECT_ID,run_id='conflict-run',policy_sha256='a'*64)
                analysis,=run.analyses
                witness=save_witness(store=store,project_id=PROJECT_ID,run_id=run.run_id,analysis_id=analysis.analysis_id,
                    witness_id='witness',policy_sha256='a'*64,scope=scope,facts=('caso sintético',),
                    predicates=('conducta positiva','conducta negativa'),condition_truth={},exception_truth={})
                policy=GovernancePolicy(project_id=PROJECT_ID,policy_id='policy',version='1.0',configured_by='admin',
                    assignments=(('admin',('maintainer',)),('author',('contributor',)),('reviewer',('reviewer',))),
                    permissions=(('submit_evaluation','formalization',('contributor',)),
                                 ('approve','formalization',('reviewer',)),('reject','formalization',('reviewer',))))
                def rev(): return store.get_state(PROJECT_ID).revision
                store.configure_governance(policy,actor_id='admin',event_id='configure',expected_revision=rev())
                for i,revision in enumerate((a,b)):
                    item=FormalizationRecord(project_id=PROJECT_ID,formalization_id=f'formal-{i}',author_id='author',
                        revision_id=revision.revision_id,revision_digest=canonical_sha256(revision.to_dict()),text=revision.text,
                        scope_digest=canonical_sha256(revision.scope.to_dict()),conditions=revision.conditions,exceptions=revision.exceptions,
                        predicates=('p',),formula=('var','p') if i==0 else ('not',('var','p')),
                        anchors=(('p','text',0,0,1,revision.text[:1]),))
                    register(store,item,expected_revision=rev())
                    queue_artifact(store,project_id=PROJECT_ID,artifact_id=item.formalization_id,artifact_type='formalization',
                        task_id=f'task-{i}',actor_id='author',event_id=f'queue-{i}',expected_revision=rev())
                    store.transition_review_task(PROJECT_ID,f'task-{i}',actor_id='reviewer',event_id=f'claim-{i}',action='claim',reason='revisar',expected_revision=rev())
                    review(store,project_id=PROJECT_ID,task_id=f'task-{i}',actor_id='reviewer',review_id=f'review-{i}',decision='approve',reason='revisado',expected_revision=rev())
                args=dict(actor_id='author',expected_revision=rev(),conflict_run_id=run.run_id,analysis_id=analysis.analysis_id,witness_id=witness.witness_id)
                with self.assertRaises(ValueError): record_analysis(store,PROJECT_ID,'no-shared',('formal-0','formal-1'),**args)
                result=record_analysis(store,PROJECT_ID,'formal-result',('formal-0','formal-1'),shared_predicates=('p',),**args)
                self.assertEqual(result['status'],'unsat')
                self.assertEqual(result['conflict_context']['witness_digest'],canonical_sha256(witness.to_dict()))
                self.assertEqual(store.get_conflict(PROJECT_ID,analysis.conflict_id).status.value,'suspected')
                with self.assertRaises(PersistenceError):
                    record_analysis(store,PROJECT_ID,'bad-link',('formal-0',),actor_id='author',expected_revision=rev(),conflict_run_id=run.run_id,analysis_id=analysis.analysis_id,witness_id=witness.witness_id)
