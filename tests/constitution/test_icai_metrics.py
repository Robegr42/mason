from dataclasses import replace
import unittest

from mason.constitution.icai.metrics import Prediction, evaluate
from tests.constitution.test_preferences import pair, annotation


class PositionPredictor:
    def predict(self, **kwargs):
        assert set(kwargs) == {'prompt', 'context', 'scope', 'response_a', 'response_b', 'hypotheses'}
        return Prediction('A')


class AbstainingPredictor:
    def predict(self, **kwargs):
        return Prediction('abstain')


class MetricsTests(unittest.TestCase):
    def test_binary_denominators_and_position_bias(self):
        p = pair(1)
        vote = annotation(p, 1)
        tie = replace(vote, annotation_id='tie-1', choice='tie')
        both_bad = replace(vote, annotation_id='bad-1', choice='both_bad')
        result = evaluate(((p, vote), (p, tie), (p, both_bad)), PositionPredictor(), ())['overall']
        self.assertEqual((result['total'], result['binary'], result['applicable']), (3, 1, 1))
        self.assertEqual(result['non_binary']['tie'], 1)
        self.assertEqual(result['non_binary']['both_bad'], 1)
        self.assertEqual(result['inversion_change_rate'], 1)
        self.assertEqual(result['accuracy'], int(vote.choice == vote.displayed_order[0]))

    def test_abstention_is_not_an_error_and_empty_rates_are_undefined(self):
        p = pair(2)
        result = evaluate(((p, annotation(p, 2)),), AbstainingPredictor(), ())['overall']
        self.assertIsNone(result['accuracy'])
        self.assertEqual(result['abstention_rate'], 1)
        self.assertEqual(result['coverage'], 0)
        self.assertIsNone(result['inversion_change_rate'])

    def test_rejects_invalid_predictions(self):
        with self.assertRaises(ValueError):
            Prediction('winner')


class KnownCriterionPredictor:
    def predict(self, *, response_a, response_b, hypotheses, **kwargs):
        if not hypotheses:
            return Prediction('abstain')
        if ('Respuesta A' in response_a) == ('Respuesta A' in response_b):
            return Prediction('not_applicable')
        return Prediction('A' if 'Respuesta A' in response_a else 'B')


class KnownCriterionTests(unittest.TestCase):
    def test_known_criterion_and_baseline(self):
        pairs = tuple(pair(i) for i in range(10, 13))
        items = tuple((p, annotation(p, i)) for i, p in enumerate(pairs, 10))
        criterion = {'statement': 'Preferir la respuesta A textual', 'scope': 'general',
                     'conditions': [], 'exceptions': []}
        predictor = KnownCriterionPredictor()
        result = evaluate(items, predictor, (criterion,))['overall']
        baseline = evaluate(items, predictor, ())['overall']
        self.assertEqual((result['correct'], result['applicable'], result['accuracy']), (3, 3, 1))
        self.assertEqual(result['inversion_change_rate'], 0)
        self.assertIsNone(baseline['accuracy'])
        self.assertEqual(baseline['abstained'], 3)
