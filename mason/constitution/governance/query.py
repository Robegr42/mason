"""Read-only, visibility-aware review context and diagnostics for local CLI/UX.

This module is part of the governance application service.  It never writes,
never grants authority, and never reads SQLite directly from the CLI.  Every
content disclosure goes through the domain visibility and permission checks
already used by the governance, conflict and active-learning services.
"""
from __future__ import annotations

from dataclasses import replace

from mason.contracts.canonical import canonical_sha256
from ..persistence.errors import PersistenceError
from .models import ACTIONS

_REVIEW_ACTIONS = frozenset({
    'approve', 'reject', 'confirm_conflict', 'open_conflict', 'dismiss_conflict',
    'resolve_conflict', 'activate_relation', 'validate_draft', 'assign_authority',
    'answer_inquiry', 'authorize_composition',
})
_HIDDEN_TARGET_TYPES = frozenset({'eval_case', 'eval_rubric', 'training_candidate', 'training_dataset'})
_ACTIVE_STATES = frozenset({'queued', 'claimed', 'deferred'})
_VALID_PURPOSES = frozenset({'induction', 'evaluation', 'training'})
_REDACTED_TEXT = '[redactado: contenido oculto por finalidad/visibilidad]'
_SAFE_EVENT_DETAIL_KEYS = frozenset({
    'action', 'target_digest', 'policy_digest', 'decision_id', 'decision',
    'target_type', 'target_id', 'module_target_type', 'module_target_id',
    'intrinsic_report_id', 'intrinsic_report_sha256', 'draft_content_sha256',
})


def _error(code, message):
    raise PersistenceError(code, message)


def _require_member(store, connection, project_id, actor_id):
    policy = store._gov_policy(connection, project_id)
    if not policy.roles_for(actor_id):
        _error('GOVERNANCE_DENIED', 'actor is not assigned in the current local policy')
    return policy


def _permitted_actions(policy, actor_id, target_type):
    return sorted(action for action in ACTIONS if policy.permits(actor_id, action, target_type))


def _policy_summary(policy, task, actor_id):
    return {
        'policy_id': policy.policy_id,
        'version': policy.version,
        'digest_sha256': policy.digest_sha256,
        'configured_by': policy.configured_by,
        'separate_author': policy.separate_author,
        'current_for_task': policy.digest_sha256 == task.policy_digest,
        'actor_roles': list(policy.roles_for(actor_id)),
        'permitted_actions': _permitted_actions(policy, actor_id, task.target_type),
    }


def _state_guidance(state, assigned, actor_id):
    if state == 'queued':
        return 'La tarea está en cola; puede reclamarse con review claim.'
    if state == 'claimed' and assigned == actor_id:
        return 'La tarea está reclamada por este actor; puede aplazarse (defer) o decidirse (decide).'
    if state == 'claimed':
        return 'La tarea está reclamada por otro actor; no se puede transicionar con esta identidad local.'
    if state == 'deferred' and assigned == actor_id:
        return 'La tarea está diferida por este actor; puede reanudarse con review resume.'
    if state == 'deferred':
        return 'La tarea está diferida por otro actor; solo su actor asignado puede reanudarla.'
    if state == 'decided':
        return 'La tarea ya fue decidida; el historial no se sobrescribe. Crea otra tarea si hace falta una nueva revisión.'
    if state == 'cancelled':
        return 'La tarea fue cancelada; no emite decisión ni se reabre automáticamente.'
    return 'Estado de tarea no reconocido.'


def _direct_target(store, connection, project_id, target_type, target_id):
    """Load a stored target without requiring it to be current; never for hidden data."""
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    from .store import _TARGETS
    if target_type in _HIDDEN_TARGET_TYPES or target_type not in _TARGETS:
        return None
    spec = _SPECS_BY_APPEND_ATTR[_TARGETS[target_type]]
    # Principle revisions and some core targets have a composite/simple key.
    keys = (target_id,) if len(spec.key_columns) == 1 else None
    if keys is None:
        return None
    row = store._entity_row(connection, spec, project_id, keys)
    if row is None:
        return None
    try:
        return store._load_spec_entity_from_row(spec, row)
    except (PersistenceError, ValueError):
        return None


def _safe_target_metadata(store, connection, project_id, target_type, target_id, target):
    if target_type in _HIDDEN_TARGET_TYPES:
        data = {
            'type': target_type,
            'id': target_id,
            'content_visible': False,
            'metadata_only': True,
            'content_policy': 'El contenido de evaluación/entrenamiento permanece oculto salvo purpose explícito y permiso vigente.',
        }
        if target is not None and hasattr(target, 'to_dict'):
            try:
                raw = target.to_dict()
            except (ValueError, TypeError):
                raw = {}
            safe_keys = {
                'eval_case': ('case_id', 'revision_id', 'author_id', 'kind', 'family_id',
                              'language', 'scope', 'origin', 'visibility', 'evaluation_consent', 'release_id'),
                'eval_rubric': ('rubric_id', 'parent_rubric_id', 'author_id', 'visibility',
                                'evaluation_consent', 'release_id'),
                'training_candidate': ('candidate_id', 'author_id', 'kind', 'split', 'release_id',
                                       'release_digest', 'dataset_id', 'case_revision_id', 'origin'),
                'training_dataset': ('dataset_id', 'author_id', 'release_id', 'release_digest', 'status'),
            }[target_type]
            for key in safe_keys:
                if key in raw:
                    data[key] = raw[key]
        return data
    if target is None:
        return {'type': target_type, 'id': target_id, 'available': False}
    if hasattr(target, 'to_dict'):
        try:
            summary = target.to_dict()
        except (ValueError, TypeError):
            summary = None
    else:
        summary = None
    return {'type': target_type, 'id': target_id, 'available': True, 'summary': summary}


