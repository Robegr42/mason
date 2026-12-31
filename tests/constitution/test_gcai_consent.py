import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from mason.constitution.gcai.permissions import StatementPermission, record_permission, permitted_statement
from mason.constitution.gcai.inputs import freeze_inputs, read_train_inputs
from mason.constitution.governance import GovernancePolicy
from mason.constitution.governance.artifacts import StatementInput
from mason.constitution.persistence import SQLiteStore, PersistenceError
from mason.constitution.preferences.service import register_batch
from mason.constitution.preferences.splits import create_dataset
from tests.constitution.fixtures import PROJECT_ID, make_project
from tests.constitution.test_preferences import pair, annotation


class GCAIConsentFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = SQLiteStore(Path(self.temp.name) / 'gcai.db')
        self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        policy = GovernancePolicy(project_id=PROJECT_ID, policy_id='policy', version='1.0', configured_by='admin',
            assignments=(('admin',('maintainer',)),('actor-1',('contributor',)),('other',('contributor',))),
            permissions=(('submit_statement','statement',('contributor',)),))
        self.store.configure_governance(policy, actor_id='admin', event_id='bootstrap', expected_revision=1)
        self.statement = StatementInput(project_id=PROJECT_ID, statement_id='value-1', actor_id='actor-1',
            text='Respeto y claridad', channel='value', consent=True, visibility='private')
        self.store.record_statement(self.statement, actor_id='actor-1', event_id='statement-event', expected_revision=self.rev())
        self.pairs = tuple(pair(i) for i in range(1, 7))
        self.votes = tuple(replace(annotation(p, i), reason='Prefiero claridad') for i,p in enumerate(self.pairs,1))
        register_batch(self.store, PROJECT_ID, self.pairs, self.votes, expected_revision=self.rev())
        self.dataset = create_dataset(self.store, PROJECT_ID, 'dataset', seed='s', actor_id='actor-1', expected_revision=self.rev())

    def rev(self):
        return self.store.get_state(PROJECT_ID).revision

    def permission(self, event_id, purposes=('evaluation','induction'), revoked=False, actor='actor-1'):
        return StatementPermission(project_id=PROJECT_ID, event_id=event_id, statement_id='value-1',
            statement_digest=self.statement.digest_sha256, actor_id=actor, purposes=purposes, revoked=revoked)


class GCAIConsentTests(GCAIConsentFixture):
    def test_permission_required_and_revocation_invalidates_manifest(self):
        with self.assertRaises(PersistenceError):
            freeze_inputs(self.store, project_id=PROJECT_ID, dataset_id='dataset', manifest_digest=self.dataset.digest_sha256,
                actor_id='actor-1', input_id='missing', statement_ids=('value-1',), seed='s', expected_revision=self.rev())
        record_permission(self.store, self.permission('grant'), expected_revision=self.rev())
        manifest = freeze_inputs(self.store, project_id=PROJECT_ID, dataset_id='dataset', manifest_digest=self.dataset.digest_sha256,
            actor_id='actor-1', input_id='inputs', statement_ids=('value-1',), seed='s', expected_revision=self.rev())
        self.assertTrue(manifest['reasons'])
        read_train_inputs(self.store, project_id=PROJECT_ID, input_id='inputs', actor_id='actor-1')
        record_permission(self.store, self.permission('revoke', purposes=(), revoked=True), expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            read_train_inputs(self.store, project_id=PROJECT_ID, input_id='inputs', actor_id='actor-1')

    def test_actor_mismatch_and_supersession(self):
        with self.assertRaises(PersistenceError):
            record_permission(self.store, self.permission('wrong', actor='other'), expected_revision=self.rev())
        record_permission(self.store, self.permission('grant'), expected_revision=self.rev())
        child = replace(self.statement, statement_id='value-2', parent_statement_id='value-1')
        self.store.record_statement(child, actor_id='actor-1', event_id='revised', expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            freeze_inputs(self.store, project_id=PROJECT_ID, dataset_id='dataset', manifest_digest=self.dataset.digest_sha256,
                actor_id='actor-1', input_id='stale', statement_ids=('value-1',), seed='s', expected_revision=self.rev())

    def test_only_written_human_reasons_are_used_including_nonbinary(self):
        store = SQLiteStore(Path(self.temp.name) / 'reasons.db')
        self.addCleanup(store.close)
        store.create_project(make_project())
        pairs = tuple(pair(i) for i in range(21, 27))
        votes = []
        for i, p in enumerate(pairs, 21):
            votes.append(replace(annotation(p, i), annotation_id=f'human-{i}', choice='tie', reason='Las dos respuestas tienen límites'))
            votes.append(replace(annotation(p, i), annotation_id=f'empty-{i}', reason=None))
            votes.append(replace(annotation(p, i), annotation_id=f'ai-{i}', origin='ai', reason='No es testimonio humano'))
        register_batch(store, PROJECT_ID, pairs, tuple(votes), expected_revision=1)
        dataset = create_dataset(store, PROJECT_ID, 'reasons', seed='s', actor_id='actor-1', expected_revision=store.get_state(PROJECT_ID).revision)
        manifest = freeze_inputs(store, project_id=PROJECT_ID, dataset_id='reasons', manifest_digest=dataset.digest_sha256,
            actor_id='actor-1', input_id='inputs', statement_ids=(), seed='s', expected_revision=store.get_state(PROJECT_ID).revision)
        self.assertTrue(manifest['reasons'])
        self.assertTrue(all(x['annotation_id'].startswith('human-') and x['choice'] == 'tie' for x in manifest['reasons']))
        self.assertGreater(manifest['excluded']['no_reason'], 0)
        self.assertGreater(manifest['excluded']['non_human'], 0)

    def test_statement_linked_across_splits_is_rejected(self):
        store = SQLiteStore(Path(self.temp.name) / 'cross.db')
        self.addCleanup(store.close)
        store.create_project(make_project())
        policy = GovernancePolicy(project_id=PROJECT_ID, policy_id='cross-policy', version='1.0', configured_by='admin',
            assignments=(('admin',('maintainer',)),('actor-1',('contributor',))),
            permissions=(('submit_statement','statement',('contributor',)),))
        store.configure_governance(policy, actor_id='admin', event_id='bootstrap', expected_revision=1)
        store.record_statement(self.statement, actor_id='actor-1', event_id='record', expected_revision=store.get_state(PROJECT_ID).revision)
        permission = self.permission('grant')
        record_permission(store, permission, expected_revision=store.get_state(PROJECT_ID).revision)
        pairs = tuple(pair(i) for i in range(31, 37))
        votes = tuple(replace(annotation(p, i), reason='respeto', value_refs=(('value-1',self.statement.digest_sha256),))
                      for i,p in enumerate(pairs,31))
        register_batch(store, PROJECT_ID, pairs, votes, expected_revision=store.get_state(PROJECT_ID).revision)
        dataset = create_dataset(store, PROJECT_ID, 'cross', seed='s', actor_id='actor-1', expected_revision=store.get_state(PROJECT_ID).revision)
        with self.assertRaises(PersistenceError):
            freeze_inputs(store, project_id=PROJECT_ID, dataset_id='cross', manifest_digest=dataset.digest_sha256,
                actor_id='actor-1', input_id='inputs', statement_ids=('value-1',), seed='s', expected_revision=store.get_state(PROJECT_ID).revision)
