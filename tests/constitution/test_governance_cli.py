from __future__ import annotations
from dataclasses import replace
from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import unittest

from mason.constitution import CandidateStatus
from mason.constitution.governance import GovernancePolicy, ReviewTask
from mason.constitution.persistence import EntityBatch, SQLiteStore
from mason.contracts.canonical import canonical_sha256
from tests.constitution.fixtures import PROJECT_ID, make_project, make_candidate


@unittest.skipUnless(find_spec('typer') and find_spec('rich'), 'CLI dependencies unavailable')
class GovernanceCLITests(unittest.TestCase):
    def test_local_cli_review_flow(self):
        from typer.testing import CliRunner
        from mason.cli import app
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'cli.sqlite'
            with SQLiteStore(path) as store:
                store.create_project(make_project())
                candidate=replace(make_candidate(),status=CandidateStatus.UNDER_REVIEW)
                store.commit(PROJECT_ID,EntityBatch(candidates=(candidate,)),expected_revision=1)
                policy=GovernancePolicy(project_id=PROJECT_ID,policy_id='policy',version='1.0',configured_by='admin',
                    assignments=(('admin',('maintainer',)),('author',('contributor',)),('reviewer',('reviewer',))),
                    permissions=(('approve','candidate',('reviewer',)),))
                store.configure_governance(policy,actor_id='admin',event_id='bootstrap',expected_revision=2)
                task=ReviewTask(project_id=PROJECT_ID,task_id='task-1',target_type='candidate',target_id=candidate.candidate_id,
                    target_digest=canonical_sha256(candidate.to_dict()),policy_digest=policy.digest_sha256,created_by='author',reason='revisión',snapshot_digest=store.get_state(PROJECT_ID).digest_sha256)
                store.create_review_task(task,event_id='created',expected_revision=3)
            runner=CliRunner()
            result=runner.invoke(app,['constitution','review','list',str(path),PROJECT_ID,'reviewer'])
            self.assertEqual(result.exit_code,0,result.output)
            self.assertEqual(json.loads(result.output)[0]['task_id'],'task-1')
            result=runner.invoke(app,['constitution','review','claim',str(path),PROJECT_ID,'task-1','reviewer','claim-1','revisar','4'])
            self.assertEqual(result.exit_code,0,result.output)
            self.assertEqual(json.loads(result.output)['revision'],5)
            result=runner.invoke(app,['constitution','review','decide',str(path),PROJECT_ID,'task-1','reviewer','decision-1','approve','aprobado','5'])
            self.assertEqual(result.exit_code,0,result.output)
            with SQLiteStore(path) as store:
                self.assertEqual(store.get_candidate(PROJECT_ID,candidate.candidate_id).status,CandidateStatus.APPROVED)
