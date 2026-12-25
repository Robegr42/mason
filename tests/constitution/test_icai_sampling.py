from dataclasses import replace
import unittest

from mason.constitution.icai.clustering import cluster
from mason.constitution.icai.models import ICAIHypothesis, validate_train_references
from mason.constitution.icai.sampling import sample_train
from tests.constitution.test_preferences import pair, annotation


class SamplingTests(unittest.TestCase):
    def test_reproducible_diverse_sampling_excludes_nonbinary(self):
        pairs = [pair(i) for i in range(1, 5)]
        votes = [annotation(p, i) for i, p in enumerate(pairs, 1)]
        votes[1] = replace(votes[1], choice='tie')
        votes[2] = replace(votes[2], choice='both_bad')
        votes[3] = replace(votes[3], choice='abstain')
        items = tuple(zip(pairs, votes))
        selected, excluded = sample_train(items, seed='fixed', max_examples=5)
        self.assertEqual(selected, ((pairs[0], votes[0]),))
        self.assertEqual(excluded, {'abstain': 1, 'both_bad': 1, 'tie': 1})
        self.assertEqual(sample_train(items, seed='fixed', max_examples=5), (selected, excluded))
        h = ICAIHypothesis(hypothesis_id='h', generator_run_id='run', statement='Ser claro',
            scope='general', conditions=(), exceptions=(), support_ids=(votes[1].annotation_id,),
            counterexample_ids=(), uncertainty='incierto')
        with self.assertRaises(ValueError):
            validate_train_references(h, items)

    def test_clusters_preserve_negation_conditions_and_rare_members(self):
        base = ICAIHypothesis(hypothesis_id='h1', generator_run_id='run', statement='Ser claro',
            scope='general', conditions=(), exceptions=(), support_ids=('vote-1',),
            counterexample_ids=('vote-2',), uncertainty='incierto')
        duplicate = replace(base, hypothesis_id='h2', statement='  ser   CLARO ', support_ids=('vote-3',))
        negative = replace(base, hypothesis_id='h3', statement='No ser claro')
        rare = replace(base, hypothesis_id='h4', conditions=('en emergencia',))
        groups = cluster((base, duplicate, negative, rare))
        self.assertEqual(sorted(map(len, groups)), [1, 1, 2])
        self.assertEqual({h.hypothesis_id for group in groups for h in group}, {'h1', 'h2', 'h3', 'h4'})
        self.assertEqual(next(h for group in groups for h in group if h.hypothesis_id == 'h1').counterexample_ids, ('vote-2',))
