import unittest
from types import SimpleNamespace
from unittest.mock import patch
from mason.contracts.canonical import exact_text_sha256
from mason.constitution.evaluation.human_preferences import summarize_human_preferences
from mason.constitution.persistence import PersistenceError


class HumanPreferenceComparisonTests(unittest.TestCase):
    def setUp(self):
        self.manifest=SimpleNamespace(digest_sha256='a'*64,purpose='evaluation',entries=(('annotation','b'*64,'c'*64,'test','d'*64),))
        self.before=SimpleNamespace(response_id='before',text='respuesta anterior')
        self.after=SimpleNamespace(response_id='after',text='respuesta posterior')
        self.pair=SimpleNamespace(responses=(self.before,self.after),family_id='family',prompt='pregunta',context=None)
        self.annotation=SimpleNamespace(annotation_id='annotation',digest_sha256='b'*64,origin='human',choice='after')
        self.refs=(('dataset','a'*64,'annotation','b'*64),)
        self.rows=[{'before_response_id':'before','after_response_id':'after','before_response_digest':exact_text_sha256(self.before.text),'after_response_digest':exact_text_sha256(self.after.text),'left_case_id':'case','before_case_digest':'f'*64,'before_family':'family','right_case_id':'right','after_case_digest':'f'*64,'after_family':'family'}]

    def summary(self):
        with patch('mason.constitution.evaluation.human_preferences._load', return_value=self.manifest), \
             patch('mason.constitution.evaluation.human_preferences._read_split_connection', return_value=((self.pair,self.annotation),)), \
             patch('mason.constitution.evaluation.human_preferences._load_evaluation', return_value=SimpleNamespace(digest_sha256='f'*64,family_id='family',turns=(('user','pregunta'),))):
            return summarize_human_preferences(object(),object(),project_id='project',actor_id='actor',refs=self.refs,rows=self.rows)

    def test_human_choice_is_separate_and_independence_unknown(self):
        result=self.summary()
        self.assertEqual(result['counts'],{'after':1})
        self.assertEqual(result['independence'],'unknown')
        self.assertEqual(result['status'],'exploratory')

    def test_ai_label_wrong_response_and_extra_unbound_test_are_rejected(self):
        self.annotation.origin='ai'
        with self.assertRaises(PersistenceError): self.summary()
        self.annotation.origin='human'
        self.after.text='alterada'
        with self.assertRaises(PersistenceError): self.summary()
        self.after.text='respuesta posterior'
        self.manifest.entries += (('extra','e'*64,'c'*64,'test','d'*64),)
        with self.assertRaises(PersistenceError): self.summary()

    def test_no_human_preference_is_undefined(self):
        result=summarize_human_preferences(object(),object(),project_id='project',actor_id='actor',refs=(),rows=[])
        self.assertEqual(result['status'],'undefined')

    def test_right_case_digest_and_family_must_match(self):
        for field, value in (('after_case_digest', 'e'*64), ('after_family', 'other')):
            with self.subTest(field=field):
                original = self.rows[0][field]
                self.rows[0][field] = value
                with self.assertRaises(PersistenceError):
                    self.summary()
                self.rows[0][field] = original

    def test_right_case_prompt_must_match(self):
        left = SimpleNamespace(digest_sha256='f'*64, family_id='family', turns=(('user','pregunta'),))
        right = SimpleNamespace(digest_sha256='f'*64, family_id='family', turns=(('user','otra pregunta'),))
        with patch('mason.constitution.evaluation.human_preferences._load', return_value=self.manifest), \
             patch('mason.constitution.evaluation.human_preferences._read_split_connection', return_value=((self.pair,self.annotation),)), \
             patch('mason.constitution.evaluation.human_preferences._load_evaluation', side_effect=(left,right)):
            with self.assertRaises(PersistenceError):
                summarize_human_preferences(object(),object(),project_id='project',actor_id='actor',refs=self.refs,rows=self.rows)
