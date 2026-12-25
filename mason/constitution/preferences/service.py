"""Atomic local preference capture and consent checks."""
from __future__ import annotations

from collections import Counter
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..governance.artifacts import StatementInput
from ..persistence.errors import PersistenceError
from .models import PreferencePair, PreferenceAnnotation, ConsentEvent, PreferenceDatasetManifest

_TABLES = {
    PreferencePair: ('preference_pairs','pair_id'),
    PreferenceAnnotation: ('preference_annotations','annotation_id'),
    ConsentEvent: ('preference_consent_events','event_id'),
    PreferenceDatasetManifest: ('preference_datasets','dataset_id'),
}


def _error(code, message): raise PersistenceError(code, message)


def _load(connection, project_id, cls, identifier):
    table, key = _TABLES[cls]
    row = connection.execute(f'SELECT * FROM {table} WHERE project_id=? AND {key}=?', (project_id,identifier)).fetchone()
    if row is None: _error('ENTITY_NOT_FOUND', f'{cls.__name__} is unavailable')
    raw = bytes(row['canonical_json'])
    if sha256_bytes(raw) != row['digest_sha256']: _error('CORRUPT_RECORD','preference record digest mismatch')
    try:
        obj = cls.from_dict(parse_json_object(raw))
        if canonical_json_bytes(obj.to_dict()) != raw or obj.project_id != project_id or getattr(obj,key) != identifier:
            raise ValueError('index or canonical record mismatch')
    except (ValueError, TypeError, KeyError) as exc:
        raise PersistenceError('CORRUPT_RECORD','invalid preference record') from exc
    return obj


def _rows(connection, project_id, cls):
    table, key = _TABLES[cls]
    rows=connection.execute(f'SELECT {key} FROM {table} WHERE project_id=? ORDER BY sequence', (project_id,)).fetchall()
    return tuple(_load(connection, project_id, cls, row[key]) for row in rows)


