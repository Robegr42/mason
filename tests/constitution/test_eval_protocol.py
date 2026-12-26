from mason.contracts.canonical import canonical_sha256
from mason.constitution.evaluation.protocol import freeze_protocol, open_test_once, record_deviation
from mason.constitution.persistence import PersistenceError
from tests.constitution.fixtures import PROJECT_ID
import tests.constitution.test_eval_splits as fixtures


class EvalProtocolFixture(fixtures.EvalSplitFixture):
    def freeze(self,dataset,identifier='protocol'):
        return freeze_protocol(self.store,project_id=PROJECT_ID,protocol_id=identifier,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
            actor_id='author',hypothesis='Se mantiene el criterio',population='casos sintéticos',arms=('baseline','candidate'),arm_sources={'baseline':'fixture','candidate':'fixture'},
            versions={'model':'fake','judge':'not-run','template':'1.0'},seeds={'selection':1},budget={'cases':10},
            metrics=('coverage',),tie_rule='empate explícito',abstention_rule='abstención explícita',
            advance_criterion='revisión humana',design='controlled',expected_revision=self.rev())

class EvalProtocolTests(EvalProtocolFixture):
    def test_test_requires_protocol_and_cannot_be_reused(self):
        _,dataset=self.create()
        protocol=self.freeze(dataset)
        self.assertEqual(protocol['dataset_digest'],canonical_sha256(dataset))
        with self.assertRaises(PersistenceError):
            open_test_once(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                protocol_id='missing',actor_id='author',expected_revision=self.rev())
        test=open_test_once(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                            protocol_id='protocol',actor_id='author',expected_revision=self.rev())
        self.assertEqual(len(test),1)
        other=self.freeze(dataset,'protocol-2')
        with self.assertRaises(PersistenceError):
            open_test_once(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                           protocol_id='protocol-2',actor_id='author',expected_revision=self.rev())

    def test_deviation_blocks_confirmatory_opening(self):
        _,dataset=self.create(); self.freeze(dataset)
        record_deviation(self.store,project_id=PROJECT_ID,protocol_id='protocol',actor_id='author',
                         deviation_id='deviation',reason='cambió la configuración',expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            open_test_once(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                           protocol_id='protocol',actor_id='author',expected_revision=self.rev())

    def test_related_preference_test_exposure_blocks_confirmation(self):
        import json
        from dataclasses import replace
        from mason.constitution.icai.generation import generate as generate_icai
        from mason.constitution.icai.experiment import freeze as freeze_icai, evaluate_test_once
        from mason.constitution.preferences.service import register_batch
        from mason.constitution.preferences.splits import create_dataset as create_preferences
        from mason.constitution.providers.fake import FakeProvider, FakeReply
        from tests.constitution.test_preferences import pair, annotation
        from tests.constitution.test_icai import Predictor
        cases,dataset=self.create(); self.freeze(dataset)
        test_entry=next(entry for entry in dataset['entries'] if entry['split']=='test')
        test_case=next(case for case in cases if case.revision_id==test_entry['revision_id'])
        pairs=tuple(replace(pair(i),family_id=test_case.family_id if i==51 else f'family-extra-{i}',
                            prompt=f'Preferencia sintética independiente número {i}') for i in range(51,57))
        votes=tuple(annotation(p,i,visibility='project') for i,p in enumerate(pairs,51))
        register_batch(self.store,PROJECT_ID,pairs,votes,expected_revision=self.rev())
        pref=create_preferences(self.store,PROJECT_ID,'pref',seed='s',actor_id='actor-1',expected_revision=self.rev())
        self.assertEqual(next(entry[3] for entry in pref.entries if entry[0]=='annotation-51'),'test')
        train_id=next(entry[0] for entry in pref.entries if entry[3]=='train')
        item={'statement':'Ser claro','scope':'general','conditions':[],'exceptions':[],
              'support_ids':[train_id],'counterexample_ids':[],'uncertainty':'pequeña muestra'}
        provider=FakeProvider(default_reply=FakeReply(text=json.dumps({'hypotheses':[item]})))
        hypotheses,_=generate_icai(self.store,project_id=PROJECT_ID,dataset_id='pref',manifest_digest=pref.digest_sha256,
            actor_id='actor-1',run_id='icai-exposure',seed=1,max_examples=100,provider=provider)
        predictor,baseline=Predictor('A'),Predictor('abstain')
        freeze_icai(self.store,project_id=PROJECT_ID,dataset_id='pref',manifest_digest=pref.digest_sha256,actor_id='actor-1',
            experiment_id='icai-exp',hypotheses=hypotheses,predictor=predictor,baseline=baseline,max_selected=1,expected_revision=self.rev())
        evaluate_test_once(self.store,project_id=PROJECT_ID,experiment_id='icai-exp',actor_id='actor-1',
                           predictor=predictor,baseline=baseline,expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            open_test_once(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                           protocol_id='protocol',actor_id='author',expected_revision=self.rev())

    def test_failed_test_read_consumes_opening(self):
        from dataclasses import replace
        from mason.constitution.evaluation.repository import register
        cases,dataset=self.create(); self.freeze(dataset)
        child=replace(cases[0],revision_id='withdrawn',parent_revision_id=cases[0].revision_id,
                      visibility='private',evaluation_consent=False)
        register(self.store,child,actor_id='author',expected_revision=self.rev())
        for _ in range(2):
            with self.assertRaises(PersistenceError):
                open_test_once(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                               protocol_id='protocol',actor_id='author',expected_revision=self.rev())
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM evaluation_test_openings').fetchone()[0],1)

    def test_exposed_test_can_be_demoted_only_with_new_independent_test(self):
        from dataclasses import replace
        from mason.constitution.evaluation.protocol import reclassify_test_group
        from mason.constitution.evaluation.repository import register
        from mason.constitution.evaluation.splits import create_dataset
        cases,dataset=self.create(); self.freeze(dataset)
        exposed=next(entry for entry in dataset['entries'] if entry['split']=='test')
        open_test_once(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                       protocol_id='protocol',actor_id='author',expected_revision=self.rev())
        reclassify_test_group(self.store,project_id=PROJECT_ID,protocol_id='protocol',revision_id=exposed['revision_id'],
            reclassification_id='reclass',actor_id='author',reason='regresión tras hallazgo',expected_revision=self.rev())
        fresh=replace(cases[0],case_id='fresh-case',revision_id='fresh-revision',parent_revision_id=None,
                      family_id='fresh-family',turns=(('user','Órbita autónoma descubre galáxias distantes.'),),
                      origin='synthetic_fixture',generator_run_id=None)
        register(self.store,fresh,actor_id='author',expected_revision=self.rev())
        self.approve(fresh.revision_id,'eval_case','fresh')
        revised=create_dataset(self.store,project_id=PROJECT_ID,dataset_id='new-dataset',actor_id='author',
            release_id='release',release_digest=self.release.digest_sha256,case_revision_ids=tuple(c.revision_id for c in cases)+(fresh.revision_id,),
            reclassification_ids=('reclass',),seed='new',expected_revision=self.rev())
        splits={entry['revision_id']:entry['split'] for entry in revised['entries']}
        self.assertEqual(splits[exposed['revision_id']],'dev')
        self.assertEqual(splits[fresh.revision_id],'test')
        freeze_protocol(self.store,project_id=PROJECT_ID,protocol_id='new-protocol',dataset_id='new-dataset',
            dataset_digest=canonical_sha256(revised),actor_id='author',hypothesis='Se mantiene el criterio',population='sintética',
            arms=('baseline','candidate'),arm_sources={'baseline':'fixture','candidate':'fixture'},versions={'model':'fake'},
            seeds={'selection':1},budget={'cases':10},metrics=('coverage',),tie_rule='empate',abstention_rule='abstención',
            advance_criterion='revisión',design='controlled',expected_revision=self.rev())
        test=open_test_once(self.store,project_id=PROJECT_ID,dataset_id='new-dataset',dataset_digest=canonical_sha256(revised),
                            protocol_id='new-protocol',actor_id='author',expected_revision=self.rev())
        self.assertEqual(test[0][0].revision_id,fresh.revision_id)
