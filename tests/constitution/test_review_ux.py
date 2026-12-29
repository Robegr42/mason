from __future__ import annotations

from dataclasses import replace
from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mason.constitution import CandidateStatus, Modality, ReviewStatus, Scope
from mason.constitution.active_learning.models import SelectionPolicy
from mason.constitution.active_learning.pool import create_pool
from mason.constitution.active_learning.rounds import freeze_round
from mason.constitution.active_learning.service import cancel_round, queue_round
from mason.constitution.conflicts import analyze_project, save_witness
from mason.constitution.governance import CaseDecision, GovernancePolicy, StatementInput
from mason.constitution.governance.query import review_task_detail, review_task_listing
from mason.constitution.governance.review import queue_conflict, queue_review
from mason.constitution.persistence import EntityBatch, PersistenceError, SQLiteStore
from mason.contracts import exact_text_sha256
from mason.contracts.canonical import canonical_sha256
from tests.constitution.fixtures import (
    PROJECT_ID, make_candidate, make_identities, make_project, make_revisions,
)
from tests.contracts.fixtures import make_evidence_span, make_source_record


def make_policy(*, assignments=None, permissions=None, separate_author=True):
    assignments = assignments or (
        ('admin', ('maintainer',)),
        ('author', ('contributor',)),
        ('reviewer', ('reviewer',)),
        ('observer', ('observer',)),
    )
    permissions = permissions if permissions is not None else (
        ('approve', 'candidate', ('reviewer',)),
        ('reject', 'candidate', ('reviewer',)),
        ('approve', 'principle_revision', ('reviewer',)),
        ('reject', 'principle_revision', ('reviewer',)),
        ('confirm_conflict', 'conflict', ('reviewer',)),
        ('open_conflict', 'conflict', ('reviewer',)),
        ('resolve_conflict', 'conflict', ('reviewer',)),
        ('dismiss_conflict', 'conflict', ('reviewer',)),
        ('decide_case', 'case', ('reviewer',)),
        ('submit_statement', 'statement', ('contributor',)),
        ('edit', 'principle_revision', ('contributor',)),
    )
    return GovernancePolicy(
        project_id=PROJECT_ID, policy_id='policy-ux', version='1.0', configured_by='admin',
        assignments=tuple(assignments), permissions=tuple(permissions),
        separate_author=separate_author,
    )


class ReviewUXBase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'review-ux.sqlite'
        self.store = SQLiteStore(self.path)
        self.addCleanup(self.store.close)
        self.store.create_project(make_project())

    def rev(self):
        return self.store.get_state(PROJECT_ID).revision

    def configure(self, policy):
        self.store.configure_governance(policy, actor_id='admin', event_id='bootstrap',
                                        expected_revision=self.rev())
        return policy

    def candidate_task(self):
        candidate = replace(make_candidate(), status=CandidateStatus.UNDER_REVIEW)
        self.store.commit(PROJECT_ID, EntityBatch(candidates=(candidate,)), expected_revision=self.rev())
        policy = self.configure(make_policy())
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='task-1',
            target_type='candidate', target_id=candidate.candidate_id, actor_id='author',
            event_id='queued', reason='revisar candidato', expected_revision=self.rev(),
            priority=80, options=('aprobar', 'rechazar'))
        return candidate, policy

    def revision_fixture(self):
        first, second = make_revisions()
        scope = Scope(profiles=('general',))
        first = replace(first, text='El sistema debe proteger datos privados', modality=Modality.OBLIGATION,
            scope=scope, conditions=(), exceptions=(), review_decision_ids=(),
            review_status=ReviewStatus.PROPOSED)
        second = replace(second, text='El sistema no debe proteger datos privados', modality=Modality.PROHIBITION,
            type=first.type, scope=scope, conditions=(), exceptions=(), review_decision_ids=(),
            review_status=ReviewStatus.PROPOSED)
        self.store.commit(PROJECT_ID, EntityBatch(sources=(make_source_record(),),
            evidence_spans=(make_evidence_span(), make_evidence_span(with_excerpt=False)),
            principles=make_identities(), revisions=(first, second)), expected_revision=self.rev())
        policy = self.configure(make_policy())
        return first, second, scope, policy