def _visible_target_content(store, connection, project_id, target_type, target, policy, actor_id, purpose):
    """Return (content, reason, metadata) for eval/training targets with explicit purpose."""
    if purpose is not None and purpose not in _VALID_PURPOSES:
        raise ValueError('purpose must be induction, evaluation or training')
    if target_type in ('eval_case', 'eval_rubric'):
        if purpose != 'evaluation':
            return None, 'requires_purpose_evaluation', {}
        visible = (actor_id == getattr(target, 'author_id', None) or
                   (getattr(target, 'visibility', None) == 'project' and
                    getattr(target, 'evaluation_consent', False) is True and
                    (policy.permits(actor_id, 'read_evaluation', 'eval_dataset') or
                     policy.permits(actor_id, 'approve', target_type) or
                     policy.permits(actor_id, 'reject', target_type))))
        if not visible:
            return None, 'visibility_or_permission_not_granted', {}
        splits = _evaluation_target_splits(connection, project_id, target_type, target)
        if 'test' in splits:
            # Never expose frozen test content through the review CLI and never
            # consume open_test_once implicitly; only the explicit protocol gate
            # may open test content.
            return None, 'split_test_requires_open_test_once', {
                'splits': splits, 'test_gate_consumed': False,
            }
        from ..evaluation.repository import validate_current
        try:
            validate_current(store, connection, target)
        except PersistenceError as exc:
            return None, 'current_validation_failed:' + exc.code, {'splits': splits}
        return target.to_dict(), None, {'splits': splits}
    if target_type in ('training_candidate', 'training_dataset'):
        if purpose != 'training':
            return None, 'requires_purpose_training', {}
        author = getattr(target, 'author_id', None)
        visible = (actor_id == author or
                   policy.permits(actor_id, 'approve', target_type) or
                   policy.permits(actor_id, 'reject', target_type) or
                   policy.permits(actor_id, 'submit_training', target_type) or
                   policy.permits(actor_id, 'build_training_dataset', target_type) or
                   policy.permits(actor_id, 'export_training', target_type) or
                   policy.permits(actor_id, 'consume_training', target_type))
        if not visible:
            return None, 'visibility_or_permission_not_granted', {}
        try:
            if target_type == 'training_candidate':
                from ..training_data.repository import validate_candidate
                validate_candidate(store, connection, project_id, target.to_dict()['candidate_id'])
            else:
                from ..training_data.datasets import validate_dataset
                validate_dataset(store, connection, project_id, target.to_dict()['dataset_id'])
        except PersistenceError as exc:
            return None, 'current_validation_failed:' + exc.code, {}
        return target.to_dict(), None, {'split': 'train'}
    return None, 'not_restricted_type', {}


def _evaluation_target_splits(connection, project_id, target_type, target):
    rows = connection.execute(
        "SELECT canonical_json,digest_sha256 FROM evaluation_artifacts WHERE project_id=? AND artifact_type='eval_dataset'",
        (project_id,)).fetchall()
    from mason.contracts.canonical import parse_json_object, sha256_bytes
    revision_id = getattr(target, 'revision_id', None)
    rubric_id = getattr(target, 'rubric_id', None)
    rubric_digest = getattr(target, 'digest_sha256', None)
    splits = set()
    for row in rows:
        raw = bytes(row['canonical_json'])
        if sha256_bytes(raw) != row['digest_sha256']:
            continue
        try:
            data = parse_json_object(raw)
        except Exception:
            continue
        for entry in data.get('entries', ()):
            if target_type == 'eval_case':
                matched = revision_id is not None and entry.get('revision_id') == revision_id
            else:
                matched = (rubric_id is not None and entry.get('rubric_id') == rubric_id) or (
                    rubric_digest is not None and entry.get('rubric_digest') == rubric_digest)
            if matched and entry.get('split') in ('train', 'dev', 'test'):
                splits.add(entry['split'])
    return sorted(splits)


def _target_revision_ids(store, connection, project_id, task, target):
    target_type = task.target_type
    if target is None or target_type in _HIDDEN_TARGET_TYPES:
        return ()
    if target_type == 'principle_revision':
        return (task.target_id,)
    if target_type == 'relation':
        return (target.from_revision_id, target.to_revision_id)
    if target_type == 'conflict':
        return tuple(target.revision_ids)
    if target_type == 'case':
        return tuple(rid for rid, _ in target.revision_refs)
    if target_type == 'draft':
        return tuple(item.revision_id for item in target.manifest)
    if target_type == 'formalization':
        return (target.revision_id,)
    if target_type == 'active_inquiry':
        if target.target_type in ('candidate', 'conflict'):
            try:
                nested, _, _ = store._gov_target(connection, project_id, target.target_type, target.target_id)
            except PersistenceError:
                nested = None
            return _target_revision_ids(store, connection,
                project_id, replace(task, target_type=target.target_type, target_id=target.target_id), nested)
    return ()


