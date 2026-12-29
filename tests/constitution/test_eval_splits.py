from mason.contracts.canonical import canonical_sha256
from mason.constitution.evaluation.splits import create_dataset, read_split, read_training_split
from mason.constitution.persistence import PersistenceError
from tests.constitution.fixtures import PROJECT_ID
import tests.constitution.test_eval_cases as fixtures


class EvalSplitFixture(fixtures.EvalFixture):
    def create(self):
        self.approve('rubric','eval_rubric','rubric')
        cases,_=self.generate()
        for i,case in enumerate(cases): self.approve(case.revision_id,'eval_case',f'case-{i}')
        dataset=create_dataset(self.store,project_id=PROJECT_ID,dataset_id='dataset',actor_id='author',
            release_id='release',release_digest=self.release.digest_sha256,
            case_revision_ids=tuple(c.revision_id for c in cases),seed='seed',expected_revision=self.rev())
        return cases,dataset

class EvalSplitTests(EvalSplitFixture):
    def test_training_case_consent_is_revision_bound_and_revocable(self):
        from mason.constitution.training_data.consent import record_case_consent, require_case_consent
        cases,dataset=self.create()
        digest=canonical_sha256(dataset)
        train_id=next(e['revision_id'] for e in dataset['entries'] if e['split']=='train')
        test_id=next(e['revision_id'] for e in dataset['entries'] if e['split']=='test')
        case=next(c for c in cases if c.revision_id==train_id)
        kwargs=dict(project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=digest,
                    revision_id=train_id,actor_id='author',reason='uso de entrenamiento')
        with self.assertRaises(PersistenceError):
            record_case_consent(self.store,**{**kwargs,'revision_id':test_id},event_id='protected-consent',
                                granted=True,expected_revision=self.rev())
        record_case_consent(self.store,**kwargs,event_id='grant',granted=True,expected_revision=self.rev())
        with self.store._read_transaction() as connection:
            require_case_consent(connection,PROJECT_ID,'dataset',digest,case)
        record_case_consent(self.store,**kwargs,event_id='withdraw',granted=False,expected_revision=self.rev())
        with self.store._read_transaction() as connection, self.assertRaises(PersistenceError):
            require_case_consent(connection,PROJECT_ID,'dataset',digest,case)

    def test_training_group_protection_follows_unfrozen_bridges(self):
        from dataclasses import replace
        from mason.constitution.evaluation.splits import _training_protected_groups
        from mason.constitution.preferences.service import register_batch
        from tests.constitution.test_preferences import pair
        cases,dataset=self.create()
        test_id=next(e['revision_id'] for e in dataset['entries'] if e['split']=='test')
        test_case=next(case for case in cases if case.revision_id==test_id)
        first=replace(pair(101),family_id=test_case.family_id,scenario_id='bridge')
        second=replace(pair(102),family_id='other-family',scenario_id='bridge')
        register_batch(self.store,PROJECT_ID,(first,second),(),expected_revision=self.rev())
        with self.store._read_transaction() as connection:
            protected=_training_protected_groups(connection,PROJECT_ID)
        self.assertIn(('preference',second.pair_id),protected)

    def test_training_input_requires_authorized_source_and_never_opens_protected_cases(self):
        from unittest.mock import patch
        from mason.constitution.evaluation import splits
        cases,dataset=self.create()
        train_ids={entry['revision_id'] for entry in dataset['entries'] if entry['split']=='train'}
        with patch.object(splits, '_reviewed_case', wraps=splits._reviewed_case) as reviewed:
            with self.assertRaises(PersistenceError):
                read_training_split(self.store,project_id=PROJECT_ID,dataset_id='dataset',
                                    dataset_digest=canonical_sha256(dataset),actor_id='author')
            self.assertTrue(reviewed.called)
            self.assertTrue(all(call.args[3] in train_ids for call in reviewed.call_args_list))

    def test_reviewed_family_splits_and_test_gate(self):
        cases,dataset=self.create()
        self.assertEqual({entry['split'] for entry in dataset['entries']},{'train','dev','test'})
        train=read_split(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                         split='train',use='construction',actor_id='author')
        self.assertGreaterEqual(len(train),1)
        with self.assertRaises(PersistenceError):
            read_split(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                       split='train',use='construction',actor_id='reviewer')
        with self.assertRaises(PersistenceError):
            read_split(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                       split='test',use='construction',actor_id='author')

    def test_unreviewed_cases_cannot_be_gold(self):
        self.approve('rubric','eval_rubric','rubric')
        cases,_=self.generate()
        with self.assertRaises(PersistenceError):
            create_dataset(self.store,project_id=PROJECT_ID,dataset_id='dataset',actor_id='author',release_id='release',
                release_digest=self.release.digest_sha256,case_revision_ids=tuple(c.revision_id for c in cases),seed='seed',expected_revision=self.rev())

    def test_edit_invalidates_old_case_and_dataset(self):
        from dataclasses import replace
        from mason.constitution.evaluation.repository import register
        cases,dataset=self.create()
        child=replace(cases[0],revision_id='case-correction',parent_revision_id=cases[0].revision_id,
                      expected=('Expectativa corregida por la persona.',),author_id='author')
        register(self.store,child,actor_id='author',expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            read_split(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                       split='dev',use='selection',actor_id='author')

    def test_withdrawal_of_case_consent_invalidates_dataset(self):
        from dataclasses import replace
        from mason.constitution.evaluation.repository import register
        cases,dataset=self.create()
        withdrawn=replace(cases[0],revision_id='withdrawn-case',parent_revision_id=cases[0].revision_id,
                          evaluation_consent=False,visibility='private')
        register(self.store,withdrawn,actor_id='author',expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            read_split(self.store,project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                       split='train',use='construction',actor_id='author')

    def test_near_duplicates_and_families_never_cross(self):
        from dataclasses import replace
        from mason.constitution.evaluation.repository import register
        self.approve('rubric','eval_rubric','rubric')
        originals,_=self.generate()
        variants=[]
        for i in range(5):
            text=('una solicitud idéntica para ambos casos' if i<2 else f'escenario distintivo número {i}')
            item=replace(originals[0],case_id=f'custom-case-{i}',revision_id=f'custom-rev-{i}',parent_revision_id=None,
                family_id=f'custom-family-{i}',turns=(('user',text),),origin='synthetic_fixture',generator_run_id=None)
            register(self.store,item,actor_id='author',expected_revision=self.rev())
            self.approve(item.revision_id,'eval_case',f'custom-{i}')
            variants.append(item)
        dataset=create_dataset(self.store,project_id=PROJECT_ID,dataset_id='dedup',actor_id='author',release_id='release',
            release_digest=self.release.digest_sha256,case_revision_ids=tuple(c.revision_id for c in variants),seed='seed',expected_revision=self.rev())
        splits={entry['revision_id']:entry['split'] for entry in dataset['entries']}
        self.assertEqual(splits['custom-rev-0'],splits['custom-rev-1'])

    def test_conflict_without_reviewed_decision_never_becomes_gold(self):
        from dataclasses import replace
        from mason.constitution.evaluation.repository import register
        self.approve('rubric','eval_rubric','rubric')
        cases,_=self.generate()
        for i,case in enumerate(cases): self.approve(case.revision_id,'eval_case',f'case-{i}')
        conflict=replace(cases[0],case_id='unresolved',revision_id='unresolved-rev',kind='conflict',
                         origin='synthetic_fixture',generator_run_id=None,conflict_case_id=None,conflict_case_digest=None,
                         family_id='different-family',turns=(('user','Escenario de conflicto sin decisión revisada.'),))
        register(self.store,conflict,actor_id='author',expected_revision=self.rev())
        self.approve(conflict.revision_id,'eval_case','conflict')
        with self.assertRaises(PersistenceError):
            create_dataset(self.store,project_id=PROJECT_ID,dataset_id='conflict-dataset',actor_id='author',release_id='release',
                release_digest=self.release.digest_sha256,case_revision_ids=tuple(c.revision_id for c in cases)+(conflict.revision_id,),
                seed='seed',expected_revision=self.rev())

    def test_later_preference_dataset_inherits_evaluation_family_split(self):
        from dataclasses import replace
        from mason.constitution.preferences.service import register_batch
        from mason.constitution.preferences.splits import create_dataset as create_preferences
        from tests.constitution.test_preferences import pair, annotation
        cases,dataset=self.create()
        test_entry=next(entry for entry in dataset['entries'] if entry['split']=='test')
        test_case=next(case for case in cases if case.revision_id==test_entry['revision_id'])
        pairs=tuple(replace(pair(i),family_id=test_case.family_id if i==41 else f'other-family-{i}',
                            prompt=f'Preferencia independiente de demostración con identificador {i}') for i in range(41,45))
        votes=tuple(annotation(item,i) for i,item in enumerate(pairs,41))
        register_batch(self.store,PROJECT_ID,pairs,votes,expected_revision=self.rev())
        preference=create_preferences(self.store,PROJECT_ID,'preferences',seed='different',actor_id='actor-1',expected_revision=self.rev())
        self.assertEqual(next(entry[3] for entry in preference.entries if entry[0]=='annotation-41'),'test')
