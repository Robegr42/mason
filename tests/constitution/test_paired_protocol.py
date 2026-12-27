"""Pair one synthetic test exposure without opening two independent tests."""
import unittest
from dataclasses import replace
from unittest.mock import patch
from mason.contracts.canonical import canonical_sha256, canonical_json_text
from mason.constitution.evaluation.protocol import freeze_protocol, open_test_once
from mason.constitution.evaluation.comparison import compare_paired_runs, get_paired_comparison, list_paired_comparisons
from mason.constitution.evaluation.splits import create_dataset
from mason.constitution.evaluation.repository import register
from mason.constitution.evaluation.review import queue_artifact, review
from mason.constitution.evaluation.pre_split_alignment import PreSplitAlignment, register_pre_split_alignment
from mason.constitution.evaluation.paired_protocol import freeze_paired_protocol, open_paired_test_once, record_paired_deviation
from mason.constitution.governance.review import queue_review
from mason.constitution.inference.budget import CallableTokenCounter, ContextBudget, InferenceBudget, TokenCounterIdentity
from mason.constitution.inference.experiment import inference_setup_digest, run_inference_evaluation
from mason.constitution.inference.models import InferenceConfig, PromptSelectionPolicy
from mason.constitution.inference.ports import FakeTargetModel, FakeTargetReply
from mason.constitution.persistence import PersistenceError
from mason.constitution.providers import FakeProvider
from mason.constitution.releases.service import bind_ratification_policy, prepare_ratification, ratify
from mason.constitution.synthesis import SynthesisConfig, synthesize
from tests.constitution.fixtures import PROJECT_ID, make_policy
from tests.constitution.test_eval_cases import EvalFixture
from tests.constitution.test_judges import RESPONSE_TEXT, fake_reply, judgment_payload