def _evidence_view(store, connection, project_id, task, actor_id, *, redact_content=False):
    from types import SimpleNamespace
    items = []
    all_authorized = True
    hidden = 0
    for ref in task.evidence_refs:
        source_id, source_revision, source_digest, span_id, span_digest = ref
        entry = {
            'source_id': source_id, 'source_revision': source_revision,
            'source_digest_sha256': source_digest, 'span_id': span_id,
            'span_digest_sha256': span_digest, 'authorized': False,
        }
        if redact_content:
            all_authorized = False
            hidden += 1
            entry.update({
                'content_visible': False,
                'reason': 'hidden_target_content',
                'reason_message': 'Evidencia oculta: el objetivo de evaluación/entrenamiento no es visible para esta consulta.',
            })
            items.append(entry)
            continue
        probe = SimpleNamespace(project_id=project_id, source_ids=(source_id,), evidence_refs=(ref,))
        try:
            store._gov_check_task_sources(connection, probe)
        except PersistenceError as exc:
            all_authorized = False
            hidden += 1
            entry['reason'] = exc.code
            entry['reason_message'] = 'Fuente o span no disponible/autorizado; no se muestra su contenido.'
            items.append(entry)
            continue
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        source_spec = _SPECS_BY_APPEND_ATTR['sources']
        span_spec = _SPECS_BY_APPEND_ATTR['evidence_spans']
        source_row = store._entity_row(connection, source_spec, project_id, (source_id, source_revision))
        span_row = store._entity_row(connection, span_spec, project_id, (span_id,))
        source = store._load_spec_entity_from_row(source_spec, source_row)
        span = store._load_spec_entity_from_row(span_spec, span_row)
        entry.update({
            'authorized': True,
            'source': {
                'source_id': source.source_id, 'source_revision': source.source_revision,
                'source_type': source.source_type, 'title': source.title,
                'author_or_entity': source.author_or_entity, 'document_date': source.document_date,
                'language': source.language, 'status': source.status.value,
                'permission_purposes': sorted({p.purpose.value + ':' + p.status.value for p in source.permissions}),
            },
            'span': {
                'span_id': span.span_id, 'document_id': span.document_id,
                'revision_id': span.revision_id, 'block_id': span.block_id,
                'offset_start': span.offset_start, 'offset_end': span.offset_end,
                'coverage': span.coverage.value, 'page': span.page,
                'section': span.section, 'locator': span.locator,
                'excerpt': span.excerpt, 'excerpt_available': span.excerpt is not None,
            },
        })
        items.append(entry)
    return {
        'source_ids': list(task.source_ids),
        'span_count': len(task.evidence_refs),
        'all_authorized': all_authorized and bool(items or not task.evidence_refs),
        'authorized_count': len(items) - hidden,
        'hidden_or_unavailable_count': hidden,
        'spans': items,
    }


def _statement_view(store, connection, project_id, statement_id, actor_id):
    from .artifacts import StatementInput
    statement = store._gov_artifact(connection, project_id, statement_id, StatementInput)
    descendants = store._gov_statement_descendants(connection, project_id, statement_id)
    sequence_rows = connection.execute(
        'SELECT artifact_id, sequence FROM governance_artifacts WHERE project_id=? AND artifact_type=?',
        (project_id, StatementInput.RECORD_TYPE)).fetchall()
    sequence = {row['artifact_id']: row['sequence'] for row in sequence_rows}
    versions = sorted((statement, *descendants), key=lambda item: (
        sequence.get(item.statement_id, 0), item.statement_id))
    superseded = bool(descendants)
    entry = {
        'statement_id': statement.statement_id,
        'actor_id': statement.actor_id,
        'visibility': statement.visibility,
        'consent': statement.consent,
        'parent_statement_id': statement.parent_statement_id,
        'digest_sha256': statement.digest_sha256,
        'version_count': len(versions),
        'superseded': superseded,
        'text_visible': False,
        'objections_visible': False,
    }
    try:
        store._gov_check_statement_visibility(connection, statement, actor_id)
    except PersistenceError as exc:
        entry['reason'] = 'private_or_consent_unavailable'
        entry['reason_message'] = 'Aportación no visible para este actor; se muestran solo metadatos mínimos.'
        return entry
    rendered_versions = []
    leaf_id = versions[-1].statement_id
    for version in versions:
        item = version.to_dict()
        item['digest_sha256'] = version.digest_sha256
        item['current'] = version.statement_id == leaf_id
        rendered_versions.append(item)
    entry.update({
        'text_visible': True,
        'objections_visible': True,
        'text': statement.text,
        'channel': statement.channel,
        'objections': list(statement.objections),
        'versions': rendered_versions,
    })
    return entry


def _statements_for(store, connection, project_id, revision_ids, actor_id, extra_ids=()):
    ids = set(extra_ids)
    if revision_ids:
        ids.update(store._gov_revision_statements(connection, project_id, tuple(revision_ids)))
    return [_statement_view(store, connection, project_id, sid, actor_id) for sid in sorted(ids)]


def _cases_for(store, connection, project_id, task, actor_id, revision_ids, conflict_id=None, case_ids=()):
    from .artifacts import CaseDecision
    rows = connection.execute(
        "SELECT artifact_id FROM governance_artifacts WHERE project_id=? AND artifact_type=? ORDER BY sequence",
        (project_id, CaseDecision.RECORD_TYPE)).fetchall()
    cases = []
    wanted_revisions = set(revision_ids)
    wanted_ids = set(case_ids)
    for row in rows:
        case = store._gov_artifact(connection, project_id, row['artifact_id'], CaseDecision)
        related = (case.case_id == task.target_id or case.case_id in wanted_ids or
                   (conflict_id is not None and case.conflict_id == conflict_id) or
                   bool(wanted_revisions & {rid for rid, _ in case.revision_refs}))
        if not related:
            continue
        try:
            from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
            revisions = {item.revision_id: item for item in store._fetch_all(
                connection, _SPECS_BY_APPEND_ATTR['revisions'], project_id)}
            decisions = store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['decisions'], project_id)
            current = (
                case.policy_digest == store._gov_policy(connection, project_id).digest_sha256 and
                not store._gov_case_children(connection, project_id, case.case_id) and
                all(rid in revisions and canonical_sha256(revisions[rid].to_dict()) == digest and
                    not any(item.parent_revision_id == rid for item in revisions.values())
                    for rid, digest in case.revision_refs)
            )
        except PersistenceError:
            current = False
        item = case.to_dict()
        item['digest_sha256'] = canonical_sha256(case.to_dict())
        item['current'] = bool(current)
        cases.append(item)
    return cases


def _review_decisions_for(store, connection, project_id, task, target_ids):
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    decisions = store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['decisions'], project_id)
    wanted = set(target_ids) | {task.target_id}
    result = []
    for decision in decisions:
        if (decision.target_id in wanted or decision.expected_revision_id in wanted or
                (decision.target_type.value == task.target_type and decision.target_id == task.target_id)):
            result.append(decision.to_dict())
    return result


