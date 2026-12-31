import json
import tempfile
import unittest
from pathlib import Path

from mason.constitution.icai.generation import generate
from mason.constitution.persistence import SQLiteStore
from mason.constitution.preferences.service import register_batch
from mason.constitution.preferences.splits import create_dataset
from mason.constitution.providers.fake import FakeProvider, FakeReply
from tests.constitution.fixtures import PROJECT_ID, make_project
from tests.constitution.test_preferences import pair, annotation


class ICAIGenerationFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = SQLiteStore(Path(self.temp.name) / 'icai.sqlite')
        self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        self.pairs = tuple(pair(i) for i in range(1, 7))
        self.votes = tuple(annotation(p, i) for i, p in enumerate(self.pairs, 1))
        register_batch(self.store, PROJECT_ID, self.pairs, self.votes, expected_revision=1)
        self.manifest = create_dataset(self.store, PROJECT_ID, 'dataset', seed='s', actor_id='actor-1',
                                       expected_revision=self.store.get_state(PROJECT_ID).revision)

    def invoke(self, support, run_id):
        item = {'statement': 'Ser claro', 'scope': 'general', 'conditions': [], 'exceptions': [],
                'support_ids': [support], 'counterexample_ids': [], 'uncertainty': 'muestra pequeña'}
        provider = FakeProvider(default_reply=FakeReply(text=json.dumps({'hypotheses': [item]})))
        result = generate(self.store, project_id=PROJECT_ID, dataset_id='dataset',
                          manifest_digest=self.manifest.digest_sha256, actor_id='actor-1',
                          run_id=run_id, seed=1, max_examples=100, provider=provider)
        return result, provider


class ICAIGenerationTests(ICAIGenerationFixture):
    def test_only_train_sent_to_provider(self):
        train = next(e[0] for e in self.manifest.entries if e[3] == 'train')
        (hypotheses, _), provider = self.invoke(train, 'run-train')
        self.assertEqual(hypotheses[0].support_ids, (train,))
        sent = ' '.join(message.content for message in provider.calls[0].messages)
        for identifier, _, _, split, _ in self.manifest.entries:
            if split == 'test':
                self.assertNotIn(identifier, sent)
                index = int(identifier.rsplit('-', 1)[1])
                self.assertNotIn(f'Pregunta {index}', sent)

    def test_test_reference_is_rejected(self):
        identifier = next(e[0] for e in self.manifest.entries if e[3] == 'test')
        from mason.constitution.providers.errors import ProviderError
        from mason.constitution.persistence.runs import RunStatus
        with self.assertRaises(ProviderError):
            self.invoke(identifier, 'run-invalid')
        self.assertEqual(self.store.get_run(PROJECT_ID, 'run-invalid').status, RunStatus.FAILED)


class Predictor:
    def __init__(self, choice):
        self.choice = choice
        self.identity = {'kind': 'fixture', 'choice': choice, 'version': '1'}

    def predict(self, **kwargs):
        from mason.constitution.icai.metrics import Prediction
        return Prediction(self.choice)


