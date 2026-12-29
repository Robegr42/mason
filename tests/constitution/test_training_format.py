import unittest
import subprocess
import sys

from mason.constitution.training_data.format import read_record, write_record


class TrainingFormatTests(unittest.TestCase):
    def test_import_does_not_load_model_dependencies(self):
        script = """
import builtins
real_import = builtins.__import__
def guarded(name, *args, **kwargs):
    if name.split('.')[0] in {'torch', 'transformers', 'unsloth'}:
        raise AssertionError('unexpected model dependency: ' + name)
    return real_import(name, *args, **kwargs)
builtins.__import__ = guarded
import mason.constitution.training_data.export
import mason.constitution.training_data.generation
"""
        subprocess.run([sys.executable,'-c',script],check=True,capture_output=True,text=True)

    def test_manifest_rejects_protected_splits_and_inconsistent_counts(self):
        from mason.constitution.training_data.models import TrainingDatasetManifest
        entry={'candidate_id':'candidate','candidate_digest':'0'*64,'review_id':'review','review_digest':'1'*64,
               'kind':'sft','origin':'human','split':'train'}
        manifest={'record_type':'training_dataset_manifest','schema_version':'1.0','project_id':'project',
            'dataset_id':'dataset','author_id':'author','release_id':'release','release_digest':'2'*64,
            'policy_digest':'3'*64,'run_id':'run','status':'validated','entries':[entry],
            'exclusions':[{'candidate_id':'excluded','code':'GOVERNANCE_DENIED'}],'screenings':[],
            'counts':{'kind:sft':1,'origin:human':1,'excluded:GOVERNANCE_DENIED':1},
            'config':{'schema':'1.0','split':'train','compatible_with_mason':False}}
        self.assertEqual(TrainingDatasetManifest.from_dict(manifest).to_dict(),manifest)
        with self.assertRaises(ValueError):
            TrainingDatasetManifest.from_dict({**manifest,'entries':[{**entry,'split':'test'}]})
        with self.assertRaises(ValueError):
            TrainingDatasetManifest.from_dict({**manifest,'counts':{}})
        with self.assertRaises(ValueError):
            TrainingDatasetManifest.from_dict({**manifest,'config':{**manifest['config'],'compatible_with_mason':0}})

    def test_candidate_requires_exact_provenance_and_train_split(self):
        from mason.constitution.training_data.models import TrainingExampleCandidate
        candidate = {'record_type':'training_example_candidate','schema_version':'1.0','project_id':'project',
            'candidate_id':'candidate','author_id':'author','kind':'sft','split':'train','release_id':'release',
            'release_digest':'0'*64,'dataset_id':'dataset','dataset_digest':'1'*64,'case_revision_id':'case',
            'case_digest':'2'*64,'family_id':'family','scenario_id':'scenario','group_digest':'3'*64,'source_refs':[['source','rev','4'*64]],
            'origin':'synthetic_fixture','preference_dataset_id':None,'preference_dataset_digest':None,
            'preference_pair_id':None,'preference_pair_digest':None,'annotation_id':None,'annotation_digest':None,
            'chosen_response_id':None,'rejected_response_id':None,'generation':None,
            'record':{'messages':[{'role':'user','content':'Hola'}],'response':'Buenas'}}
        obj=TrainingExampleCandidate.from_dict(candidate)
        self.assertEqual(obj.to_dict(),candidate)
        for change in ({'split':'test'}, {'source_refs':[]}, {'unknown':True}, {'group_digest':'bad'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                TrainingExampleCandidate.from_dict({**candidate,**change})

    def test_round_trip_both_kinds(self):
        for kind, record in (
            ('sft', {'messages': [{'role': 'user', 'content': 'Hola'}], 'response': 'Buenas'}),
            ('preferences', {'prompt': 'Hola', 'chosen': 'Buenas', 'rejected': 'Adiós'}),
        ):
            with self.subTest(kind=kind):
                self.assertEqual(read_record(write_record(record, kind=kind), kind=kind), record)

    def test_reject_invalid_or_noncanonical_records(self):
        examples = [
            (b'{"prompt":"x","chosen":"y","rejected":"y"}\n', 'preferences'),
            (b'{"messages":[],"response":"x"}\n', 'sft'),
            (b'{"chosen":"a", "prompt":"b","rejected":"c"}\n', 'preferences'),
            (b'{"chosen":"a","prompt":"b","rejected":"c","split":"test"}\n', 'preferences'),
            (b'{"chosen":"a","prompt":"b","rejected":"c"}', 'preferences'),
        ]
        for line, kind in examples:
            with self.subTest(line=line), self.assertRaises(ValueError):
                read_record(line, kind=kind)
        with self.assertRaises(ValueError):
            read_record(b'{}\n', kind='sft', schema_version='2.0')