def _events_for(store, connection, project_id, task_id):
    rows = connection.execute(
        'SELECT canonical_json,digest_sha256 FROM governance_events WHERE project_id=? AND task_id=? ORDER BY sequence',
        (project_id, task_id)).fetchall()
    from mason.contracts.canonical import parse_json_object, sha256_bytes
    result = []
    for row in rows:
        raw = bytes(row['canonical_json'])
        if sha256_bytes(raw) != row['digest_sha256']:
            _error('CORRUPT_RECORD', 'event digest mismatch')
        result.append(parse_json_object(raw))
    return result


def _redact_events(events):
    redacted = []
    for event in events:
        details = event.get('details')
        safe_details = {}
        if isinstance(details, dict):
            for key, value in sorted(details.items()):
                if key in _SAFE_EVENT_DETAIL_KEYS and isinstance(value, (str, int, bool, type(None))):
                    safe_details[key] = value
                else:
                    safe_details[key] = _REDACTED_TEXT
        redacted.append({
            'event_type': event.get('event_type'),
            'actor_id': event.get('actor_id'),
            'timestamp_utc': event.get('timestamp_utc'),
            'details': safe_details,
            'content_redacted': True,
        })
    return redacted


def _diff_mapping(before, after):
    left = before.to_dict() if hasattr(before, 'to_dict') else dict(before)
    right = after.to_dict() if hasattr(after, 'to_dict') else dict(after)
    changes = {}
    for key in sorted(set(left) | set(right)):
        if left.get(key) != right.get(key):
            changes[key] = {'before': left.get(key), 'after': right.get(key)}
    return changes


def _differences_for(store, connection, project_id, task, target, direct_target):
    if task.target_type in _HIDDEN_TARGET_TYPES:
        return {'available': False, 'reason': 'El objetivo de evaluación/entrenamiento permanece oculto por defecto.'}
    if task.target_type == 'principle_revision':
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        spec = _SPECS_BY_APPEND_ATTR['revisions']
        current = direct_target or target
        if current is None or getattr(current, 'parent_revision_id', None) is None:
            return {'available': False, 'reason': 'La revisión no tiene una revisión padre registrada.'}
        parent_row = store._entity_row(connection, spec, project_id, (current.parent_revision_id,))
        if parent_row is None:
            return {'available': False, 'reason': 'La revisión padre ya no está disponible.'}
        parent = store._load_spec_entity_from_row(spec, parent_row)
        return {
            'available': True,
            'kind': 'parent_revision',
            'before_revision_id': parent.revision_id,
            'after_revision_id': current.revision_id,
            'changed_fields': _diff_mapping(parent, current),
        }
    if task.target_type == 'conflict':
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        spec = _SPECS_BY_APPEND_ATTR['revisions']
        revisions = []
        for rid in (target.revision_ids if target is not None else ()):
            row = store._entity_row(connection, spec, project_id, (rid,))
            if row is not None:
                revisions.append(store._load_spec_entity_from_row(spec, row))
        if len(revisions) < 2:
            return {'available': False, 'reason': 'No hay dos revisiones disponibles para comparar.'}
        base = revisions[0]
        pairs = []
        for other in revisions[1:]:
            pairs.append({
                'before_revision_id': base.revision_id,
                'after_revision_id': other.revision_id,
                'changed_fields': _diff_mapping(base, other),
            })
        return {'available': True, 'kind': 'conflict_revisions', 'pairs': pairs}
    return {'available': False, 'reason': 'El servicio no ofrece un diff estructural para este tipo de objetivo.'}


def _conflict_view(store, connection, project_id, task, direct_target, actor_id):
    if task.target_type != 'conflict':
        return None
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    conflict = direct_target
    if conflict is None:
        try:
            conflict, _, _ = store._gov_target(connection, project_id, 'conflict', task.target_id)
        except PersistenceError:
            return {'available': False, 'conflict_id': task.target_id}
    record = conflict.to_dict()
    analyses = []
    artifacts = []
    for artifact in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['conflict_runs'], project_id):
        matching = [item for item in artifact.analyses if item.conflict_id == task.target_id]
        if not matching:
            continue
        artifacts.append(artifact)
        for item in matching:
            analysis = item.to_dict()
            analysis['run_id'] = artifact.run_id
            analysis['run_policy_sha256'] = artifact.policy_sha256
            analysis['authority'] = 'provisional_analysis_not_decision'
            for ref in analysis.get('source_refs', ()):
                ref['authorized'] = _analysis_ref_authorized(store, connection, project_id, ref)
            analyses.append(analysis)
    analysis_ids = {item['analysis_id'] for item in analyses}
    witnesses = []
    for record_item in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['conflict_witnesses'], project_id):
        if record_item.witness.analysis_id in analysis_ids:
            witness = record_item.to_dict()
            witness['authority'] = 'synthetic_witness_not_decision'
            witnesses.append(witness)
    return {
        'available': True,
        'conflict': record,
        'analyses': analyses,
        'witnesses': witnesses,
        'authority_note': 'Las opciones, análisis y testigos son revisables y no emiten decisiones ni autoridad.',
        '_artifacts': artifacts,
    }


def _analysis_ref_authorized(store, connection, project_id, ref):
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    from mason.contracts import PermissionPurpose, PermissionStatus, SourceStatus
    source_spec = _SPECS_BY_APPEND_ATTR['sources']
    span_spec = _SPECS_BY_APPEND_ATTR['evidence_spans']
    source_row = store._entity_row(connection, source_spec, project_id,
        (ref['source_id'], ref['source_revision']))
    span_row = store._entity_row(connection, span_spec, project_id, (ref['span_id'],))
    if source_row is None or span_row is None:
        return False
    if (source_row['digest_sha256'] != ref['source_digest_sha256'] or
            span_row['digest_sha256'] != ref['span_digest_sha256']):
        return False
    sources = store._fetch_all(connection, source_spec, project_id)
    if any(item.source_id == ref['source_id'] and item.source_revision != ref['source_revision'] for item in sources):
        return False
    source = store._load_spec_entity_from_row(source_spec, source_row)
    span = store._load_spec_entity_from_row(span_spec, span_row)
    return (span.source_id, span.source_revision) == (ref['source_id'], ref['source_revision']) and (
        source.status is SourceStatus.ACCEPTED and any(
            p.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES and p.status is PermissionStatus.ALLOWED
            for p in source.permissions))


