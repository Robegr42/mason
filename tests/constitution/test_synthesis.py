from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mason.constitution import DraftStatus, ReviewStatus
from mason.constitution.persistence import EntityBatch, SQLiteStore
from mason.constitution.persistence.errors import PersistenceError
from mason.constitution.synthesis import SynthesisConfig, synthesize
from tests.constitution.fixtures import PROJECT_ID, make_identities, make_policy, make_project, make_revisions
from tests.contracts.fixtures import make_evidence_span, make_source_record


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.sqlite3'
        self.store = SQLiteStore(self.path)
        self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        revisions = tuple(replace(r, review_status=ReviewStatus.PROPOSED, review_decision_ids=()) for r in make_revisions())
        self.store.commit(PROJECT_ID, EntityBatch(sources=(make_source_record(),),
            evidence_spans=(make_evidence_span(), make_evidence_span(with_excerpt=False)),
            principles=make_identities(), revisions=revisions), expected_revision=1)
        self.config = SynthesisConfig(policy_ref=make_policy())

    def synthesize(self, ids, digest=None):
        return synthesize(PROJECT_ID, ids, self.config, digest or self.store.get_state(PROJECT_ID).digest_sha256, store=self.store)

    def test_proposed_revision_is_blocked_and_excluded(self):
        result = self.synthesize(['rev-honesty-1'])
        self.assertEqual(result.draft.status, DraftStatus.BLOCKED)
        self.assertTrue(result.report.blocked)
        self.assertIn('REVISION_NOT_APPROVED', {f.code.value for f in result.report.findings})
        self.assertEqual(result.draft.manifest, ())
        self.assertEqual(self.store.list_draft_compositions(PROJECT_ID)[0], result.composition)
        self.assertEqual(self.store.list_intrinsic_reports(PROJECT_ID)[0], result.report)
        self.store.close()
        self.store = SQLiteStore(self.path)
        self.addCleanup(self.store.close)
        self.assertEqual(self.store.list_intrinsic_reports(PROJECT_ID)[0], result.report)

    def test_stale_cas_has_no_partial_artifacts(self):
        with self.assertRaises(PersistenceError):
            self.synthesize(['rev-honesty-1'], '0' * 64)
        self.assertEqual(self.store.list_drafts(PROJECT_ID), ())
        self.assertEqual(self.store.list_intrinsic_reports(PROJECT_ID), ())

    def test_empty_selection_is_blocked(self):
        result = self.synthesize([])
        self.assertTrue(result.report.blocked)
        self.assertIn('EMPTY_SELECTION', {f.code.value for f in result.report.findings})

    def test_approved_literal_content_is_reviewable_and_reproducible(self):
        from mason.constitution import Origin, OriginKind
        from mason.constitution.synthesis import validate_draft_intrinsically
        path = Path(self.temp.name) / 'approved.sqlite3'
        store = SQLiteStore(path)
        self.addCleanup(store.close)
        store.create_project(make_project())
        revision = replace(make_revisions()[1], origin=Origin(kind=OriginKind.PARTICIPANT_PROPOSAL),
                           authority_ref=None, review_decision_ids=())
        store.commit(PROJECT_ID, EntityBatch(principles=(make_identities()[1],), revisions=(revision,)), expected_revision=1)
        result = synthesize(PROJECT_ID, [revision.revision_id], self.config,
                            store.get_state(PROJECT_ID).digest_sha256, store=store)
        self.assertEqual(result.draft.status, DraftStatus.REVIEWABLE)
        self.assertFalse(result.report.blocked)
        entries = [entry for section in result.composition.sections for entry in section.entries
                   if entry.revision_id == revision.revision_id]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].text, revision.text)
        self.assertEqual(entries[0].exceptions, revision.exceptions)
        again = synthesize(PROJECT_ID, [revision.revision_id], self.config,
                           store.get_state(PROJECT_ID).digest_sha256, store=store)
        self.assertEqual(again.draft, result.draft)
        self.assertEqual(again.report, result.report)
        report = validate_draft_intrinsically(PROJECT_ID, result.draft_id, store=store,
                                             expected_digest=store.get_state(PROJECT_ID).digest_sha256)
        self.assertEqual(report, result.report)

    def test_required_authority_blocks_approved_revision(self):
        from mason.constitution import Origin, OriginKind
        store = SQLiteStore(Path(self.temp.name) / 'authority.sqlite3')
        self.addCleanup(store.close)
        store.create_project(make_project())
        revision = replace(make_revisions()[1], origin=Origin(kind=OriginKind.PARTICIPANT_PROPOSAL),
                           authority_ref=None, review_decision_ids=())
        store.commit(PROJECT_ID, EntityBatch(principles=(make_identities()[1],), revisions=(revision,)), expected_revision=1)
        config = replace(self.config, require_authority_for_normative=True)
        result = synthesize(PROJECT_ID, [revision.revision_id], config,
                            store.get_state(PROJECT_ID).digest_sha256, store=store)
        self.assertEqual(result.draft.status, DraftStatus.BLOCKED)
        self.assertIn('AUTHORITY_REQUIRED_MISSING', {f.code.value for f in result.report.findings})

    def test_historical_revision_is_excluded(self):
        from mason.constitution import Origin, OriginKind
        store = SQLiteStore(Path(self.temp.name) / 'history.sqlite3')
        self.addCleanup(store.close)
        store.create_project(make_project())
        old = replace(make_revisions()[1], origin=Origin(kind=OriginKind.PARTICIPANT_PROPOSAL),
                      authority_ref=None, review_decision_ids=())
        new = replace(old, revision_id='rev-privacy-2', parent_revision_id=old.revision_id,
                      review_status=ReviewStatus.PROPOSED)
        store.commit(PROJECT_ID, EntityBatch(principles=(make_identities()[1],), revisions=(old, new)), expected_revision=1)
        result = synthesize(PROJECT_ID, [old.revision_id], self.config,
                            store.get_state(PROJECT_ID).digest_sha256, store=store)
        self.assertEqual(result.draft.status, DraftStatus.BLOCKED)
        self.assertIn('REVISION_HISTORICAL', {f.code.value for f in result.report.findings})
        self.assertEqual(result.draft.manifest, ())

    def test_governed_validation_requires_report_and_human_review(self):
        from mason.constitution import Origin, OriginKind
        from mason.constitution.governance import GovernancePolicy
        from mason.constitution.governance.review import queue_review
        store = SQLiteStore(Path(self.temp.name) / 'governed.sqlite3')
        self.addCleanup(store.close)
        store.create_project(make_project())
        revision = replace(make_revisions()[1], origin=Origin(kind=OriginKind.PARTICIPANT_PROPOSAL),
                           authority_ref=None, review_decision_ids=())
        store.commit(PROJECT_ID, EntityBatch(principles=(make_identities()[1],), revisions=(revision,)), expected_revision=1)
        policy = GovernancePolicy(project_id=PROJECT_ID, policy_id='local-policy', version='1.0',
            configured_by='actor-maintainer', assignments=(('actor-maintainer', ('maintainer',)),
            ('actor-author', ('contributor',)), ('actor-reviewer', ('reviewer',))),
            permissions=(('validate_draft', 'draft', ('reviewer',)),))
        store.configure_governance(policy, actor_id='actor-maintainer', event_id='bootstrap', expected_revision=2)
        result = synthesize(PROJECT_ID, [revision.revision_id], self.config,
                            store.get_state(PROJECT_ID).digest_sha256, store=store)
        with self.assertRaises(PersistenceError):
            store.commit(PROJECT_ID, EntityBatch(replace_drafts=(replace(result.draft, status=DraftStatus.VALIDATED),)),
                         expected_revision=store.get_state(PROJECT_ID).revision)
        queue_review(store=store, project_id=PROJECT_ID, task_id='draft-review', target_type='draft',
                     target_id=result.draft_id, actor_id='actor-author', event_id='queued', reason='revisar',
                     expected_revision=store.get_state(PROJECT_ID).revision)
        store.transition_review_task(PROJECT_ID, 'draft-review', actor_id='actor-reviewer', event_id='claimed',
                                     action='claim', reason='revisar', expected_revision=store.get_state(PROJECT_ID).revision)
        store.submit_review(PROJECT_ID, 'draft-review', actor_id='actor-reviewer', event_id='validated',
                            action='validate_draft', justification='revisado', expected_revision=store.get_state(PROJECT_ID).revision)
        self.assertEqual(store.get_draft(PROJECT_ID, result.draft_id).status, DraftStatus.VALIDATED)
        from mason.contracts.canonical import canonical_sha256
        event = store.list_governance_events(PROJECT_ID, task_id='draft-review')[-1]
        self.assertEqual(event['details']['intrinsic_report_sha256'], canonical_sha256(result.report.to_dict()))
        self.assertEqual(event['details']['draft_content_sha256'], result.report.draft_content_sha256)

    def test_governed_legacy_draft_without_report_is_denied(self):
        from mason.constitution import ConstitutionDraft
        from mason.constitution.governance import GovernancePolicy
        from mason.constitution.governance.review import queue_review
        store = SQLiteStore(Path(self.temp.name) / 'legacy.sqlite3')
        self.addCleanup(store.close)
        store.create_project(make_project())
        draft = ConstitutionDraft(project_id=PROJECT_ID, draft_id='legacy-draft', manifest=(),
                                  policy_ref=make_policy(), status=DraftStatus.REVIEWABLE)
        store.commit(PROJECT_ID, EntityBatch(drafts=(draft,)), expected_revision=1)
        policy = GovernancePolicy(project_id=PROJECT_ID, policy_id='local-policy', version='1.0',
            configured_by='actor-maintainer', assignments=(('actor-maintainer', ('maintainer',)),
            ('actor-author', ('contributor',)), ('actor-reviewer', ('reviewer',))),
            permissions=(('validate_draft', 'draft', ('reviewer',)),))
        store.configure_governance(policy, actor_id='actor-maintainer', event_id='bootstrap', expected_revision=2)
        queue_review(store=store, project_id=PROJECT_ID, task_id='legacy-review', target_type='draft',
                     target_id=draft.draft_id, actor_id='actor-author', event_id='queued', reason='revisar',
                     expected_revision=store.get_state(PROJECT_ID).revision)
        store.transition_review_task(PROJECT_ID, 'legacy-review', actor_id='actor-reviewer', event_id='claimed',
                                     action='claim', reason='revisar', expected_revision=store.get_state(PROJECT_ID).revision)
        with self.assertRaises(PersistenceError):
            store.submit_review(PROJECT_ID, 'legacy-review', actor_id='actor-reviewer', event_id='validated',
                                action='validate_draft', justification='revisado', expected_revision=store.get_state(PROJECT_ID).revision)
        self.assertEqual(store.get_draft(PROJECT_ID, draft.draft_id).status, DraftStatus.REVIEWABLE)

    def test_open_critical_conflict_blocks(self):
        from mason.constitution import ConflictStatus, Origin, OriginKind, Severity
        from tests.constitution.fixtures import make_conflict
        store = SQLiteStore(Path(self.temp.name) / 'conflict.sqlite3')
        self.addCleanup(store.close)
        store.create_project(make_project())
        revisions = tuple(replace(r, origin=Origin(kind=OriginKind.PARTICIPANT_PROPOSAL),
                                  authority_ref=None, review_decision_ids=()) for r in make_revisions())
        conflict = replace(make_conflict(), severity=Severity.CRITICAL, status=ConflictStatus.SUSPECTED,
                           resolution_summary=None, resolution_decision_ids=())
        store.commit(PROJECT_ID, EntityBatch(principles=make_identities(), revisions=revisions, conflicts=(conflict,)), expected_revision=1)
        result = synthesize(PROJECT_ID, [r.revision_id for r in revisions], self.config,
                            store.get_state(PROJECT_ID).digest_sha256, store=store)
        self.assertEqual(result.draft.status, DraftStatus.BLOCKED)
        self.assertIn('CRITICAL_CONFLICT_OPEN', {f.code.value for f in result.report.findings})
