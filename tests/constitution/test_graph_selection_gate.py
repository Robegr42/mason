from dataclasses import replace
from unittest.mock import patch
from mason.constitution.core.models import ContentType, Modality
import tests.constitution.test_releases as release_fixtures
from tests.constitution.fixtures import make_revisions

from mason.contracts.canonical import canonical_sha256
from mason.constitution.evaluation.splits import create_dataset
from mason.constitution.evaluation.protocol import freeze_protocol
from mason.constitution.evaluation.paired_protocol import freeze_paired_protocol, open_paired_test_once
from mason.constitution.evaluation.comparison import compare_paired_runs
from mason.constitution.graph.selection import GraphSelectionPolicy
from mason.constitution.graph.frozen_selection import freeze_selection, approved_graph_snapshot
from mason.constitution.inference.budget import CallableTokenCounter, ContextBudget, InferenceBudget, TokenCounterIdentity
from mason.constitution.inference.experiment import inference_setup_digest, run_inference_evaluation
from mason.constitution.inference.models import InferenceConfig, PromptSelectionPolicy
from mason.constitution.inference.ports import FakeTargetModel, FakeTargetReply
from mason.constitution.persistence import PersistenceError
from mason.constitution.providers import FakeProvider
from tests.constitution.fixtures import PROJECT_ID
from tests.constitution.test_eval_cases import EvalFixture
from tests.constitution.test_judges import RESPONSE_TEXT, fake_reply, judgment_payload