def _active_inquiry_view(store, connection, project_id, task, actor_id):
    if task.target_type != 'active_inquiry':
        return None, ()
    from ..active_learning.pool import _load
    from mason.contracts.canonical import parse_json_object, sha256_bytes
    try:
        data = _load(connection, 'active_inquiries', 'inquiry_id', project_id, task.target_id)
    except PersistenceError as exc:
        return ({'available': False, 'inquiry_id': task.target_id, 'reason': exc.code}, ())
    statement_ids = []
    responses = []
    rows = connection.execute(
        'SELECT canonical_json,digest_sha256 FROM active_events WHERE project_id=? ORDER BY sequence',
        (project_id,)).fetchall()
    for row in rows:
        raw = bytes(row['canonical_json'])
        if sha256_bytes(raw) != row['digest_sha256']:
            _error('CORRUPT_RECORD', 'active event digest mismatch')
        event = parse_json_object(raw)
        if event.get('record_type') != 'active_response' or event.get('inquiry_id') != task.target_id:
            continue
        ref = event.get('response', {})
        if ref.get('kind') == 'statement' and ref.get('id'):
            statement_ids.append(ref['id'])
        responses.append({
            'event_id': event.get('event_id'),
            'task_id': event.get('task_id'),
            'actor_id': event.get('actor_id'),
            'response_kind': ref.get('kind'),
            'response_id': ref.get('id'),
            'response_digest': ref.get('digest'),
        })
    view = {
        'available': True,
        'inquiry': data,
        'question': data.get('question'),
        'options': data.get('options', []),
        'responses': responses,
        'authority_note': 'La consulta y sus respuestas no aprueban normas ni crean autoridad.',
    }
    return view, tuple(statement_ids)


def _diagnose_task(store, connection, project_id, task, state, assigned_actor, policy, actor_id):
    diagnostics = []
    target, target_digest = None, None
    if state == 'decided':
        diagnostics.append({
            'code': 'TASK_DECIDED', 'scope': 'task',
            'message': 'La tarea ya fue decidida; el historial no se sobrescribe. Crea una nueva tarea si necesitas otra revisión.',
        })
    elif state == 'cancelled':
        diagnostics.append({
            'code': 'TASK_CANCELLED', 'scope': 'task',
            'message': 'La tarea fue cancelada; no emite decisión y no se reabre automáticamente.',
        })
    if policy.digest_sha256 != task.policy_digest:
        diagnostics.append({
            'code': 'POLICY_CHANGED', 'scope': 'task',
            'message': 'La política vigente cambió respecto a la política congelada en la tarea; la tarea es histórica.',
        })
    try:
        loaded, digest, _ = store._gov_target(connection, project_id, task.target_type, task.target_id)
    except PersistenceError as exc:
        loaded, digest = None, None
        message = exc.message or ''
        if 'historical' in message:
            code = 'TARGET_HISTORICAL'
            text = 'El objetivo referenciado es histórico: existe una versión posterior o fue superado.'
        elif exc.code == 'ENTITY_NOT_FOUND':
            code = 'TARGET_MISSING'
            text = 'El objetivo referenciado ya no está disponible en el proyecto.'
        elif exc.code == 'GOVERNANCE_DENIED':
            code = 'TARGET_UNAVAILABLE'
            text = 'El objetivo no es accesible con la autorización vigente.'
        else:
            code = 'TARGET_UNAVAILABLE'
            text = 'El objetivo no pudo verificarse con el estado actual.'
        diagnostics.append({'code': code, 'scope': 'task', 'message': text})
    else:
        target, target_digest = loaded, digest
        if target_digest != task.target_digest:
            diagnostics.append({
                'code': 'TARGET_CHANGED', 'scope': 'task',
                'message': 'El objetivo cambió desde que se creó la tarea (digest distinto); la tarea quedó obsoleta.',
            })
    # Source/evidence freshness is checked through the same domain function used on commit.
    try:
        store._gov_check_task_sources(connection, task)
    except PersistenceError as exc:
        message = exc.message or ''
        if 'unauthorized' in message or 'unavailable' in message:
            code, text = 'SOURCES_UNAUTHORIZED', 'Una fuente requerida ya no está aceptada o autorizada para fuentes constitucionales.'
        elif 'revision changed' in message or 'changed' in message:
            code, text = 'SOURCES_CHANGED', 'Una fuente o span cambió de revisión o digest desde que se creó la tarea.'
        else:
            code, text = 'SOURCES_UNAVAILABLE', 'La evidencia de la tarea no pudo verificarse.'
        diagnostics.append({'code': code, 'scope': 'task', 'message': text})
    # Consent/visibility checks can depend on the selected actor.
    try:
        store._gov_check_task_consent(connection, task, actor_id)
    except PersistenceError as exc:
        message = exc.message or ''
        if 'not visible' in message or 'consent' in message or exc.code in ('GOVERNANCE_DENIED', 'SPLIT_ACCESS_DENIED'):
            code, text = 'CONSENT_OR_VISIBILITY', 'Una aportación vinculada no es visible para este actor o retiró consentimiento/objeción.'
        elif exc.code == 'STALE_REVISION':
            code, text = 'CONSENT_CHANGED', 'Una aportación vinculada cambió o quedó histórica; la revisión requiere reevaluación.'
        else:
            code, text = 'CONSENT_UNAVAILABLE', 'No se pudo verificar el consentimiento de las aportaciones vinculadas.'
        diagnostics.append({'code': code, 'scope': 'task', 'message': text})
    if policy.separate_author:
        try:
            authors = store._gov_target_authors(connection, task)
        except PersistenceError:
            authors = set()
        if actor_id == task.created_by or actor_id in authors:
            diagnostics.append({
                'code': 'ACTOR_IS_KNOWN_AUTHOR', 'scope': 'actor',
                'message': 'La política exige revisor separado; este actor es creador o autor conocido del objetivo.',
            })
    if state == 'claimed' and assigned_actor != actor_id:
        diagnostics.append({
            'code': 'ASSIGNED_TO_OTHER', 'scope': 'actor',
            'message': 'La tarea está reclamada por otro actor; esta identidad local no puede continuar.',
        })
    task_blockers = [d for d in diagnostics if d['scope'] == 'task']
    fresh = not task_blockers
    hint = None
    if task_blockers:
        hint = ('No se sobrescribe la tarea anterior. Crea una nueva tarea sobre el objetivo y la política vigentes '
                'con `mason constitution review reopen ...` (usa --target-id si el objetivo histórico tiene sucesor).')
        if any(d['code'] == 'TARGET_HISTORICAL' for d in task_blockers):
            hint = ('La revisión/objetivo es histórico. No se sobrescribe la tarea anterior; reabre con '
                    '`mason constitution review reopen ... --target-id <revisión vigente>` o crea una tarea nueva.')
        if state == 'cancelled':
            hint = ('La ronda fue cancelada y no emite decisión. Crea una nueva ronda/tarea si procede; '
                    'no se reabre la tarea cancelada.')
    return {
        'fresh': fresh,
        'usable_by_actor': not diagnostics,
        'diagnostics': diagnostics,
        'reopen_hint': hint,
        'state_guidance': _state_guidance(state, assigned_actor, actor_id),
        '_target': target,
        '_target_digest': target_digest,
    }


