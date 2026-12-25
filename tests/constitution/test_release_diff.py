from __future__ import annotations

import unittest
from mason.constitution.releases import compare_snapshots


class ReleaseDiffTests(unittest.TestCase):
    def test_detects_structural_changes_without_semantic_claims(self):
        old = {'project_id': 'p', 'revisions': [{'principle_id': 'a', 'revision_id': 'a1',
                'text': 'Antes', 'modality': 'obligation', 'conditions': [], 'exceptions': []}],
               'relations': [{'relation_id': 'r', 'kind': 'overrides'}]}
        new = {'project_id': 'p', 'revisions': [{'principle_id': 'a', 'revision_id': 'a2',
                'text': 'Después', 'modality': 'prohibition', 'conditions': [], 'exceptions': ['salvo autorización']},
                {'principle_id': 'b', 'revision_id': 'b1'}], 'relations': []}
        diff = compare_snapshots(old, new)
        self.assertEqual([(c.category, c.identifier, c.kind) for c in diff.changes],
                         [('revisions', 'a', 'changed'), ('revisions', 'b', 'added'), ('relations', 'r', 'removed')])
        self.assertEqual(diff.changes[0].fields, ('exceptions', 'modality', 'revision_id', 'text'))
        first = diff.to_bytes()
        new['revisions'][0]['text'] = 'mutación posterior'
        self.assertEqual(diff.to_bytes(), first)
        self.assertIn(b'semantic compatibility is not inferred', first)

    def test_duplicate_identity_and_cross_project_are_rejected(self):
        with self.assertRaises(ValueError):
            compare_snapshots({'project_id': 'p'}, {'project_id': 'q'})
        with self.assertRaises(ValueError):
            compare_snapshots({'project_id': 'p', 'sources': [{'source_id': 's'}, {'source_id': 's'}]}, {'project_id': 'p'})

    def test_source_revisions_have_distinct_diff_identities(self):
        old = {'project_id': 'p', 'sources': [
            {'source_id': 's', 'source_revision': 'r1', 'license': 'first'},
            {'source_id': 's', 'source_revision': 'r2', 'license': 'second'},
        ]}
        new = {'project_id': 'p', 'sources': [
            {'source_id': 's', 'source_revision': 'r1', 'license': 'first'},
            {'source_id': 's', 'source_revision': 'r2', 'license': 'updated'},
        ]}
        changes = compare_snapshots(old, new).changes
        self.assertEqual(len(changes), 1)
        self.assertEqual((changes[0].category, changes[0].identifier, changes[0].kind),
                         ('sources', '["s","r2"]', 'changed'))
        self.assertEqual(changes[0].fields, ('license',))