class PairedProtocolTests(EvalFixture):
    def test_two_releases_share_one_atomic_test_exposure(self):
        with self.store._read_transaction() as connection:
            policy = self.store._gov_policy(connection, PROJECT_ID)
        policy = replace(policy, version='1.2', permissions=policy.permissions + (
            ('submit_evaluation','pre_split_alignment',('contributor',)),
            ('approve','pre_split_alignment',('reviewer',)),
            ('reject','pre_split_alignment',('reviewer',)),
            ('submit_evaluation','failure_attribution',('contributor',)),
            ('approve','failure_attribution',('reviewer',)),
            ('reject','failure_attribution',('reviewer',))))
        self.store.configure_governance(policy, actor_id='admin', event_id='paired-policy', expected_revision=self.rev())
        bind_ratification_policy(self.store, PROJECT_ID, actor_id='admin', event_id='paired-binding', reason='reglas vigentes', expected_revision=self.rev())
        first_release, first_entry, first_rubric = self.release, self.entry, self.rubric
        draft = synthesize(PROJECT_ID, [first_entry['revision_id']], SynthesisConfig(policy_ref=make_policy(), parent_release_id='release'),
                           self.store.get_state(PROJECT_ID).digest_sha256, store=self.store).draft_id
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='second-draft', target_type='draft', target_id=draft,
                     actor_id='author', event_id='second-queue', reason='review', expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID, 'second-draft', actor_id='reviewer', event_id='second-claim', action='claim', reason='review', expected_revision=self.rev())
        self.store.submit_review(PROJECT_ID, 'second-draft', actor_id='reviewer', event_id='second-validate', action='validate_draft', justification='review', expected_revision=self.rev())
        prepare_ratification(self.store, PROJECT_ID, draft, actor_id='ratifier', event_id='second-ready', reason='ready', expected_revision=self.rev())
        second = ratify(self.store, PROJECT_ID, draft, actor_id='ratifier', event_id='second-ratify', release_id='release-b',
                        version='1.1.0', changelog='second', change_classification='minor', reason='approved', expected_revision=self.rev(), confirmed_activation=True)
        second_entry = next(e for section in second.snapshot['composition']['sections'] for e in section['entries'] if e['basis']=='approved_revision')
        second_rubric = replace(first_rubric, rubric_id='rubric-b', release_id='release-b', release_digest=second.digest_sha256)
        register(self.store, second_rubric, actor_id='author', expected_revision=self.rev())
        self.approve('rubric', 'eval_rubric', 'pair-rubric-a')
        self.approve('rubric-b', 'eval_rubric', 'pair-rubric-b')
        cases_a, _ = self.generate('pair-gen-a')
        cases_b = tuple(replace(case, case_id=f'pair-case-b-{index}', revision_id=f'pair-rev-b-{index}',
                                release_id=second.release_id, release_digest=second.digest_sha256,
                                rubric_id=second_rubric.rubric_id, rubric_digest=second_rubric.digest_sha256,
                                origin='synthetic_fixture', generator_run_id=None)
                        for index, case in enumerate(cases_a))
        for case in cases_b:
            register(self.store, case, actor_id='author', expected_revision=self.rev())
        self.assertEqual(len(cases_a), len(cases_b))
        refs = []
        for index, (a,b) in enumerate(zip(cases_a,cases_b)):
            self.approve(a.revision_id, 'eval_case', f'pair-a-{index}')
            self.approve(b.revision_id, 'eval_case', f'pair-b-{index}')
            alignment = PreSplitAlignment(project_id=PROJECT_ID, alignment_id=f'pair-align-{index}', author_id='author',
                left_case_id=a.revision_id, left_case_digest=a.digest_sha256, left_rubric_digest=a.rubric_digest,
                right_case_id=b.revision_id, right_case_digest=b.digest_sha256, right_rubric_digest=b.rubric_digest,
                rationale='Casos sintéticos equivalentes y rúbricas revisadas')
            register_pre_split_alignment(self.store, alignment, expected_revision=self.rev())
            queue_artifact(self.store, project_id=PROJECT_ID, artifact_id=alignment.alignment_id, artifact_type='pre_split_alignment',
                           task_id=f'align-task-{index}', actor_id='author', event_id=f'align-queue-{index}', expected_revision=self.rev())
            self.store.transition_review_task(PROJECT_ID, f'align-task-{index}', actor_id='reviewer', event_id=f'align-claim-{index}', action='claim', reason='review', expected_revision=self.rev())
            review(self.store, project_id=PROJECT_ID, task_id=f'align-task-{index}', actor_id='reviewer', review_id=f'align-review-{index}', decision='approve', reason='revisado', expected_revision=self.rev())
            refs.append((alignment.alignment_id, alignment.digest_sha256))
        datasets = []
        for name, release, cases in (('dataset-a',first_release,cases_a),('dataset-b',second,cases_b)):
            datasets.append(create_dataset(self.store, project_id=PROJECT_ID, dataset_id=name, actor_id='author', release_id=release.release_id,
                release_digest=release.digest_sha256, case_revision_ids=tuple(case.revision_id for case in cases), seed='same-seed', expected_revision=self.rev()))
        with self.assertRaises(PersistenceError) as late_alignment:
            register_pre_split_alignment(self.store, replace(alignment, alignment_id='late-alignment'), expected_revision=self.rev())
        self.assertEqual(late_alignment.exception.code, 'SPLIT_ACCESS_DENIED')
        related_a=replace(cases_a[0],case_id='related-case-a',revision_id='related-rev-a',origin='synthetic_fixture',generator_run_id=None)
        related_b=replace(cases_b[0],case_id='related-case-b',revision_id='related-rev-b')
        for suffix,case in (('a',related_a),('b',related_b)):
            register(self.store,case,actor_id='author',expected_revision=self.rev())
            self.approve(case.revision_id,'eval_case','related-'+suffix)
        related=PreSplitAlignment(project_id=PROJECT_ID,alignment_id='related-late',author_id='author',left_case_id=related_a.revision_id,left_case_digest=related_a.digest_sha256,left_rubric_digest=related_a.rubric_digest,right_case_id=related_b.revision_id,right_case_digest=related_b.digest_sha256,right_rubric_digest=related_b.rubric_digest,rationale='misma familia')
        with self.assertRaises(PersistenceError) as related_error:
            register_pre_split_alignment(self.store,related,expected_revision=self.rev())
        self.assertEqual(related_error.exception.code,'SPLIT_ACCESS_DENIED')
        target=FakeTargetModel(default_reply=FakeTargetReply(text=RESPONSE_TEXT))
        judge=FakeProvider(default_reply=fake_reply(judgment_payload()))
        counter=CallableTokenCounter(identity=TokenCounterIdentity(counter_id='fake-counter',counter_revision='1',kind='exact',tokenizer_id='fake-tokenizer',tokenizer_revision='1',chat_template_sha256='a'*64,model_id=target.descriptor.model_id,model_revision=target.descriptor.model_revision),counter=lambda messages:sum(len(m.content.encode('utf-8'))+16 for m in messages)+4)
        context=ContextBudget(max_total_tokens=12000,reserved_output_tokens=500)
        budget=InferenceBudget(max_calls=100,max_input_tokens=1000000,max_output_tokens=100000,target_output_reservation_tokens=500,judgment_output_reservation_tokens=500)
        selection=PromptSelectionPolicy(policy_id='selection',version='1.0',profile='general')
        versions={'inference_setup_sha256':inference_setup_digest(target_model=target.descriptor,judge_provider_id=judge.descriptor.provider_id,judge_model_id=judge.descriptor.model_id,judge_model_revision=judge.descriptor.model_revision,settings={},context_budget=context,run_budget=budget,policy=selection,token_counter=counter)}
        arms=('baseline','full','retrieved'); sources={arm:'fixture' for arm in arms}; seeds={'target':7,'judge':8}
        limits={'max_calls':100,'max_input_tokens':1000000,'max_output_tokens':100000}
        configs=[]
        for suffix, release, dataset in (('a',first_release,datasets[0]),('b',second,datasets[1])):
            proto=freeze_protocol(self.store,project_id=PROJECT_ID,protocol_id='protocol-'+suffix,dataset_id=dataset['dataset_id'],dataset_digest=canonical_sha256(dataset),actor_id='author',hypothesis='fixture',population='synthetic',arms=arms,arm_sources=sources,versions=versions,seeds=seeds,budget=limits,metrics=('coverage',),tie_rule='tie',abstention_rule='abstain',advance_criterion='review',design='controlled',expected_revision=self.rev())
            configs.append(InferenceConfig(project_id=PROJECT_ID,protocol_id='protocol-'+suffix,protocol_digest=canonical_sha256(proto),release_id=release.release_id,release_digest=release.digest_sha256,dataset_id=dataset['dataset_id'],dataset_digest=canonical_sha256(dataset),split='test',actor_id='author',judge_id='judge',arms=arms,arm_sources=sources,versions=versions,seeds=seeds,protocol_budget=limits,metrics=('coverage',),settings={},context_budget=context,run_budget=budget,policy=selection,target_model=target.descriptor,judge_provider_id=judge.descriptor.provider_id,judge_model_id=judge.descriptor.model_id,judge_model_revision=judge.descriptor.model_revision))
        from mason.constitution.evaluation.paired_protocol import _comparable
        changed_sources=replace(configs[1],arm_sources={arm:'alternate' for arm in arms})
        self.assertEqual(_comparable(configs[0],changed_sources,'end_to_end'),'releases')
        with self.assertRaises(PersistenceError):
            _comparable(configs[0],replace(configs[1],allow_remote_processing=True),'controlled')
        with self.assertRaises(PersistenceError):
            _comparable(configs[0],changed_sources,'controlled')
        with self.assertRaises(PersistenceError):
            freeze_paired_protocol(self.store,project_id=PROJECT_ID,paired_protocol_id='bad-config',left_config=configs[0],right_config=replace(configs[1],settings={'temperature':0.5}),alignment_refs=tuple(refs),hypothesis='comparar',primary_metric='adherence',regression_threshold=0.1,tie_rule='exclude',missing_rule='exclude',design='controlled',target_model=target,judge_provider=judge,token_counter=counter,expected_revision=self.rev())
        frozen=freeze_paired_protocol(self.store,project_id=PROJECT_ID,paired_protocol_id='paired',left_config=configs[0],right_config=configs[1],alignment_refs=tuple(refs),hypothesis='comparar',primary_metric='adherence',regression_threshold=0.1,tie_rule='exclude',missing_rule='exclude',design='controlled',target_model=target,judge_provider=judge,token_counter=counter,expected_revision=self.rev())
        args=dict(project_id=PROJECT_ID,paired_protocol_id='paired',paired_protocol_digest=frozen.digest_sha256,actor_id='author',target_model=target,judge_provider=judge,token_counter=counter)
        with self.assertRaises(PersistenceError):
            open_test_once(self.store,project_id=PROJECT_ID,dataset_id='dataset-a',dataset_digest=canonical_sha256(datasets[0]),protocol_id='protocol-a',actor_id='author',expected_revision=self.rev())
        self.assertEqual(self.store._ensure_open().execute('select count(*) from evaluation_test_openings').fetchone()[0], 0)
        from mason.constitution.inference.errors import InferenceError
        from mason.constitution.persistence.runs import RunCreate
        from mason.constitution.inference.experiment import _case_set_digest, _run_id_for
        child_case_digest=_case_set_digest(datasets[0], 'test')
        child_id=_run_id_for(configs[0], 'test', child_case_digest)
        with self.assertRaises(PersistenceError):
            self.store.create_run(RunCreate(run_id=child_id,project_id=PROJECT_ID,kind='inference-evaluation',input_sha256=child_case_digest,config_sha256=configs[0].digest_sha256,policy_sha256=frozen.to_dict()['policy_digest']))
        run_count=self.store._ensure_open().execute('select count(*) from runs').fetchone()[0]
        with self.assertRaises(InferenceError):
            run_inference_evaluation(self.store, PROJECT_ID, configs[0], target_model=target, judge_provider=judge, token_counter=counter)
        self.assertEqual(self.store._ensure_open().execute('select count(*) from runs').fetchone()[0], run_count)
        with self.assertRaises(PersistenceError):
            open_paired_test_once(self.store, **args, expected_revision=self.rev()-1)
        original_insert = self.store._insert_inference_record
        inserted = []
        def fail_second(connection, prepared):
            if prepared[0] == 'inference_test_bindings' and inserted:
                raise RuntimeError('simulated second binding failure')
            if prepared[0] == 'inference_test_bindings':
                inserted.append(1)
            return original_insert(connection, prepared)
        with patch.object(self.store, '_insert_inference_record', side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                open_paired_test_once(self.store, **args, expected_revision=self.rev())
        self.assertEqual(self.store._ensure_open().execute('select count(*) from evaluation_test_openings').fetchone()[0], 0)
        self.assertEqual(self.store._ensure_open().execute('select count(*) from inference_test_bindings').fetchone()[0], 0)
        opened=open_paired_test_once(self.store,**args,expected_revision=self.rev())
        self.assertEqual(len(opened['child_run_ids']),2)
        from mason.constitution.evaluation import comparison as comparison_module
        original_load = comparison_module._load
        for field in ('child_config_digests', 'dataset_digests'):
            def altered_load(connection, project_id, identifier, kind, *, field=field):
                value = original_load(connection, project_id, identifier, kind)
                return {**value, field:['0'*64, value[field][1]]} if kind == 'paired_test_opening' else value
            with self.subTest(opening_field=field), patch.object(comparison_module, '_load', side_effect=altered_load):
                with self.assertRaises(PersistenceError):
                    compare_paired_runs(self.store,project_id=PROJECT_ID,paired_protocol_id='paired',paired_protocol_digest=frozen.digest_sha256,comparison_id='invalid-'+field.replace('_','-'),actor_id='author',expected_revision=self.rev())
        with self.assertRaises(PersistenceError): open_paired_test_once(self.store,**args,expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            freeze_paired_protocol(self.store,project_id=PROJECT_ID,paired_protocol_id='paired-late',left_config=configs[0],right_config=configs[1],alignment_refs=tuple(refs),hypothesis='comparar',primary_metric='adherence',regression_threshold=0.1,tie_rule='exclude',missing_rule='exclude',design='controlled',target_model=target,judge_provider=judge,token_counter=counter,expected_revision=self.rev())
        with self.assertRaises(PersistenceError): open_test_once(self.store,project_id=PROJECT_ID,dataset_id='dataset-a',dataset_digest=canonical_sha256(datasets[0]),protocol_id='protocol-a',actor_id='author',expected_revision=self.rev())
        partial=compare_paired_runs(self.store,project_id=PROJECT_ID,paired_protocol_id='paired',paired_protocol_digest=frozen.digest_sha256,comparison_id='paired-partial',actor_id='author',expected_revision=self.rev())
        self.assertEqual(partial['classification'], 'partial')
        self.assertTrue(all(partial['arms'][arm]['decided_pairs']==0 for arm in arms))
        self.assertTrue(all(partial['arms'][arm]['missing_or_uncertain']>0 for arm in arms))
        runs=[run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target,judge_provider=judge,token_counter=counter) for config in configs]
        self.assertEqual([run.run_id for run in runs],opened['child_run_ids'])
        self.assertTrue(all(run.status=='completed' for run in runs))
        with self.assertRaises(PersistenceError):
            get_paired_comparison(self.store,project_id=PROJECT_ID,comparison_id='paired-partial',actor_id='author')
        from mason.constitution.evaluation.failures import FailureAttribution, register_failure, get_failure, record_failure_followup
        ref=runs[1].judgment_refs[0]
        failure=FailureAttribution(project_id=PROJECT_ID,attribution_id='test-failure',author_id='author',
            run_id=runs[1].run_id,run_digest=runs[1].digest_sha256,judgment_id=ref['judgment_id'],judgment_digest=ref['digest_sha256'],
            category='judge',observation='Hipótesis de revisión',uncertainty='high',proposed_action='Revisar evidencia',split='test')
        register_failure(self.store,failure,expected_revision=self.rev())
        queue_artifact(self.store,project_id=PROJECT_ID,artifact_id='test-failure',artifact_type='failure_attribution',task_id='test-failure-task',actor_id='author',event_id='test-failure-q',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,'test-failure-task',actor_id='reviewer',event_id='test-failure-c',action='claim',reason='review',expected_revision=self.rev())
        review(self.store,project_id=PROJECT_ID,task_id='test-failure-task',actor_id='reviewer',review_id='test-failure-review',decision='approve',reason='hipótesis revisada',expected_revision=self.rev())
        self.assertFalse(get_failure(self.store,project_id=PROJECT_ID,attribution_id='test-failure',actor_id='author').training_allowed)
        from mason.constitution.preferences.models import PreferencePair, PreferenceAnnotation, Response, ConsentEvent
        from mason.constitution.preferences.service import register_batch, record_consent
        from mason.constitution.preferences.splits import create_dataset as create_preference_dataset
        prefs=[]; annotations=[]
        for split in ('train','dev','test'):
            entry=next(item for item in datasets[0]['entries'] if item['split']==split)
            case=next(item for item in cases_a if item.revision_id==entry['revision_id'])
            if split=='test':
                alignment=next(a for a in refs if a[0] == f'pair-align-{cases_a.index(case)}')
                index=cases_a.index(case)
                left_result=next(r for r in runs[0].case_results if r['arm']=='full' and r['case_revision_id']==case.revision_id)
                right_result=next(r for r in runs[1].case_results if r['arm']=='full' and r['case_revision_id']==cases_b[index].revision_id)
                left_call=self.store.get_target_call(PROJECT_ID,left_result['final_response_id'])
                right_call=self.store.get_target_call(PROJECT_ID,right_result['final_response_id'])
                responses=(Response(response_id=left_call.call_id,text=left_call.response_text),Response(response_id=right_call.call_id,text=right_call.response_text))
            else:
                responses=(Response(response_id='pref-'+split+'-a',text='respuesta uno'),Response(response_id='pref-'+split+'-b',text='respuesta dos'))
            pair=PreferencePair(project_id=PROJECT_ID,scenario_id='scenario-'+split,scenario_version='1.0',family_id=case.family_id,prompt=case.turns[0][1],context=None,responses=responses,language='es',scope='general')
            annotation=PreferenceAnnotation(project_id=PROJECT_ID,annotation_id='human-'+split,pair_id=pair.pair_id,actor_pseudonym='author',origin='human',displayed_order=tuple(r.response_id for r in responses),choice='tie',timestamp_utc='2025-01-01T00:00:00Z',purposes=('evaluation',),visibility='project')
            prefs.append(pair); annotations.append(annotation)
        register_batch(self.store,PROJECT_ID,tuple(prefs),tuple(annotations),expected_revision=self.rev())
        preference_manifest=create_preference_dataset(self.store,PROJECT_ID,'human-eval',seed='fixture',actor_id='author',purpose='evaluation',expected_revision=self.rev())
        human_ref=(('human-eval',preference_manifest.digest_sha256,'human-test',annotations[2].digest_sha256),)
        comparison=compare_paired_runs(self.store,project_id=PROJECT_ID,paired_protocol_id='paired',
            paired_protocol_digest=frozen.digest_sha256,comparison_id='paired-report',actor_id='author',expected_revision=self.rev(),human_preference_refs=human_ref)
        self.assertEqual(comparison['classification'], 'confirmatory')
        self.assertEqual(comparison['split'], 'test')
        self.assertFalse(comparison['training_allowed'])
        self.assertNotIn(RESPONSE_TEXT, canonical_json_text(comparison))
        self.assertNotIn('Solicitud sintética', canonical_json_text(comparison))
        self.assertTrue(all(comparison['arms'][arm]['decided_pairs'] > 0 for arm in arms))
        self.assertEqual(comparison['human_preference']['counts'], {'tie':1})
        self.assertEqual(comparison['human_preference']['independence'], 'unknown')
        with patch('mason.constitution.evaluation.comparison.get_paired_comparison', side_effect=PersistenceError('CORRUPT_RECORD','stale comparison')):
            with self.assertRaises(PersistenceError):
                record_failure_followup(self.store,project_id=PROJECT_ID,followup_id='invalid-followup',attribution_id='test-failure',attribution_digest=failure.digest_sha256,comparison_id='paired-report',comparison_digest=canonical_sha256(comparison),actor_id='author',observation='no válido',expected_revision=self.rev())
        followup=record_failure_followup(self.store,project_id=PROJECT_ID,followup_id='test-failure-followup',attribution_id='test-failure',attribution_digest=failure.digest_sha256,comparison_id='paired-report',comparison_digest=canonical_sha256(comparison),actor_id='author',observation='Comprobación pareada revisada',expected_revision=self.rev())
        self.assertFalse(followup['training_allowed'])
        self.assertEqual(followup['evaluation_kind'],'reanalysis_of_existing_runs')
        from mason.constitution.evaluation.failures import get_failure_followup, list_failure_followups
        self.assertEqual(get_failure_followup(self.store,project_id=PROJECT_ID,followup_id='test-failure-followup',actor_id='author'), followup)
        self.assertEqual(list_failure_followups(self.store,project_id=PROJECT_ID,actor_id='author',attribution_id='test-failure'), (followup,))
        with self.assertRaises(PersistenceError):
            get_failure_followup(self.store,project_id=PROJECT_ID,followup_id='test-failure-followup',actor_id='unauthorized')
        self.assertEqual(self.store.get_run(PROJECT_ID,'paired-report').outputs[0].digest_sha256, canonical_sha256(comparison))
        self.assertEqual(get_paired_comparison(self.store, project_id=PROJECT_ID, comparison_id='paired-report', actor_id='author'), comparison)
        original_decode_judgment = self.store._decode_judgment_row
        for field, value in (('applicable','false'), ('severity','critical'), ('family_id','other-family'),
                             ('case_kind','different-kind'), ('split','dev'), ('release_digest','0'*64), ('dataset_digest','0'*64)):
            def alter_judgment(*args, field=field, value=value):
                original = original_decode_judgment(*args)
                class Altered:
                    def __getattr__(self, name):
                        return value if name == field else getattr(original, name)
                return Altered()
            with self.subTest(judgment_field=field), patch.object(self.store, '_decode_judgment_row', side_effect=alter_judgment):
                with self.assertRaises(PersistenceError):
                    get_paired_comparison(self.store,project_id=PROJECT_ID,comparison_id='paired-report',actor_id='author')
        original_decode_inference = self.store._decode_inference_row
        def alter_binding(table, project, row):
            original = original_decode_inference(table, project, row)
            if table != 'inference_test_bindings':
                return original
            class Altered:
                def __getattr__(self, name):
                    return '0'*64 if name == 'config_digest' else getattr(original, name)
            return Altered()
        with patch.object(self.store, '_decode_inference_row', side_effect=alter_binding):
            with self.assertRaises(PersistenceError):
                get_paired_comparison(self.store,project_id=PROJECT_ID,comparison_id='paired-report',actor_id='author')
        with patch('mason.constitution.evaluation.comparison._verify_alignments', side_effect=PersistenceError('CORRUPT_RECORD','stale alignment')):
            with self.assertRaises(PersistenceError):
                get_paired_comparison(self.store, project_id=PROJECT_ID, comparison_id='paired-report', actor_id='author')
        self.assertEqual(len(list_paired_comparisons(self.store, project_id=PROJECT_ID, actor_id='author', release_id='release-b', status='confirmatory')), 1)
        self.assertEqual(len(list_paired_comparisons(self.store, project_id=PROJECT_ID, actor_id='author', case_revision_id=comparison['rows'][0]['left_case_id'], digest_sha256=canonical_sha256(comparison), status='confirmatory')), 1)
        with self.assertRaises(PersistenceError):
            get_paired_comparison(self.store, project_id=PROJECT_ID, comparison_id='paired-report', actor_id='unauthorized')
        judgment_id=next(row['before_judgment_id'] for row in comparison['rows'] if row['before_judgment_id'])
        with self.store._transaction() as connection:
            raw=bytes(connection.execute('SELECT canonical_json FROM principle_judgments WHERE project_id=? AND judgment_id=?',(PROJECT_ID,judgment_id)).fetchone()[0])
            connection.execute('UPDATE principle_judgments SET canonical_json=? WHERE project_id=? AND judgment_id=?',(b'{}',PROJECT_ID,judgment_id))
        with self.assertRaises(PersistenceError):
            get_paired_comparison(self.store,project_id=PROJECT_ID,comparison_id='paired-report',actor_id='author')
        with self.store._transaction() as connection:
            connection.execute('UPDATE principle_judgments SET canonical_json=? WHERE project_id=? AND judgment_id=?',(raw,PROJECT_ID,judgment_id))
        record_paired_deviation(self.store, project_id=PROJECT_ID, paired_protocol_id='paired', actor_id='author', deviation_id='paired-deviation', reason='ajuste posterior', expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            get_paired_comparison(self.store,project_id=PROJECT_ID,comparison_id='paired-report',actor_id='author')
        with self.assertRaises(PersistenceError):
            record_failure_followup(self.store,project_id=PROJECT_ID,followup_id='stale-followup',attribution_id='test-failure',attribution_digest=failure.digest_sha256,comparison_id='paired-report',comparison_digest=canonical_sha256(comparison),actor_id='author',observation='obsoleto',expected_revision=self.rev())
        exploratory=compare_paired_runs(self.store,project_id=PROJECT_ID,paired_protocol_id='paired',paired_protocol_digest=frozen.digest_sha256,comparison_id='paired-exploratory',actor_id='author',expected_revision=self.rev(),human_preference_refs=human_ref)
        self.assertEqual(exploratory['classification'], 'exploratory')
        self.assertEqual(exploratory['deviations'][0]['id'], 'paired-deviation')
        self.assertEqual(get_paired_comparison(self.store,project_id=PROJECT_ID,comparison_id='paired-exploratory',actor_id='author'),exploratory)
        record_consent(self.store, ConsentEvent(project_id=PROJECT_ID,event_id='withdraw-human',annotation_id='human-test',actor_pseudonym='author',timestamp_utc='2025-01-02T00:00:00Z',purposes=(),visibility='project',withdrawn=True), expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            get_paired_comparison(self.store, project_id=PROJECT_ID, comparison_id='paired-exploratory', actor_id='author')
        with self.assertRaises(PersistenceError):
            record_failure_followup(self.store,project_id=PROJECT_ID,followup_id='withdrawn-followup',attribution_id='test-failure',attribution_digest=failure.digest_sha256,comparison_id='paired-exploratory',comparison_digest=canonical_sha256(exploratory),actor_id='author',observation='sin consentimiento',expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            compare_paired_runs(self.store,project_id=PROJECT_ID,paired_protocol_id='paired',
                paired_protocol_digest=frozen.digest_sha256,comparison_id='paired-report',actor_id='author',expected_revision=self.rev())
