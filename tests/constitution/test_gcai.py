import json
from mason.contracts.canonical import canonical_sha256
from mason.constitution.gcai.generation import generate
from mason.constitution.gcai.inputs import freeze_inputs
from mason.constitution.gcai.permissions import record_permission
from mason.constitution.providers.fake import FakeProvider, FakeReply
from mason.constitution.providers.errors import ProviderError
from tests.constitution.test_gcai_consent import GCAIConsentFixture
from tests.constitution.fixtures import PROJECT_ID


class GCAIGenerationFixture(GCAIConsentFixture):
    def setup_inputs(self):
        record_permission(self.store, self.permission('grant'), expected_revision=self.rev())
        seed = next(str(i) for i in range(100) if int(canonical_sha256({'seed':str(i),'statement_id':'value-1'}),16) % 3 == 0)
        return freeze_inputs(self.store, project_id=PROJECT_ID, dataset_id='dataset', manifest_digest=self.dataset.digest_sha256,
            actor_id='actor-1', input_id='inputs', statement_ids=('value-1',), seed=seed, expected_revision=self.rev())

    def generate_one(self, channel, source_id, run_id):
        item = {'channel':channel, 'statement':'Proponer claridad', 'scope':'general', 'conditions':[],
                'exceptions':[], 'support_ids':[source_id], 'counterexample_ids':[],
                'uncertainty':'muestra limitada', 'editorial_attribution':'generated'}
        provider = FakeProvider(default_reply=FakeReply(text=json.dumps({'hypotheses':[item]})))
        hypotheses = generate(self.store, project_id=PROJECT_ID, input_id='inputs', actor_id='actor-1',
                              run_id=run_id, channel=channel, provider=provider, seed=7)
        return hypotheses, provider


class GCAIGenerationTests(GCAIGenerationFixture):
    def test_contextual_reason_exact_and_general_unpaired_value(self):
        manifest = self.setup_inputs()
        reason_id = manifest['reasons'][0]['annotation_id']
        contextual, provider = self.generate_one('contextual', reason_id, 'contextual-run')
        self.assertEqual(contextual[0].support[0][2], manifest['reasons'][0]['reason_sha256'])
        sent = ' '.join(message.content for message in provider.calls[0].messages)
        for identifier, _, _, split, _ in self.dataset.entries:
            if split == 'test':
                self.assertNotIn(identifier, sent)
        general, _ = self.generate_one('general', 'value-1', 'general-run')
        self.assertEqual(general[0].support[0][0], 'value-1')
        self.assertEqual(general[0].support[0][1], self.statement.digest_sha256)

    def test_unknown_or_test_reference_fails(self):
        self.setup_inputs()
        test_id = next(e[0] for e in self.dataset.entries if e[3] == 'test')
        with self.assertRaises(ProviderError):
            self.generate_one('contextual', test_id, 'invalid-run')
