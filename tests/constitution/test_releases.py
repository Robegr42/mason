from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mason.constitution import DraftStatus, Origin, OriginKind, PolicyReference
from mason.constitution.governance import GovernancePolicy
from mason.constitution.governance.review import queue_review
from mason.constitution.persistence import EntityBatch, PersistenceError, SQLiteStore
from mason.constitution.releases.service import prepare_ratification
from mason.constitution.synthesis import SynthesisConfig, synthesize
from tests.constitution.fixtures import PROJECT_ID, make_identities, make_policy, make_project, make_revisions


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = SQLiteStore(Path(temp.name) / 'release.sqlite3')
        self.addCleanup(self.store.close)
        self.policy = GovernancePolicy(project_id=PROJECT_ID, policy_id='policy-release', version='1.0',
            configured_by='admin', assignments=(('admin', ('maintainer',)), ('author', ('contributor',)),
                ('reviewer', ('reviewer',)), ('ratifier', ('ratifier',))),
            permissions=(('validate_draft', 'draft', ('reviewer',)),
                         ('prepare_ratification', 'draft', ('ratifier',)), ('ratify', 'draft', ('ratifier',)),
                         ('activate_release', 'draft', ('ratifier',)), ('withdraw_release', 'draft', ('ratifier',))))
        ref = PolicyReference(policy_id=self.policy.policy_id, version=self.policy.version, digest_sha256=self.policy.digest_sha256)
        self.store.create_project(replace(make_project(), ratification_policy=ref))
        revision = replace(make_revisions()[1], origin=Origin(kind=OriginKind.PARTICIPANT_PROPOSAL), authority_ref=None, review_decision_ids=())
        self.store.commit(PROJECT_ID, EntityBatch(principles=(make_identities()[1],), revisions=(revision,)), expected_revision=1)
        self.store.configure_governance(self.policy, actor_id='admin', event_id='bootstrap', expected_revision=2)
        result = synthesize(PROJECT_ID, [revision.revision_id], SynthesisConfig(policy_ref=make_policy()),
                            self.store.get_state(PROJECT_ID).digest_sha256, store=self.store)
        self.draft_id = result.draft_id
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='review', target_type='draft',
                     target_id=self.draft_id, actor_id='author', event_id='queued', reason='review',
                     expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID, 'review', actor_id='reviewer', event_id='claim',
                                          action='claim', reason='review', expected_revision=self.rev())
        self.store.submit_review(PROJECT_ID, 'review', actor_id='reviewer', event_id='validate',
                                 action='validate_draft', justification='reviewed', expected_revision=self.rev())

    def rev(self): return self.store.get_state(PROJECT_ID).revision

    def test_preparation_requires_authorization_and_validated_report(self):
        revision = self.rev()
        with self.assertRaises(PersistenceError):
            prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='reviewer', event_id='bad',
                                 reason='prepare', expected_revision=revision)
        self.assertEqual(self.rev(), revision)
        prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ready',
                             reason='ready', expected_revision=revision)
        self.assertEqual(self.store.get_draft(PROJECT_ID, self.draft_id).status, DraftStatus.READY_FOR_RATIFICATION)
        with self.assertRaises(PersistenceError):
            prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='again',
                                 reason='prepare', expected_revision=revision)

    def test_ratification_is_atomic_and_requires_explicit_activation(self):
        from mason.constitution.releases.service import ratify
        prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ready',
                             reason='ready', expected_revision=self.rev())
        kwargs = dict(actor_id='ratifier', event_id='ratify-1', release_id='release-1', version='1.0.0',
                      changelog='initial', change_classification='major', reason='approved', expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            ratify(self.store, PROJECT_ID, self.draft_id, confirmed_activation=False, **kwargs)
        with self.assertRaises(PersistenceError):
            ratify(self.store, PROJECT_ID, self.draft_id, confirmed_activation=True, **{**kwargs, 'actor_id':'reviewer'})
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM constitution_releases').fetchone()[0], 0)
        release = ratify(self.store, PROJECT_ID, self.draft_id, confirmed_activation=True, **kwargs)
        self.assertEqual(release.snapshot['behavioral_evaluation'], 'not_run')
        self.assertEqual(self.store._ensure_open().execute('SELECT release_id FROM active_releases').fetchone()[0], 'release-1')
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM ratification_records').fetchone()[0], 1)
        with self.assertRaises(PersistenceError):
            ratify(self.store, PROJECT_ID, self.draft_id, confirmed_activation=True, **kwargs)

    def test_withdrawal_preserves_release_and_cannot_be_reactivated(self):
        from mason.constitution.releases.service import ratify, get_release, active_release, change_active_release, list_release_events
        prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ready', reason='ready', expected_revision=self.rev())
        release = ratify(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ratify', release_id='r1',
                         version='1.0.0', changelog='initial', change_classification='major', reason='approved',
                         expected_revision=self.rev(), confirmed_activation=True)
        change_active_release(self.store, PROJECT_ID, 'r1', actor_id='ratifier', event_id='withdraw', reason='retired',
                              expected_revision=self.rev(), withdraw=True)
        self.assertIsNone(active_release(self.store, PROJECT_ID))
        self.assertEqual(get_release(self.store, PROJECT_ID, 'r1'), release)
        self.assertEqual([e['event_type'] for e in list_release_events(self.store, PROJECT_ID)], ['ratified', 'withdrawn'])
        with self.assertRaises(PersistenceError):
            change_active_release(self.store, PROJECT_ID, 'r1', actor_id='ratifier', event_id='restore', reason='retry', expected_revision=self.rev())

    def test_export_is_reproducible_atomic_and_detects_tampering(self):
        import json
        import subprocess
        from mason.contracts.canonical import sha256_bytes
        from mason.constitution.releases.service import ratify
        from mason.constitution.releases.compile import compile_release, export_release
        prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ready', reason='ready', expected_revision=self.rev())
        ratify(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ratify', release_id='r1',
               version='1.0.0', changelog='initial', change_classification='major', reason='approved', expected_revision=self.rev(), confirmed_activation=True)
        first = compile_release(self.store, PROJECT_ID, 'r1')
        self.assertEqual(first, compile_release(self.store, PROJECT_ID, 'r1'))
        manifest = json.loads(first['manifest.json'])
        self.assertTrue(all(sha256_bytes(first[item['path']]) == item['sha256'] for item in manifest['files']))
        self.assertEqual(json.loads(first['constitution.json']), json.loads(first['constitution.yaml']))
        probe = subprocess.run(['python3', '-c', 'import yaml'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if probe.returncode == 0:
            independent = subprocess.run(['python3', '-c', 'import json,sys,yaml; print(json.dumps(yaml.safe_load(sys.stdin), ensure_ascii=False))'],
                                         input=first['constitution.yaml'], stdout=subprocess.PIPE, check=True)
            self.assertEqual(json.loads(independent.stdout), json.loads(first['constitution.json']))
        # Use a dedicated temporary root whose lifecycle is managed by the test.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(export_release(self.store, PROJECT_ID, 'r1', root=root, package_name='release', dry_run=True), first)
            self.assertEqual(list(root.iterdir()), [])
            package = export_release(self.store, PROJECT_ID, 'r1', root=root, package_name='release')
            self.assertEqual(export_release(self.store, PROJECT_ID, 'r1', root=root, package_name='release'), package)
            (package / 'constitution.md').write_text('tampered')
            with self.assertRaises(FileExistsError):
                export_release(self.store, PROJECT_ID, 'r1', root=root, package_name='release')
            with self.assertRaises(ValueError):
                export_release(self.store, PROJECT_ID, 'r1', root=root, package_name='../escape')
        with self.assertRaises(PersistenceError):
            compile_release(self.store, PROJECT_ID, 'r1', target='public')

    def test_changed_policy_cannot_ratify_prepared_draft(self):
        from mason.constitution.releases.service import ratify
        prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ready', reason='ready', expected_revision=self.rev())
        self.store.configure_governance(replace(self.policy, version='1.1'), actor_id='admin', event_id='policy-change', expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            ratify(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ratify', release_id='r1',
                   version='1.0.0', changelog='initial', change_classification='major', reason='approved', expected_revision=self.rev(), confirmed_activation=True)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM constitution_releases').fetchone()[0], 0)
        self.assertEqual(self.store._ensure_open().execute('SELECT count(*) FROM release_events').fetchone()[0], 0)

    def test_history_and_rollback_preserve_both_releases(self):
        from mason.constitution.releases.service import ratify, active_release, change_active_release, list_releases
        prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ready1', reason='ready', expected_revision=self.rev())
        first = ratify(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ratify1', release_id='r1',
                       version='1.0.0', changelog='initial', change_classification='major', reason='approved', expected_revision=self.rev(), confirmed_activation=True)
        second_draft = synthesize(PROJECT_ID, ['rev-privacy-1'], SynthesisConfig(policy_ref=make_policy(), parent_release_id='r1'),
                                  self.store.get_state(PROJECT_ID).digest_sha256, store=self.store).draft_id
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='review2', target_type='draft', target_id=second_draft,
                     actor_id='author', event_id='queued2', reason='review', expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID, 'review2', actor_id='reviewer', event_id='claim2', action='claim', reason='review', expected_revision=self.rev())
        self.store.submit_review(PROJECT_ID, 'review2', actor_id='reviewer', event_id='validate2', action='validate_draft', justification='reviewed', expected_revision=self.rev())
        prepare_ratification(self.store, PROJECT_ID, second_draft, actor_id='ratifier', event_id='ready2', reason='ready', expected_revision=self.rev())
        kwargs = dict(actor_id='ratifier', event_id='ratify2', release_id='r2', changelog='next', change_classification='minor', reason='approved', expected_revision=self.rev(), confirmed_activation=True)
        with self.assertRaises(PersistenceError):
            ratify(self.store, PROJECT_ID, second_draft, version='1.0.0', **kwargs)
        self.assertEqual(active_release(self.store, PROJECT_ID), first)
        second = ratify(self.store, PROJECT_ID, second_draft, version='1.1.0', **kwargs)
        self.assertEqual(active_release(self.store, PROJECT_ID), second)
        change_active_release(self.store, PROJECT_ID, 'r1', actor_id='ratifier', event_id='rollback', reason='rollback', expected_revision=self.rev())
        self.assertEqual(active_release(self.store, PROJECT_ID), first)
        self.assertEqual(list_releases(self.store, PROJECT_ID), (first, second))

    def test_preview_is_read_only_and_shows_structural_diff(self):
        from mason.constitution.releases import preview_ratification
        state = self.store.get_state(PROJECT_ID)
        preview = preview_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier')
        self.assertEqual(self.store.get_state(PROJECT_ID), state)
        self.assertIsNone(preview['active_release_id'])
        self.assertEqual(preview['diff']['changes'][0]['kind'], 'added')
        self.assertEqual(preview['behavioral_evaluation'], 'not_run')
        with self.assertRaises(PersistenceError):
            preview_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='reviewer')

    def test_cli_preview_ratify_and_export(self):
        import json
        from typer.testing import CliRunner
        from mason.cli import app
        runner = CliRunner()
        path = str(self.store._ensure_open().execute('PRAGMA database_list').fetchone()[2])
        run = lambda *args: runner.invoke(app, ['constitution', *map(str, args)])
        preview = run('ratification-preview', path, PROJECT_ID, self.draft_id, 'ratifier')
        self.assertEqual(preview.exit_code, 0, preview.output)
        self.assertEqual(json.loads(preview.stdout)['draft_id'], self.draft_id)
        ready = run('prepare-ratification', path, PROJECT_ID, self.draft_id, 'ratifier', 'ready', 'ready', self.rev())
        self.assertEqual(ready.exit_code, 0, ready.output)
        args = ('ratify', path, PROJECT_ID, self.draft_id, 'ratifier', 'ratify', 'release-cli', '1.0.0', 'initial', 'major', 'approved', self.rev())
        rejected = run(*args)
        self.assertNotEqual(rejected.exit_code, 0)
        done = run(*args, '--activate')
        self.assertEqual(done.exit_code, 0, done.output)
        with tempfile.TemporaryDirectory() as temp:
            exported = run('export-release', path, PROJECT_ID, 'release-cli', 'ratifier', temp, 'package')
            self.assertEqual(exported.exit_code, 0, exported.output)
            self.assertTrue((Path(temp) / 'package' / 'manifest.json').is_file())

    def test_explicit_policy_binding_enables_existing_project(self):
        from mason.constitution.releases.service import bind_ratification_policy, _authorized
        with tempfile.TemporaryDirectory() as temp, SQLiteStore(Path(temp) / 'legacy.sqlite3') as store:
            store.create_project(make_project())
            revision = replace(make_revisions()[1], origin=Origin(kind=OriginKind.PARTICIPANT_PROPOSAL), authority_ref=None, review_decision_ids=())
            store.commit(PROJECT_ID, EntityBatch(principles=(make_identities()[1],), revisions=(revision,)), expected_revision=1)
            store.configure_governance(self.policy, actor_id='admin', event_id='legacy-bootstrap', expected_revision=2)
            result = synthesize(PROJECT_ID, [revision.revision_id], SynthesisConfig(policy_ref=make_policy()),
                                store.get_state(PROJECT_ID).digest_sha256, store=store)
            with self.assertRaises(PersistenceError):
                _authorized(store, store._ensure_open(), PROJECT_ID, result.draft, 'ratifier', 'ratify')
            before = store.get_state(PROJECT_ID).revision
            with self.assertRaises(PersistenceError):
                bind_ratification_policy(store, PROJECT_ID, actor_id='reviewer', event_id='bad-binding', reason='bind', expected_revision=before)
            bind_ratification_policy(store, PROJECT_ID, actor_id='admin', event_id='bind', reason='bind explicit rules', expected_revision=before)
            self.assertEqual(_authorized(store, store._ensure_open(), PROJECT_ID, result.draft, 'ratifier', 'ratify'), self.policy)

    def test_policy_change_requires_new_report_and_human_revalidation(self):
        from mason.constitution.releases.service import bind_ratification_policy
        from mason.constitution.synthesis import validate_draft_intrinsically
        self.store.configure_governance(replace(self.policy, version='1.1'), actor_id='admin', event_id='policy-change', expected_revision=self.rev())
        bind_ratification_policy(self.store, PROJECT_ID, actor_id='admin', event_id='bind-new', reason='new rules', expected_revision=self.rev())
        validate_draft_intrinsically(PROJECT_ID, self.draft_id, store=self.store, expected_digest=self.store.get_state(PROJECT_ID).digest_sha256)
        with self.assertRaises(PersistenceError):
            prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='too-early', reason='ready', expected_revision=self.rev())
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='review-again', target_type='draft',
                     target_id=self.draft_id, actor_id='author', event_id='queued-again', reason='review new policy', expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID, 'review-again', actor_id='reviewer', event_id='claim-again', action='claim', reason='review', expected_revision=self.rev())
        self.store.submit_review(PROJECT_ID, 'review-again', actor_id='reviewer', event_id='validate-again', action='validate_draft', justification='reviewed again', expected_revision=self.rev())
        prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ready-again', reason='ready', expected_revision=self.rev())
        self.assertEqual(self.store.get_draft(PROJECT_ID, self.draft_id).status, DraftStatus.READY_FOR_RATIFICATION)

    def test_reopen_isolation_and_incomplete_package(self):
        from mason.constitution.releases import ratify, get_release, export_release
        prepare_ratification(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ready', reason='ready', expected_revision=self.rev())
        release = ratify(self.store, PROJECT_ID, self.draft_id, actor_id='ratifier', event_id='ratify', release_id='r1',
                         version='1.0.0', changelog='initial', change_classification='major', reason='approved', expected_revision=self.rev(), confirmed_activation=True)
        path = self.store._ensure_open().execute('PRAGMA database_list').fetchone()[2]
        self.store.close()
        self.store = SQLiteStore(path)
        self.addCleanup(self.store.close)
        self.assertEqual(get_release(self.store, PROJECT_ID, 'r1'), release)
        with self.assertRaises(PersistenceError):
            get_release(self.store, 'another-project', 'r1')
        with tempfile.TemporaryDirectory() as temp:
            package = export_release(self.store, PROJECT_ID, 'r1', root=temp, package_name='package')
            (package / 'graph.json').unlink()
            with self.assertRaises(FileExistsError):
                export_release(self.store, PROJECT_ID, 'r1', root=temp, package_name='package')
