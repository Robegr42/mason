from mason.contracts.canonical import canonical_sha256
from mason.constitution.evaluation.splits import create_dataset, read_split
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
