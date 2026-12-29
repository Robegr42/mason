import unittest
from mason.constitution.graph.selection import CoverageObservation, GraphSelectionPolicy, propose
from mason.constitution.inference.models import PromptSelectionPolicy
from tests.constitution.test_ablation import entry


class GraphSelectionTests(unittest.TestCase):
    def test_protects_obligation_and_exception_closure(self):
        a, b, c = entry('a'), entry('b'), entry('c')
        a['modality'], b['modality'], c['modality'] = 'obligation', 'permission', 'preference'
        snapshot = {'composition': {'sections': [{'entries': [a, b, c]}]}, 'relations': [
            {'relation_id':'rel-1','kind':'exception_to','status':'active',
             'from_revision_id':'rev-a','to_revision_id':'rev-b'}]}
        result = propose(snapshot, PromptSelectionPolicy(policy_id='p',version='1.0',profile='general'),
                         GraphSelectionPolicy('g','1.0',0), ())
        self.assertEqual({x.revision_id for x in result['selection'].selected}, {'rev-a','rev-b'})
        self.assertEqual(result['classification'], 'candidate_only')

    def test_test_split_rejected(self):
        with self.assertRaises(ValueError):
            CoverageObservation('case','a'*64,'test','rev-a','a'*64,True,True)

    def test_projection_uses_authorized_train_and_dev_only(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from mason.constitution.graph.selection import authorized_projection
        case = SimpleNamespace(release_id='release',release_digest='a'*64,
            expected_applicability='applicable',revision_id='case-1',digest_sha256='b'*64,
            principle_refs=(('rev-a','c'*64),))
        def read(store, **kwargs):
            return ((case, None),) if kwargs['split'] == 'train' else ()
        with patch('mason.constitution.evaluation.splits.read_split', side_effect=read) as mocked:
            result = authorized_projection(None,project_id='project',dataset_id='data',dataset_digest='d'*64,
                release_id='release',release_digest='a'*64,actor_id='actor')
        self.assertEqual(len(result), 1)
        self.assertEqual([(call.kwargs['split'],call.kwargs['use']) for call in mocked.call_args_list],
                         [('train','construction'),('dev','selection')])

    def test_low_frequency_precedence_is_preserved_and_optional_is_omitted(self):
        a, b, c = entry('a'), entry('b'), entry('c')
        for item in (a,b,c): item['modality'] = 'preference'
        snapshot = {'composition':{'sections':[{'entries':[a,b,c]}]}, 'relations':[
            {'relation_id':'precedence-1','kind':'overrides','status':'active',
             'from_revision_id':'rev-a','to_revision_id':'rev-b'}]}
        result=propose(snapshot,PromptSelectionPolicy(policy_id='p',version='1.0',profile='general'),
                       GraphSelectionPolicy('g','1.0',0),())
        self.assertEqual({x.revision_id for x in result['selection'].selected},{'rev-a','rev-b'})
        self.assertIn('rev-c',{x['revision_id'] for x in result['report']['omitted']})
        self.assertIsNone(result['report']['human_preference'])
        self.assertIsNone(result['report']['model_adherence'])
