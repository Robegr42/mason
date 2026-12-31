import json
from mason.constitution.gcai.comparison import freeze_comparison, evaluate_comparison_once
from mason.constitution.icai.generation import generate as generate_icai
from mason.constitution.icai.experiment import freeze as freeze_icai
from mason.constitution.persistence import PersistenceError
from mason.constitution.providers.fake import FakeProvider, FakeReply
from tests.constitution.test_icai import Predictor
from tests.constitution.test_gcai import GCAIGenerationFixture
from tests.constitution.fixtures import PROJECT_ID


class GCAIComparisonTests(GCAIGenerationFixture):
    def prepare_comparison(self):
        manifest = self.setup_inputs()
        source = manifest['reasons'][0]['annotation_id']
        self.generate_one('contextual', source, 'gcai-context')
        self.generate_one('general', 'value-1', 'gcai-general')
        item = {'statement':'Ser claro', 'scope':'general', 'conditions':[], 'exceptions':[],
                'support_ids':[source], 'counterexample_ids':[], 'uncertainty':'incierto'}
        provider = FakeProvider(default_reply=FakeReply(text=json.dumps({'hypotheses':[item]})))
        hypotheses, _ = generate_icai(self.store, project_id=PROJECT_ID, dataset_id='dataset',
            manifest_digest=self.dataset.digest_sha256, actor_id='actor-1', run_id='icai-run', seed=1,
            max_examples=100, provider=provider)
        predictor, baseline = Predictor('A'), Predictor('abstain')
        freeze_icai(self.store, project_id=PROJECT_ID, dataset_id='dataset', manifest_digest=self.dataset.digest_sha256,
            actor_id='actor-1', experiment_id='icai-exp', hypotheses=hypotheses, predictor=predictor,
            baseline=baseline, max_selected=1, expected_revision=self.rev())
        protocol = freeze_comparison(self.store, project_id=PROJECT_ID, input_id='inputs', actor_id='actor-1',
            protocol_id='protocol', icai_experiment_id='icai-exp', generation_ids=('gcai-context','gcai-general'),
            predictor=predictor, baseline=baseline, expected_revision=self.rev())
        return protocol, predictor, baseline

    def test_one_shared_opening_and_metrics(self):
        protocol, predictor, baseline = self.prepare_comparison()
        self.assertEqual(protocol['comparison_type'], 'end_to_end')
        result = evaluate_comparison_once(self.store, project_id=PROJECT_ID, protocol_id='protocol', actor_id='actor-1',
            predictor=predictor, baseline=baseline, expected_revision=self.rev())
        self.assertEqual(set(result['metrics']), {'icai','contextual','general','baseline'})
        self.assertIsNone(result['fidelity'])
        with self.assertRaises(PersistenceError):
            evaluate_comparison_once(self.store, project_id=PROJECT_ID, protocol_id='protocol', actor_id='actor-1',
                predictor=predictor, baseline=baseline, expected_revision=self.rev())

    def test_materialization_records_exact_links_and_revocation_blocks(self):
        from mason.constitution.gcai.candidates import candidates_for, materialize, get_candidate_link
        from mason.constitution.gcai.permissions import record_permission
        protocol, predictor, baseline = self.prepare_comparison()
        candidates = candidates_for(protocol)
        state = self.store.get_state(PROJECT_ID)
        materialize(self.store, project_id=PROJECT_ID, protocol_id='protocol', expected_digest=state.digest_sha256)
        self.assertEqual(len(candidates), 2)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM gcai_candidate_links').fetchone()[0], 2)
        self.assertEqual({c.origin.kind.value for c in candidates}, {'feedback', 'value_induction'})
        self.assertTrue(all(self.store.get_candidate(PROJECT_ID, c.candidate_id) == c for c in candidates))
        link = get_candidate_link(self.store, project_id=PROJECT_ID, candidate_id=candidates[1].candidate_id, actor_id='actor-1')
        self.assertEqual(link['channel'], candidates[1].origin.kind.value == 'value_induction' and 'general' or 'contextual')
        with self.assertRaises(PersistenceError):
            get_candidate_link(self.store, project_id=PROJECT_ID, candidate_id=candidates[1].candidate_id, actor_id='other')
        record_permission(self.store, self.permission('withdraw', purposes=(), revoked=True), expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            materialize(self.store, project_id=PROJECT_ID, protocol_id='protocol', expected_digest=self.store.get_state(PROJECT_ID).digest_sha256)
        with self.assertRaises(PersistenceError):
            get_candidate_link(self.store, project_id=PROJECT_ID, candidate_id=candidates[1].candidate_id, actor_id='actor-1')

    def test_test_exposure_after_freeze_is_exploratory(self):
        from mason.constitution.icai.experiment import evaluate_test_once
        protocol, predictor, baseline = self.prepare_comparison()
        evaluate_test_once(self.store, project_id=PROJECT_ID, experiment_id='icai-exp', actor_id='actor-1',
                           predictor=predictor, baseline=baseline, expected_revision=self.rev())
        result = evaluate_comparison_once(self.store, project_id=PROJECT_ID, protocol_id='protocol', actor_id='actor-1',
                                          predictor=predictor, baseline=baseline, expected_revision=self.rev())
        self.assertEqual(result['comparison_type'], 'exploratory')

    def test_revocation_after_freeze_consumes_opening(self):
        from mason.constitution.gcai.permissions import record_permission
        protocol, predictor, baseline = self.prepare_comparison()
        record_permission(self.store, self.permission('withdraw', purposes=(), revoked=True), expected_revision=self.rev())
        for _ in range(2):
            with self.assertRaises(PersistenceError):
                evaluate_comparison_once(self.store, project_id=PROJECT_ID, protocol_id='protocol', actor_id='actor-1',
                                         predictor=predictor, baseline=baseline, expected_revision=self.rev())
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM gcai_test_openings').fetchone()[0], 1)
