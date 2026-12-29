from __future__ import annotations

import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

from mason.constitution.persistence import SQLiteStore, PersistenceError
from mason.constitution.preferences.models import ConsentEvent, PreferenceDatasetManifest
from mason.constitution.preferences.service import register_batch, record_consent, list_annotations
from mason.constitution.preferences.splits import create_dataset, read_split, read_training_split
from tests.constitution.fixtures import PROJECT_ID, make_project
from tests.constitution.test_preferences import pair, annotation


class PreferenceSplitTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store=SQLiteStore(Path(self.temp.name)/'split.sqlite3'); self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        self.pairs=tuple(pair(i, family='shared' if i in (1,2) else None, document='doc-joined' if i in (3,4) else None) for i in range(1,8))
        self.items=tuple(annotation(p,i) for i,p in enumerate(self.pairs,1))
        register_batch(self.store,PROJECT_ID,self.pairs,self.items,expected_revision=1)

    def create(self, dataset_id='dataset-1', **kwargs):
        return create_dataset(self.store,PROJECT_ID,dataset_id,seed='fixed',actor_id='actor-1',
            expected_revision=self.store.get_state(PROJECT_ID).revision,**kwargs)

    def test_training_reader_requires_current_training_consent(self):
        from dataclasses import replace
        with SQLiteStore(Path(self.temp.name)/'training.sqlite3') as store:
            store.create_project(make_project())
            votes=tuple(replace(item, purposes=('induction',)) for item in self.items)
            register_batch(store, PROJECT_ID, self.pairs, votes, expected_revision=1)
            manifest=create_dataset(store, PROJECT_ID, 'training', seed='seed', actor_id='actor-1',
                                    expected_revision=store.get_state(PROJECT_ID).revision)
            kwargs=dict(manifest_digest=manifest.digest_sha256, actor_id='actor-1')
            self.assertEqual(read_training_split(store, PROJECT_ID, 'training', **kwargs), ())
            target=next(item for item in votes if any(entry[0]==item.annotation_id and entry[3]=='train' for entry in manifest.entries))
            event=ConsentEvent(project_id=PROJECT_ID,event_id='grant-training',annotation_id=target.annotation_id,
                actor_pseudonym=target.actor_pseudonym,timestamp_utc='2026-12-25T02:00:00Z',
                purposes=('induction','training'),visibility='project',withdrawn=False)
            record_consent(store,event,expected_revision=store.get_state(PROJECT_ID).revision)
            with self.assertRaises(PersistenceError):
                read_training_split(store,PROJECT_ID,'training',**kwargs)
            fresh=create_dataset(store,PROJECT_ID,'fresh',seed='seed',actor_id='actor-1',
                                 expected_revision=store.get_state(PROJECT_ID).revision)
            selected=read_training_split(store,PROJECT_ID,'fresh',manifest_digest=fresh.digest_sha256,actor_id='actor-1')
            self.assertEqual([item.annotation_id for _,item in selected],[target.annotation_id])

    def test_group_integrity_determinism_and_test_gate(self):
        manifest=self.create()
        self.assertEqual(PreferenceDatasetManifest.from_dict(manifest.to_dict()),manifest)
        by_id={item[0]:item[3] for item in manifest.entries}
        self.assertEqual(by_id['annotation-1'],by_id['annotation-2'])
        self.assertEqual(by_id['annotation-3'],by_id['annotation-4'])
        self.assertEqual(set(by_id.values()),{'train','dev','test'})
        self.assertEqual(self.create(),manifest)
        self.assertEqual(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction'),())
        kwargs=dict(manifest_digest=manifest.digest_sha256,actor_id='actor-1')
        self.assertTrue(read_split(self.store,PROJECT_ID,manifest.dataset_id,split='train',use='generation',**kwargs))
        self.assertTrue(read_split(self.store,PROJECT_ID,manifest.dataset_id,split='dev',use='selection',**kwargs))
        for split,use,confirm in [('test','generation',False),('test','confirmatory',False),('dev','generation',False)]:
            with self.assertRaises(PersistenceError):
                read_split(self.store,PROJECT_ID,manifest.dataset_id,split=split,use=use,confirmatory=confirm,**kwargs)
        self.assertTrue(read_split(self.store,PROJECT_ID,manifest.dataset_id,split='test',use='confirmatory',confirmatory=True,**kwargs))
        with self.assertRaises(PersistenceError):
            read_split(self.store,PROJECT_ID,manifest.dataset_id,split='train',use='generation',manifest_digest='0'*64,actor_id='actor-1')

    def test_withdrawal_invalidates_whole_manifest(self):
        manifest=self.create(); item=self.items[0]
        event=ConsentEvent(project_id=PROJECT_ID,event_id='withdraw',annotation_id=item.annotation_id,actor_pseudonym=item.actor_pseudonym,
            timestamp_utc='2026-12-25T02:00:00Z',purposes=(),visibility='private',withdrawn=True)
        record_consent(self.store,event,expected_revision=self.store.get_state(PROJECT_ID).revision)
        with self.assertRaises(PersistenceError):
            read_split(self.store,PROJECT_ID,manifest.dataset_id,manifest_digest=manifest.digest_sha256,split='train',use='generation',actor_id='actor-1')
        newer=self.create(dataset_id='dataset-2')
        self.assertNotIn(item.annotation_id,{entry[0] for entry in newer.entries})

    def test_actor_group_can_fail_without_leakage(self):
        with self.assertRaises(PersistenceError): self.create(group_by_actor=True)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM preference_datasets').fetchone()[0],0)

    def test_identical_text_and_new_annotation_follow_prior_test_assignment(self):
        from dataclasses import replace
        p1=self.pairs[4]
        p2=replace(pair(8),prompt=p1.prompt,context=p1.context,
                   responses=tuple(replace(r,text=p1.responses[i].text) for i,r in enumerate(pair(8).responses)))
        a2=annotation(p2,8)
        register_batch(self.store,PROJECT_ID,(p2,),(a2,),expected_revision=self.store.get_state(PROJECT_ID).revision)
        first=self.create()
        lookup={x[0]:x[3] for x in first.entries}
        self.assertEqual(lookup['annotation-5'],lookup['annotation-8'])
        test_id=next(x[0] for x in first.entries if x[3]=='test')
        test_annotation=next(a for a in (*self.items,a2) if a.annotation_id==test_id)
        new=replace(test_annotation,annotation_id='annotation-new',actor_pseudonym='actor-1')
        register_batch(self.store,PROJECT_ID,(),(new,),expected_revision=self.store.get_state(PROJECT_ID).revision)
        visible=list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction')
        self.assertNotIn('annotation-new',{a.annotation_id for _,a in visible})
        newer=self.create(dataset_id='dataset-new')
        self.assertEqual(next(x[3] for x in newer.entries if x[0]=='annotation-new'),'test')

    def test_new_pair_bridging_frozen_splits_invalidates_reads(self):
        from dataclasses import replace
        manifest=self.create()
        mapping={entry[0]:entry[3] for entry in manifest.entries}
        by_annotation={item.annotation_id:item for item in self.items}
        by_pair={item.pair_id:item for item in self.pairs}
        train=by_pair[by_annotation[next(k for k,v in mapping.items() if v=='train')].pair_id]
        test=by_pair[by_annotation[next(k for k,v in mapping.items() if v=='test')].pair_id]
        bridge=replace(pair(99),scenario_id=train.scenario_id,family_id=test.family_id)
        register_batch(self.store,PROJECT_ID,(bridge,),(),expected_revision=self.store.get_state(PROJECT_ID).revision)
        with self.assertRaises(PersistenceError):
            read_split(self.store,PROJECT_ID,manifest.dataset_id,manifest_digest=manifest.digest_sha256,
                       split='train',use='generation',actor_id='actor-1')
        with self.assertRaises(PersistenceError): self.create(dataset_id='new-after-bridge')

    def test_reproducible_across_stores_and_origin_filtered(self):
        first=self.create()
        path=Path(self.temp.name)/'second.sqlite3'
        with SQLiteStore(path) as other:
            other.create_project(make_project())
            register_batch(other,PROJECT_ID,self.pairs,self.items,expected_revision=1)
            second=create_dataset(other,PROJECT_ID,'dataset-1',seed='fixed',actor_id='actor-1',expected_revision=other.get_state(PROJECT_ID).revision)
            self.assertEqual(first.to_dict(),second.to_dict())
            self.assertEqual(first.digest_sha256,second.digest_sha256)
            human=read_split(other,PROJECT_ID,second.dataset_id,manifest_digest=second.digest_sha256,
                             split='train',use='generation',actor_id='actor-1',origin='human')
            fixture=read_split(other,PROJECT_ID,second.dataset_id,manifest_digest=second.digest_sha256,
                               split='train',use='generation',actor_id='actor-1',origin='synthetic_fixture')
            self.assertTrue(human); self.assertEqual(fixture,())

    def test_evaluation_only_dataset_cannot_drive_induction(self):
        manifest=self.create(purpose='evaluation')
        with self.assertRaises(PersistenceError):
            read_split(self.store,PROJECT_ID,manifest.dataset_id,manifest_digest=manifest.digest_sha256,
                       split='train',use='generation',actor_id='actor-1')
        self.assertTrue(read_split(self.store,PROJECT_ID,manifest.dataset_id,manifest_digest=manifest.digest_sha256,
                       split='test',use='confirmatory',confirmatory=True,actor_id='actor-1'))

    def test_test_requires_evaluation_consent_and_grouping_cannot_weaken(self):
        from dataclasses import replace
        with SQLiteStore(Path(self.temp.name)/'limited.sqlite3') as store:
            store.create_project(make_project())
            votes=tuple(replace(item,purposes=('induction',)) for item in self.items)
            register_batch(store,PROJECT_ID,self.pairs,votes,expected_revision=1)
            manifest=create_dataset(store,PROJECT_ID,'limited',seed='seed',actor_id='actor-1',
                                    group_by_document=True,expected_revision=store.get_state(PROJECT_ID).revision)
            with self.assertRaises(PersistenceError):
                read_split(store,PROJECT_ID,'limited',manifest_digest=manifest.digest_sha256,split='test',
                           use='confirmatory',actor_id='actor-1',confirmatory=True)
            newer=create_dataset(store,PROJECT_ID,'later',seed='another',actor_id='actor-1',
                                 group_by_document=False,expected_revision=store.get_state(PROJECT_ID).revision)
            self.assertTrue(newer.group_by_document)
            self.assertEqual({x[0]:x[3] for x in manifest.entries},{x[0]:x[3] for x in newer.entries})