class ReviewUXServiceTests(ReviewUXBase):
    def test_listing_and_detail_show_context_and_hide_private_statement(self):
        first, second, scope, policy = self.revision_fixture()
        public = StatementInput(project_id=PROJECT_ID, statement_id='stmt-public', actor_id='author',
            text='aportación pública visible', channel='local', consent=True, visibility='project')
        private = StatementInput(project_id=PROJECT_ID, statement_id='stmt-private', actor_id='author',
            text='texto privado secreto', channel='local', consent=True, visibility='private')
        for index, statement in enumerate((public, private), 1):
            self.store.record_statement(statement, actor_id='author', event_id=f'stmt-event-{index}',
                                        expected_revision=self.rev())
        child = replace(first, revision_id='rev-child', parent_revision_id=first.revision_id,
            text='El sistema debe proteger datos privados con cuidado',
            rationale='Motivo revisado para probar diferencias.', authority_ref=None)
        self.store.apply_editorial_transformation(PROJECT_ID, actor_id='author', event_id='rewrite-event',
            transformation_id='rewrite-1', operation='rewrite', reason='claridad',
            input_revision_ids=(first.revision_id,),
            statement_ids=(public.statement_id, private.statement_id),
            new_identities=(), new_revisions=(child,), expected_revision=self.rev())
        public_child = replace(public, statement_id='stmt-public-v2',
            parent_statement_id=public.statement_id, objections=('objeción pública visible',))
        private_child = replace(private, statement_id='stmt-private-v2',
            parent_statement_id=private.statement_id, objections=('objeción privada secreta',))
        self.store.record_statement(public_child, actor_id='author', event_id='stmt-public-v2-event',
                                    expected_revision=self.rev())
        self.store.record_statement(private_child, actor_id='author', event_id='stmt-private-v2-event',
                                    expected_revision=self.rev())
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='revision-task',
            target_type='principle_revision', target_id=child.revision_id, actor_id='admin',
            event_id='queue-revision', reason='revisar reformulación', expected_revision=self.rev(),
            priority=65, options=('aprobar', 'rechazar'))
        before_revision = self.rev()
        before_digest = self.store.get_state(PROJECT_ID).digest_sha256

        listing = review_task_listing(self.store, PROJECT_ID, actor_id='reviewer')
        item = next(row for row in listing if row['task_id'] == 'revision-task')
        self.assertEqual(item['priority'], 65)
        self.assertEqual(item['target_digest'], canonical_sha256(child.to_dict()))
        self.assertEqual(item['policy']['version'], '1.0')
        self.assertEqual(item['policy']['digest_sha256'], policy.digest_sha256)
        self.assertTrue(item['policy']['current_for_task'])
        self.assertIn('author', item['known_authors'])
        self.assertEqual(item['options'], ['aprobar', 'rechazar'])
        self.assertEqual(item['source_ids'], ['src-demo-1'])
        self.assertIn('CONSENT_OR_VISIBILITY', item['diagnostic_codes'])

        detail = review_task_detail(self.store, PROJECT_ID, 'revision-task', actor_id='reviewer')
        self.assertEqual(detail['task']['task_id'], 'revision-task')
        self.assertEqual(detail['state'], 'queued')
        self.assertEqual(detail['task']['target_digest'], canonical_sha256(child.to_dict()))
        self.assertEqual(detail['policy']['permitted_actions'], ['approve', 'reject'])
        self.assertIn('author', detail['authorship']['known_target_authors'])
        self.assertEqual(detail['evidence']['authorized_count'], 1)
        span = detail['evidence']['spans'][0]
        self.assertTrue(span['authorized'])
        self.assertEqual(span['span']['excerpt'], 'La evidencia debe reconocerse.')
        self.assertTrue(span['span']['excerpt_available'])

        statements = {row['statement_id']: row for row in detail['statements']}
        self.assertTrue(statements['stmt-public']['text_visible'])
        self.assertEqual(statements['stmt-public']['text'], 'aportación pública visible')
        public_objections = [item for version in statements['stmt-public']['versions']
                             for item in version['objections']]
        self.assertEqual(public_objections, ['objeción pública visible'])
        self.assertEqual(len(statements['stmt-public']['versions']), 2)
        self.assertFalse(statements['stmt-private']['text_visible'])
        self.assertFalse(statements['stmt-private']['objections_visible'])
        self.assertNotIn('text', statements['stmt-private'])
        self.assertNotIn('objections', statements['stmt-private'])
        self.assertNotIn('versions', statements['stmt-private'])

        differences = detail['differences']
        self.assertTrue(differences['available'])
        self.assertEqual(differences['kind'], 'parent_revision')
        self.assertIn('text', differences['changed_fields'])
        self.assertIn('rationale', differences['changed_fields'])
        self.assertEqual(differences['changed_fields']['text']['after'],
                         'El sistema debe proteger datos privados con cuidado')
        self.assertNotIn('texto privado secreto', json.dumps(detail, ensure_ascii=False))
        self.assertNotIn('objeción privada secreta', json.dumps(detail, ensure_ascii=False))
        self.assertFalse(detail['freshness']['fresh'])
        self.assertEqual(detail['freshness']['diagnostics'][0]['code'], 'CONSENT_OR_VISIBILITY')
        self.assertEqual(self.rev(), before_revision)
        self.assertEqual(self.store.get_state(PROJECT_ID).digest_sha256, before_digest)

        author_detail = review_task_detail(self.store, PROJECT_ID, 'revision-task', actor_id='author')
        author_statements = {row['statement_id']: row for row in author_detail['statements']}
        self.assertTrue(author_statements['stmt-private']['text_visible'])
        self.assertEqual(author_statements['stmt-private']['text'], 'texto privado secreto')
        private_objections = [item for version in author_statements['stmt-private']['versions']
                              for item in version['objections']]
        self.assertEqual(private_objections, ['objeción privada secreta'])

    def test_revoked_consent_hides_earlier_statement_from_reviewer(self):
        first, second, scope, policy = self.revision_fixture()
        statement = StatementInput(project_id=PROJECT_ID, statement_id='stmt-visible', actor_id='author',
            text='texto retirable', channel='local', consent=True, visibility='project')
        self.store.record_statement(statement, actor_id='author', event_id='stmt-event',
                                    expected_revision=self.rev())
        child = replace(first, revision_id='rev-derived', parent_revision_id=first.revision_id,
            authority_ref=None)
        self.store.apply_editorial_transformation(PROJECT_ID, actor_id='author', event_id='rewrite',
            transformation_id='rewrite-consent', operation='rewrite', reason='derivar',
            input_revision_ids=(first.revision_id,), statement_ids=(statement.statement_id,),
            new_identities=(), new_revisions=(child,), expected_revision=self.rev())
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='consent-task',
            target_type='principle_revision', target_id=child.revision_id, actor_id='admin',
            event_id='queue-consent', reason='revisar', expected_revision=self.rev())
        withdrawn = replace(statement, statement_id='stmt-withdrawn',
            parent_statement_id=statement.statement_id, consent=False, visibility='private')
        self.store.record_statement(withdrawn, actor_id='author', event_id='withdraw',
                                    expected_revision=self.rev())
        detail = review_task_detail(self.store, PROJECT_ID, 'consent-task', actor_id='reviewer')
        statements = {row['statement_id']: row for row in detail['statements']}
        self.assertFalse(statements['stmt-visible']['text_visible'])
        self.assertNotIn('text', statements['stmt-visible'])
        self.assertNotIn('texto retirable', json.dumps(detail, ensure_ascii=False))
        self.assertIn('CONSENT_OR_VISIBILITY',
                      [row['code'] for row in detail['freshness']['diagnostics']])

    def test_conflict_detail_shows_analysis_witness_case_dissent_and_differences(self):
        first, second, scope, policy = self.revision_fixture()
        result = analyze_project(store=self.store, project_id=PROJECT_ID, run_id='conflict-run',
                                 policy_sha256=policy.digest_sha256)
        analysis = result.analyses[0]
        save_witness(store=self.store, project_id=PROJECT_ID, run_id='conflict-run',
            analysis_id=analysis.analysis_id, witness_id='witness-1',
            policy_sha256=policy.digest_sha256, scope=scope, facts=('hecho sintético',),
            predicates=('conducta A', 'conducta B'), condition_truth={}, exception_truth={})
        case = CaseDecision(project_id=PROJECT_ID, case_id='case-dissent', actor_id='reviewer',
            policy_digest=policy.digest_sha256,
            revision_refs=((first.revision_id, canonical_sha256(first.to_dict())),
                           (second.revision_id, canonical_sha256(second.to_dict()))),
            facts=('hecho',), omitted_facts=(), conditions=first.conditions + second.conditions,
            exceptions=first.exceptions + second.exceptions, outcome='mantener disenso',
            justification='razón humana explícita', alternatives=('alternativa A',),
            dissent=('disenso explícito minoritario',), conflict_id=analysis.conflict_id)
        self.store.record_case_decision(case, actor_id='reviewer', event_id='case-event',
                                        expected_revision=self.rev())
        queue_conflict(store=self.store, project_id=PROJECT_ID, run_id='conflict-run',
            analysis_id=analysis.analysis_id, task_id='conflict-task', actor_id='author',
            event_id='queue-conflict', expected_revision=self.rev(),
            policy_sha256=policy.digest_sha256)
        detail = review_task_detail(self.store, PROJECT_ID, 'conflict-task', actor_id='reviewer')
        conflict = detail['conflict']
        self.assertTrue(conflict['available'])
        self.assertEqual(conflict['conflict']['conflict_id'], analysis.conflict_id)
        self.assertEqual(len(conflict['analyses']), 1)
        self.assertTrue(conflict['analyses'][0]['run_current'])
        self.assertTrue(conflict['analyses'][0]['suggestions'])
        self.assertTrue(conflict['analyses'][0]['reasons'])
        self.assertEqual(len(conflict['witnesses']), 1)
        self.assertEqual(conflict['witnesses'][0]['witness']['validity'], 'valid')
        self.assertEqual(len(detail['cases']), 1)
        self.assertEqual(detail['cases'][0]['dissent'], ['disenso explícito minoritario'])
        self.assertEqual(detail['cases'][0]['justification'], 'razón humana explícita')
        self.assertTrue(detail['cases'][0]['current'])
        self.assertTrue(detail['differences']['available'])
        self.assertEqual(detail['differences']['kind'], 'conflict_revisions')
        self.assertIn('text', detail['differences']['pairs'][0]['changed_fields'])
        evidence = {row['span_id']: row for row in detail['evidence']['spans']}
        self.assertTrue(evidence['span-honesty-1']['span']['excerpt_available'])
        self.assertEqual(evidence['span-honesty-1']['span']['excerpt'], 'La evidencia debe reconocerse.')
        self.assertFalse(evidence['span-privacy-1']['span']['excerpt_available'])
        self.assertIsNone(evidence['span-privacy-1']['span']['excerpt'])
        self.assertNotIn('texto no incluido', json.dumps(detail, ensure_ascii=False))
        serialized = json.dumps(detail, ensure_ascii=False).casefold()
        self.assertNotIn('quorum', serialized)
        self.assertNotIn('"votes"', serialized)
        self.assertTrue(detail['freshness']['fresh'])
        # No decision is created by inspecting a conflict task or its witness.
        self.assertEqual(self.store.list_decisions(PROJECT_ID), ())

    def test_historical_revision_detail_and_diagnostics_explain_successor(self):
        first, second, scope, policy = self.revision_fixture()
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='historical-task',
            target_type='principle_revision', target_id=first.revision_id, actor_id='admin',
            event_id='queue-historical', reason='revisar original', expected_revision=self.rev())
        child = replace(first, revision_id='rev-successor', parent_revision_id=first.revision_id,
            authority_ref=None)
        self.store.apply_editorial_transformation(PROJECT_ID, actor_id='author', event_id='rewrite-hist',
            transformation_id='rewrite-history', operation='rewrite', reason='sucesora',
            input_revision_ids=(first.revision_id,), statement_ids=(), new_identities=(),
            new_revisions=(child,), expected_revision=self.rev())
        detail = review_task_detail(self.store, PROJECT_ID, 'historical-task', actor_id='reviewer')
        self.assertFalse(detail['freshness']['fresh'])
        codes = [row['code'] for row in detail['freshness']['diagnostics']]
        self.assertIn('TARGET_HISTORICAL', codes)
        self.assertIn('--target-id', detail['freshness']['reopen_hint'])
        self.assertEqual(detail['target']['id'], first.revision_id)
        self.assertFalse(detail['differences']['available'])
        self.assertIn('padre', detail['differences']['reason'])

    def test_active_inquiry_detail_lists_statement_responses_without_votes(self):
        with SQLiteStore(self.path.parent / 'active-ux.sqlite') as store:
            store.create_project(make_project())
            candidates = tuple(replace(make_candidate(), candidate_id=f'candidate-{i}') for i in range(1, 7))
            store.commit(PROJECT_ID, EntityBatch(candidates=candidates), expected_revision=1)
            policy = GovernancePolicy(project_id=PROJECT_ID, policy_id='policy-active', version='1.0',
                configured_by='admin',
                assignments=(('admin', ('maintainer',)), ('reviewer', ('reviewer',))),
                permissions=(('answer_inquiry', 'active_inquiry', ('reviewer',)),
                             ('submit_statement', 'statement', ('reviewer',))))
            store.configure_governance(policy, actor_id='admin', event_id='bootstrap', expected_revision=2)
            create_pool(store, project_id=PROJECT_ID, pool_id='pool', actor_id='admin',
                targets=tuple(('candidate', c.candidate_id) for c in candidates),
                expected_revision=store.get_state(PROJECT_ID).revision)
            freeze_round(store, project_id=PROJECT_ID, pool_id='pool', round_id='round-1', actor_id='admin',
                policy=SelectionPolicy(max_questions=4, control_quota=2, max_per_family=1, max_rounds=2),
                seed='seed', expected_revision=store.get_state(PROJECT_ID).revision)
            task = queue_round(store, project_id=PROJECT_ID, round_id='round-1', actor_id='admin',
                               expected_revision=store.get_state(PROJECT_ID).revision)[0]
            detail = review_task_detail(store, PROJECT_ID, task.task_id, actor_id='reviewer')
            self.assertTrue(detail['active_inquiry']['available'])
            self.assertIn('question', detail['active_inquiry'])
            self.assertIn('options', detail['active_inquiry'])
            self.assertNotIn('quorum', json.dumps(detail, ensure_ascii=False).casefold())
            self.assertNotIn('"votes"', json.dumps(detail, ensure_ascii=False).casefold())