def task_diagnostics(store, project_id, task_id, *, actor_id):
    """Return freshness/authorization diagnostics without mutating anything."""
    with store._read_transaction() as connection:
        policy = _require_member(store, connection, project_id, actor_id)
        task, row = store._gov_task(connection, project_id, task_id)
        result = _diagnose_task(store, connection, project_id, task, row['state'], row['assigned_actor'], policy, actor_id)
    return {
        'task_id': task.task_id, 'state': row['state'], 'assigned_actor': row['assigned_actor'],
        'fresh': result['fresh'], 'usable_by_actor': result['usable_by_actor'],
        'diagnostics': result['diagnostics'], 'reopen_hint': result['reopen_hint'],
        'state_guidance': result['state_guidance'],
    }


def _task_freshness_summary(store, connection, project_id, task, state, assigned, policy, actor_id):
    diagnostics = _diagnose_task(store, connection, project_id, task, state, assigned, policy, actor_id)
    # Avoid recomputing target authors for every list row; only expose diagnostics.
    return {
        'fresh': diagnostics['fresh'],
        'usable_by_actor': diagnostics['usable_by_actor'],
        'diagnostics': diagnostics['diagnostics'],
        'reopen_hint': diagnostics['reopen_hint'],
    }


def review_task_listing(store, project_id, *, actor_id, state=None):
    """List review tasks with safe metadata, policy and freshness summaries."""
    with store._read_transaction() as connection:
        policy = _require_member(store, connection, project_id, actor_id)
        rows = connection.execute(
            'SELECT task_id FROM governance_tasks WHERE project_id=? ORDER BY task_id',
            (project_id,)).fetchall()
        result = []
        for row in rows:
            task, item = store._gov_task(connection, project_id, row['task_id'])
            if state is not None and item['state'] != state:
                continue
            try:
                authors = sorted(store._gov_target_authors(connection, task))
                authorship_complete = True
            except PersistenceError:
                authors = [task.created_by]
                authorship_complete = False
            freshness = _task_freshness_summary(store, connection, project_id, task, item['state'],
                item['assigned_actor'], policy, actor_id)
            hidden_target = task.target_type in _HIDDEN_TARGET_TYPES
            evidence = _evidence_view(store, connection, project_id, task, actor_id,
                                      redact_content=hidden_target)
            conflict_summary = None
            if task.target_type == 'conflict':
                direct = _direct_target(store, connection, project_id, task.target_type, task.target_id)
                conflict_view = _conflict_view(store, connection, project_id, task, direct, actor_id)
                if conflict_view and conflict_view.get('available'):
                    record = conflict_view['conflict']
                    conflict_summary = {
                        'status': record.get('status'),
                        'kind': record.get('kind'),
                        'severity': record.get('severity'),
                        'analysis_count': len(conflict_view['analyses']),
                        'witness_count': len(conflict_view['witnesses']),
                    }
            result.append({
                'task_id': task.task_id,
                'state': item['state'],
                'assigned_actor': item['assigned_actor'],
                'priority': task.priority,
                'target_type': task.target_type,
                'target_id': task.target_id,
                'target_digest': task.target_digest,
                'reason': _REDACTED_TEXT if hidden_target else task.reason,
                'reason_redacted': hidden_target,
                'created_by': task.created_by,
                'known_authors': authors,
                'authorship_complete': authorship_complete,
                'policy': {
                    'policy_id': policy.policy_id,
                    'version': policy.version,
                    'digest_sha256': policy.digest_sha256,
                    'current_for_task': policy.digest_sha256 == task.policy_digest,
                },
                'source_ids': list(task.source_ids),
                'span_count': len(task.evidence_refs),
                'authorized_span_count': evidence['authorized_count'],
                'evidence_authorized': evidence['all_authorized'],
                'options': [] if hidden_target else list(task.options),
                'options_redacted': hidden_target,
                'conflict_summary': conflict_summary,
                'fresh': freshness['fresh'],
                'usable_by_actor': freshness['usable_by_actor'],
                'diagnostic_codes': [item['code'] for item in freshness['diagnostics']],
                'reopen_hint': freshness['reopen_hint'],
            })
        return result


