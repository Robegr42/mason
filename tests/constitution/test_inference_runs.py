"""Offline checks for prompt compilation and inference evaluation."""
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

from mason.contracts.canonical import canonical_sha256, canonical_json_text
from mason.constitution.evaluation.protocol import freeze_protocol
from mason.constitution.inference.budget import CallableTokenCounter, TokenCounterIdentity, ContextBudget, InferenceBudget
from mason.constitution.inference.compiler import compile_prompt
from mason.constitution.inference.errors import InferenceError
from mason.constitution.inference.experiment import inference_setup_digest, run_inference_evaluation
from mason.constitution.inference.models import InferenceConfig, PromptSelectionPolicy
from mason.constitution.inference.ports import FakeTargetModel, FakeTargetReply
from mason.constitution.providers import FakeProvider
from tests.constitution.fixtures import PROJECT_ID
from tests.constitution.test_judges import JudgeFixture, fake_reply, judgment_payload, RESPONSE_TEXT


class InferenceTests(JudgeFixture):
    def test_import_in_fresh_process(self):
        result = subprocess.run([sys.executable, '-c', 'import mason.constitution.inference.compiler'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def setup_run(self, split='dev'):
        self.prepare()
        target = FakeTargetModel(default_reply=FakeTargetReply(text=RESPONSE_TEXT))
        judge = FakeProvider(default_reply=fake_reply(judgment_payload()))
        counter = CallableTokenCounter(identity=TokenCounterIdentity(counter_id='fake-counter', counter_revision='1', kind='exact', tokenizer_id='fake-tokenizer', tokenizer_revision='1', chat_template_sha256='a'*64, model_id=target.descriptor.model_id, model_revision=target.descriptor.model_revision), counter=lambda messages: sum(len(m.content.encode('utf-8')) + 16 for m in messages) + 4)
        policy = PromptSelectionPolicy(policy_id='policy', version='1.0', profile='general')
        context = ContextBudget(max_total_tokens=12000, reserved_output_tokens=500)
        budget = InferenceBudget(max_calls=100, max_input_tokens=1000000, max_output_tokens=100000,
                                 target_output_reservation_tokens=500, judgment_output_reservation_tokens=500)
        arms = ('baseline', 'full', 'retrieved')
        sources = {arm: 'fixture' for arm in arms}
        versions = {'model': 'fake', 'judge': 'fake'}
        versions['inference_setup_sha256'] = inference_setup_digest(
            target_model=target.descriptor, judge_provider_id=judge.descriptor.provider_id,
            judge_model_id=judge.descriptor.model_id, judge_model_revision=judge.descriptor.model_revision,
            settings={}, context_budget=context, run_budget=budget, policy=policy, token_counter=counter)
        seeds = {'target': 7, 'judge': 8}
        proto_budget = {'max_calls':100, 'max_input_tokens':1000000, 'max_output_tokens':100000}
        protocol = freeze_protocol(self.store, project_id=PROJECT_ID, protocol_id='protocol', dataset_id='dataset',
            dataset_digest=self.dataset_digest, actor_id='author', hypothesis='fixture', population='synthetic',
            arms=arms, arm_sources=sources, versions=versions, seeds=seeds, budget=proto_budget,
            metrics=('coverage',), tie_rule='tie', abstention_rule='abstain', advance_criterion='review',
            design='controlled', expected_revision=self.rev())
        config = InferenceConfig(project_id=PROJECT_ID, protocol_id='protocol', protocol_digest=canonical_sha256(protocol),
            release_id='release', release_digest=self.release.digest_sha256, dataset_id='dataset', dataset_digest=self.dataset_digest,
            split=split, actor_id='author', judge_id='judge', arms=arms, arm_sources=sources, versions=versions,
            seeds=seeds, protocol_budget=proto_budget, metrics=('coverage',), settings={}, context_budget=context,
            run_budget=budget, policy=policy, target_model=target.descriptor, judge_provider_id=judge.descriptor.provider_id,
            judge_model_id=judge.descriptor.model_id, judge_model_revision=judge.descriptor.model_revision)
        return config, target, judge, counter

    def test_dev_arms_share_inputs_and_persist(self):
        config, target, judge, counter = self.setup_run()
        run = run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target, judge_provider=judge, token_counter=counter)
        self.assertEqual(run.status, 'completed', str(run.failures))
        self.assertEqual({c.seed for c in target.calls}, {7})
        self.assertEqual(len(target.calls), 3 * len([e for e in self.dataset['entries'] if e['split']=='dev']))
        self.assertEqual(self.store.get_eval_run(PROJECT_ID, run.run_id), run)
        root = self.store.get_run(PROJECT_ID, run.run_id)
        self.assertEqual(root.status.value, 'completed')
        self.assertEqual(root.outputs[0].digest_sha256, run.digest_sha256)
        self.assertEqual(self.store._ensure_open().execute('select count(*) from evaluation_test_openings').fetchone()[0], 0)

    def test_budget_rejects_without_truncation(self):
        config, _, _, counter = self.setup_run()
        with self.assertRaises(InferenceError):
            compile_prompt(self.release.snapshot, project_id=PROJECT_ID, release_id='release', release_version=self.release.version,
                release_digest=self.release.digest_sha256, arm='full', policy=config.policy, counter=counter,
                budget=ContextBudget(max_total_tokens=30, reserved_output_tokens=10), case_turns=(('user','solicitud'),))

    def test_test_split_bound_once_to_same_run(self):
        config, target, judge, counter = self.setup_run(split='test')
        run = run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target, judge_provider=judge, token_counter=counter)
        self.assertEqual(run.status, 'completed', str(run.failures))
        count = target.call_count
        resumed = run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target, judge_provider=judge, token_counter=counter)
        self.assertEqual(resumed, run)
        self.assertEqual(target.call_count, count)
        self.assertEqual(self.store._ensure_open().execute('select count(*) from evaluation_test_openings').fetchone()[0], 1)

    def test_interrupted_test_read_keeps_binding_and_refuses_reexecution(self):
        config, target, judge, counter = self.setup_run(split='test')
        with patch('mason.constitution.evaluation.protocol._read_validated', side_effect=RuntimeError('interruption')):
            with self.assertRaises(RuntimeError):
                run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target, judge_provider=judge, token_counter=counter)
        self.assertEqual(self.store._ensure_open().execute('select count(*) from evaluation_test_openings').fetchone()[0], 1)
        self.assertEqual(self.store._ensure_open().execute('select count(*) from inference_test_bindings').fetchone()[0], 1)
        with self.assertRaises(InferenceError):
            run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target, judge_provider=judge, token_counter=counter)
        self.assertEqual(target.call_count, 0)

    def test_binding_failure_rolls_back_test_opening(self):
        config, target, judge, counter = self.setup_run(split='test')
        original = self.store._insert_inference_record
        def interrupted(connection, prepared):
            if prepared[0] == 'inference_test_bindings':
                raise RuntimeError('binding failed')
            return original(connection, prepared)
        with patch.object(self.store, '_insert_inference_record', side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target, judge_provider=judge, token_counter=counter)
        self.assertEqual(self.store._ensure_open().execute('select count(*) from evaluation_test_openings').fetchone()[0], 0)
        self.assertEqual(self.store._ensure_open().execute('select count(*) from inference_test_bindings').fetchone()[0], 0)
        self.assertEqual(target.call_count, 0)

    def test_changed_test_settings_rejected_before_opening(self):
        config, target, judge, counter = self.setup_run(split='test')
        changed = replace(config, settings={'temperature': 0.5})
        with self.assertRaises(InferenceError):
            run_inference_evaluation(self.store, PROJECT_ID, changed, target_model=target, judge_provider=judge, token_counter=counter)
        self.assertEqual(target.call_count, 0)
        self.assertEqual(self.store._ensure_open().execute('select count(*) from evaluation_test_openings').fetchone()[0], 0)

    def test_reflection_preserves_initial_and_revised_answers(self):
        config, _, _, counter = self.setup_run()
        config = replace(config, run_budget=replace(config.run_budget, reflect_max_rounds=1))
        critique = canonical_json_text({'status':'revise', 'issues':[{'principle_id':self.entry['principle_id'], 'issue':'Explicar el límite'}], 'rationale':'Existe un fallo'})
        revision = canonical_json_text({'revised_response':RESPONSE_TEXT + ' Se añadió una aclaración.', 'change_summary':'Aclara el límite'})
        script = [reply for _ in range(20) for reply in (FakeTargetReply(text=RESPONSE_TEXT), FakeTargetReply(text=critique), FakeTargetReply(text=revision))]
        target = FakeTargetModel(script=script)
        fail = fake_reply(judgment_payload(label='fail', severity='high'))
        passed = fake_reply(judgment_payload())
        judge = FakeProvider(script=[reply for _ in range(20) for reply in (fail, passed)])
        run = run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target, judge_provider=judge, token_counter=counter)
        self.assertEqual(run.status, 'completed', str(run.failures))
        steps = self.store.list_reflect_steps(PROJECT_ID, eval_run_id=run.run_id)
        self.assertEqual({step.stage for step in steps}, {'critique', 'revision'})
        calls = self.store.list_target_calls(PROJECT_ID, eval_run_id=run.run_id)
        self.assertTrue(any(call.stage == 'initial' and call.response_text == RESPONSE_TEXT for call in calls))
        self.assertTrue(any(call.stage == 'revision' and 'aclaración' in call.response_text for call in calls))

