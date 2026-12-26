import unittest
from mason.constitution.gcai.clustering import cluster, possible_tensions


class GCAIGroupingTests(unittest.TestCase):
    def test_alternatives_are_preserved_and_tensions_are_not_resolved(self):
        common = {'channel':'contextual', 'scope':'general', 'conditions':[], 'exceptions':[]}
        items = [dict(common, hypothesis_id='majority', statement='Ser detallado'),
                 dict(common, hypothesis_id='rare', statement='Ser breve'),
                 dict(common, hypothesis_id='contrary', statement='No ser detallado')]
        groups = cluster(items)
        self.assertEqual({item for group in groups for item in group}, {'majority','rare','contrary'})
        self.assertEqual(len(groups), 3)
        self.assertEqual(len(possible_tensions(items)), 3)
        self.assertTrue(all(x['status'] == 'requires_human_review' for x in possible_tensions(items)))