def review_task_detail(store, project_id, task_id, *, actor_id, purpose=None):
    """Return the complete visibility-checked context for one review task."""
    if purpose is not None and purpose not in _VALID_PURPOSES:
        raise ValueError('purpose must be induction, evaluation or training')
    with store._read_transaction() as connection:
        policy = _require_member(store, connection, project_id, actor_id)
        task, row = store._gov_task(connection, project_id, task_id)
        state, assigned = row['state'], row['assigned_actor']
        freshened = _diagnose_task(store, connection, project_id, task, state, assigned, policy, actor_id)
        target = freshened['_target']
        direct_target = _direct_target(store, connection, project_id, task.target_type, task.target_id)
        if task.target_type in _HIDDEN_TARGET_TYPES:
            # The validated target is only used internally to check permissions;
            # content is disclosed separately below after explicit purpose checks.
            hidden_target = target
            if hidden_target is None and direct_target is not None:
                hidden_target = direct_target
            target_view = _safe_target_metadata(store, connection, project_id, task.target_type, task.target_id, hidden_target)
            if hidden_target is not None:
                content, reason, extra = _visible_target_content(store, connection, project_id,
                    task.target_type, hidden_target, policy, actor_id, purpose)
                if content is not None:
                    target_view.update({'content_visible': True, 'metadata_only': False, 'content': content, **extra})
                else:
                    target_view.update({'content_visible': False, 'metadata_only': True,
                                        'content_hidden_reason': reason, **extra})
        else:
            target_view = _safe_target_metadata(store, connection, project_id, task.target_type, task.target_id,
                direct_target if direct_target is not None else target)
        hidden_target_content = (task.target_type in _HIDDEN_TARGET_TYPES and
                                 target_view.get('content_visible') is not True)
        try:
            authors = sorted(store._gov_target_authors(connection, task))
            authorship_complete = True
        except PersistenceError:
            authors = [task.created_by]
            authorship_complete = False
        revision_ids = _target_revision_ids(store, connection, project_id, task,
            direct_target if direct_target is not None else target)
        active_view, active_statement_ids = _active_inquiry_view(store, connection, project_id, task, actor_id)
        conflict_view = _conflict_view(store, connection, project_id, task,
            direct_target if task.target_type == 'conflict' else target, actor_id)
        statements = _statements_for(store, connection, project_id, revision_ids, actor_id, active_statement_ids)
        conflict_id = task.target_id if task.target_type == 'conflict' else None
        cases = _cases_for(store, connection, project_id, task, actor_id, revision_ids,
            conflict_id=conflict_id, case_ids={task.target_id} if task.target_type == 'case' else ())
        case_ids = {case['case_id'] for case in cases}
        decision_ids = set(target_ids := set(revision_ids) | {task.target_id})
        decision_ids.update(case_ids)
        decisions = _review_decisions_for(store, connection, project_id, task, decision_ids)
        events = _events_for(store, connection, project_id, task_id)
        evidence = _evidence_view(store, connection, project_id, task, actor_id,
                                  redact_content=hidden_target_content)
        differences = _differences_for(store, connection, project_id, task, target, direct_target)
        if hidden_target_content:
            statements = []
            cases = []
            decisions = []
            events = _redact_events(events)
            differences = {'available': False, 'reason': 'El objetivo de evaluación/entrenamiento permanece oculto por defecto.'}
        task_payload = task.to_dict()
        if hidden_target_content:
            task_payload['reason'] = _REDACTED_TEXT
            task_payload['options'] = []
        detail = {
            'task': task_payload,
            'state': state,
            'assigned_actor': assigned,
            'policy': _policy_summary(policy, task, actor_id),
            'authorship': {
                'created_by': task.created_by,
                'known_target_authors': authors,
                'authorship_complete': authorship_complete,
                'actor_is_task_creator': actor_id == task.created_by,
                'separate_author': policy.separate_author,
                'actor_blocked_by_separate_author': bool(policy.separate_author and
                    (actor_id == task.created_by or actor_id in authors)),
            },
            'freshness': {
                'fresh': freshened['fresh'],
                'usable_by_actor': freshened['usable_by_actor'],
                'diagnostics': freshened['diagnostics'],
                'reopen_hint': freshened['reopen_hint'],
                'state_guidance': _state_guidance(state, assigned, actor_id),
            },
            'target': target_view,
            'evidence': evidence,
            'conflict': conflict_view,
            'active_inquiry': active_view,
            'statements': statements,
            'cases': cases,
            'review_decisions': decisions,
            'events': events,
            'differences': differences,
            'redacted_fields': (['task.reason', 'task.options', 'events', 'evidence.spans',
                                 'statements', 'cases', 'review_decisions']
                                if hidden_target_content else []),
            'limits': [
                'La identidad de actor es una selección local; no autentica a una persona.',
                'Esta vista es de solo lectura: no crea decisiones, autoridad, releases ni votos.',
                'Los datos ocultos por visibilidad o finalidad se muestran solo como metadatos mínimos.',
            ],
        }
        artifacts = conflict_view.pop('_artifacts', ()) if conflict_view else ()
    if conflict_view is not None and conflict_view.get('available'):
        try:
            from ..conflicts import conflict_run_is_current
            current_runs = {}
            for artifact in artifacts:
                try:
                    current_runs[artifact.run_id] = bool(conflict_run_is_current(
                        store, artifact, policy_sha256=policy.digest_sha256))
                except (PersistenceError, ValueError):
                    current_runs[artifact.run_id] = False
            for analysis in conflict_view['analyses']:
                analysis['run_current'] = current_runs.get(analysis['run_id'], False)
        except (PersistenceError, ValueError):
            for analysis in conflict_view['analyses']:
                analysis['run_current'] = None
    return detail