class ICAIExperimentTests(ICAIGenerationFixture):
    def test_frozen_test_is_consumed_once_and_survives_reopen(self):
        from mason.constitution.icai.experiment import freeze, evaluate_test_once, get_experiment, get_result
        from mason.constitution.persistence import PersistenceError
        train = next(e[0] for e in self.manifest.entries if e[3] == 'train')
        (hypotheses, _), _ = self.invoke(train, 'run-freeze')
        predictor, baseline = Predictor('A'), Predictor('abstain')
        state = self.store.get_state(PROJECT_ID)
        frozen = freeze(self.store, project_id=PROJECT_ID, dataset_id='dataset',
            manifest_digest=self.manifest.digest_sha256, actor_id='actor-1', experiment_id='exp-1',
            hypotheses=hypotheses, predictor=predictor, baseline=baseline, max_selected=1,
            expected_revision=state.revision, expected_digest=state.digest_sha256)
        self.assertEqual(frozen['selected_ids'], [hypotheses[0].hypothesis_id])
        state = self.store.get_state(PROJECT_ID)
        result = evaluate_test_once(self.store, project_id=PROJECT_ID, experiment_id='exp-1',
            actor_id='actor-1', predictor=predictor, baseline=baseline, expected_revision=state.revision)
        self.assertGreater(result['selection_metrics']['overall']['binary'], 0)
        self.store.close()
        self.store = SQLiteStore(Path(self.temp.name) / 'icai.sqlite')
        self.addCleanup(self.store.close)
        self.assertEqual(get_experiment(self.store, PROJECT_ID, 'exp-1'), frozen)
        self.assertEqual(get_result(self.store, PROJECT_ID, 'exp-1'), result)
        state = self.store.get_state(PROJECT_ID)
        with self.assertRaises(PersistenceError):
            evaluate_test_once(self.store, project_id=PROJECT_ID, experiment_id='exp-1',
                actor_id='actor-1', predictor=predictor, baseline=baseline, expected_revision=state.revision)

    def test_test_failure_still_consumes_opening(self):
        from mason.constitution.icai.experiment import freeze, evaluate_test_once
        from mason.constitution.persistence import PersistenceError
        from mason.constitution.preferences.models import ConsentEvent
        from mason.constitution.preferences.service import record_consent
        train = next(e[0] for e in self.manifest.entries if e[3] == 'train')
        (hypotheses, _), _ = self.invoke(train, 'run-revoked')
        predictor, baseline = Predictor('A'), Predictor('abstain')
        freeze(self.store, project_id=PROJECT_ID, dataset_id='dataset', manifest_digest=self.manifest.digest_sha256,
            actor_id='actor-1', experiment_id='exp-revoked', hypotheses=hypotheses, predictor=predictor,
            baseline=baseline, max_selected=1, expected_revision=self.store.get_state(PROJECT_ID).revision)
        vote = self.votes[0]
        event = ConsentEvent(project_id=PROJECT_ID, event_id='withdraw', annotation_id=vote.annotation_id,
            actor_pseudonym=vote.actor_pseudonym, timestamp_utc='2026-12-25T02:00:00Z',
            purposes=(), visibility='private', withdrawn=True)
        record_consent(self.store, event, expected_revision=self.store.get_state(PROJECT_ID).revision)
        for _ in range(2):
            with self.assertRaises(PersistenceError):
                evaluate_test_once(self.store, project_id=PROJECT_ID, experiment_id='exp-revoked', actor_id='actor-1',
                    predictor=predictor, baseline=baseline, expected_revision=self.store.get_state(PROJECT_ID).revision)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM icai_test_openings').fetchone()[0], 1)

    def test_only_selected_train_feedback_can_materialize(self):
        from dataclasses import replace
        from mason.constitution.icai.experiment import freeze, materialize, proposed_candidates
        from mason.constitution.persistence import PersistenceError
        from mason.constitution.persistence.ports import EntityBatch
        train = next(e[0] for e in self.manifest.entries if e[3] == 'train')
        test = next(e[0] for e in self.manifest.entries if e[3] == 'test')
        (hypotheses, _), _ = self.invoke(train, 'run-candidate')
        predictor, baseline = Predictor('A'), Predictor('abstain')
        frozen = freeze(self.store, project_id=PROJECT_ID, dataset_id='dataset', manifest_digest=self.manifest.digest_sha256,
            actor_id='actor-1', experiment_id='exp-candidate', hypotheses=hypotheses, predictor=predictor,
            baseline=baseline, max_selected=1, expected_revision=self.store.get_state(PROJECT_ID).revision)
        candidate = proposed_candidates(frozen)[0]
        tampered = replace(candidate, origin=replace(candidate.origin, feedback_ids=(test,)))
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID, EntityBatch(candidates=(tampered,)),
                              expected_digest=self.store.get_state(PROJECT_ID).digest_sha256)
        old_digest = self.store.get_state(PROJECT_ID).digest_sha256
        materialize(self.store, project_id=PROJECT_ID, experiment_id='exp-candidate', expected_digest=old_digest)
        found = self.store.get_candidate(PROJECT_ID, candidate.candidate_id)
        self.assertEqual(found, candidate)
        with self.assertRaises(PersistenceError):
            materialize(self.store, project_id=PROJECT_ID, experiment_id='exp-candidate', expected_digest=old_digest)

    def test_stale_cas_cannot_freeze_and_run_records_failure(self):
        from mason.constitution.icai.experiment import freeze
        from mason.constitution.persistence import PersistenceError
        from mason.constitution.persistence.runs import RunStatus
        from mason.contracts.canonical import canonical_sha256
        train = next(e[0] for e in self.manifest.entries if e[3] == 'train')
        (hypotheses, _), _ = self.invoke(train, 'run-stale')
        with self.assertRaises(PersistenceError):
            freeze(self.store, project_id=PROJECT_ID, dataset_id='dataset', manifest_digest=self.manifest.digest_sha256,
                actor_id='actor-1', experiment_id='exp-stale', hypotheses=hypotheses, predictor=Predictor('A'),
                baseline=Predictor('abstain'), max_selected=1, expected_revision=1)
        experiment_run = 'icai-' + canonical_sha256({'project_id': PROJECT_ID, 'experiment_id': 'exp-stale'})
        self.assertEqual(self.store.get_run(PROJECT_ID, experiment_run).status, RunStatus.FAILED)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM icai_experiments').fetchone()[0], 0)

    def test_selection_never_sends_test_to_predictor(self):
        from mason.constitution.icai.experiment import freeze
        class Spy(Predictor):
            def __init__(self, choice):
                super().__init__(choice)
                self.seen = []
            def predict(self, **kwargs):
                self.seen.append(kwargs)
                return super().predict(**kwargs)
        train = next(e[0] for e in self.manifest.entries if e[3] == 'train')
        test_ids = {e[0] for e in self.manifest.entries if e[3] == 'test'}
        test_prompts = {p.prompt for p, a in zip(self.pairs, self.votes) if a.annotation_id in test_ids}
        (hypotheses, _), _ = self.invoke(train, 'run-spy')
        predictor, baseline = Spy('A'), Spy('abstain')
        freeze(self.store, project_id=PROJECT_ID, dataset_id='dataset', manifest_digest=self.manifest.digest_sha256,
            actor_id='actor-1', experiment_id='exp-spy', hypotheses=hypotheses, predictor=predictor,
            baseline=baseline, max_selected=1, expected_revision=self.store.get_state(PROJECT_ID).revision)
        for call in predictor.seen + baseline.seen:
            self.assertNotIn(call['prompt'], test_prompts)
            self.assertNotIn('origin', call)
            self.assertNotIn('choice', call)

    def test_invalid_provider_output_fails_without_generation_artifact(self):
        from mason.constitution.persistence.runs import RunStatus
        from mason.constitution.providers.errors import ProviderError
        provider = FakeProvider(default_reply=FakeReply(text='not json'))
        with self.assertRaises(ProviderError):
            generate(self.store, project_id=PROJECT_ID, dataset_id='dataset',
                manifest_digest=self.manifest.digest_sha256, actor_id='actor-1',
                run_id='run-bad-provider', seed=1, max_examples=100, provider=provider)
        self.assertEqual(self.store.get_run(PROJECT_ID, 'run-bad-provider').status, RunStatus.FAILED)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM icai_generations').fetchone()[0], 0)
