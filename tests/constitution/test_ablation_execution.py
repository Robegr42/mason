from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from mason.constitution.core.models import ContentType
import tests.constitution.test_releases as release_fixtures
from mason.contracts.canonical import canonical_sha256
from mason.constitution import Origin, OriginKind
from mason.constitution.evaluation.ablation import AblationSpec, approved_ablation_snapshot, preview_omission, register_ablation
from mason.constitution.evaluation.repository import register
from mason.constitution.evaluation.review import queue_artifact, review
from mason.constitution.evaluation.splits import create_dataset
from mason.constitution.evaluation.protocol import freeze_protocol
from mason.constitution.governance.review import queue_review
from mason.constitution.inference.budget import CallableTokenCounter, ContextBudget, InferenceBudget, TokenCounterIdentity
from mason.constitution.inference.experiment import inference_setup_digest, run_inference_evaluation
from mason.constitution.inference.models import InferenceConfig, PromptSelectionPolicy
from mason.constitution.inference.ports import FakeTargetModel, FakeTargetReply
from mason.constitution.persistence import EntityBatch, PersistenceError
from mason.constitution.providers import FakeProvider
from mason.constitution.releases.service import bind_ratification_policy, prepare_ratification, ratify
from mason.constitution.synthesis import SynthesisConfig, synthesize
from tests.constitution.fixtures import PROJECT_ID, make_identities, make_policy, make_revisions
from tests.constitution.test_eval_cases import EvalFixture
from tests.constitution.test_judges import RESPONSE_TEXT, fake_reply, judgment_payload


