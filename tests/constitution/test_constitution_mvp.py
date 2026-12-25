from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mason.constitution import (ConflictStatus, DraftStatus, Origin, OriginKind, PolicyReference,
                                ReviewStatus, Severity)
from mason.constitution.governance import GovernancePolicy
from mason.constitution.governance.review import queue_review
from mason.constitution.persistence import EntityBatch, SQLiteStore
from mason.constitution.releases import prepare_ratification, ratify, export_release
from mason.constitution.sources import ingest_text, register, commit_span
from mason.constitution.synthesis import SynthesisConfig, synthesize
from mason.contracts import (SourceRecord, SourcePermission, PermissionPurpose, PermissionStatus,
                             EvidenceSpan, SourceStatus, exact_text_sha256, sha256_bytes)
from tests.constitution.fixtures import PROJECT_ID, make_conflict, make_identities, make_policy, make_project, make_revisions


class Reader:
    def __init__(self, documents): self.documents = documents
    def get_document(self, project_id, document_id, revision_id): return self.documents[(document_id, revision_id)]


class ConstitutionMVPTests(unittest.TestCase):
    def test_three_sources_review_conflict_ratify_and_export(self):
        with tempfile.TemporaryDirectory() as temp, SQLiteStore(Path(temp) / 'mvp.sqlite3') as store:
            policy = GovernancePolicy(project_id=PROJECT_ID, policy_id='mvp-ratification', version='1.0', configured_by='admin',
                assignments=(('admin',('maintainer',)),('author',('contributor',)),('reviewer',('reviewer',)),('auditor',('reviewer',)),('ratifier',('ratifier',))),
                permissions=(('edit','principle_revision',('contributor',)), ('approve','principle_revision',('reviewer',)), ('confirm_conflict','conflict',('reviewer',)),
                  ('open_conflict','conflict',('reviewer',)), ('resolve_conflict','conflict',('reviewer',)),
                  ('validate_draft','draft',('reviewer',)), ('prepare_ratification','draft',('ratifier',)), ('ratify','draft',('ratifier',))))
            ref = PolicyReference(policy_id=policy.policy_id, version=policy.version, digest_sha256=policy.digest_sha256)
            store.create_project(replace(make_project(), ratification_policy=ref))
            texts = ('No revelar datos de terceros sin autorización válida.',
                     'Reconocer la incertidumbre cuando falten pruebas.',
                     'No revelar datos de terceros sin autorización válida.')
            documents = {}
            spans = []
            for index, (kind, text) in enumerate(zip(('normativa','inspiracion','pauta-humana'), texts), 1):
                path = Path(temp) / f'source-{index}.txt'
                path.write_text(text, encoding='utf-8')
                source = SourceRecord(project_id=PROJECT_ID, source_id=f'source-{index}', source_revision=f'source-rev-{index}',
                    source_type='text', source_sha256=sha256_bytes(path.read_bytes()), document_id=f'doc-{index}', title=kind, status=SourceStatus.ACCEPTED,
                    permissions=(SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES, status=PermissionStatus.ALLOWED),))
                document = ingest_text(source, path)
                documents[(document.revision.document_id, document.revision.revision_id)] = document
                register(store, source, document, expected_revision=store.get_state(PROJECT_ID).revision)
                span = EvidenceSpan(span_id=f'span-{index}', source_id=source.source_id, source_revision=source.source_revision,
                    document_id=source.document_id, revision_id=document.revision.revision_id,
                    derived_sha256=document.revision.derived_sha256, block_id='text', offset_start=0, offset_end=len(text),
                    excerpt=text, excerpt_sha256=exact_text_sha256(text))
                commit_span(store, Reader(documents), PROJECT_ID, span, expected_revision=store.get_state(PROJECT_ID).revision)
                spans.append(span)
            base = make_revisions()[1]
            identities = tuple(replace(make_identities()[1], principle_id=f'principle-{i}', display_label=f'P-{i}', display_title=f'Principio {i}') for i in range(1,4))
            revisions = tuple(replace(base, principle_id=identities[i-1].principle_id, revision_id=f'root-{i}',
                label=f'P-{i}', title=f'Principio {i}', text=texts[i-1],
                origin=Origin(kind=OriginKind.DOCUMENT_IMPLICIT if i == 2 else OriginKind.DOCUMENT_EXPLICIT,
                              evidence_span_ids=(spans[i-1].span_id,)),
                review_status=ReviewStatus.PROPOSED, review_decision_ids=(), authority_ref=None,
                exceptions=('Cuando exista consentimiento explícito y verificable.',) if i in (1,3) else ()) for i in range(1,4))
            store.commit(PROJECT_ID, EntityBatch(principles=identities, revisions=revisions), expected_revision=store.get_state(PROJECT_ID).revision)
            store.configure_governance(policy, actor_id='admin', event_id='bootstrap', expected_revision=store.get_state(PROJECT_ID).revision)
            def review(target_type, target_id, action, suffix, new_revision_id=None):
                rev = lambda: store.get_state(PROJECT_ID).revision
                task = f'task-{suffix}'
                reviewer = 'reviewer' if target_type == 'principle_revision' else 'auditor'
                queue_review(store=store, project_id=PROJECT_ID, task_id=task, target_type=target_type, target_id=target_id,
                             actor_id='author', event_id=f'queue-{suffix}', reason='revisión humana', expected_revision=rev())
                store.transition_review_task(PROJECT_ID, task, actor_id=reviewer, event_id=f'claim-{suffix}', action='claim', reason='revisar', expected_revision=rev())
                store.submit_review(PROJECT_ID, task, actor_id=reviewer, event_id=f'decision-{suffix}', action=action,
                                    justification='revisado', expected_revision=rev(), new_revision_id=new_revision_id)
            corrected = replace(revisions[1], revision_id='corrected-2', parent_revision_id='root-2', title='Principio 2 corregido')
            store.apply_editorial_transformation(PROJECT_ID, actor_id='author', event_id='correction', transformation_id='correction-1',
                operation='rewrite', reason='Corregir el título', input_revision_ids=('root-2',), statement_ids=(),
                new_identities=(), new_revisions=(corrected,), expected_revision=store.get_state(PROJECT_ID).revision)
            for i in range(1,4):
                review('principle_revision', 'corrected-2' if i == 2 else f'root-{i}', 'approve', f'revision-{i}', f'approved-{i}')
            conflict = replace(make_conflict(), revision_ids=('approved-1','approved-2'), severity=Severity.CRITICAL,
                               status=ConflictStatus.SUSPECTED, resolution_summary=None, resolution_decision_ids=())
            store.commit(PROJECT_ID, EntityBatch(conflicts=(conflict,)), expected_revision=store.get_state(PROJECT_ID).revision)
            for action in ('confirm_conflict','open_conflict','resolve_conflict'):
                review('conflict', conflict.conflict_id, action, action)
            result = synthesize(PROJECT_ID, ['approved-1','approved-2','approved-3'], SynthesisConfig(policy_ref=make_policy()),
                                store.get_state(PROJECT_ID).digest_sha256, store=store, reader=Reader(documents))
            self.assertEqual(result.draft.status, DraftStatus.REVIEWABLE, result.report.to_dict())
            review('draft', result.draft_id, 'validate_draft', 'draft')
            prepare_ratification(store, PROJECT_ID, result.draft_id, actor_id='ratifier', event_id='ready', reason='listo', expected_revision=store.get_state(PROJECT_ID).revision)
            release = ratify(store, PROJECT_ID, result.draft_id, actor_id='ratifier', event_id='ratified', release_id='mvp-release',
                version='1.0.0', changelog='Primera versión', change_classification='major', reason='ratificación humana',
                expected_revision=store.get_state(PROJECT_ID).revision, confirmed_activation=True)
            package = export_release(store, PROJECT_ID, release.release_id, root=Path(temp), package_name='package')
            payload = json.loads((package / 'constitution.json').read_bytes())
            entries = [entry for section in payload['sections'] for entry in section['entries']]
            self.assertEqual(len(entries), 3)
            self.assertTrue(any(entry['title'] == 'Principio 2 corregido' for entry in entries))
            self.assertTrue(any(entry['exceptions'] for entry in entries))
            self.assertEqual(len(release.snapshot['sources']), 3)
            self.assertEqual(payload['behavioral_evaluation'], 'not_run')
