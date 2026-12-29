import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from mason.constitution.training_data.repository import _preference_candidate
from tests.constitution.test_preferences import annotation, pair
from tests.constitution.fixtures import PROJECT_ID


class TrainingCandidateTests(unittest.TestCase):
    def test_choice_uses_response_ids_independent_of_display_order(self):
        p=pair(31,document='doc')
        vote=annotation(p,31,choice=p.responses[1].response_id,
                        order=(p.responses[1].response_id,p.responses[0].response_id),
                        purposes=('induction','training'),visibility='project')
        case=SimpleNamespace(revision_id='rev', case_id=p.scenario_id, family_id=p.family_id,
            turns=(('user',p.prompt),), source_refs=(('source','v1','a'*64),),
            release_id='release',release_digest='b'*64,digest_sha256='c'*64)
        store=MagicMock()
        store._load_spec_entity_from_row.return_value=SimpleNamespace(document_id='doc')
        kwargs=dict(project_id=PROJECT_ID,candidate_id='candidate',author_id='author',dataset_id='dataset',
                    dataset_digest='d'*64,case_revision_id='rev',preference_dataset_id='preferences',
                    preference_dataset_digest='e'*64,annotation_id=vote.annotation_id)
        with patch('mason.constitution.evaluation.splits._read_training_split_connection',return_value=((case,None),)), \
             patch('mason.constitution.preferences.splits._read_training_split_connection',return_value=((p,vote),)), \
             patch('mason.constitution.preferences.service._effective_consent',return_value=((), 'project', False, 'f'*64)), \
             patch('mason.constitution.evaluation.repository._load',return_value={'entries':[{'revision_id':'rev','split':'train','group_digest':'1'*64}]}):
            candidate=_preference_candidate(store,MagicMock(),**kwargs)
        self.assertEqual(candidate.to_dict()['record'],{'prompt':p.prompt,'chosen':p.responses[1].text,'rejected':p.responses[0].text})
