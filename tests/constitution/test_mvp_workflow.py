from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mason.constitution import CandidateStatus, DraftStatus, OriginKind, ReviewStatus
from mason.constitution.mvp import demo
from mason.constitution.persistence import SQLiteStore
from mason.constitution.releases import prepare_ratification, ratify, export_release


class MVPWorkflowTests(unittest.TestCase):
    def test_offline_extraction_normalization_review_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'mvp'
            with patch('socket.socket', side_effect=AssertionError('network disabled')):
                result = demo.start(root)
                with SQLiteStore(result['database']) as store:
                    self.assertEqual(len(result['candidates']), 3)
                    candidates = store.list_candidates(demo.PROJECT_ID)
                    implicit = [c for c in candidates if c.origin.kind is OriginKind.DOCUMENT_IMPLICIT]
                    explicit = [c for c in candidates if c.origin.kind is OriginKind.DOCUMENT_EXPLICIT]
                    self.assertEqual((len(implicit), len(explicit)), (2, 1))
                    run = store.get_normalization_run(demo.PROJECT_ID, demo.RUN_ID)
                    self.assertEqual(len(run.clusters), 1)
                    self.assertEqual(set(run.clusters[0].member_ids), {c.candidate_id for c in implicit})
                    self.assertTrue(all(c.status is CandidateStatus.PROPOSED for c in candidates))
                    with self.assertRaises(ValueError):
                        demo.propose(store, implicit[0].candidate_id, 'not-approved', 'not-approved-r',
                                     content_type='behavioral_principle', modality='guidance', reason='human', event_id='bad')
                    demo.queue_suggestion(store, run.clusters[0].cluster_id, 'suggestion-task', 'suggestion-queued')
                    def decide(task, actor, action, event, new_revision_id=None):
                        revision = lambda: store.get_state(demo.PROJECT_ID).revision
                        store.transition_review_task(demo.PROJECT_ID, task, actor_id=actor, event_id=event+'-claim',
                            action='claim', reason='humano', expected_revision=revision())
                        store.submit_review(demo.PROJECT_ID, task, actor_id=actor, event_id=event, action=action,
                            justification='revisión humana', expected_revision=revision(), new_revision_id=new_revision_id)
                    decide('suggestion-task', 'reviewer', 'approve', 'suggestion-decision')
                    self.assertEqual(len(store.list_principle_revisions(demo.PROJECT_ID)), 0)
                    self.assertTrue(all(c.status is CandidateStatus.PROPOSED for c in store.list_candidates(demo.PROJECT_ID)))
                    approved = []
                    for index, candidate in enumerate((explicit[0], implicit[0]), 1):
                        demo.queue_candidate(store, candidate.candidate_id, f'candidate-task-{index}', f'candidate-queue-{index}')
                        decide(f'candidate-task-{index}', 'reviewer', 'approve', f'candidate-decision-{index}')
                        if index == 1:
                            with self.assertRaises(ValueError):
                                demo.propose(store, candidate.candidate_id, 'wrong', 'wrong-revision',
                                    content_type='hard_constraint', modality='obligation', reason='human', event_id='wrong-event')
                        demo.propose(store, candidate.candidate_id, f'principle-{index}', f'proposal-{index}',
                            content_type='hard_constraint' if index == 1 else 'behavioral_principle',
                            modality='prohibition' if index == 1 else 'guidance', reason='propuesta humana', event_id=f'proposal-event-{index}')
                        proposed = store.get_principle_revision(demo.PROJECT_ID, f'proposal-{index}')
                        self.assertEqual(proposed.review_status, ReviewStatus.PROPOSED)
                        self.assertEqual(proposed.origin.evidence_span_ids, candidate.origin.evidence_span_ids)
                        self.assertEqual(proposed.exceptions, candidate.exceptions)
                        demo.queue_target(store, 'principle_revision', proposed.revision_id, f'revision-task-{index}', f'revision-queue-{index}')
                        decide(f'revision-task-{index}', 'reviewer', 'approve', f'revision-decision-{index}', f'approved-{index}')
                        approved.append(f'approved-{index}')
                    conflict = demo.record_conflict(store, 'conflict-demo', approved, kind='conditional_coapplication',
                        severity='critical', description='Posible tensión durante la atención.')
                    self.assertEqual(conflict.status.value, 'suspected')
                    for index, action in enumerate(('confirm_conflict', 'open_conflict', 'resolve_conflict'), 1):
                        demo.queue_target(store, 'conflict', conflict.conflict_id, f'conflict-task-{index}', f'conflict-queue-{index}')
                        decide(f'conflict-task-{index}', 'auditor', action, f'conflict-decision-{index}')
                    self.assertEqual(store.get_conflict(demo.PROJECT_ID, conflict.conflict_id).status.value, 'resolved')
                    draft = demo.build_draft(store, root, approved)
                    self.assertEqual(draft.draft.status, DraftStatus.REVIEWABLE, draft.report.to_dict())
                    demo.queue_target(store, 'draft', draft.draft_id, 'draft-task', 'draft-queue')
                    decide('draft-task', 'auditor', 'validate_draft', 'draft-decision')
                    prepare_ratification(store, demo.PROJECT_ID, draft.draft_id, actor_id='ratifier', event_id='ready',
                                         reason='decisión humana', expected_revision=store.get_state(demo.PROJECT_ID).revision)
                    release = ratify(store, demo.PROJECT_ID, draft.draft_id, actor_id='ratifier', event_id='ratified',
                        release_id='mvp-release', version='1.0.0', changelog='primera versión', change_classification='major',
                        reason='decisión humana', expected_revision=store.get_state(demo.PROJECT_ID).revision, confirmed_activation=True)
                    package = export_release(store, demo.PROJECT_ID, release.release_id, root=root, package_name='package')
                    self.assertTrue((package / 'manifest.json').is_file())
                    self.assertEqual(release.snapshot['behavioral_evaluation'], 'not_run')
                    self.assertEqual(len(store.list_candidates(demo.PROJECT_ID)), 3)

    def test_cli_steps_pause_for_human_decisions_and_resume(self):
        import json
        from typer.testing import CliRunner
        from mason.cli import app
        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'cli-demo'
            def run(*args):
                result = runner.invoke(app, ['constitution', *map(str, args)])
                self.assertEqual(result.exit_code, 0, f'{args}: {result.output} {result.exception}')
                return json.loads(result.stdout)
            with patch('socket.socket', side_effect=AssertionError('network disabled')):
                data = run('mvp-demo', 'start', root)
                db = data['database']
                status = run('mvp-demo', 'status', db)
                self.assertEqual(len(status['candidates']), 3)
                selected = next(c for c in status['candidates'] if c['origin']['kind'] == 'document_implicit')
                cluster = status['normalization']['clusters'][0]
                run('mvp-demo', 'queue-suggestion', db, cluster['cluster_id'], 'cluster-task', 'cluster-queue')
                def rev():
                    with SQLiteStore(db) as store:
                        return store.get_state(demo.PROJECT_ID).revision
                def decide(task, actor, decision, name, new_revision=None):
                    run('review', 'claim', db, demo.PROJECT_ID, task, actor, name+'-claim', 'humano', rev())
                    args = ['review', 'decide', db, demo.PROJECT_ID, task, actor, name, decision, 'decisión humana', rev()]
                    if new_revision:
                        args += ['--new-revision-id', new_revision]
                    run(*args)
                decide('cluster-task', 'reviewer', 'approve', 'cluster-decision')
                run('mvp-demo', 'queue-candidate', db, selected['candidate_id'], 'candidate-task', 'candidate-queue')
                decide('candidate-task', 'reviewer', 'approve', 'candidate-decision')
                run('mvp-demo', 'propose', db, selected['candidate_id'], 'principle-cli', 'proposed-cli',
                    'behavioral_principle', 'guidance', 'elección humana', 'proposal-event')
                run('mvp-demo', 'queue-target', db, 'principle_revision', 'proposed-cli', 'revision-task', 'revision-queue')
                decide('revision-task', 'reviewer', 'approve', 'revision-decision', 'approved-cli')
                draft = run('mvp-demo', 'draft', db, root, 'approved-cli')['draft']
                self.assertEqual(draft['status'], 'reviewable')
                run('mvp-demo', 'queue-target', db, 'draft', draft['draft_id'], 'draft-task', 'draft-queue')
                decide('draft-task', 'auditor', 'validate_draft', 'draft-decision')
                run('prepare-ratification', db, demo.PROJECT_ID, draft['draft_id'], 'ratifier', 'ready', 'listo', rev())
                release = run('ratify', db, demo.PROJECT_ID, draft['draft_id'], 'ratifier', 'ratified',
                              'cli-release', '1.0.0', 'primera', 'major', 'aprobada', rev(), '--activate')
                self.assertEqual(release['release_id'], 'cli-release')
                export = runner.invoke(app, ['constitution', 'export-release', db, demo.PROJECT_ID, 'cli-release', 'ratifier', str(root), 'package'])
                self.assertEqual(export.exit_code, 0, export.output)
                self.assertTrue((root / 'package' / 'manifest.json').is_file())

    def test_altered_synthetic_source_is_not_silently_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'mvp'
            result = demo.start(root)
            with SQLiteStore(result['database']) as store:
                (root / 'inspiracion.md').write_text('texto alterado', encoding='utf-8')
                with self.assertRaises(ValueError):
                    demo.DemoReader(store, root)
