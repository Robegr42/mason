import unittest
from types import SimpleNamespace
from unittest.mock import patch
from mason.constitution.evaluation.alignment import CaseAlignment, validate_alignment
from mason.contracts.canonical import canonical_sha256


class AlignmentTests(unittest.TestCase):
    def test_controlled_alignment_rejects_different_case_or_rubric(self):
        from mason.constitution.evaluation.paired_protocol import _verify_alignments
        from mason.constitution.persistence import PersistenceError
        alignment = SimpleNamespace(digest_sha256='a'*64, left_case_id='left', right_case_id='right',
            left_case_digest='b'*64, right_case_digest='c'*64, left_rubric_digest='d'*64, right_rubric_digest='e'*64)
        common = dict(family_id='family', kind='positive', language='es', scope='general', turns=(('user','prompt'),),
            tools_simulated=True, principle_refs=(('p','f'*64),), conditions=(), exceptions=(), expected=('yes',),
            failures=('no',), expected_applicability='applicable', source_refs=(), conflict_case_id=None, conflict_case_digest=None,
            conflict_digest=None, conflict_resolution_ids=())
        left = SimpleNamespace(**common, rubric_id='r1', digest_sha256='b'*64)
        right = SimpleNamespace(**{**common, 'turns':(('user','different'),)}, rubric_id='r2', digest_sha256='c'*64)
        rubric = dict(principle_refs=(('p','f'*64),), applicability='yes', criteria=(), unjustified_refusal='no')
        lookup = {'alignment':alignment,'left':left,'right':right,'r1':SimpleNamespace(**rubric,digest_sha256='d'*64),'r2':SimpleNamespace(**rubric,digest_sha256='e'*64)}
        datasets = ({'entries':[{'revision_id':'left','case_digest':'b'*64,'rubric_digest':'d'*64,'split':'test'}]},
                    {'entries':[{'revision_id':'right','case_digest':'c'*64,'rubric_digest':'e'*64,'split':'test'}]})
        protocol = {'comparison_kind':'releases','design':'controlled','project_id':'project','alignment_refs':[['alignment','a'*64]]}
        with patch('mason.constitution.evaluation.paired_protocol._load', side_effect=lambda c,p,i,k:lookup[i]), \
             patch('mason.constitution.evaluation.paired_protocol.require_approved'):
            with self.assertRaises(PersistenceError):
                _verify_alignments(object(),object(),protocol,*datasets)
            right.turns = left.turns
            _verify_alignments(object(),object(),protocol,*datasets)
            lookup['r2'].applicability = 'different'
            with self.assertRaises(PersistenceError):
                _verify_alignments(object(),object(),protocol,*datasets)

    def test_two_reviewed_dev_releases_have_exact_reference_checks(self):
        left_case = SimpleNamespace(revision_id='case-a', digest_sha256='a'*64, rubric_id='rubric-a', rubric_digest='c'*64, release_id='release-a', release_digest='e'*64, evaluation_consent=True, visibility='project')
        right_case = SimpleNamespace(revision_id='case-b', digest_sha256='b'*64, rubric_id='rubric-b', rubric_digest='d'*64, release_id='release-b', release_digest='f'*64, evaluation_consent=True, visibility='project')
        left_rubric = SimpleNamespace(rubric_id='rubric-a', digest_sha256='c'*64, evaluation_consent=True, visibility='project')
        right_rubric = SimpleNamespace(rubric_id='rubric-b', digest_sha256='d'*64, evaluation_consent=True, visibility='project')
        datasets = {
            'data-a': {'policy_digest':'p'*64, 'release_id':'release-a', 'release_digest':'e'*64, 'entries':[{'revision_id':'case-a','split':'dev','case_digest':'a'*64,'rubric_digest':'c'*64}]},
            'data-b': {'policy_digest':'p'*64, 'release_id':'release-b', 'release_digest':'f'*64, 'entries':[{'revision_id':'case-b','split':'dev','case_digest':'b'*64,'rubric_digest':'d'*64}]},
        }
        lookup = {**datasets, 'case-a':left_case, 'case-b':right_case, 'rubric-a':left_rubric, 'rubric-b':right_rubric}
        alignment = CaseAlignment(project_id='project', alignment_id='alignment', author_id='author',
            left_dataset_id='data-a', left_dataset_digest=canonical_sha256(datasets['data-a']),
            left_case_id='case-a', left_case_digest='a'*64, left_rubric_digest='c'*64,
            right_dataset_id='data-b', right_dataset_digest=canonical_sha256(datasets['data-b']),
            right_case_id='case-b', right_case_digest='b'*64, right_rubric_digest='d'*64, rationale='revisión explícita')
        with patch('mason.constitution.evaluation.alignment._load', side_effect=lambda conn, project, identifier, kind: lookup[identifier]), \
             patch('mason.constitution.evaluation.alignment.validate_current') as current, \
             patch('mason.constitution.evaluation.alignment.require_approved') as approved:
            store = SimpleNamespace(_gov_policy=lambda connection, project: SimpleNamespace(digest_sha256='p'*64))
            validate_alignment(store, object(), alignment)
        self.assertEqual(current.call_count, 4)
        self.assertEqual(approved.call_count, 4)
        self.assertEqual(CaseAlignment.from_dict(alignment.to_dict()), alignment)