def _insert(connection, entity):
    cls=type(entity); table,key=_TABLES[cls]; identifier=getattr(entity,key)
    raw=canonical_json_bytes(entity.to_dict()); digest=sha256_bytes(raw)
    existing=connection.execute(f'SELECT canonical_json,digest_sha256 FROM {table} WHERE project_id=? AND {key}=?',
                                (entity.project_id, identifier)).fetchone()
    if existing:
        if bytes(existing['canonical_json']) == raw and existing['digest_sha256'] == digest: return False
        _error('DUPLICATE_ENTITY', f'{key} already has different content')
    sequence=connection.execute(f'SELECT COALESCE(MAX(sequence),0)+1 FROM {table} WHERE project_id=?',(entity.project_id,)).fetchone()[0]
    if cls is PreferenceAnnotation:
        connection.execute('INSERT INTO preference_annotations(project_id,annotation_id,pair_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                           (entity.project_id,identifier,entity.pair_id,sequence,raw,digest))
    elif cls is ConsentEvent:
        connection.execute('INSERT INTO preference_consent_events(project_id,event_id,annotation_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                           (entity.project_id,identifier,entity.annotation_id,sequence,raw,digest))
    else:
        connection.execute(f'INSERT INTO {table}(project_id,{key},sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?)',
                           (entity.project_id,identifier,sequence,raw,digest))
    return True


def _validate_annotation(store, connection, annotation):
    pair = _load(connection, annotation.project_id, PreferencePair, annotation.pair_id)
    if set(annotation.displayed_order) != {x.response_id for x in pair.responses}: _error('REFERENCE_MISMATCH','displayed response ids differ from pair')
    if annotation.binary_eligible and pair.responses[0].text == pair.responses[1].text: _error('INVALID_ENTITY','identical responses cannot have a binary preference')
    if annotation.supersedes:
        prior = _load(connection, annotation.project_id, PreferenceAnnotation, annotation.supersedes)
        if prior.pair_id != annotation.pair_id or prior.actor_pseudonym != annotation.actor_pseudonym or prior.origin != annotation.origin:
            _error('REFERENCE_MISMATCH','superseded annotation has a different author, origin or pair')
        if any(a.supersedes == prior.annotation_id for a in _rows(connection, annotation.project_id, PreferenceAnnotation)):
            _error('INVALID_TRANSITION','annotation is already superseded')
    for statement_id, digest in annotation.value_refs:
        statement=store._gov_artifact(connection, annotation.project_id, statement_id, StatementInput)
        if statement.digest_sha256 != digest or statement.actor_id != annotation.actor_pseudonym or not statement.consent or statement.objections:
            _error('REFERENCE_MISMATCH','value declaration is unavailable or not consented')
        if annotation.visibility == 'project' and statement.visibility != 'project':
            _error('GOVERNANCE_DENIED','private value cannot be referenced by a project-visible annotation')
        if store._gov_statement_descendants(connection, annotation.project_id, statement_id):
            _error('STALE_REVISION','value declaration is historical')


def register_batch(store, project_id, pairs, annotations, *, consent_events=(), expected_revision=None, expected_digest=None):
    """Validate and write an entire batch atomically; exact reimports are idempotent."""
    if type(pairs) is not tuple or type(annotations) is not tuple or type(consent_events) is not tuple or not (pairs or annotations or consent_events): raise ValueError('nonempty tuple batch required')
    if any(not isinstance(x,PreferencePair) or x.project_id != project_id for x in pairs) or any(not isinstance(x,PreferenceAnnotation) or x.project_id != project_id for x in annotations):
        raise ValueError('records must belong to the same project')
    if any(not isinstance(x,ConsentEvent) or x.project_id != project_id for x in consent_events):
        raise ValueError('consent events must belong to the same project')
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        changed=False
        response_texts = {}
        for pair in (*_rows(connection,project_id,PreferencePair), *pairs):
            for response in pair.responses:
                previous = response_texts.setdefault(response.response_id,response.text)
                if previous != response.text:
                    _error('REFERENCE_MISMATCH','stable response id has different text')
        for pair in pairs: changed=_insert(connection,pair) or changed
        for annotation in annotations:
            # Exact imports can be repeated even when an annotation was later corrected.
            table,key=_TABLES[PreferenceAnnotation]
            existing=connection.execute(f'SELECT canonical_json,digest_sha256 FROM {table} WHERE project_id=? AND {key}=?',(project_id,annotation.annotation_id)).fetchone()
            if existing is not None:
                changed=_insert(connection,annotation) or changed
                continue
            _validate_annotation(store,connection,annotation)
            changed=_insert(connection,annotation) or changed
        for event in consent_events:
            annotation=_load(connection,project_id,PreferenceAnnotation,event.annotation_id)
            if annotation.actor_pseudonym != event.actor_pseudonym: _error('GOVERNANCE_DENIED','consent actor does not match annotator')
            changed=_insert(connection,event) or changed
        return store._gov_bump(connection,row) if changed else store._state_from_row(connection,store,row)


def record_consent(store, event, *, expected_revision=None, expected_digest=None):
    if not isinstance(event,ConsentEvent): raise ValueError('consent event required')
    with store._transaction() as connection:
        row=store._require_project_row(connection,event.project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        annotation=_load(connection,event.project_id,PreferenceAnnotation,event.annotation_id)
        if annotation.actor_pseudonym != event.actor_pseudonym: _error('GOVERNANCE_DENIED','consent actor does not match annotator')
        changed=_insert(connection,event)
        return store._gov_bump(connection,row) if changed else store._state_from_row(connection,store,row)


def _effective_consent(connection, annotation):
    events=[x for x in _rows(connection,annotation.project_id,ConsentEvent) if x.annotation_id == annotation.annotation_id]
    if events:
        event=events[-1]
        return event.purposes, event.visibility, event.withdrawn, event.digest_sha256
    return annotation.purposes, annotation.visibility, False, canonical_sha256({'annotation_id':annotation.annotation_id,
        'purposes':list(annotation.purposes),'visibility':annotation.visibility,'withdrawn':False})


def _check_values_current(store, connection, annotation, actor_id):
    for statement_id,digest in annotation.value_refs:
        item=store._gov_artifact(connection,annotation.project_id,statement_id,StatementInput)
        store._gov_check_statement_visibility(connection,item,actor_id)
        if (item.digest_sha256 != digest or not item.consent or item.objections or
                store._gov_statement_descendants(connection, annotation.project_id, statement_id)):
            _error('STALE_REVISION','linked value statement has changed or consent was withdrawn')


def _may_read(store, connection, annotation, actor_id, purpose):
    purposes, visibility, withdrawn, _ = _effective_consent(connection,annotation)
    if withdrawn or purpose not in purposes: return False
    if visibility == 'private' and actor_id != annotation.actor_pseudonym: return False
    if actor_id != annotation.actor_pseudonym:
        try: policy=store._gov_policy(connection,annotation.project_id)
        except PersistenceError: return False
        if not policy.roles_for(actor_id): return False
    try: _check_values_current(store,connection,annotation,actor_id)
    except PersistenceError: return False
    return True


def list_annotations(store, project_id, *, actor_id, purpose, scenario_id=None, origin=None, choice=None, annotator=None):
    if purpose not in ('induction','evaluation','training'): raise ValueError('invalid purpose')
    with store._read_transaction() as connection:
        store._require_project_row(connection,project_id)
        result=[]
        superseded={a.supersedes for a in _rows(connection,project_id,PreferenceAnnotation) if a.supersedes}
        annotations=_rows(connection,project_id,PreferenceAnnotation)
        # Once a split exists, generic reads cannot express generation vs selection.
        # Require read_split for all frozen and newly captured annotations.
        if _rows(connection,project_id,PreferenceDatasetManifest):
            return ()
        for item in annotations:
            if item.annotation_id in superseded or not _may_read(store,connection,item,actor_id,purpose): continue
            if origin is not None and item.origin != origin or choice is not None and item.choice != choice or annotator is not None and item.actor_pseudonym != annotator: continue
            pair=_load(connection,project_id,PreferencePair,item.pair_id)
            if scenario_id is None or pair.scenario_id == scenario_id: result.append((pair,item))
        return tuple(result)


def summary(store, project_id, *, actor_id, purpose):
    items=list_annotations(store,project_id,actor_id=actor_id,purpose=purpose)
    frozen=bool(_rows(store._ensure_open(),project_id,PreferenceDatasetManifest))
    return {'requires_split_access':frozen,'count':len(items),'origins':dict(sorted(Counter(a.origin for _,a in items).items())),
            'choices':dict(sorted(Counter(a.choice if not a.binary_eligible else 'binary' for _,a in items).items()))}
