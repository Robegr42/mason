from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typer.testing import CliRunner

from mason.cli import app
from mason.contracts import canonical_json_bytes
from mason.constitution.persistence import SQLiteStore, PersistenceError
from mason.constitution.preferences import import_jsonl, list_annotations
from tests.constitution.fixtures import PROJECT_ID, make_project
from tests.constitution.test_preferences import pair, annotation


class PreferenceImportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.db=self.root/'store.sqlite3'
        self.store=SQLiteStore(self.db); self.addCleanup(self.store.close)
        self.store.create_project(make_project())

    def test_atomic_import_idempotence_and_filters(self):
        p=pair(); a=annotation(p,origin='ai'); path=self.root/'pairs.jsonl'
        path.write_bytes(canonical_json_bytes(p.to_dict())+b'\n'+canonical_json_bytes(a.to_dict())+b'\n')
        state=import_jsonl(self.store,PROJECT_ID,path,expected_revision=1)
        self.assertEqual(import_jsonl(self.store,PROJECT_ID,path,expected_revision=state.revision),state)
        self.assertEqual(len(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction',origin='ai',scenario_id=p.scenario_id)),1)
        self.assertEqual(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction',origin='human'),())
        bad=pair(2); path.write_bytes(canonical_json_bytes(bad.to_dict())+b'\n{"record_type":"unknown"}\n')
        with self.assertRaises(ValueError): import_jsonl(self.store,PROJECT_ID,path,expected_revision=state.revision)
        self.assertEqual(self.store.get_state(PROJECT_ID),state)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM preference_pairs').fetchone()[0],1)
        with self.assertRaises(PersistenceError):
            path.write_bytes(canonical_json_bytes(bad.to_dict())+b'\n')
            import_jsonl(self.store,PROJECT_ID,path,expected_revision=1)
        self.assertEqual(self.store.get_state(PROJECT_ID),state)

    def test_invalid_schema_cross_project_and_private_cli_summary(self):
        p=pair(); a=annotation(p); path=self.root/'pairs.jsonl'
        payload=p.to_dict(); payload['schema_version']='9.0'
        path.write_bytes(canonical_json_bytes(payload)+b'\n')
        with self.assertRaises(ValueError): import_jsonl(self.store,PROJECT_ID,path,expected_revision=1)
        path.write_bytes(canonical_json_bytes(p.to_dict())+b'\n'+canonical_json_bytes(a.to_dict())+b'\n')
        import_jsonl(self.store,PROJECT_ID,path,expected_revision=1)
        result=CliRunner().invoke(app,['constitution','preferences','summary',str(self.db),PROJECT_ID,'actor-1','induction'])
        self.assertEqual(result.exit_code,0,result.output)
        self.assertEqual(json.loads(result.stdout)['count'],1)
        self.assertNotIn(p.prompt,result.stdout); self.assertNotIn(p.responses[0].text,result.stdout)
        result=CliRunner().invoke(app,['constitution','preferences','summary',str(self.db),PROJECT_ID,'other','induction'])
        self.assertEqual(json.loads(result.stdout)['count'],0)

    def test_jsonl_reference_errors_and_consent_events_are_atomic(self):
        from dataclasses import replace
        from mason.constitution.preferences import ConsentEvent
        p=pair(); a=annotation(p,origin='synthetic_fixture'); path=self.root/'batch.jsonl'
        event=ConsentEvent(project_id=PROJECT_ID,event_id='withdraw-1',annotation_id=a.annotation_id,
            actor_pseudonym=a.actor_pseudonym,timestamp_utc='2026-12-25T02:00:00Z',
            purposes=(),visibility='private',withdrawn=True)
        path.write_bytes(b'\n'.join(canonical_json_bytes(x.to_dict()) for x in (p,a,event))+b'\n')
        state=import_jsonl(self.store,PROJECT_ID,path,expected_revision=1)
        self.assertEqual(list_annotations(self.store,PROJECT_ID,actor_id='actor-1',purpose='induction'),())
        other=replace(pair(2),project_id='another-project')
        path.write_bytes(canonical_json_bytes(other.to_dict())+b'\n')
        with self.assertRaises(ValueError): import_jsonl(self.store,PROJECT_ID,path,expected_revision=state.revision)
        self.assertEqual(self.store.get_state(PROJECT_ID),state)
        path.write_bytes(b'{"record_type":"preference_pair","record_type":"preference_pair"}\n')
        with self.assertRaises(ValueError): import_jsonl(self.store,PROJECT_ID,path,expected_revision=state.revision)

    def test_cli_freeze_hides_test_choice_breakdown(self):
        pairs=tuple(pair(i) for i in range(1,5))
        votes=tuple(annotation(p,i) for i,p in enumerate(pairs,1))
        path=self.root/'freeze.jsonl'
        path.write_bytes(b'\n'.join(canonical_json_bytes(x.to_dict()) for x in (*pairs,*votes))+b'\n')
        import_jsonl(self.store,PROJECT_ID,path,expected_revision=1)
        rev=str(self.store.get_state(PROJECT_ID).revision)
        result=CliRunner().invoke(app,['constitution','preferences','freeze',str(self.db),PROJECT_ID,'dataset-cli','actor-1','seed',rev])
        self.assertEqual(result.exit_code,0,result.output)
        output=json.loads(result.stdout)
        self.assertGreater(output['test_count'],0)
        self.assertTrue(all(count[0] != 'test' for count in output['counts']))
        summary=CliRunner().invoke(app,['constitution','preferences','summary',str(self.db),PROJECT_ID,'actor-1','induction'])
        self.assertTrue(json.loads(summary.stdout)['requires_split_access'])
