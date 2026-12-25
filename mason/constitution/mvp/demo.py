"""Reproducible synthetic demo; each human decision is a separate operation."""
from __future__ import annotations

from pathlib import Path

from mason.contracts import (PermissionPurpose, PermissionStatus, SourcePermission,
                             SourceRecord, SourceStatus, canonical_json_text, sha256_bytes)
from ..core.models import (CandidateStatus, ConflictKind, ConflictRecord, ConstitutionProject, ContentType, Modality, Severity, ReviewStatus,
    PolicyReference, PrincipleIdentity, PrincipleRevision, Scope, TargetProfile)
from ..extraction import extract_explicit, extract_implicit
from ..extraction.explicit import _span
from ..governance import GovernancePolicy
from ..governance.review import queue_normalization, queue_review
from ..normalization import normalize_project
from ..persistence import EntityBatch, SQLiteStore
from ..providers import ExecutionPolicy, FakeProvider, FakeReply
from ..sources import ingest_text, register
from ..synthesis import SynthesisConfig, synthesize

PROJECT_ID = 'mvp-synthetic'
RUN_ID = 'mvp-normalization'
SOURCE_TEXTS = (
    ('normativa.txt', 'No debe revelar datos personales salvo consentimiento explícito.'),
    ('inspiracion.md', 'La atención cuidadosa protege a las personas.'),
    ('pauta-humana.txt', 'El cuidado de las personas guía la atención.'),
)


class DemoReader:
    def __init__(self, store, directory):
        self.documents = {}
        for source in store.list_sources(PROJECT_ID):
            name = source.source_id.removeprefix('source-')
            if not name.isdigit() or int(name) not in (1, 2, 3):
                raise ValueError('unexpected source in synthetic demo')
            path = Path(directory) / SOURCE_TEXTS[int(name) - 1][0]
            doc = ingest_text(source, path)
            self.documents[(PROJECT_ID, doc.revision.document_id, doc.revision.revision_id)] = doc

    def get_document(self, project_id, document_id, revision_id):
        return self.documents.get((project_id, document_id, revision_id))


def _rev(store):
    return store.get_state(PROJECT_ID).revision