def explain_review_error(store, project_id, task_id, actor_id, error, *, action=None, expected_revision=None):
    """Turn a domain error into a readable JSON payload with explicit reopen guidance."""
    current_revision = None
    task_state = None
    assigned_actor = None
    try:
        current_revision = store.get_state(project_id).revision
    except PersistenceError:
        pass
    diagnostics = []
    if task_id is not None:
        try:
            task, task_state, assigned_actor = store.get_review_task(project_id, task_id)
            info = task_diagnostics(store, project_id, task_id, actor_id=actor_id) if actor_id else None
            diagnostics = info['diagnostics'] if info else []
        except PersistenceError:
            pass
    code = getattr(error, 'code', 'ERROR')
    message = getattr(error, 'message', str(error))
    task_diagnostics_only = [row for row in diagnostics if row.get('scope') == 'task']
    explanation = 'La operación no se aplicó; no se emitió ninguna decisión.'
    reopen = {
        'required': False,
        'hint': 'No se modificó el historial. Revisa el detalle con `review detail` y reintenta cuando corresponda.',
    }
    if task_state == 'cancelled' and code in ('INVALID_TRANSITION', 'GOVERNANCE_DENIED', 'STALE_REVISION'):
        explanation = 'La tarea/ronda está cancelada; no se aplicó ningún cambio y no se emite decisión.'
        reopen = {
            'required': True,
            'hint': 'Una cancelación no emite decisión. Crea una nueva ronda/tarea si procede; no se reabre la cancelada.',
        }
    elif task_state == 'decided' and code in ('INVALID_TRANSITION', 'GOVERNANCE_DENIED', 'STALE_REVISION'):
        explanation = 'La tarea ya fue decidida; no se sobrescribe el trabajo anterior.'
        reopen = {
            'required': True,
            'hint': 'Crea una nueva tarea con `mason constitution review reopen ...`; la decisión anterior permanece intacta.',
        }
    elif code == 'STALE_REVISION' and message.startswith('expected revision '):
        explanation = ('La revisión esperada está obsoleta (CAS). No se aplicó ningún cambio ni se emitió decisión; '
                       'vuelve a inspeccionar la tarea y reintenta con la revisión actual.')
        reopen = {
            'required': False,
            'retryable': True,
            'current_revision': current_revision,
            'hint': f'Reintenta con expected_revision={current_revision} si la tarea sigue vigente.',
        }
    elif code in ('STALE_REVISION', 'INVALID_TRANSITION', 'REFERENCE_MISMATCH', 'INVALID_AGGREGATE') and (
            task_diagnostics_only or any(token in message for token in ('historical', 'policy changed', 'target changed',
                'cancelled', 'already decided', 'consent', 'unauthorized', 'unavailable'))):
        if task_state == 'cancelled' or 'cancelled' in message:
            explanation = 'La tarea/ronda está cancelada; no se aplicó ningún cambio y no se emite decisión.'
            reopen = {
                'required': True,
                'hint': 'Una cancelación no emite decisión. Crea una nueva ronda/tarea si procede; no se reabre la cancelada.',
            }
        elif task_state == 'decided' or 'already decided' in message:
            explanation = 'La tarea ya fue decidida; no se sobrescribe el trabajo anterior.'
            reopen = {
                'required': True,
                'hint': 'Crea una nueva tarea con `mason constitution review reopen ...`; la decisión anterior permanece intacta.',
            }
        elif code == 'STALE_REVISION' or task_diagnostics_only:
            explanation = 'La tarea o su objetivo quedaron históricos/cambiaron; no se aplicó ningún cambio.'
            hint = 'No se sobrescribe la tarea anterior. Crea una nueva tarea con `mason constitution review reopen ...` (usa --target-id si hay sucesor).'
            if any(d['code'] == 'TARGET_HISTORICAL' for d in task_diagnostics_only):
                hint = 'El objetivo es histórico. No se sobrescribe la tarea; usa `review reopen ... --target-id <revisión vigente>`.'
            reopen = {'required': True, 'hint': hint}
        else:
            explanation = 'La precondición de dominio falló; no se aplicó ningún cambio ni se emitió decisión.'
    elif code == 'INVALID_TRANSITION':
        if action == 'reopen' and 'still active' in message:
            explanation = 'La tarea anterior sigue activa; no hace falta reabrirla y no se creó ninguna tarea nueva.'
            reopen = {'required': False, 'hint': 'Usa las transiciones existentes (claim/defer/resume/decide) sobre la tarea activa.'}
        elif task_state == 'claimed' and assigned_actor not in (None, actor_id):
            explanation = 'La tarea está reclamada por otro actor; no se aplicó ningún cambio.'
            reopen = {'required': False, 'hint': 'La tarea debe reclamarla o continuarla su actor asignado.'}
        elif task_state == 'queued':
            explanation = 'La transición no es válida desde el estado en cola; primero debe reclamarse.'
            reopen = {'required': False, 'hint': 'Usa `review claim` antes de diferir, reanudar o decidir.'}
        elif message == 'task must be claimed by actor':
            explanation = 'La tarea no está reclamada por este actor; no se emitió decisión.'
            reopen = {'required': False, 'hint': 'Reclama la tarea con `review claim` con el actor asignado y vuelve a decidir.'}
        else:
            explanation = 'La transición de tarea no es válida; no se aplicó ningún cambio.'
            reopen = {'required': False, 'hint': 'Consulta el estado y las acciones disponibles con `review detail`.'}
    elif code == 'GOVERNANCE_DENIED':
        if 'separate' in message or 'own work' in message or 'author' in message:
            explanation = 'La política exige revisión separada del autor o creador; no se emitó decisión.'
            reopen = {'required': False, 'hint': 'Selecciona otro actor revisor autorizado; no se modificó la tarea.'}
        elif 'actor' in message or 'policy' in message or 'permission' in message or 'denies' in message:
            explanation = 'El actor seleccionado carece de rol/permiso vigente para esta operación; no se emitió decisión.'
            reopen = {'required': False, 'hint': 'Revisa la política y elige un actor autorizado; no se modificó la tarea.'}
        else:
            explanation = 'La operación fue denegada por la política o visibilidad vigente; no se emitió decisión.'
            reopen = {'required': False, 'hint': 'Revisa el detalle y los permisos vigentes; no se expuso contenido oculto.'}
    return {
        'error': {
            'code': code,
            'message': message,
            'action': action,
            'task_id': task_id,
            'task_state': task_state,
            'assigned_actor': assigned_actor,
            'expected_revision': expected_revision,
            'current_revision': current_revision,
            'explanation': explanation,
            'reopen': reopen,
            'diagnostics': diagnostics,
        }
    }
