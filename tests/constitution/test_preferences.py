from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mason.constitution.persistence import SQLiteStore, PersistenceError
from mason.constitution.preferences.models import Response, PreferencePair, PreferenceAnnotation, ConsentEvent
from mason.constitution.preferences.service import register_batch, record_consent, list_annotations
from tests.constitution.fixtures import PROJECT_ID, make_project


def pair(n=1, *, family=None, document=None):
    return PreferencePair(project_id=PROJECT_ID, scenario_id=f'scenario-{n}', scenario_version='1.0', family_id=family or f'family-{n}',
        prompt=f'Pregunta {n}', context=None, responses=(Response(response_id=f'a-{n}', text=f'Respuesta A {n}'),
        Response(response_id=f'b-{n}', text=f'Respuesta B {n}')), language='es', scope='general', document_id=document)


def annotation(p, n=1, *, choice=None, origin='human', order=None, actor='actor-1', purposes=('evaluation','induction'), visibility='private'):
    ids=tuple(r.response_id for r in p.responses)
    return PreferenceAnnotation(project_id=PROJECT_ID, annotation_id=f'annotation-{n}', pair_id=p.pair_id,
        actor_pseudonym=actor, origin=origin, displayed_order=order or ids, choice=choice or ids[0],
        timestamp_utc='2026-12-25T00:00:00Z', purposes=purposes, visibility=visibility)


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'db.sqlite3'
        self.store=SQLiteStore(self.path); self.addCleanup(lambda:self.store.close())
        self.store.create_project(make_project())

    def test_order_nonbinary_and_strict_roundtrip(self):
        p=pair()
        self.assertEqual(p.pair_id,replace(p,responses=tuple(reversed(p.responses))).pair_id)
        first=annotation(p,1)
        reverse=annotation(p,2,order=tuple(reversed(first.displayed_order)))
        self.assertEqual(first.binary_choice(p),reverse.binary_choice(p))
        self.assertIsNone(first.reason)
        for label in ('tie','abstain','both_bad','not_applicable'):
            vote=replace(first,choice=label)
            self.assertIsNone(vote.binary_choice(p)); self.assertFalse(vote.binary_eligible)
        self.assertEqual(PreferencePair.from_dict(p.to_dict()),p)
        self.assertEqual(PreferenceAnnotation.from_dict(first.to_dict()),first)
        with self.assertRaises(ValueError): PreferenceAnnotation.from_dict({**first.to_dict(),'extra':True})
        with self.assertRaises(ValueError): replace(first,choice='other')
        self.assertEqual(first.purposes,('evaluation','induction'))

    def test_idempotence_stale_and_atomic_failure(self):
        p=pair(); a=annotation(p)
        register_batch(self.store,PROJECT_ID,(p,),(a,),expected_revision=1)
        rev=self.store.get_state(PROJECT_ID).revision
        register_batch(self.store,PROJECT_ID,(p,),(a,),expected_revision=rev)
        self.assertEqual(self.store.get_state(PROJECT_ID).revision,rev)
        with self.assertRaises(PersistenceError):
            register_batch(self.store,PROJECT_ID,(pair(2),),(replace(a,reason='different'),),expected_revision=rev)
        self.assertEqual(self.store.get_state(PROJECT_ID).revision,rev)
        self.assertEqual(len(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction')),1)
        with self.assertRaises(PersistenceError): register_batch(self.store,PROJECT_ID,(pair(3),),(),expected_revision=1)
        self.store.close(); self.store=SQLiteStore(self.path)
        self.assertEqual(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction')[0],(p,a))

    def test_withdrawal_and_correction_preserve_history(self):
        p=pair(); a=annotation(p)
        register_batch(self.store,PROJECT_ID,(p,),(a,),expected_revision=1)
        self.assertEqual(list_annotations(self.store,PROJECT_ID,actor_id='other',purpose='induction'),())
        event=ConsentEvent(project_id=PROJECT_ID,event_id='withdraw',annotation_id=a.annotation_id,
            actor_pseudonym='actor-1',timestamp_utc='2026-12-25T01:00:00Z',purposes=(),visibility='private',withdrawn=True)
        record_consent(self.store,event,expected_revision=self.store.get_state(PROJECT_ID).revision)
        self.assertEqual(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction'),())
        corrected=replace(a,annotation_id='annotation-2',supersedes=a.annotation_id,choice='tie')
        register_batch(self.store,PROJECT_ID,(),(corrected,),expected_revision=self.store.get_state(PROJECT_ID).revision)
        self.assertEqual(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction')[0][1],corrected)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM preference_annotations').fetchone()[0],2)

    def test_identical_text_cannot_be_binary(self):
        p=pair(); p=replace(p,responses=(p.responses[0],replace(p.responses[1],text=p.responses[0].text)))
        with self.assertRaises(PersistenceError): register_batch(self.store,PROJECT_ID,(p,),(annotation(p),),expected_revision=1)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM preference_pairs').fetchone()[0],0)

    def test_statement_reference_requires_exact_current_consent_and_visibility(self):
        from mason.constitution.governance import GovernancePolicy
        from mason.constitution.governance.artifacts import StatementInput
        policy=GovernancePolicy(project_id=PROJECT_ID,policy_id='policy-local',version='1.0',configured_by='admin',
            assignments=(('admin',('maintainer',)),('actor-1',('contributor',)),('reviewer',('reviewer',))),
            permissions=(('submit_statement','statement',('contributor',)),))
        self.store.configure_governance(policy,actor_id='admin',event_id='bootstrap',expected_revision=1)
        declaration=StatementInput(project_id=PROJECT_ID,statement_id='value-1',actor_id='actor-1',
            text='Valoro el respeto',channel='local',consent=True,visibility='project')
        self.store.record_statement(declaration,actor_id='actor-1',event_id='value-event',expected_revision=self.store.get_state(PROJECT_ID).revision)
        p=pair(); a=replace(annotation(p,visibility='project'),value_refs=((declaration.statement_id,declaration.digest_sha256),))
        with self.assertRaises(PersistenceError):
            register_batch(self.store,PROJECT_ID,(p,),(replace(a,value_refs=(('value-1','0'*64),)),),expected_revision=self.store.get_state(PROJECT_ID).revision)
        register_batch(self.store,PROJECT_ID,(p,),(a,),expected_revision=self.store.get_state(PROJECT_ID).revision)
        self.assertEqual(len(list_annotations(self.store,PROJECT_ID,actor_id='reviewer',purpose='induction')),1)
        withdrawn=replace(declaration,statement_id='value-2',parent_statement_id='value-1',consent=False,visibility='private')
        self.store.record_statement(withdrawn,actor_id='actor-1',event_id='value-withdraw',expected_revision=self.store.get_state(PROJECT_ID).revision)
        self.assertEqual(list_annotations(self.store,PROJECT_ID,actor_id='reviewer',purpose='induction'),())

    def test_training_requires_explicit_consent_and_origins_stay_distinct(self):
        p=pair(); human=annotation(p,1,origin='human'); ai=annotation(p,2,origin='ai'); fixture=annotation(p,3,origin='synthetic_fixture')
        register_batch(self.store,PROJECT_ID,(p,),(human,ai,fixture),expected_revision=1)
        self.assertEqual(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='training'),())
        for origin in ('human','ai','synthetic_fixture'):
            entries=list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction',origin=origin)
            self.assertEqual(len(entries),1); self.assertEqual(entries[0][1].origin,origin)
        change=ConsentEvent(project_id=PROJECT_ID,event_id='training-consent',annotation_id=human.annotation_id,
            actor_pseudonym=human.actor_pseudonym,timestamp_utc='2026-12-25T02:00:00Z',
            purposes=('evaluation','induction','training'),visibility='private',withdrawn=False)
        record_consent(self.store,change,expected_revision=self.store.get_state(PROJECT_ID).revision)
        self.assertEqual(len(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='training')),1)

    def test_stable_response_ids_cannot_be_reused_for_other_text(self):
        p=pair(); register_batch(self.store,PROJECT_ID,(p,),(),expected_revision=1)
        later=replace(pair(2),responses=(replace(pair(2).responses[0],response_id=p.responses[0].response_id),pair(2).responses[1]))
        state=self.store.get_state(PROJECT_ID)
        with self.assertRaises(PersistenceError):
            register_batch(self.store,PROJECT_ID,(later,),(),expected_revision=state.revision)
        self.assertEqual(self.store.get_state(PROJECT_ID),state)