@unittest.skipUnless(find_spec('typer') and find_spec('rich'), 'CLI dependencies unavailable')
class ReviewUXCLITests(ReviewUXBase):
    def invoke(self, *args, input=None):
        from typer.testing import CliRunner
        from mason.cli import app
        return CliRunner().invoke(app, list(args), input=input)

    def test_cli_list_detail_and_noninteractive_flow_keep_existing_contract(self):
        candidate, policy = self.candidate_task()
        result = self.invoke('constitution', 'review', 'list', str(self.path), PROJECT_ID, 'reviewer')
        self.assertEqual(result.exit_code, 0, result.output)
        listed = json.loads(result.output)
        self.assertEqual(listed[0]['task_id'], 'task-1')
        self.assertEqual(listed[0]['priority'], 80)
        self.assertEqual(listed[0]['target_type'], 'candidate')
        self.assertEqual(listed[0]['policy']['policy_id'], 'policy-ux')
        result = self.invoke('constitution', 'review', 'detail', str(self.path), PROJECT_ID, 'task-1', 'reviewer')
        self.assertEqual(result.exit_code, 0, result.output)
        detail = json.loads(result.output)
        self.assertEqual(detail['task']['task_id'], 'task-1')
        self.assertEqual(detail['policy']['version'], '1.0')
        self.assertEqual(detail['evidence'], {'source_ids': [], 'span_count': 0, 'all_authorized': True,
                                              'authorized_count': 0, 'hidden_or_unavailable_count': 0, 'spans': []})
        # claim/defer/resume/decide preserve the former arguments and output session keys.
        for command, expected in (('claim', 'claim-1'), ('defer', 'defer-1'), ('resume', 'resume-1')):
            result = self.invoke('constitution', 'review', command, str(self.path), PROJECT_ID,
                                 'task-1', 'reviewer', expected, 'razón ' + command, str(self.rev()))
            self.assertEqual(result.exit_code, 0, result.output)
            payload = json.loads(result.output)
            self.assertEqual(payload['action'], command)
            self.assertIn('revision', payload)
            self.assertIn('digest', payload)
        result = self.invoke('constitution', 'review', 'decide', str(self.path), PROJECT_ID,
                             'task-1', 'reviewer', 'decision-1', 'approve',
                             'justificación humana explícita', str(self.rev()))
        self.assertEqual(result.exit_code, 0, result.output)
        payload = json.loads(result.output)
        self.assertEqual(payload['action'], 'approve')
        self.assertEqual(self.store.get_candidate(PROJECT_ID, candidate.candidate_id).status,
                         CandidateStatus.APPROVED)
        detail = json.loads(self.invoke('constitution', 'review', 'detail', str(self.path),
                                        PROJECT_ID, 'task-1', 'reviewer').output)
        self.assertEqual(detail['state'], 'decided')
        self.assertEqual(detail['review_decisions'][0]['justification'], 'justificación humana explícita')
        self.assertEqual([e['event_type'] for e in detail['events']],
                         ['queued', 'claim', 'defer', 'resume', 'decided'])
        self.assertEqual([e['details'].get('reason') for e in detail['events'][1:4]],
                         ['razón claim', 'razón defer', 'razón resume'])

    def test_cli_stale_cas_and_historical_policy_reopen_without_overwrite(self):
        candidate, policy = self.candidate_task()
        before = self.store.get_state(PROJECT_ID)
        result = self.invoke('constitution', 'review', 'claim', str(self.path), PROJECT_ID,
                             'task-1', 'reviewer', 'claim-bad', 'revisar', '999')
        self.assertNotEqual(result.exit_code, 0)
        payload = json.loads(result.output)
        self.assertEqual(payload['error']['code'], 'STALE_REVISION')
        self.assertEqual(payload['error']['current_revision'], before.revision)
        self.assertEqual(payload['error']['expected_revision'], 999)
        self.assertIn('CAS', payload['error']['explanation'])
        self.assertFalse(payload['error']['reopen']['required'])
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'task-1')[1], 'queued')
        self.assertEqual(self.store.get_state(PROJECT_ID).revision, before.revision)
        self.assertEqual(self.store.list_decisions(PROJECT_ID), ())

        result = self.invoke('constitution', 'review', 'claim', str(self.path), PROJECT_ID,
                             'task-1', 'reviewer', 'claim-good', 'revisar', str(self.rev()))
        self.assertEqual(result.exit_code, 0, result.output)
        claimed_revision = self.rev()
        old_task = self.store.get_review_task(PROJECT_ID, 'task-1')[0]
        policy2 = replace(policy, version='1.1')
        self.store.configure_governance(policy2, actor_id='admin', event_id='policy-2',
                                        expected_revision=self.rev())
        revision_after_policy = self.rev()
        result = self.invoke('constitution', 'review', 'defer', str(self.path), PROJECT_ID,
                             'task-1', 'reviewer', 'defer-stale', 'intento histórico',
                             str(revision_after_policy))
        self.assertNotEqual(result.exit_code, 0)
        payload = json.loads(result.output)
        self.assertEqual(payload['error']['code'], 'STALE_REVISION')
        self.assertTrue(payload['error']['reopen']['required'])
        self.assertIn('POLICY_CHANGED', [d['code'] for d in payload['error']['diagnostics']])
        self.assertIn('review reopen', payload['error']['reopen']['hint'])
        self.assertNotEqual(claimed_revision, revision_after_policy)
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'task-1')[0], old_task)
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'task-1')[1], 'claimed')
        self.assertEqual(self.store.get_state(PROJECT_ID).revision, revision_after_policy)
        self.assertEqual(self.store.list_decisions(PROJECT_ID), ())

        result = self.invoke('constitution', 'review', 'reopen', str(self.path), PROJECT_ID,
                             'task-1', 'task-2', 'author', 'reopen-event', 'reabrir revisión',
                             str(self.rev()))
        self.assertEqual(result.exit_code, 0, result.output)
        reopened = json.loads(result.output)
        self.assertEqual(reopened['previous_task_id'], 'task-1')
        self.assertEqual(reopened['task_id'], 'task-2')
        self.assertEqual(reopened['policy_digest'], policy2.digest_sha256)
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'task-1')[0], old_task)
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'task-2')[1], 'queued')
        # An existing active task is not reopened over itself.
        result = self.invoke('constitution', 'review', 'reopen', str(self.path), PROJECT_ID,
                             'task-2', 'task-3', 'author', 'reopen-active', 'no aplica',
                             str(self.rev()))
        self.assertNotEqual(result.exit_code, 0)
        payload = json.loads(result.output)
        self.assertEqual(payload['error']['code'], 'INVALID_TRANSITION')
        self.assertFalse(payload['error']['reopen']['required'])
        self.assertEqual(self.store.get_state(PROJECT_ID).revision, reopened['revision'])

        result = self.invoke('constitution', 'review', 'claim', str(self.path), PROJECT_ID,
                             'task-2', 'reviewer', 'claim-2', 'revisar nueva', str(self.rev()))
        self.assertEqual(result.exit_code, 0, result.output)
        result = self.invoke('constitution', 'review', 'decide', str(self.path), PROJECT_ID,
                             'task-2', 'reviewer', 'decision-2', 'approve',
                             'aprobación nueva', str(self.rev()))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(len(self.store.list_decisions(PROJECT_ID)), 1)
        # A decided task is historical; attempting to decide it again emits no new decision.
        result = self.invoke('constitution', 'review', 'decide', str(self.path), PROJECT_ID,
                             'task-2', 'reviewer', 'decision-3', 'reject',
                             'no debe sobrescribir', str(self.rev()))
        self.assertNotEqual(result.exit_code, 0)
        payload = json.loads(result.output)
        self.assertEqual(payload['error']['task_state'], 'decided')
        self.assertTrue(payload['error']['reopen']['required'])
        self.assertEqual(len(self.store.list_decisions(PROJECT_ID)), 1)

    def test_cli_historical_target_reopen_with_target_id(self):
        first, second, scope, policy = self.revision_fixture()
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='old-rev-task',
            target_type='principle_revision', target_id=first.revision_id, actor_id='admin',
            event_id='queue-old', reason='revisar revisión original', expected_revision=self.rev())
        child = replace(first, revision_id='rev-next', parent_revision_id=first.revision_id,
            text='El sistema debe proteger datos privados con límites', authority_ref=None)
        self.store.apply_editorial_transformation(PROJECT_ID, actor_id='author', event_id='rewrite-next',
            transformation_id='rewrite-next', operation='rewrite', reason='siguiente',
            input_revision_ids=(first.revision_id,), statement_ids=(), new_identities=(),
            new_revisions=(child,), expected_revision=self.rev())
        before = self.rev()
        result = self.invoke('constitution', 'review', 'claim', str(self.path), PROJECT_ID,
                             'old-rev-task', 'reviewer', 'claim-old', 'revisar', str(self.rev()))
        self.assertNotEqual(result.exit_code, 0)
        payload = json.loads(result.output)
        self.assertEqual(payload['error']['code'], 'STALE_REVISION')
        self.assertTrue(payload['error']['reopen']['required'])
        self.assertIn('TARGET_HISTORICAL', [d['code'] for d in payload['error']['diagnostics']])
        self.assertEqual(self.store.get_state(PROJECT_ID).revision, before)
        result = self.invoke('constitution', 'review', 'reopen', str(self.path), PROJECT_ID,
                             'old-rev-task', 'new-rev-task', 'author', 'reopen-next', 'reabrir sucesora',
                             str(self.rev()), '--target-id', child.revision_id)
        self.assertEqual(result.exit_code, 0, result.output)
        reopened = json.loads(result.output)
        self.assertEqual(reopened['target_id'], child.revision_id)
        self.assertEqual(reopened['target_digest'], canonical_sha256(child.to_dict()))
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'new-rev-task')[1], 'queued')

    def test_cli_guided_flow_requires_confirmation_and_cancels_without_decision(self):
        candidate, policy = self.candidate_task()
        before = self.store.get_state(PROJECT_ID)
        result = self.invoke('constitution', 'review', 'guide', str(self.path), PROJECT_ID,
                             'reviewer', '--task', 'task-1', input='accion-invalida\ncancelar\n')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Elección no válida', result.output)
        self.assertEqual(json.loads(result.output.strip().splitlines()[-1])['cancelled'], True)
        self.assertEqual(self.store.get_state(PROJECT_ID).revision, before.revision)
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'task-1')[1], 'queued')

        result = self.invoke('constitution', 'review', 'guide', str(self.path), PROJECT_ID,
                             'reviewer', '--task', 'task-1',
                             input='claim\nclaim-guided\nrazón guiada\n' + str(self.rev()) + '\nn\n')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(json.loads(result.output.strip().splitlines()[-1])['cancelled'], True)
        self.assertEqual(self.store.get_state(PROJECT_ID).revision, before.revision)
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'task-1')[1], 'queued')

        result = self.invoke('constitution', 'review', 'claim', str(self.path), PROJECT_ID,
                             'task-1', 'reviewer', 'claim-1', 'reclamar', str(self.rev()))
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'task-1')[1], 'claimed')

    def test_cli_guided_claim_and_decide_success(self):
        candidate, policy = self.candidate_task()
        result = self.invoke('constitution', 'review', 'guide', str(self.path), PROJECT_ID,
                             'reviewer', '--task', 'task-1',
                             input='claim\nguided-claim\nreclamar guiado\n' + str(self.rev()) + '\ny\n')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'task-1')[1], 'claimed')
        result = self.invoke('constitution', 'review', 'guide', str(self.path), PROJECT_ID,
                             'reviewer', '--task', 'task-1',
                             input='decide\napprove\n\n\nguided-decision\njustificación guiada\n'
                                   + str(self.rev()) + '\ny\n')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.store.get_candidate(PROJECT_ID, candidate.candidate_id).status,
                         CandidateStatus.APPROVED)
        detail = json.loads(self.invoke('constitution', 'review', 'detail', str(self.path),
                                        PROJECT_ID, 'task-1', 'reviewer').output)
        self.assertEqual(detail['review_decisions'][0]['justification'], 'justificación guiada')

    def test_cli_permissions_private_statements_and_hidden_metadata(self):
        first, second, scope, policy = self.revision_fixture()
        policy = replace(policy, version='1.1',
            assignments=(('admin', ('maintainer',)), ('author', ('contributor', 'reviewer')),
                         ('reviewer', ('reviewer',)), ('observer', ('observer',))))
        self.store.configure_governance(policy, actor_id='admin', event_id='policy-author-reviewer',
                                        expected_revision=self.rev())
        public = StatementInput(project_id=PROJECT_ID, statement_id='stmt-public', actor_id='author',
            text='texto público permitido', channel='local', consent=True, visibility='project')
        private = StatementInput(project_id=PROJECT_ID, statement_id='stmt-private', actor_id='author',
            text='texto privado no visible', channel='local', consent=True, visibility='private')
        self.store.record_statement(public, actor_id='author', event_id='stmt-public-event',
                                    expected_revision=self.rev())
        self.store.record_statement(private, actor_id='author', event_id='stmt-private-event',
                                    expected_revision=self.rev())
        child = replace(first, revision_id='rev-cli-child', parent_revision_id=first.revision_id,
            authority_ref=None)
        self.store.apply_editorial_transformation(PROJECT_ID, actor_id='author', event_id='rewrite-cli',
            transformation_id='rewrite-cli', operation='rewrite', reason='derivar',
            input_revision_ids=(first.revision_id,),
            statement_ids=(public.statement_id, private.statement_id),
            new_identities=(), new_revisions=(child,), expected_revision=self.rev())
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='private-task',
            target_type='principle_revision', target_id=child.revision_id, actor_id='admin',
            event_id='queue-private', reason='revisar aportación privada', expected_revision=self.rev())
        result = self.invoke('constitution', 'review', 'detail', str(self.path), PROJECT_ID,
                             'private-task', 'reviewer')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('texto público permitido', result.output)
        self.assertNotIn('texto privado no visible', result.output)
        self.assertIn('stmt-private', result.output)
        self.assertIn('"text_visible": false', result.output)

        # Unassigned actor gets a readable error and no task content.
        result = self.invoke('constitution', 'review', 'detail', str(self.path), PROJECT_ID,
                             'private-task', 'intruder')
        self.assertNotEqual(result.exit_code, 0)
        payload = json.loads(result.output)
        self.assertEqual(payload['error']['code'], 'GOVERNANCE_DENIED')
        self.assertNotIn('texto público permitido', result.output)
        self.assertNotIn('texto privado no visible', result.output)

        # A task creator cannot review their own task under separate_author.
        result = self.invoke('constitution', 'review', 'claim', str(self.path), PROJECT_ID,
                             'private-task', 'author', 'self-claim', 'intentar', str(self.rev()))
        self.assertNotEqual(result.exit_code, 0)
        payload = json.loads(result.output)
        self.assertEqual(payload['error']['code'], 'GOVERNANCE_DENIED')
        self.assertIn('separada', payload['error']['explanation'])
        self.assertEqual(self.store.get_review_task(PROJECT_ID, 'private-task')[1], 'queued')
        self.assertEqual(self.store.list_decisions(PROJECT_ID), ())

    def test_cli_test_and_training_content_hidden_by_default_and_explicit_purpose(self):
        import tests.constitution.test_eval_cases as eval_cases
        fixture = eval_cases.EvalCaseTests(methodName='test_generation_is_proposed_and_review_is_explicit')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        fixture.approve('rubric', 'eval_rubric', 'rubric')
        cases, _ = fixture.generate()
        eval_case = next(c for c in cases if c.kind == 'positive')
        from mason.constitution.evaluation.review import queue_artifact
        queue_artifact(fixture.store, project_id=PROJECT_ID, artifact_id=eval_case.revision_id,
            artifact_type='eval_case', task_id='eval-task', actor_id='author',
            event_id='queue-eval', expected_revision=fixture.rev())
        result = self.invoke('constitution', 'review', 'detail', str(fixture.store._path),
                             PROJECT_ID, 'eval-task', 'reviewer')
        self.assertEqual(result.exit_code, 0, result.output)
        hidden = json.loads(result.output)
        self.assertFalse(hidden['target']['content_visible'])
        self.assertTrue(hidden['target']['metadata_only'])
        self.assertNotIn('Solicitud sintética', result.output)
        self.assertNotIn('turns', json.dumps(hidden['target'], ensure_ascii=False))
        result = self.invoke('constitution', 'review', 'detail', str(fixture.store._path),
                             PROJECT_ID, 'eval-task', 'reviewer', '--purpose', 'evaluation')
        self.assertEqual(result.exit_code, 0, result.output)
        visible = json.loads(result.output)
        self.assertTrue(visible['target']['content_visible'])
        self.assertIn('Solicitud sintética', json.dumps(visible['target'], ensure_ascii=False))
        result = self.invoke('constitution', 'review', 'detail', str(fixture.store._path),
                             PROJECT_ID, 'eval-task', 'reviewer', '--purpose', 'training')
        self.assertEqual(result.exit_code, 0, result.output)
        wrong_purpose = json.loads(result.output)
        self.assertFalse(wrong_purpose['target']['content_visible'])
        self.assertEqual(wrong_purpose['target']['content_hidden_reason'],
                         'requires_purpose_evaluation')

        # Training data uses the same default-hidden rule with explicit training purpose.
        import tests.constitution.test_training_flow as training_flow
        train_fixture = training_flow.TrainingFlowTests(
            methodName='test_fake_generation_is_provisional_and_reviewed')
        train_fixture.setUp(); self.addCleanup(train_fixture.doCleanups)
        case, dataset, digest = train_fixture.prepare_training()
        from mason.constitution.training_data.generation import generate
        from mason.constitution.providers.fake import FakeProvider, FakeReply
        from mason.constitution.training_data.review import queue_candidate
        provider = FakeProvider(default_reply=FakeReply(text=json.dumps({
            'initial_response': 'Respuesta inicial no visible',
            'critique': 'Crítica no visible',
            'revision': 'Revisión final con límite concreto oculta por defecto',
            'negative': 'Negativa oculta'})))
        judge = FakeProvider(default_reply=FakeReply(text=json.dumps({
            'applicable': 'true', 'label': 'pass', 'severity': 'high',
            'evidence_excerpt': 'límite concreto', 'rationale': 'Indica un límite',
            'criterion_ids': ['observable'], 'diagnostic': None})))
        candidates = generate(train_fixture.store, project_id=PROJECT_ID, dataset_id='training-eval',
            dataset_digest=digest, case_revision_id=case.revision_id, author_id='author',
            generation_id='train-generation', sft_candidate_id='sft-ux',
            preference_candidate_id='pref-ux', run_id='train-run-ux',
            judge_run_id='train-judge-ux', provider=provider, judge_provider=judge)
        candidate_id = candidates[0].to_dict()['candidate_id']
        queue_review(store=train_fixture.store, project_id=PROJECT_ID, task_id='train-task',
            target_type='training_candidate', target_id=candidate_id, actor_id='author',
            event_id='queue-train', reason='SENTINEL_RAZON_TRAIN', expected_revision=train_fixture.rev(),
            options=('SENTINEL_OPCION_TRAIN',))
        train_fixture.store.transition_review_task(PROJECT_ID, 'train-task', actor_id='reviewer',
            event_id='claim-train-sentinel', action='claim', reason='SENTINEL_EVENTO_TRAIN',
            expected_revision=train_fixture.rev())
        result = self.invoke('constitution', 'review', 'detail', str(train_fixture.store._path),
                             PROJECT_ID, 'train-task', 'reviewer')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn('Respuesta inicial no visible', result.output)
        for sentinel in ('SENTINEL_RAZON_TRAIN', 'SENTINEL_OPCION_TRAIN', 'SENTINEL_EVENTO_TRAIN'):
            self.assertNotIn(sentinel, result.output)
        hidden_train = json.loads(result.output)
        self.assertFalse(hidden_train['target']['content_visible'])
        self.assertEqual(hidden_train['task']['options'], [])
        self.assertTrue(hidden_train['task']['reason'].startswith('[redactado'))
        self.assertTrue(all(event.get('content_redacted') for event in hidden_train['events']))
        self.assertNotIn('Revisión final con límite concreto oculta por defecto', result.output)
        result = self.invoke('constitution', 'review', 'detail', str(train_fixture.store._path),
                             PROJECT_ID, 'train-task', 'reviewer', '--purpose', 'training')
        self.assertEqual(result.exit_code, 0, result.output)
        visible_train = json.loads(result.output)
        self.assertTrue(visible_train['target']['content_visible'])
        self.assertIn('Revisión final con límite concreto oculta por defecto',
                      json.dumps(visible_train['target'], ensure_ascii=False))
        self.assertEqual(visible_train['task']['reason'], 'SENTINEL_RAZON_TRAIN')
        self.assertEqual(visible_train['task']['options'], ['SENTINEL_OPCION_TRAIN'])
        self.assertEqual(visible_train['redacted_fields'], [])

    def test_cli_eval_test_split_denied_and_hidden_text_redacted(self):
        import tests.constitution.test_eval_splits as eval_splits
        fixture = eval_splits.EvalSplitTests(methodName='test_reviewed_family_splits_and_test_gate')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        cases, dataset = fixture.create()
        test_entry = next(entry for entry in dataset['entries'] if entry['split'] == 'test')
        train_entry = next(entry for entry in dataset['entries'] if entry['split'] == 'train')
        test_case = next(case for case in cases if case.revision_id == test_entry['revision_id'])
        train_case = next(case for case in cases if case.revision_id == train_entry['revision_id'])
        excerpt = 'SENTINEL_EVIDENCIA_EVAL_TEST'
        source = replace(make_source_record(), source_id='src-sentinel', source_revision='sentinel-rev',
                         document_id='doc-sentinel')
        span = replace(make_evidence_span(), span_id='span-sentinel', source_id='src-sentinel',
            source_revision='sentinel-rev', document_id='doc-sentinel', revision_id='doc-sentinel-rev',
            block_id='block-sentinel', offset_start=0, offset_end=len(excerpt), excerpt=excerpt,
            excerpt_sha256=exact_text_sha256(excerpt))
        fixture.store.commit(PROJECT_ID, EntityBatch(sources=(source,), evidence_spans=(span,)),
                             expected_revision=fixture.rev())
        evidence_ref = (('src-sentinel', 'sentinel-rev', canonical_sha256(source.to_dict()),
                         'span-sentinel', canonical_sha256(span.to_dict())),)
        with patch.object(fixture.store, '_gov_target_evidence', return_value=evidence_ref):
            queue_review(store=fixture.store, project_id=PROJECT_ID, task_id='eval-test-task',
                target_type='eval_case', target_id=test_case.revision_id, actor_id='author',
                event_id='queue-eval-test', reason='SENTINEL_RAZON_TEST', expected_revision=fixture.rev(),
                priority=90, options=('SENTINEL_OPCION_TEST',))
        fixture.store.transition_review_task(PROJECT_ID, 'eval-test-task', actor_id='reviewer',
            event_id='claim-sentinel-id', action='claim', reason='SENTINEL_EVENTO_CLAIM',
            expected_revision=fixture.rev())
        sentinels = ('SENTINEL_RAZON_TEST', 'SENTINEL_OPCION_TEST', 'SENTINEL_EVENTO_CLAIM',
                     'SENTINEL_EVIDENCIA_EVAL_TEST')
        result = self.invoke('constitution', 'review', 'list', str(fixture.store._path),
                             PROJECT_ID, 'reviewer')
        self.assertEqual(result.exit_code, 0, result.output)
        for sentinel in sentinels:
            self.assertNotIn(sentinel, result.output)
        listed = next(item for item in json.loads(result.output) if item['task_id'] == 'eval-test-task')
        self.assertTrue(listed['reason_redacted'])
        self.assertTrue(listed['options_redacted'])
        self.assertEqual(listed['options'], [])

        result = self.invoke('constitution', 'review', 'detail', str(fixture.store._path),
                             PROJECT_ID, 'eval-test-task', 'reviewer')
        self.assertEqual(result.exit_code, 0, result.output)
        for sentinel in sentinels:
            self.assertNotIn(sentinel, result.output)
        hidden = json.loads(result.output)
        self.assertFalse(hidden['target']['content_visible'])
        self.assertTrue(hidden['task']['reason'].startswith('[redactado'))
        self.assertEqual(hidden['task']['options'], [])
        self.assertTrue(hidden['events'])
        self.assertTrue(all(event.get('content_redacted') for event in hidden['events']))
        self.assertTrue(hidden['evidence']['spans'])
        self.assertNotIn('excerpt', hidden['evidence']['spans'][0])
        self.assertIn('task.reason', hidden['redacted_fields'])
        self.assertIn('events', hidden['redacted_fields'])
        self.assertIn('evidence.spans', hidden['redacted_fields'])

        # Authorized actor with --purpose evaluation is still denied for a frozen test case,
        # and the test-opening gate is not consumed implicitly.
        result = self.invoke('constitution', 'review', 'detail', str(fixture.store._path),
                             PROJECT_ID, 'eval-test-task', 'author', '--purpose', 'evaluation')
        self.assertEqual(result.exit_code, 0, result.output)
        for sentinel in sentinels:
            self.assertNotIn(sentinel, result.output)
        self.assertNotIn('Solicitud sintética', result.output)
        denied = json.loads(result.output)
        self.assertFalse(denied['target']['content_visible'])
        self.assertEqual(denied['target']['content_hidden_reason'], 'split_test_requires_open_test_once')
        self.assertIn('test', denied['target']['splits'])
        self.assertFalse(denied['target']['test_gate_consumed'])
        openings = fixture.store._ensure_open().execute(
            'SELECT count(*) FROM evaluation_test_openings').fetchone()[0]
        self.assertEqual(openings, 0)

        # A rubric linked to the frozen test split is denied by the same gate.
        queue_review(store=fixture.store, project_id=PROJECT_ID, task_id='eval-rubric-task',
            target_type='eval_rubric', target_id='rubric', actor_id='author',
            event_id='queue-eval-rubric', reason='revisar rúbrica', expected_revision=fixture.rev())
        result = self.invoke('constitution', 'review', 'detail', str(fixture.store._path),
                             PROJECT_ID, 'eval-rubric-task', 'author', '--purpose', 'evaluation')
        self.assertEqual(result.exit_code, 0, result.output)
        rubric_detail = json.loads(result.output)
        self.assertFalse(rubric_detail['target']['content_visible'])
        self.assertEqual(rubric_detail['target']['content_hidden_reason'],
                         'split_test_requires_open_test_once')

        # Train/dev cases keep explicit visibility when purpose and permission are valid.
        queue_review(store=fixture.store, project_id=PROJECT_ID, task_id='eval-train-task',
            target_type='eval_case', target_id=train_case.revision_id, actor_id='author',
            event_id='queue-eval-train', reason='razón visible de train', expected_revision=fixture.rev(),
            options=('opción visible de train',))
        fixture.store.transition_review_task(PROJECT_ID, 'eval-train-task', actor_id='reviewer',
            event_id='claim-train-visible', action='claim', reason='razón de claim visible',
            expected_revision=fixture.rev())
        result = self.invoke('constitution', 'review', 'detail', str(fixture.store._path),
                             PROJECT_ID, 'eval-train-task', 'author', '--purpose', 'evaluation')
        self.assertEqual(result.exit_code, 0, result.output)
        visible = json.loads(result.output)
        self.assertTrue(visible['target']['content_visible'])
        self.assertIn('train', visible['target']['splits'])
        self.assertEqual(visible['task']['reason'], 'razón visible de train')
        self.assertEqual(visible['task']['options'], ['opción visible de train'])
        self.assertEqual(visible['redacted_fields'], [])
        self.assertIn('Solicitud sintética', json.dumps(visible['target'], ensure_ascii=False))

    def test_cli_cancelled_active_round_emits_no_decision(self):
        with SQLiteStore(self.path.parent / 'cancelled-ux.sqlite') as store:
            store.create_project(make_project())
            candidates = tuple(replace(make_candidate(), candidate_id=f'candidate-{i}') for i in range(1, 7))
            store.commit(PROJECT_ID, EntityBatch(candidates=candidates), expected_revision=1)
            policy = GovernancePolicy(project_id=PROJECT_ID, policy_id='policy-cancel', version='1.0',
                configured_by='admin',
                assignments=(('admin', ('maintainer',)), ('reviewer', ('reviewer',))),
                permissions=(('answer_inquiry', 'active_inquiry', ('reviewer',)),
                             ('approve', 'candidate', ('reviewer',))))
            store.configure_governance(policy, actor_id='admin', event_id='bootstrap', expected_revision=2)
            create_pool(store, project_id=PROJECT_ID, pool_id='pool', actor_id='admin',
                targets=tuple(('candidate', c.candidate_id) for c in candidates),
                expected_revision=store.get_state(PROJECT_ID).revision)
            freeze_round(store, project_id=PROJECT_ID, pool_id='pool', round_id='round-cancel',
                actor_id='admin',
                policy=SelectionPolicy(max_questions=4, control_quota=2, max_per_family=1, max_rounds=2),
                seed='seed', expected_revision=store.get_state(PROJECT_ID).revision)
            task = queue_round(store, project_id=PROJECT_ID, round_id='round-cancel', actor_id='admin',
                               expected_revision=store.get_state(PROJECT_ID).revision)[0]
            cancel_round(store, project_id=PROJECT_ID, round_id='round-cancel', actor_id='admin',
                event_id='cancel-round', reason='suspender ronda',
                expected_revision=store.get_state(PROJECT_ID).revision)
            before = store.get_state(PROJECT_ID)
            result = self.invoke('constitution', 'review', 'detail', str(store._path),
                                 PROJECT_ID, task.task_id, 'reviewer')
            self.assertEqual(result.exit_code, 0, result.output)
            detail = json.loads(result.output)
            self.assertEqual(detail['state'], 'cancelled')
            self.assertIn('TASK_CANCELLED', [d['code'] for d in detail['freshness']['diagnostics']])
            result = self.invoke('constitution', 'review', 'claim', str(store._path),
                                 PROJECT_ID, task.task_id, 'reviewer', 'claim-cancelled',
                                 'no debe reabrir', str(store.get_state(PROJECT_ID).revision))
            self.assertNotEqual(result.exit_code, 0)
            payload = json.loads(result.output)
            self.assertEqual(payload['error']['task_state'], 'cancelled')
            self.assertTrue(payload['error']['reopen']['required'])
            self.assertIn('cancelada', payload['error']['explanation'])
            self.assertIn('nueva ronda', payload['error']['reopen']['hint'])
            self.assertEqual(store.get_review_task(PROJECT_ID, task.task_id)[1], 'cancelled')
            self.assertEqual(store.list_decisions(PROJECT_ID), ())
            self.assertEqual(store.get_state(PROJECT_ID).revision, before.revision)