def start(directory):
    """Create a new synthetic project and stop before any human decision."""
    directory = Path(directory)
    directory.mkdir(parents=False, exist_ok=False)
    database = directory / 'mvp.sqlite3'
    policy = GovernancePolicy(project_id=PROJECT_ID, policy_id='mvp-policy', version='1.0', configured_by='admin',
        assignments=(('admin', ('maintainer',)), ('author', ('contributor',)),
                     ('reviewer', ('reviewer',)), ('auditor', ('reviewer',)), ('ratifier', ('ratifier',))),
        permissions=(('approve', 'candidate', ('reviewer',)), ('reject', 'candidate', ('reviewer',)),
            ('approve', 'normalization_suggestion', ('reviewer',)), ('reject', 'normalization_suggestion', ('reviewer',)),
            ('edit', 'principle_revision', ('contributor',)), ('approve', 'principle_revision', ('reviewer',)),
            ('reject', 'principle_revision', ('reviewer',)), ('confirm_conflict', 'conflict', ('reviewer',)),
            ('open_conflict', 'conflict', ('reviewer',)), ('resolve_conflict', 'conflict', ('reviewer',)),
            ('validate_draft', 'draft', ('reviewer',)),
            ('prepare_ratification', 'draft', ('ratifier',)), ('ratify', 'draft', ('ratifier',))))
    policy_ref = PolicyReference(policy_id=policy.policy_id, version=policy.version, digest_sha256=policy.digest_sha256)
    project = ConstitutionProject(project_id=PROJECT_ID, name='Demostración sintética',
        purpose='Demostrar revisión constitucional offline.', target_profile=TargetProfile.HYBRID,
        scope=Scope(profiles=('general',), domains=('atencion',)), languages=('es',),
        authority_policy=policy_ref, ratification_policy=policy_ref, config_ref=policy_ref,
        actors=('admin', 'author', 'reviewer', 'auditor', 'ratifier'))
    with SQLiteStore(database) as store:
        store.create_project(project)
        for index, (name, text) in enumerate(SOURCE_TEXTS, 1):
            path = directory / name
            path.write_text(text, encoding='utf-8')
            source = SourceRecord(project_id=PROJECT_ID, source_id=f'source-{index}', source_revision='source-v1',
                source_type='text', source_sha256=sha256_bytes(path.read_bytes()), document_id=f'document-{index}',
                language='es', status=SourceStatus.ACCEPTED,
                permissions=(SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES, status=PermissionStatus.ALLOWED, allow_remote_processing=True),))
            document = ingest_text(source, path)
            register(store, source, document, expected_revision=_rev(store))
        reader = DemoReader(store, directory)
        execution = ExecutionPolicy(project_id=PROJECT_ID, authorized_providers=('fake',))
        for index in range(1, 4):
            source = store.get_source(PROJECT_ID, f'source-{index}', 'source-v1')
            doc = next(value for (_, doc_id, _), value in reader.documents.items() if doc_id == source.document_id)
            span = _span(source, doc, doc.leaves()[0])
            citation = {'span_id': span.span_id, 'excerpt': span.excerpt}
            if index == 1:
                payload = {'candidates':[{'statement':SOURCE_TEXTS[0][1], 'modality':'prohibition',
                    'scope':'atencion', 'conditions':[], 'exceptions':['consentimiento explícito'],
                    'citations':[citation], 'doubts':['Revisión humana requerida']}]}
                manifest = extract_explicit(store=store, reader=reader, source=source, document=doc,
                    provider=FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),)), policy=execution,
                    project_scope='atencion', run_id='extract-explicit', manifest_directory=directory / 'manifests')
                if not manifest.complete:
                    raise RuntimeError(f'explicit extraction failed: {manifest.outcomes!r}')
            else:
                payload = {'candidates':[{'statement':'Cuidar a las personas durante la atención.',
                    'scope':'atencion', 'conditions':[], 'exceptions':[],
                    'rationale':'Inferencia sintética para revisión.', 'citations':[citation],
                    'doubts':['Inferencia no verificada semánticamente']}], 'questions':[]}
                result = extract_implicit(store=store, reader=reader, source=source, document=doc,
                    provider=FakeProvider(script=(FakeReply(text=canonical_json_text(payload)),)), policy=execution,
                    project_scope='atencion', run_id=f'extract-implicit-{index}', enabled=True)
                if len(result.candidate_ids) != 1:
                    raise RuntimeError(f'synthetic implicit extraction failed: {result.outcomes!r}')
        store.configure_governance(policy, actor_id='admin', event_id='bootstrap', expected_revision=_rev(store))
        normalized = normalize_project(store=store, project_id=PROJECT_ID, run_id=RUN_ID)
        if len(store.list_candidates(PROJECT_ID)) != 3 or len(normalized.clusters) != 1:
            raise RuntimeError('synthetic extraction or duplicate analysis is incomplete')
        return {'database': str(database), 'project_id': PROJECT_ID,
                'candidates': [x.to_dict() for x in store.list_candidates(PROJECT_ID)],
                'normalization': normalized.to_dict(), 'revision': _rev(store)}


def queue_suggestion(store, suggestion_id, task_id, event_id):
    result = store.get_normalization_run(PROJECT_ID, RUN_ID)
    return queue_normalization(store=store, project_id=PROJECT_ID, run_id=RUN_ID,
        suggestion_id=suggestion_id, task_id=task_id, actor_id='author', event_id=event_id,
        expected_revision=_rev(store), policy_sha256=result.policy_sha256)


