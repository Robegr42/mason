"""Transactional operations for locally governed constitutional releases."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_id, require_text
from ..core.models import DraftStatus
from ..persistence.errors import PersistenceError
from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
from ..synthesis.validation import require_current_intrinsic_report


def _deny(message: str, code: str = 'GOVERNANCE_DENIED') -> None:
    raise PersistenceError(code, message)


def _authorized(store, connection, project_id, draft, actor_id, action):
    policy = store._gov_policy(connection, project_id)
    project = store._decode_project(store._require_project_row(connection, project_id))
    ref = project.ratification_policy
    if (ref.policy_id, ref.version, ref.digest_sha256) != (policy.policy_id, policy.version, policy.digest_sha256):
        binding = connection.execute('SELECT * FROM ratification_policy_bindings WHERE project_id=? ORDER BY sequence DESC LIMIT 1', (project_id,)).fetchone()
        if binding is None:
            _deny('project ratification policy has no executable binding')
        raw = bytes(binding['canonical_json'])
        payload = parse_json_object(raw)
        if (sha256_bytes(raw) != binding['digest_sha256'] or canonical_json_bytes(payload) != raw or
                payload.get('project_id') != project_id or payload.get('event_id') != binding['event_id'] or
                payload.get('ratification_policy') != ref.to_dict() or payload.get('governance_policy_sha256') != binding['policy_digest']):
            _deny('ratification policy binding is corrupt', 'CORRUPT_RECORD')
        if binding['policy_digest'] != policy.digest_sha256:
            _deny('ratification policy binding does not match the current governance policy', 'STALE_VALIDATION')
    if not policy.permits(actor_id, action, 'draft'):
        _deny('actor is not authorized for this release action')
    authors = set()
    if policy.separate_author:
        for entry in draft.manifest:
            authors.update(store._gov_target_authors(connection, SimpleNamespace(
                project_id=project_id, target_type='principle_revision', target_id=entry.revision_id)))
    if actor_id in authors:
        _deny('known author cannot perform this release action')
    return policy


def _validated_report(store, connection, project_id, draft, allowed_status):
    try:
        report = require_current_intrinsic_report(store, connection, project_id, draft,
                                                  allowed_statuses=(allowed_status,))
    except PersistenceError as exc:
        raise PersistenceError('STALE_VALIDATION', f'validated report is not current: {exc}') from exc
    digest = canonical_sha256(report.to_dict())
    rows = connection.execute('SELECT canonical_json,digest_sha256 FROM governance_events WHERE project_id=? AND event_type=? ORDER BY sequence DESC',
                              (project_id, 'decided')).fetchall()
    for row in rows:
        raw = bytes(row['canonical_json'])
        if sha256_bytes(raw) != row['digest_sha256']:
            _deny('governance event digest mismatch', 'CORRUPT_RECORD')
        event = parse_json_object(raw)
        details = event.get('details', {})
        if event.get('event_id') in draft.decision_ids and details.get('action') == 'validate_draft':
            if (details.get('intrinsic_report_id'), details.get('intrinsic_report_sha256'), details.get('draft_content_sha256')) != (report.report_id, digest, report.draft_content_sha256):
                _deny('report does not match the report approved by human validation', 'STALE_VALIDATION')
            return report
    _deny('no validation decision bound to the exact intrinsic report', 'STALE_VALIDATION')



def bind_ratification_policy(store, project_id: str, *, actor_id: str, event_id: str,
                             reason: str, expected_revision: int):
    """Bind the project policy reference to current executable rules, with audit and CAS."""
    for name, value in (('project_id', project_id), ('actor_id', actor_id), ('event_id', event_id)):
        require_id(value, name)
    require_text(reason, 'reason', max_length=5000)
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, None)
        policy = store._gov_policy(connection, project_id)
        if 'maintainer' not in policy.roles_for(actor_id):
            _deny('only a maintainer can bind the ratification policy')
        project = store._decode_project(row)
        ref = project.ratification_policy
        if ref.digest_sha256 is None:
            _deny('ratification policy reference needs a digest')
        sequence = connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM ratification_policy_bindings WHERE project_id=?', (project_id,)).fetchone()[0]
        payload = {'record_type':'ratification_policy_binding', 'schema_version':'1.0', 'project_id':project_id,
                   'event_id':event_id, 'actor_id':actor_id, 'timestamp_utc':store._clock(), 'reason':reason,
                   'ratification_policy':ref.to_dict(), 'governance_policy_sha256':policy.digest_sha256}
        raw = canonical_json_bytes(payload)
        connection.execute('INSERT INTO ratification_policy_bindings(project_id,event_id,sequence,policy_digest,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                           (project_id,event_id,sequence,policy.digest_sha256,raw,sha256_bytes(raw)))
        store._gov_event(connection,project_id,event_id,None,actor_id,'ratification_policy_bound',
                         {'binding_sha256':sha256_bytes(raw), 'policy_digest':policy.digest_sha256})
        return store._gov_bump(connection,row)

def prepare_ratification(store, project_id: str, draft_id: str, *, actor_id: str, event_id: str,
                         reason: str, expected_revision: int):
    """Explicitly prepare a validated draft after rechecking the human decision."""
    for name, value in (('project_id', project_id), ('draft_id', draft_id), ('actor_id', actor_id), ('event_id', event_id)):
        require_id(value, name)
    require_text(reason, 'reason', max_length=5000)
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, None)
        draft, _, spec = store._gov_target(connection, project_id, 'draft', draft_id)
        policy = _authorized(store, connection, project_id, draft, actor_id, 'prepare_ratification')
        report = _validated_report(store, connection, project_id, draft, 'validated')
        ready = replace(draft, status=DraftStatus.READY_FOR_RATIFICATION)
        store._check_replacement_transition(draft, ready)
        store._gov_write_core(connection, project_id, spec, ready, append=False, project_revision=row['revision'] + 1)
        store._gov_validate_snapshot(connection, project_id, row)
        store._gov_event(connection, project_id, event_id, None, actor_id, 'ratification_prepared',
                         {'draft_id': draft_id, 'content_sha256': report.draft_content_sha256,
                          'report_sha256': canonical_sha256(report.to_dict()), 'policy_sha256': policy.digest_sha256,
                          'reason': reason})
        return store._gov_bump(connection, row)


def ratify(store, project_id: str, draft_id: str, *, actor_id: str, event_id: str,
           release_id: str, version: str, changelog: str, change_classification: str,
           reason: str, expected_revision: int, confirmed_activation: bool):
    """Ratify exactly the validated content and activate it in one transaction."""
    import sqlite3
    from .models import ConstitutionRelease, RatificationRecord
    for name, value in (('project_id', project_id), ('draft_id', draft_id), ('actor_id', actor_id),
                        ('event_id', event_id), ('release_id', release_id)):
        require_id(value, name)
    require_text(reason, 'reason', max_length=5000)
    if confirmed_activation is not True:
        _deny('ratification requires explicit confirmation of activation')
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, None)
        draft, _, _ = store._gov_target(connection, project_id, 'draft', draft_id)
        policy = _authorized(store, connection, project_id, draft, actor_id, 'ratify')
        report = _validated_report(store, connection, project_id, draft, 'ready_for_ratification')
        report_digest = canonical_sha256(report.to_dict())
        events = store.list_governance_events(project_id)
        preparation = next((e for e in reversed(events) if e.get('event_type') == 'ratification_prepared'
                            and e.get('details', {}).get('draft_id') == draft_id), None)
        if preparation is None or any(preparation['details'].get(k) != v for k, v in (
                ('content_sha256', report.draft_content_sha256), ('report_sha256', report_digest),
                ('policy_sha256', policy.digest_sha256))):
            _deny('preparation does not match the current validation and policy', 'STALE_VALIDATION')
        active = connection.execute('SELECT release_id,revision FROM active_releases WHERE project_id=?', (project_id,)).fetchone()
        previous_id = active['release_id'] if active else None
        if draft.parent_release_id != previous_id:
            _deny('draft parent must be the current active release', 'STALE_REVISION')
        composition_spec = _SPECS_BY_APPEND_ATTR['draft_compositions']
        comp_row = store._entity_row(connection, composition_spec, project_id, (report.composition_id,))
        composition = store._load_spec_entity_from_row(composition_spec, comp_row)
        revision_ids = {item.revision_id for item in draft.manifest}
        relations = [r.to_dict() for r in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['relations'], project_id)
                     if r.from_revision_id in revision_ids and r.to_revision_id in revision_ids]
        conflicts = [c.to_dict() for c in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['conflicts'], project_id)
                     if revision_ids.intersection(c.revision_ids)]
        selected_revisions = [r.to_dict() for r in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['revisions'], project_id)
                              if r.revision_id in revision_ids]
        source_refs = {(ref.source_id, ref.source_revision) for section in composition.sections
                       for entry in section.entries for ref in entry.source_refs}
        sources = [source.to_dict() for source in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['sources'], project_id)
                   if (source.source_id, source.source_revision) in source_refs]
        from ..governance.artifacts import CaseDecision
        case_rows = connection.execute('SELECT artifact_id FROM governance_artifacts WHERE project_id=? AND artifact_type=?',
                                       (project_id, CaseDecision.RECORD_TYPE)).fetchall()
        cases = []
        for case_row in case_rows:
            case = store._gov_artifact(connection, project_id, case_row['artifact_id'], CaseDecision)
            if revision_ids.intersection(ref[0] for ref in case.revision_refs):
                cases.append(case.to_dict())
        snapshot = {'project_id': project_id, 'composition': composition.to_dict(),
                    'revisions': sorted(selected_revisions, key=lambda r: r['principle_id']),
                    'relations': sorted(relations, key=lambda r: r['relation_id']),
                    'conflicts': sorted(conflicts, key=lambda c: c['conflict_id']),
                    'sources': sorted(sources, key=lambda x: (x['source_id'], x['source_revision'])),
                    'cases': sorted(cases, key=lambda x: x['case_id']),
                    'behavioral_evaluation': 'not_run'}
        link = store._module_draft_link(connection, project_id, draft_id)
        if link is not None:
            if (link.project_id != project_id or link.draft_id != draft_id
                    or link.draft_content_sha256 != report.draft_content_sha256
                    or link.governance_policy_sha256 != policy.digest_sha256):
                _deny('module composition draft link is stale or corrupt', 'STALE_VALIDATION')
            from ..modules.models import CompositionView
            view = store._module_get_connection(connection, project_id, 'composition_view', link.view_id)
            if (not isinstance(view, CompositionView)
                    or canonical_sha256(view.to_dict()) != link.view_digest_sha256
                    or view.status.value == 'blocked'):
                _deny('module composition view changed before ratification', 'STALE_VALIDATION')
            snapshot['module_lineage'] = {
                'view_id': link.view_id,
                'view_digest_sha256': link.view_digest_sha256,
                'policy_id': link.policy_id,
                'policy_digest_sha256': link.policy_digest_sha256,
                'review_decision_ids': list(link.review_decision_ids),
                'modules': [
                    {'module_id': item[0], 'version': item[1], 'manifest_id': item[2],
                     'kind': item[3], 'manifest_digest_sha256': item[4]}
                    for item in link.module_refs
                ],
                'source_releases': [
                    {'module_id': item[0], 'manifest_id': item[1], 'release_id': item[2],
                     'release_digest_sha256': item[3]}
                    for item in link.source_release_refs
                ],
            }
        roles = next(roles for action, target, roles in policy.permissions if action == 'ratify' and target == 'draft')
        role = sorted(set(roles).intersection(policy.roles_for(actor_id)))[0]
        record = RatificationRecord(record_id=event_id, project_id=project_id, draft_id=draft_id,
            actor_id=actor_id, actor_role=role, timestamp_utc=store._clock(), reason=reason,
            content_sha256=report.draft_content_sha256, report_sha256=report_digest,
            policy_sha256=policy.digest_sha256, expected_revision=expected_revision)
        release = ConstitutionRelease(release_id=release_id, project_id=project_id, version=version,
            parent_release_id=previous_id, draft_id=draft_id, content_sha256=report.draft_content_sha256,
            report_sha256=report_digest, ratification_id=event_id, snapshot_json=canonical_json_bytes(snapshot),
            changelog=changelog, change_classification=change_classification)
        seq = connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM constitution_releases WHERE project_id=?', (project_id,)).fetchone()[0]
        try:
            connection.execute('INSERT INTO constitution_releases(project_id,release_id,version,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                (project_id, release_id, version, seq, canonical_json_bytes(release.to_dict()), release.digest_sha256))
            connection.execute('INSERT INTO ratification_records(project_id,record_id,release_id,canonical_json,digest_sha256) VALUES(?,?,?,?,?)',
                (project_id, event_id, release_id, canonical_json_bytes(record.to_dict()), record.digest_sha256))
            _release_event(connection, store, project_id, event_id, release_id, actor_id, 'ratified',
                           {'previous_release_id': previous_id, 'release_sha256': release.digest_sha256,
                            'policy_sha256': policy.digest_sha256})
            if active:
                connection.execute('UPDATE active_releases SET release_id=?, revision=revision+1 WHERE project_id=?', (release_id, project_id))
            else:
                connection.execute('INSERT INTO active_releases(project_id,release_id,revision) VALUES(?,?,1)', (project_id, release_id))
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'release, version or ratification already exists') from exc
        store._gov_bump(connection, row)
        return release


def _release_event(connection, store, project_id, event_id, release_id, actor_id, kind, details):
    sequence = connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM release_events WHERE project_id=?', (project_id,)).fetchone()[0]
    payload = {'record_type':'release_event', 'schema_version':'1.0', 'project_id':project_id,
               'event_id':event_id, 'release_id':release_id, 'actor_id':actor_id, 'event_type':kind,
               'timestamp_utc':store._clock(), 'details':details}
    raw = canonical_json_bytes(payload)
    connection.execute('INSERT INTO release_events(project_id,event_id,sequence,release_id,event_type,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?,?)',
                       (project_id,event_id,sequence,release_id,kind,raw,sha256_bytes(raw)))


def get_release(store, project_id: str, release_id: str):
    from .models import ConstitutionRelease
    row = store._ensure_open().execute('SELECT * FROM constitution_releases WHERE project_id=? AND release_id=?',
                                       (project_id, release_id)).fetchone()
    if row is None:
        _deny('release not found', 'ENTITY_NOT_FOUND')
    raw = bytes(row['canonical_json'])
    if sha256_bytes(raw) != row['digest_sha256']:
        _deny('release digest mismatch', 'CORRUPT_RECORD')
    try:
        result = ConstitutionRelease.from_dict(parse_json_object(raw))
        if (canonical_json_bytes(result.to_dict()) != raw or result.project_id != project_id
                or result.release_id != release_id or result.version != row['version']):
            raise ValueError('release index or canonical form mismatch')
        from ..synthesis.models import DraftComposition
        composition = DraftComposition.from_dict(result.snapshot.get('composition'))
        if (composition.project_id != project_id or composition.draft_id != result.draft_id or
                composition.draft_content_sha256 != result.content_sha256):
            raise ValueError('release composition does not match approved content')
    except (ValueError, TypeError, KeyError) as exc:
        raise PersistenceError('CORRUPT_RECORD', 'invalid release') from exc
    ratification = store._ensure_open().execute(
        'SELECT * FROM ratification_records WHERE project_id=? AND release_id=?',
        (project_id, release_id)).fetchone()
    if ratification is None:
        _deny('release lacks ratification record', 'CORRUPT_RECORD')
    rat_raw = bytes(ratification['canonical_json'])
    rat = parse_json_object(rat_raw)
    if (sha256_bytes(rat_raw) != ratification['digest_sha256'] or canonical_json_bytes(rat) != rat_raw or
            rat.get('record_type') != 'ratification_record' or rat.get('project_id') != project_id or
            rat.get('record_id') != result.ratification_id or ratification['record_id'] != result.ratification_id or
            rat.get('draft_id') != result.draft_id or rat.get('content_sha256') != result.content_sha256 or
            rat.get('report_sha256') != result.report_sha256):
        _deny('release ratification is inconsistent', 'CORRUPT_RECORD')
    return result


def list_releases(store, project_id: str):
    store._require_project_row(store._ensure_open(), project_id)
    rows = store._ensure_open().execute('SELECT release_id FROM constitution_releases WHERE project_id=? ORDER BY sequence', (project_id,)).fetchall()
    return tuple(get_release(store, project_id, row['release_id']) for row in rows)


def list_release_events(store, project_id: str):
    store._require_project_row(store._ensure_open(), project_id)
    rows = store._ensure_open().execute('SELECT * FROM release_events WHERE project_id=? ORDER BY sequence', (project_id,)).fetchall()
    events = []
    for row in rows:
        raw = bytes(row['canonical_json'])
        if sha256_bytes(raw) != row['digest_sha256']:
            _deny('release event digest mismatch', 'CORRUPT_RECORD')
        event = parse_json_object(raw)
        if (canonical_json_bytes(event) != raw or event.get('project_id') != project_id or
                event.get('release_id') != row['release_id'] or event.get('event_id') != row['event_id'] or
                event.get('event_type') != row['event_type']):
            _deny('release event metadata mismatch', 'CORRUPT_RECORD')
        events.append(event)
    return tuple(events)


def active_release(store, project_id: str):
    store._require_project_row(store._ensure_open(), project_id)
    row = store._ensure_open().execute('SELECT release_id FROM active_releases WHERE project_id=?', (project_id,)).fetchone()
    return get_release(store, project_id, row['release_id']) if row and row['release_id'] is not None else None


def change_active_release(store, project_id: str, release_id: str, *, actor_id: str, event_id: str,
                          reason: str, expected_revision: int, withdraw: bool = False):
    """Withdraw an active release or reactivate a non-withdrawn historical one."""
    require_text(reason, 'reason', max_length=5000)
    for name, value in (('project_id', project_id), ('release_id', release_id), ('actor_id', actor_id), ('event_id', event_id)):
        require_id(value, name)
    if type(withdraw) is not bool:
        raise ValueError('withdraw must be bool')
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, None)
        release = get_release(store, project_id, release_id)
        spec = _SPECS_BY_APPEND_ATTR['drafts']
        draft_row = store._entity_row(connection, spec, project_id, (release.draft_id,))
        if draft_row is None:
            _deny('release draft unavailable', 'CORRUPT_RECORD')
        draft = store._load_spec_entity_from_row(spec, draft_row)
        action = 'withdraw_release' if withdraw else 'activate_release'
        policy = _authorized(store, connection, project_id, draft, actor_id, action)
        active = connection.execute('SELECT release_id FROM active_releases WHERE project_id=?', (project_id,)).fetchone()
        previous = active['release_id'] if active else None
        events = list_release_events(store, project_id)
        withdrawn = any(e['event_type'] == 'withdrawn' and e['release_id'] == release_id for e in events)
        if withdraw and previous != release_id:
            _deny('only the active release can be withdrawn', 'INVALID_TRANSITION')
        if not withdraw and (withdrawn or previous == release_id):
            _deny('release is withdrawn or already active', 'INVALID_TRANSITION')
        _release_event(connection, store, project_id, event_id, release_id, actor_id,
                       'withdrawn' if withdraw else 'activated',
                       {'previous_release_id': previous, 'reason': reason, 'policy_sha256': policy.digest_sha256})
        connection.execute('UPDATE active_releases SET release_id=?,revision=revision+1 WHERE project_id=?',
                           (None if withdraw else release_id, project_id))
        return store._gov_bump(connection, row)


def preview_ratification(store, project_id: str, draft_id: str, *, actor_id: str):
    """Return the current report and structural diff without changing state."""
    from .diff import compare_snapshots
    with store._read_transaction() as connection:
        draft, _, _ = store._gov_target(connection, project_id, 'draft', draft_id)
        if draft.status not in (DraftStatus.VALIDATED, DraftStatus.READY_FOR_RATIFICATION):
            _deny('draft must be validated before preview', 'INVALID_TRANSITION')
        policy = _authorized(store, connection, project_id, draft, actor_id, 'ratify')
        report = _validated_report(store, connection, project_id, draft, draft.status.value)
        ids = {entry.revision_id for entry in draft.manifest}
        revisions = [item.to_dict() for item in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['revisions'], project_id)
                     if item.revision_id in ids]
        relations = [item.to_dict() for item in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['relations'], project_id)
                     if item.from_revision_id in ids and item.to_revision_id in ids]
        comp_spec = _SPECS_BY_APPEND_ATTR['draft_compositions']
        composition = store._load_spec_entity_from_row(comp_spec, store._entity_row(connection, comp_spec, project_id, (report.composition_id,)))
        refs = {(ref.source_id, ref.source_revision) for section in composition.sections for entry in section.entries for ref in entry.source_refs}
        sources = [item.to_dict() for item in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR['sources'], project_id)
                   if (item.source_id, item.source_revision) in refs]
        from ..governance.artifacts import CaseDecision
        case_rows = connection.execute('SELECT artifact_id FROM governance_artifacts WHERE project_id=? AND artifact_type=?', (project_id, CaseDecision.RECORD_TYPE)).fetchall()
        cases = []
        for case_row in case_rows:
            case = store._gov_artifact(connection, project_id, case_row['artifact_id'], CaseDecision)
            if ids.intersection(ref[0] for ref in case.revision_refs):
                cases.append(case.to_dict())
        candidate = {'project_id':project_id, 'revisions':revisions, 'relations':relations, 'sources':sources, 'cases':cases}
        active = connection.execute('SELECT release_id FROM active_releases WHERE project_id=?', (project_id,)).fetchone()
        before = get_release(store, project_id, active['release_id']).snapshot if active and active['release_id'] else {'project_id':project_id}
        return {'project_id':project_id, 'draft_id':draft_id, 'content_sha256':report.draft_content_sha256,
                'report':report.to_dict(), 'policy_sha256':policy.digest_sha256,
                'active_release_id':active['release_id'] if active else None,
                'diff':compare_snapshots(before, candidate).to_dict(), 'behavioral_evaluation':'not_run'}


def release_statuses(store, project_id: str):
    releases = list_releases(store, project_id)
    active = active_release(store, project_id)
    withdrawn = {event['release_id'] for event in list_release_events(store, project_id) if event['event_type'] == 'withdrawn'}
    return {item.release_id: ('withdrawn' if item.release_id in withdrawn else
            'active' if active is not None and item.release_id == active.release_id else 'superseded') for item in releases}
