from dataclasses import replace
from pathlib import Path
from mason.constitution.active_learning.deliberation import deliberate_preferences
from mason.constitution.persistence import SQLiteStore, PersistenceError
from mason.constitution.preferences.service import register_batch
from mason.constitution.preferences.splits import create_dataset
from tests.constitution.test_active_learning_queue import ActivePreferenceFixture
from tests.constitution.fixtures import PROJECT_ID, make_project
from tests.constitution.test_preferences import pair, annotation


class DeliberationTests(ActivePreferenceFixture):
    def test_opt_in_and_origin_counts_do_not_create_authority(self):
        store=SQLiteStore(Path(self.temp.name)/'deliberation.db'); self.addCleanup(store.close)
        store.create_project(make_project())
        pairs=tuple(pair(i) for i in range(21,25))
        votes=[]
        for i,p in enumerate(pairs,21):
            votes.append(replace(annotation(p,i),annotation_id=f'human-{i}',choice='abstain',reason='duda'))
            votes.append(replace(annotation(p,i),annotation_id=f'fixture-{i}',origin='synthetic_fixture',reason='fixture'))
        register_batch(store,PROJECT_ID,pairs,tuple(votes),expected_revision=1)
        ds=create_dataset(store,PROJECT_ID,'dataset',seed='seed',actor_id='actor-1',expected_revision=store.get_state(PROJECT_ID).revision)
        train_id=next(x[0] for x in ds.entries if x[3]=='train' and x[0].startswith('human-'))
        target=next(v.pair_id for v in votes if v.annotation_id==train_id)
        args=dict(project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=ds.digest_sha256,split='train',pair_id=target,actor_id='actor-1')
        with self.assertRaises(PersistenceError): deliberate_preferences(store,**args)
        result=deliberate_preferences(store,**args,enabled=True,include_details=True)
        self.assertEqual(result['human_total'],1)
        self.assertEqual(result['by_origin']['synthetic_fixture'],1)
        self.assertEqual(result['abstentions'],1)
        self.assertIsNone(result['binary_agreement'])
        self.assertFalse(result['normative_authority'])
        self.assertEqual(next(x['reason'] for x in result['annotations'] if x['origin']=='human'),'duda')
        with self.assertRaises(ValueError): deliberate_preferences(store,**{**args,'split':'test'},enabled=True)