class GraphSelectionGateTests(EvalFixture):
    def setUp(self):
        revisions = make_revisions()
        optional = replace(revisions[1], type=ContentType.BEHAVIORAL_PRINCIPLE,
                           modality=Modality.PREFERENCE, exceptions=())
        with patch.object(release_fixtures, 'make_revisions', return_value=(revisions[0], optional)):
            super().setUp()

    def test_frozen_reviewed_selection_uses_paired_gate(self):
        policy=self.store.get_governance_policy(PROJECT_ID)
        policy=replace(policy,version='1.2',permissions=policy.permissions+(
            ('submit_evaluation','graph_selection',('contributor',)),
            ('approve','graph_selection',('reviewer',)),('reject','graph_selection',('reviewer',))))
        self.store.configure_governance(policy,actor_id='admin',event_id='graph-policy',expected_revision=self.rev())
        self.approve('rubric','eval_rubric','graph-rubric')
        cases,_=self.generate('graph-source')
        for i,case in enumerate(cases): self.approve(case.revision_id,'eval_case',f'graph-case-{i}')
        dataset=create_dataset(self.store,project_id=PROJECT_ID,dataset_id='graph-data',actor_id='author',
            release_id=self.release.release_id,release_digest=self.release.digest_sha256,
            case_revision_ids=tuple(c.revision_id for c in cases),seed='seed',expected_revision=self.rev())
        dataset_digest=canonical_sha256(dataset)
        selection=PromptSelectionPolicy(policy_id='selection',version='1.0',profile='general')
        graph_policy=GraphSelectionPolicy('graph-policy','1.0',0)
        item=freeze_selection(self.store,project_id=PROJECT_ID,selection_id='graph-1',author_id='author',
            release_id=self.release.release_id,release_digest=self.release.digest_sha256,dataset_id='graph-data',
            dataset_digest=dataset_digest,prompt_policy=selection,graph_policy=graph_policy,expected_revision=self.rev())
        self.assertEqual(item.to_dict()['selected_refs'], [])
        self.approve('graph-1','graph_selection','graph-review')
        target=FakeTargetModel(default_reply=FakeTargetReply(text=RESPONSE_TEXT))
        judge=FakeProvider(default_reply=fake_reply(judgment_payload()))
        counter=CallableTokenCounter(identity=TokenCounterIdentity(counter_id='fake-counter',counter_revision='1',kind='exact',tokenizer_id='fake-tokenizer',tokenizer_revision='1',chat_template_sha256='a'*64,model_id=target.descriptor.model_id,model_revision=target.descriptor.model_revision),counter=lambda messages:sum(len(m.content.encode('utf-8'))+16 for m in messages)+4)
        context=ContextBudget(max_total_tokens=12000,reserved_output_tokens=500)
        budget=InferenceBudget(max_calls=100,max_input_tokens=1000000,max_output_tokens=100000,target_output_reservation_tokens=500,judgment_output_reservation_tokens=500)
        versions={'inference_setup_sha256':inference_setup_digest(target_model=target.descriptor,judge_provider_id=judge.descriptor.provider_id,judge_model_id=judge.descriptor.model_id,judge_model_revision=judge.descriptor.model_revision,settings={},context_budget=context,run_budget=budget,policy=selection,token_counter=counter)}
        variant={**versions,'graph_selection_id':'graph-1','graph_selection_digest':item.digest_sha256}
        arms=('full','retrieved'); sources={arm:'fixture' for arm in arms}; seeds={'target':7,'judge':8}
        limits={'max_calls':100,'max_input_tokens':1000000,'max_output_tokens':100000}
        configs=[]
        for suffix,vers in (('base',versions),('graph',variant)):
            proto=freeze_protocol(self.store,project_id=PROJECT_ID,protocol_id='graph-proto-'+suffix,dataset_id='graph-data',dataset_digest=dataset_digest,actor_id='author',hypothesis='fixture',population='synthetic',arms=arms,arm_sources=sources,versions=vers,seeds=seeds,budget=limits,metrics=('coverage',),tie_rule='tie',abstention_rule='abstain',advance_criterion='review',design='controlled',expected_revision=self.rev())
            configs.append(InferenceConfig(project_id=PROJECT_ID,protocol_id='graph-proto-'+suffix,protocol_digest=canonical_sha256(proto),release_id=self.release.release_id,release_digest=self.release.digest_sha256,dataset_id='graph-data',dataset_digest=dataset_digest,split='test',actor_id='author',judge_id='judge',arms=arms,arm_sources=sources,versions=vers,seeds=seeds,protocol_budget=limits,metrics=('coverage',),settings={},context_budget=context,run_budget=budget,policy=selection,target_model=target.descriptor,judge_provider_id=judge.descriptor.provider_id,judge_model_id=judge.descriptor.model_id,judge_model_revision=judge.descriptor.model_revision))
        with self.assertRaises(PersistenceError): approved_graph_snapshot(self.store,PROJECT_ID,configs[1],self.release)
        paired=freeze_paired_protocol(self.store,project_id=PROJECT_ID,paired_protocol_id='graph-pair',left_config=configs[0],right_config=configs[1],alignment_refs=(),hypothesis='comparar',primary_metric='adherence',regression_threshold=0.1,tie_rule='exclude',missing_rule='exclude',design='controlled',target_model=target,judge_provider=judge,token_counter=counter,expected_revision=self.rev())
        self.assertEqual(paired.to_dict()['comparison_kind'],'graph_selection')
        opening=open_paired_test_once(self.store,project_id=PROJECT_ID,paired_protocol_id='graph-pair',paired_protocol_digest=paired.digest_sha256,actor_id='author',target_model=target,judge_provider=judge,token_counter=counter,expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            freeze_selection(self.store,project_id=PROJECT_ID,selection_id='graph-late',author_id='author',release_id=self.release.release_id,release_digest=self.release.digest_sha256,dataset_id='graph-data',dataset_digest=dataset_digest,prompt_policy=selection,graph_policy=graph_policy,expected_revision=self.rev())
        runs=[run_inference_evaluation(self.store,PROJECT_ID,c,target_model=target,judge_provider=judge,token_counter=counter) for c in configs]
        self.assertEqual([r.run_id for r in runs],opening['child_run_ids'])
        self.assertTrue(all(r.status=='completed' for r in runs))
        base = [self.store.get_prompt_compilation(PROJECT_ID, r['compilation_id']) for r in runs[0].compilation_refs if r['arm']=='full']
        variant_compilations = [self.store.get_prompt_compilation(PROJECT_ID, r['compilation_id']) for r in runs[1].compilation_refs if r['arm']=='full']
        self.assertTrue(all(c.included for c in base))
        self.assertTrue(all(not c.included for c in variant_compilations))
        report=compare_paired_runs(self.store,project_id=PROJECT_ID,paired_protocol_id='graph-pair',paired_protocol_digest=paired.digest_sha256,comparison_id='graph-report',actor_id='author',expected_revision=self.rev())
        self.assertEqual(report['comparison_kind'],'graph_selection')
        self.assertEqual(report['classification'],'confirmatory')