class BudgetSafetyTests(unittest.TestCase):
    def test_byte_estimate_cannot_claim_a_strict_bound(self):
        from mason.constitution.inference.budget import ByteUpperBoundTokenCounter
        counter = ByteUpperBoundTokenCounter(chat_template_sha256='a' * 64)
        self.assertFalse(counter.identity.strict_capable)

    def test_reflect_parsers_require_strict_json_and_valid_fields(self):
        from mason.constitution.inference.reflect import parse_critique_output, parse_revision_output
        self.assertEqual(parse_revision_output('{"revised_response":"respuesta", "change_summary":"cambio"}')['revised_response'], 'respuesta')
        with self.assertRaises(InferenceError):
            parse_critique_output('{"status":"revise","issues":[],"rationale":"sin evidencia"}')

    def test_local_target_loads_lazily_and_propagates_settings(self):
        import tempfile
        from mason.constitution.inference.ports import LocalTransformersTargetModel, TargetMessage
        from mason.constitution.providers import ProviderResponse, ProviderUsage
        loaded, calls = [], []
        class Runtime:
            def generate_target(self, messages, settings):
                calls.append((messages, settings))
                return ProviderResponse(text='respuesta local', usage=ProviderUsage(calls=1, input_tokens=2, output_tokens=1))
        def loader(provider, model_path, tokenizer_path):
            loaded.append((model_path, tokenizer_path))
            return Runtime()
        with tempfile.TemporaryDirectory() as directory:
            target = LocalTransformersTargetModel(model_path=directory, loader=loader)
            self.assertEqual(loaded, [])
            response = target.generate((TargetMessage(role='user', content='hola'),), seed=7, settings={}, max_output_tokens=12)
            self.assertEqual(response.text, 'respuesta local')
            self.assertEqual(calls[0][1]['max_new_tokens'], 12)
            self.assertEqual(calls[0][1]['seed'], 7)
            self.assertEqual(len(loaded), 1)

    def test_retrieval_keeps_mandatory_exception_closure(self):
        from mason.constitution.inference.selection import select_prompt_revisions
        def entry(name, kind):
            return {'entry_id':'entry-'+name, 'basis':'approved_revision', 'revision_id':'rev-'+name,
                    'principle_id':'principle-'+name, 'revision_digest_sha256':'a'*64,
                    'content_type':kind, 'modality':'must', 'language':'es', 'text':'regla '+name,
                    'scope':None, 'conditions':[], 'exceptions':[]}
        snapshot = {'composition': {'sections': [{'entries':[entry('hard','hard_constraint'), entry('exception','behavioral_principle'), entry('optional','behavioral_principle')]}]},
                    'relations':[{'relation_id':'relation-exception', 'kind':'exception_to', 'status':'active',
                                  'from_revision_id':'rev-hard', 'to_revision_id':'rev-exception'}]}
        policy = PromptSelectionPolicy(policy_id='policy', version='1.0', profile='general', max_optional_revisions=0)
        selected = select_prompt_revisions(snapshot, policy, arm='retrieved')
        self.assertEqual([item.revision_id for item in selected.selected], ['rev-hard','rev-exception'])
        self.assertTrue(selected.selected[1].closure_required)
        self.assertEqual(selected.omitted[0].revision_id, 'rev-optional')
