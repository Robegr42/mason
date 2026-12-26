import json
import tempfile
from pathlib import Path
from mason.contracts.canonical import canonical_sha256, sha256_bytes
from mason.constitution.evaluation.export import export_cases
from mason.constitution.persistence import PersistenceError
from tests.constitution.fixtures import PROJECT_ID
import tests.constitution.test_eval_protocol as fixtures


class EvalExportTests(fixtures.EvalProtocolFixture):
    def test_split_export_is_reproducible_and_blocks_training_test(self):
        cases,dataset=self.create(); self.freeze(dataset)
        with tempfile.TemporaryDirectory() as temp:
            args=dict(project_id=PROJECT_ID,dataset_id='dataset',dataset_digest=canonical_sha256(dataset),
                      protocol_id='protocol',actor_id='author',split='train',root=temp,package_name='train')
            first=export_cases(self.store,**args,dry_run=True)
            self.assertEqual(first,export_cases(self.store,**args,dry_run=True))
            exported={json.loads(line)['revision_id'] for line in first['eval_cases.jsonl'].splitlines()}
            held_out={entry['revision_id'] for entry in dataset['entries'] if entry['split']=='test'}
            self.assertFalse(exported & held_out)
            manifest=json.loads(first['manifest.json'])
            self.assertEqual(manifest['behavioral_evaluation'],'not_run')
            for entry in manifest['files']: self.assertEqual(entry['sha256'],sha256_bytes(first[entry['path']]))
            path=export_cases(self.store,**args)
            self.assertEqual(export_cases(self.store,**args),path)
            with self.assertRaises(PersistenceError):
                export_cases(self.store,**{**args,'split':'test','package_name':'test','target':'training'},expected_revision=self.rev())
            self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM evaluation_test_openings').fetchone()[0],0)
            with self.assertRaises(ValueError): export_cases(self.store,**{**args,'package_name':'../escape'})
            output=export_cases(self.store,**{**args,'split':'test','package_name':'test'},expected_revision=self.rev())
            self.assertEqual(json.loads((output/'manifest.json').read_text())['split'],'test')
            with self.assertRaises(PersistenceError):
                export_cases(self.store,**{**args,'split':'test','package_name':'another'},expected_revision=self.rev())
