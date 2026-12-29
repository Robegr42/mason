import unittest

from mason.constitution.formalization import evaluate, verify_witness


class FiniteSolverTests(unittest.TestCase):
    def test_sat_witness_and_unsat(self):
        x = ('var', 'x')
        sat = evaluate((x,), ('x',))
        self.assertEqual(sat.status, 'sat')
        self.assertTrue(verify_witness((x,), ('x',), dict(sat.witness)))
        self.assertFalse(verify_witness((x,), ('x',), {'x': False}))
        unsat = evaluate((x, ('not', x)), ('x',))
        self.assertEqual((unsat.status, unsat.examined), ('unsat', 2))

    def test_bound_and_invalid_witness(self):
        x = ('var', 'x')
        huge = ('and', *(x for _ in range(4096)))
        self.assertEqual(evaluate((huge,), ('x',)).status, 'unknown')
        self.assertFalse(verify_witness((x,), ('x',), {'x': 1}))
        self.assertFalse(verify_witness((x,), ('x',), {'x': True, 'y': False}))
        self.assertEqual(evaluate((x,), ('x',), max_variables=0).status, 'unknown')

    def test_unknown_and_missing(self):
        x = ('var', 'x')
        self.assertEqual(evaluate(None, ('x',)).status, 'not_formalized')
        self.assertEqual(evaluate((('var', 'y'),), ('x',)).status, 'unknown')
        self.assertEqual(evaluate((x,), ('x',), timeout_seconds=0).status, 'unknown')
        self.assertEqual(evaluate((x,), ('x',), max_assignments=1).status, 'unknown')


if __name__ == '__main__':
    unittest.main()