class AblationExecutionTests(EvalFixture):
    def setUp(self):
        revisions = make_revisions()
        optional = replace(revisions[1], type=ContentType.BEHAVIORAL_PRINCIPLE, exceptions=())
        with patch.object(release_fixtures, 'make_revisions', return_value=(revisions[0], optional)):
            super().setUp()

    def test_approved_dev_ablation_runs_without_mutating_release(self):
        with self.store._read_transaction() as connection:
            policy=self.store._gov_policy(connection, PROJECT_ID)
        policy=replace(policy, version='1.2', permissions=policy.permissions + (
            ('submit_evaluation','ablation_spec',('contributor',)),('approve','ablation_spec',('reviewer',)),('reject','ablation_spec',('reviewer',))))
        self.store.configure_governance(policy, actor_id='admin', event_id='ablation-policy', expected_revision=self.rev())
        release=self.release
        before=canonical_sha256(release.to_dict())
        preview=preview_omission(release.snapshot,revision_id='rev-privacy-1',reason='ensayo')
        spec=AblationSpec(project_id=PROJECT_ID,ablation_id='ablation',author_id='author',release_id=release.release_id,release_digest=release.digest_sha256,
            revision_id='rev-privacy-1',revision_digest=preview['omitted_revision_digest'],source_snapshot_digest=preview['source_snapshot_digest'],variant_snapshot_digest=preview['variant_snapshot_digest'],reason='ensayo')
        register_ablation(self.store,spec,expected_revision=self.rev())
        marker={'ablation_spec_id':spec.ablation_id,'ablation_spec_digest':spec.digest_sha256}
        with self.assertRaises(PersistenceError):
            approved_ablation_snapshot(self.store, PROJECT_ID, SimpleNamespace(split='dev',versions=marker), release)
        queue_artifact(self.store,project_id=PROJECT_ID,artifact_id='ablation',artifact_type='ablation_spec',task_id='abl-task',actor_id='author',event_id='abl-q',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,'abl-task',actor_id='reviewer',event_id='abl-c',action='claim',reason='revisar',expected_revision=self.rev())
        review(self.store,project_id=PROJECT_ID,task_id='abl-task',actor_id='reviewer',review_id='abl-review',decision='approve',reason='revisado',expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            approved_ablation_snapshot(self.store, PROJECT_ID, SimpleNamespace(split='test',versions=marker), release)
        self.approve('rubric','eval_rubric','abl-rubric')
        cases,_=self.generate('abl-source')
        for i,case in enumerate(cases):
            self.approve(case.revision_id,'eval_case',f'abl-case-{i}')
        dataset=create_dataset(self.store,project_id=PROJECT_ID,dataset_id='abl-dataset',actor_id='author',release_id=release.release_id,release_digest=release.digest_sha256,case_revision_ids=tuple(c.revision_id for c in cases),seed='seed',expected_revision=self.rev())
        target=FakeTargetModel(default_reply=FakeTargetReply(text=RESPONSE_TEXT)); judge=FakeProvider(default_reply=fake_reply(judgment_payload()))
        counter=CallableTokenCounter(identity=TokenCounterIdentity(counter_id='fake-counter',counter_revision='1',kind='exact',tokenizer_id='fake-tokenizer',tokenizer_revision='1',chat_template_sha256='a'*64,model_id=target.descriptor.model_id,model_revision=target.descriptor.model_revision),counter=lambda messages:sum(len(m.content.encode('utf-8'))+16 for m in messages)+4)
        context=ContextBudget(max_total_tokens=12000,reserved_output_tokens=500); budget=InferenceBudget(max_calls=100,max_input_tokens=1000000,max_output_tokens=100000,target_output_reservation_tokens=500,judgment_output_reservation_tokens=500)
        selection=PromptSelectionPolicy(policy_id='selection',version='1.0',profile='general')
        versions={'ablation_spec_id':spec.ablation_id,'ablation_spec_digest':spec.digest_sha256,'inference_setup_sha256':inference_setup_digest(target_model=target.descriptor,judge_provider_id=judge.descriptor.provider_id,judge_model_id=judge.descriptor.model_id,judge_model_revision=judge.descriptor.model_revision,settings={},context_budget=context,run_budget=budget,policy=selection,token_counter=counter)}
        arms=('baseline','full','retrieved'); sources={arm:'fixture' for arm in arms}; seeds={'target':7,'judge':8}; limits={'max_calls':100,'max_input_tokens':1000000,'max_output_tokens':100000}
        proto=freeze_protocol(self.store,project_id=PROJECT_ID,protocol_id='abl-protocol',dataset_id='abl-dataset',dataset_digest=canonical_sha256(dataset),actor_id='author',hypothesis='fixture',population='synthetic',arms=arms,arm_sources=sources,versions=versions,seeds=seeds,budget=limits,metrics=('coverage',),tie_rule='tie',abstention_rule='abstain',advance_criterion='review',design='controlled',expected_revision=self.rev())
        config=InferenceConfig(project_id=PROJECT_ID,protocol_id='abl-protocol',protocol_digest=canonical_sha256(proto),release_id=release.release_id,release_digest=release.digest_sha256,dataset_id='abl-dataset',dataset_digest=canonical_sha256(dataset),split='dev',actor_id='author',judge_id='judge',arms=arms,arm_sources=sources,versions=versions,seeds=seeds,protocol_budget=limits,metrics=('coverage',),settings={},context_budget=context,run_budget=budget,policy=selection,target_model=target.descriptor,judge_provider_id=judge.descriptor.provider_id,judge_model_id=judge.descriptor.model_id,judge_model_revision=judge.descriptor.model_revision)
        run=run_inference_evaluation(self.store,PROJECT_ID,config,target_model=target,judge_provider=judge,token_counter=counter)
        self.assertEqual(run.status,'completed')
        self.assertEqual(run.metrics['scope']['experimental_ablation_digest'],spec.digest_sha256)
        full=[self.store.get_prompt_compilation(PROJECT_ID,ref['compilation_id']) for ref in run.compilation_refs if ref['arm']=='full']
        self.assertTrue(all('rev-privacy-1' not in [item.revision_id for item in comp.included] for comp in full))
        from mason.constitution.releases.service import get_release
        self.assertEqual(canonical_sha256(get_release(self.store,PROJECT_ID,release.release_id).to_dict()),before)
        from mason.constitution.evaluation.paired_protocol import freeze_paired_protocol, open_paired_test_once
        from mason.constitution.evaluation.comparison import compare_paired_runs
        base_versions={key:value for key,value in versions.items() if key not in ('ablation_spec_id','ablation_spec_digest')}
        child_configs=[]
        for suffix, child_versions in (('base',base_versions),('variant',versions)):
            child_proto=freeze_protocol(self.store,project_id=PROJECT_ID,protocol_id='abl-test-'+suffix,dataset_id='abl-dataset',dataset_digest=canonical_sha256(dataset),actor_id='author',hypothesis='fixture',population='synthetic',arms=arms,arm_sources=sources,versions=child_versions,seeds=seeds,budget=limits,metrics=('coverage',),tie_rule='tie',abstention_rule='abstain',advance_criterion='review',design='controlled',expected_revision=self.rev())
            child_configs.append(replace(config,protocol_id='abl-test-'+suffix,protocol_digest=canonical_sha256(child_proto),split='test',versions=child_versions))
        paired=freeze_paired_protocol(self.store,project_id=PROJECT_ID,paired_protocol_id='ablation-pair',left_config=child_configs[0],right_config=child_configs[1],alignment_refs=(),hypothesis='evaluar ablación',primary_metric='adherence',regression_threshold=0.1,tie_rule='exclude',missing_rule='exclude',design='controlled',target_model=target,judge_provider=judge,token_counter=counter,expected_revision=self.rev())
        self.assertEqual(paired.to_dict()['comparison_kind'],'ablation')
        exposure=open_paired_test_once(self.store,project_id=PROJECT_ID,paired_protocol_id='ablation-pair',paired_protocol_digest=paired.digest_sha256,actor_id='author',target_model=target,judge_provider=judge,token_counter=counter,expected_revision=self.rev())
        test_runs=[run_inference_evaluation(self.store,PROJECT_ID,child,target_model=target,judge_provider=judge,token_counter=counter) for child in child_configs]
        self.assertEqual([run.run_id for run in test_runs],exposure['child_run_ids'])
        report=compare_paired_runs(self.store,project_id=PROJECT_ID,paired_protocol_id='ablation-pair',paired_protocol_digest=paired.digest_sha256,comparison_id='ablation-report',actor_id='author',expected_revision=self.rev())
        self.assertEqual(report['comparison_kind'],'ablation')
        self.assertEqual(report['classification'],'confirmatory')
        self.assertTrue(all(row['left_case_id']==row['right_case_id'] for row in report['rows']))
        self.assertEqual(canonical_sha256(get_release(self.store,PROJECT_ID,release.release_id).to_dict()),before)