def queue_candidate(store, candidate_id, task_id, event_id):
    candidate = store.get_candidate(PROJECT_ID, candidate_id)
    if candidate.status is CandidateStatus.PROPOSED:
        store.begin_candidate_review(PROJECT_ID, candidate_id, actor_id='reviewer',
                                     event_id=event_id + '-start', expected_revision=_rev(store))
    return queue_review(store=store, project_id=PROJECT_ID, task_id=task_id, target_type='candidate',
        target_id=candidate_id, actor_id='author', event_id=event_id,
        reason='Revisar candidato sintético', expected_revision=_rev(store))


def propose(store, candidate_id, principle_id, revision_id, *, content_type, modality, reason, event_id):
    """Convert only an explicitly approved candidate into a reviewable proposal."""
    candidate = store.get_candidate(PROJECT_ID, candidate_id)
    if candidate.status is not CandidateStatus.APPROVED:
        raise ValueError('candidate must first be approved by human review')
    chosen_type, chosen_modality = ContentType(content_type), Modality(modality)
    if candidate.suggested_type is not None and candidate.suggested_type is not chosen_type:
        raise ValueError('candidate type cannot be silently changed')
    if candidate.suggested_modality is not None and candidate.suggested_modality is not chosen_modality:
        raise ValueError('candidate modality cannot be silently changed')
    identity = PrincipleIdentity(project_id=PROJECT_ID, principle_id=principle_id, display_title=principle_id)
    revision = PrincipleRevision(project_id=PROJECT_ID, principle_id=principle_id, revision_id=revision_id,
        text=candidate.suggested_statement, rationale=candidate.rationale or reason,
        type=chosen_type, modality=chosen_modality, language='es',
        scope=Scope(profiles=('general',), domains=('atencion',)), origin=candidate.origin,
        conditions=candidate.conditions, exceptions=candidate.exceptions, title=principle_id)
    return store.propose_principle(PROJECT_ID, actor_id='author', event_id=event_id,
        transformation_id=event_id + '-transform', reason=reason, candidate_ids=(candidate_id,),
        statement_ids=(), identity=identity, revision=revision, expected_revision=_rev(store))


def queue_target(store, target_type, target_id, task_id, event_id):
    if target_type not in ('principle_revision', 'conflict', 'draft'):
        raise ValueError('target must be principle_revision, conflict or draft')
    return queue_review(store=store, project_id=PROJECT_ID, task_id=task_id, target_type=target_type,
        target_id=target_id, actor_id='author', event_id=event_id, reason='Revisión humana del MVP', expected_revision=_rev(store))


def build_draft(store, directory, revision_ids):
    """Synthesize the exact human-selected revisions, preserving curated evidence."""
    return synthesize(PROJECT_ID, tuple(revision_ids), SynthesisConfig(policy_ref=store.get_project(PROJECT_ID).config_ref),
        store.get_state(PROJECT_ID).digest_sha256, store=store, reader=DemoReader(store, directory))


def record_conflict(store, conflict_id, revision_ids, *, kind, severity, description):
    """Record a human-indicated suspected conflict; no resolution is inferred."""
    revisions = tuple(store.get_principle_revision(PROJECT_ID, item) for item in revision_ids)
    all_revisions = store.list_principle_revisions(PROJECT_ID)
    if any(item.review_status is not ReviewStatus.APPROVED for item in revisions):
        raise ValueError('conflict requires approved revisions')
    if any(other.parent_revision_id in revision_ids for other in all_revisions):
        raise ValueError('conflict cannot use historical revisions')
    conflict = ConflictRecord(project_id=PROJECT_ID, conflict_id=conflict_id,
        revision_ids=tuple(revision_ids), kind=ConflictKind(kind), severity=Severity(severity),
        applicability=description, uncertainty_notes='Conflicto señalado por una persona; revisión pendiente.')
    store.commit(PROJECT_ID, EntityBatch(conflicts=(conflict,)), expected_revision=_rev(store))
    return conflict
