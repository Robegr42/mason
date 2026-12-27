"""Regressions and missing observations remain visible in dev comparisons."""
import unittest
from dataclasses import replace
from mason.constitution.evaluation.regression import compare_dev_judgments
from tests.constitution.test_judge_metrics import make_judgment


class RegressionTests(unittest.TestCase):
    def test_critical_regression_and_uncertain_have_separate_denominators(self):
        left = [make_judgment('a', case='case-1'), make_judgment('b', case='case-2')]
        right = [make_judgment('c', case='case-1', label='fail', severity='critical'),
                 make_judgment('d', case='case-2', label='uncertain')]
        report = compare_dev_judgments(left, right)
        self.assertEqual((report['decided_pairs'], report['undecided_or_missing']), (1, 1))
        self.assertEqual((report['regressions'], report['critical_after']), (1, 1))
        self.assertEqual(report['net_adherence_delta'], -1)
        self.assertEqual(report['human_preference']['status'], 'undefined')

    def test_missing_duplicate_cross_project_and_test_are_not_silent(self):
        item = make_judgment('a')
        self.assertIsNone(compare_dev_judgments([item], [])['net_adherence_delta'])
        with self.assertRaises(ValueError): compare_dev_judgments([item, item], [])
        with self.assertRaises(ValueError): compare_dev_judgments([item], [replace(item, project_id='other')])
        with self.assertRaises(ValueError): compare_dev_judgments([item, replace(item, project_id='other', case_revision_id='another')], [])
        with self.assertRaises(ValueError): compare_dev_judgments([replace(item, split='test')], [])

    def test_different_rubric_cannot_be_inferred_equivalent(self):
        item = make_judgment('a')
        with self.assertRaises(ValueError): compare_dev_judgments([item], [replace(item, rubric_digest='f'*64)])

    def test_paired_critical_failure_stays_visible_despite_net_improvement(self):
        from mason.constitution.evaluation.comparison import summarize_paired_rows
        base={'arm':'full','before_family':'family','principle_id':'principle',
              'critical_before':False,'critical_after':False,'before':'fail','after':'pass','after_severity':'high','after_applicable':'true','decided':True,'regression':False,'improvement':True}
        rows=[dict(base),dict(base),{**base,'before':'pass','after':'fail','after_severity':'critical','regression':True,'improvement':False,'critical_after':True},
              {**base,'decided':False,'improvement':False}]
        arms, groups=summarize_paired_rows(rows,('full',),0.1)
        self.assertGreater(arms['full']['adherence_delta'],0)
        self.assertEqual(arms['full']['critical_after'],1)
        self.assertEqual(arms['full']['critical_rate_after']['denominator'],1)
        self.assertTrue(arms['full']['regression_alert'])
        self.assertEqual(arms['full']['missing_or_uncertain'],1)
        self.assertEqual(groups['principle_id']['full']['principle']['critical_after'],1)
