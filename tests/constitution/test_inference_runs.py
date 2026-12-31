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

    def setup_run(self, split='dev', enable_failure=False):
        if enable_failure:
            with self.store._read_transaction() as connection:
                policy = self.store._gov_policy(connection, PROJECT_ID)
            policy = replace(policy, version='1.2', permissions=policy.permissions + (
                ('submit_evaluation', 'failure_attribution', ('contributor',)),
                ('approve', 'failure_attribution', ('reviewer',)),
                ('reject', 'failure_attribution', ('reviewer',)),
                ('submit_evaluation', 'case_alignment', ('contributor',)),
                ('approve', 'case_alignment', ('reviewer',)),
                ('reject', 'case_alignment', ('reviewer',)),))
            self.store.configure_governance(policy, actor_id='admin', event_id='policy-failures', expected_revision=self.rev())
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

    def test_web_dev_with_strict_fixture_counter(self):
        from mason.web.worker import invoke
        from pathlib import Path
        config, target, judge, _ = self.setup_run()
        path = Path(self.store._path)
        run = invoke({"operation": "service:inference.experiment.run_inference_evaluation",
                      "database": path.name, "root": str(path.parent), "params": {
                          "config": {"$inference_config": config.to_dict()}, "project_id": PROJECT_ID,
                          "target_model": {"$fake_target": {"reply": RESPONSE_TEXT}},
                          "judge_provider": {"$fake_provider": {"reply": canonical_json_text(judgment_payload())}},
                          "token_counter": {"$token_counter": "fixture"},
                      }})
        self.assertEqual(run.status, "completed", run.failures)
        self.assertEqual(self.store.get_eval_run(PROJECT_ID, run.run_id), run)

    def test_web_active_release_checks_actor(self):
        from mason.web.conversations import _instructions
        text, metadata = _instructions(self.store._path, PROJECT_ID, "author")
        self.assertEqual(metadata["digest"], self.release.digest_sha256)
        self.assertTrue(metadata["rules"])
        self.assertIn(metadata["rules"][0], text)
        from mason.chat_profiles import ChatProfile
        api = ChatProfile("test", "https://example.org/v1", "model", ())
        with self.assertRaisesRegex(ValueError, "autorización"):
            _instructions(self.store._path, PROJECT_ID, "author", api)
        api = replace(api, allowed_releases=(self.release.digest_sha256,))
        self.assertEqual(_instructions(self.store._path, PROJECT_ID, "author", api), (text, metadata))
        with self.assertRaises(ValueError):
            _instructions(self.store._path, PROJECT_ID, "other")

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

    def test_dev_tracking_verifies_lineage_and_authorization(self):
        from mason.constitution.evaluation.tracking import compare_dev_arms
        from mason.constitution.persistence import PersistenceError
        config, target, judge, counter = self.setup_run()
        run = run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target, judge_provider=judge, token_counter=counter)
        options = dict(project_id=PROJECT_ID, run_id=run.run_id, run_digest=run.digest_sha256,
                       before_arm='baseline', after_arm='full', actor_id='author')
        report = compare_dev_arms(self.store, **options)
        self.assertEqual(report['classification'], 'exploratory_dev')
        self.assertGreater(report['decided_pairs'], 0)
        with self.assertRaises(PersistenceError):
            compare_dev_arms(self.store, **{**options, 'run_digest':'f'*64})
        with self.assertRaises(PersistenceError):
            compare_dev_arms(self.store, **{**options, 'actor_id':'unauthorized'})
        reference = next(ref for ref in run.judgment_refs if ref['arm'] == 'baseline')
        original = self.store.get_principle_judgment
        judgment = original(PROJECT_ID, reference['judgment_id'])
        for field, value in (('split', 'test'), ('release_digest', 'f'*64),
                             ('dataset_digest', 'e'*64), ('case_revision_id', 'other'),
                             ('case_digest', 'd'*64)):
            class AlteredJudgment:
                def __getattr__(self, name):
                    return value if name == field else getattr(judgment, name)
            altered = AlteredJudgment()
            def get_judgment(project_id, identifier):
                return altered if identifier == judgment.judgment_id else original(project_id, identifier)
            with self.subTest(field=field), patch.object(self.store, 'get_principle_judgment', side_effect=get_judgment):
                with self.assertRaises(PersistenceError):
                    compare_dev_arms(self.store, **options)

    def test_failure_hypothesis_requires_evidence_and_independent_review(self):
        from mason.constitution.evaluation.failures import FailureAttribution, register_failure, get_failure, list_failures
        from mason.constitution.evaluation.review import queue_artifact, review
        from mason.constitution.persistence import PersistenceError
        config, target, judge, counter = self.setup_run(enable_failure=True)
        run = run_inference_evaluation(self.store, PROJECT_ID, config, target_model=target, judge_provider=judge, token_counter=counter)
        ref = run.judgment_refs[0]
        item = FailureAttribution(project_id=PROJECT_ID, attribution_id='failure-1', author_id='author',
            run_id=run.run_id, run_digest=run.digest_sha256, judgment_id=ref['judgment_id'],
            judgment_digest=ref['digest_sha256'], category='judge', observation='Posible discrepancia observada',
            uncertainty='high', proposed_action='Revisar la rúbrica')
        with self.assertRaises(PersistenceError):
            register_failure(self.store, replace(item, judgment_digest='f'*64), expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            register_failure(self.store, replace(item, author_id='unauthorized'), expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            register_failure(self.store, item, expected_revision=self.rev() - 1)
        register_failure(self.store, item, expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            register_failure(self.store, item, expected_revision=self.rev())
        self.assertEqual(get_failure(self.store, project_id=PROJECT_ID, attribution_id='failure-1', actor_id='author'), item)
        queue_artifact(self.store, project_id=PROJECT_ID, artifact_id='failure-1', artifact_type='failure_attribution',
                       task_id='failure-task', actor_id='author', event_id='failure-queue', expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            self.store.transition_review_task(PROJECT_ID, 'failure-task', actor_id='author', event_id='self-claim',
                                              action='claim', reason='revisión', expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID, 'failure-task', actor_id='reviewer', event_id='failure-claim',
                                          action='claim', reason='revisión', expected_revision=self.rev())
        decision = review(self.store, project_id=PROJECT_ID, task_id='failure-task', actor_id='reviewer',
                          review_id='failure-review', decision='approve', reason='hipótesis revisada', expected_revision=self.rev())
        self.assertEqual(decision['target_digest'], item.digest_sha256)
        self.assertEqual(list_failures(self.store,project_id=PROJECT_ID,actor_id='author',run_id=run.run_id,review_status='approve'),((item,'approve'),))

    def test_alignment_rejects_same_release_and_test_split(self):
        from mason.constitution.evaluation.alignment import CaseAlignment, register_alignment
        from mason.constitution.persistence import PersistenceError
        self.setup_run(enable_failure=True)
        dev = [case for case in self.cases if self.entries[case.revision_id]['split'] == 'dev']
        test = next(case for case in self.cases if self.entries[case.revision_id]['split'] == 'test')
        def alignment(right):
            return CaseAlignment(project_id=PROJECT_ID, alignment_id='align-1', author_id='author',
                left_dataset_id='dataset', left_dataset_digest=self.dataset_digest,
                left_case_id=dev[0].revision_id, left_case_digest=dev[0].digest_sha256,
                left_rubric_digest=dev[0].rubric_digest, right_dataset_id='dataset', right_dataset_digest=self.dataset_digest,
                right_case_id=right.revision_id, right_case_digest=right.digest_sha256,
                right_rubric_digest=right.rubric_digest, rationale='Criterios comparables')
        self.assertEqual(CaseAlignment.from_dict(alignment(dev[1]).to_dict()), alignment(dev[1]))
        with self.assertRaises(PersistenceError) as same_release:
            register_alignment(self.store, alignment(dev[1]), expected_revision=self.rev())
        self.assertEqual(same_release.exception.code, 'REFERENCE_MISMATCH')
        with self.assertRaises(PersistenceError) as test_split:
            register_alignment(self.store, alignment(test), expected_revision=self.rev())
        self.assertEqual(test_split.exception.code, 'SPLIT_ACCESS_DENIED')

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


class RelationPromptTests(unittest.TestCase):
    def test_only_relation_condition_changes_effective_prompt(self):
        entries = [
            dict(entry_id="e"+i, basis="approved_revision", revision_id="r"+i,
                 principle_id="p"+i, revision_digest_sha256=canonical_sha256(t),
                 content_type="behavioral_principle", modality="obligation",
                 language="es", text=t)
            for i, t in [("1", "Entrega resumen."), ("2", "Entrega detalles.")]]
        from mason.constitution.inference.budget import HeuristicTokenCounter
        def render(condition, kind="overrides"):
            snapshot = {"composition": {"sections": [{"entries": entries}]},
                        "relations": [dict(relation_id="rel", kind=kind, status="active",
                                           from_revision_id="r2", to_revision_id="r1",
                                           condition=condition)]}
            return compile_prompt(
                snapshot, project_id="demo", release_id="r", release_version="1.0",
                release_digest=canonical_sha256(snapshot), arm="full",
                policy=PromptSelectionPolicy(policy_id="pol", version="1.0", profile="general"),
                counter=HeuristicTokenCounter(),
                budget=ContextBudget(max_total_tokens=4096, reserved_output_tokens=256, strict=False),
                case_turns=(("user", "Informe"),))
        a, b = render("permiso escrito"), render("permiso verbal")
        self.assertNotEqual(a.messages, b.messages)
        self.assertIn("r2 prevalece sobre r1", a.messages[0].content)
        self.assertIn("permiso escrito", a.messages[0].content)
        self.assertIn("r2 es excepción de r1", render("solo hoy", "exception_to").messages[0].content)
        with self.assertRaises(InferenceError):
            render("sin resolver", "conflicts_with")
