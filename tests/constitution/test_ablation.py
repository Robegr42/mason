import unittest
from copy import deepcopy
from mason.constitution.evaluation.ablation import preview_omission


def entry(name, kind='behavioral_principle', exceptions=None):
    return {'entry_id':'entry-'+name, 'basis':'approved_revision', 'revision_id':'rev-'+name,
            'principle_id':'principle-'+name, 'revision_digest_sha256':'a'*64,
            'content_type':kind, 'modality':'must', 'language':'es', 'text':'regla '+name,
            'scope':None, 'conditions':[], 'exceptions':exceptions or []}


class AblationPreviewTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {'composition':{'sections':[{'entries':[entry('optional'), entry('hard','hard_constraint')]}]}, 'relations':[]}

    def test_preview_keeps_source_immutable_and_is_not_approved(self):
        original = deepcopy(self.snapshot)
        result = preview_omission(self.snapshot, revision_id='rev-optional', reason='comparación')
        self.assertEqual(self.snapshot, original)
        self.assertFalse(result['approved_for_evaluation'])
        self.assertNotEqual(result['source_snapshot_digest'], result['variant_snapshot_digest'])

    def test_hard_missing_exception_and_linked_are_rejected(self):
        for revision in ('rev-hard', 'rev-missing'):
            with self.assertRaises(ValueError): preview_omission(self.snapshot, revision_id=revision, reason='ensayo')
        self.snapshot['relations'].append({'relation_id':'relation-1','kind':'depends_on','status':'active',
                                           'from_revision_id':'rev-optional','to_revision_id':'rev-hard'})
        with self.assertRaises(ValueError): preview_omission(self.snapshot, revision_id='rev-optional', reason='ensayo')
        self.snapshot['relations'].clear()
        self.snapshot['composition']['sections'][0]['entries'][0]['exceptions']=['salvo emergencia']
        with self.assertRaises(ValueError): preview_omission(self.snapshot, revision_id='rev-optional', reason='ensayo')
