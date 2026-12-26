"""Frozen GCAI input manifests with purpose-gated human contributions."""
from collections import Counter
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_id
from ..persistence.errors import PersistenceError
from ..preferences.models import PreferenceAnnotation, PreferenceDatasetManifest
from ..preferences.service import _load as preference_load, _rows
from ..preferences.splits import read_split
from .permissions import permitted_statement
from .models import GCAIInputManifest, GCAIComparisonProtocol


def _save(connection, project_id, artifact_id, artifact_type, data):
    raw = canonical_json_bytes(data)
    connection.execute('INSERT INTO gcai_artifacts(project_id,artifact_id,artifact_type,canonical_json,digest_sha256) VALUES(?,?,?,?,?)',
                       (project_id, artifact_id, artifact_type, raw, sha256_bytes(raw)))


def _load(connection, project_id, artifact_id, artifact_type):
    row = connection.execute('SELECT artifact_type,canonical_json,digest_sha256 FROM gcai_artifacts WHERE project_id=? AND artifact_id=?',
                             (project_id, artifact_id)).fetchone()
    if row is None or row['artifact_type'] != artifact_type:
        raise PersistenceError('ENTITY_NOT_FOUND', 'GCAI artifact unavailable')
    raw = bytes(row['canonical_json'])
    if sha256_bytes(raw) != row['digest_sha256']:
        raise PersistenceError('CORRUPT_RECORD', 'GCAI digest mismatch')
    value = parse_json_object(raw)
    if canonical_json_bytes(value) != raw or value.get('project_id') != project_id or value.get('artifact_id') != artifact_id:
        raise PersistenceError('CORRUPT_RECORD', 'invalid GCAI artifact identity')
    try:
        if artifact_type == 'gcai_input_manifest':
            GCAIInputManifest(raw)
        elif artifact_type == 'gcai_comparison_protocol':
            GCAIComparisonProtocol(raw)
    except (ValueError, TypeError, KeyError) as exc:
        raise PersistenceError('CORRUPT_RECORD', 'invalid GCAI artifact') from exc
    return value


def freeze_inputs(store, *, project_id, dataset_id, manifest_digest, actor_id, input_id,
                  statement_ids, seed, expected_revision=None, expected_digest=None):
    require_id(input_id, 'input_id')
    if type(statement_ids) is not tuple or len(set(statement_ids)) != len(statement_ids):
        raise ValueError('statement_ids must be a unique tuple')
    if not isinstance(seed, str) or not seed:
        raise ValueError('seed is required')
    train = read_split(store, project_id, dataset_id, manifest_digest=manifest_digest,
                       split='train', use='generation', actor_id=actor_id)
    excluded = Counter()
    reasons = []
    for pair, annotation in train:
        if annotation.origin != 'human':
            excluded['non_human'] += 1
        elif not annotation.reason or not annotation.reason.strip():
            excluded['no_reason'] += 1
        else:
            reasons.append({'annotation_id': annotation.annotation_id, 'annotation_digest': annotation.digest_sha256,
                            'pair_digest': pair.digest_sha256, 'reason_sha256': sha256_bytes(annotation.reason.encode('utf-8')),
                            'actor_id': annotation.actor_pseudonym, 'choice': annotation.choice,
                            'displayed_order': list(annotation.displayed_order)})
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        dataset = preference_load(connection, project_id, PreferenceDatasetManifest, dataset_id)
        if dataset.digest_sha256 != manifest_digest or dataset.purpose != 'induction':
            raise PersistenceError('REFERENCE_MISMATCH', 'invalid dataset')
        entry_split = {entry[0]: entry[3] for entry in dataset.entries}
        linked = {}
        for annotation in _rows(connection, project_id, PreferenceAnnotation):
            if annotation.annotation_id not in entry_split:
                continue
            for statement_id, digest in annotation.value_refs:
                linked.setdefault(statement_id, set()).add(entry_split[annotation.annotation_id])
        statements = []
        for statement_id in sorted(statement_ids):
            splits = linked.get(statement_id, set())
            if len(splits) > 1:
                raise PersistenceError('SPLIT_CONFLICT', 'statement linked across frozen splits')
            split = next(iter(splits)) if splits else ('train','dev','test')[int(canonical_sha256({'seed': seed, 'statement_id': statement_id}), 16) % 3]
            purpose = 'evaluation' if split == 'test' else 'induction'
            statement, permission_digest = permitted_statement(store, connection, project_id, statement_id, actor_id, purpose)
            if statement.channel not in ('value', 'purpose', 'preference'):
                raise ValueError('statement channel is not authorized for GCAI')
            statements.append({'statement_id': statement_id, 'digest': statement.digest_sha256,
                               'permission_digest': permission_digest, 'actor_id': statement.actor_id,
                               'channel': statement.channel, 'visibility': statement.visibility, 'split': split})
        data = {'record_type': 'gcai_input_manifest', 'schema_version': '1.0', 'project_id': project_id,
                'artifact_id': input_id, 'dataset_id': dataset_id, 'dataset_digest': manifest_digest,
                'actor_id': actor_id, 'seed': seed, 'grouping': 'linked-split-or-sha256-v1',
                'reasons': reasons, 'excluded': dict(sorted(excluded.items())), 'statements': statements}
        GCAIInputManifest.from_dict(data)
        _save(connection, project_id, input_id, 'gcai_input_manifest', data)
        store._gov_bump(connection, row)
    return data


def read_train_inputs(store, *, project_id, input_id, actor_id):
    with store._read_transaction() as connection:
        manifest = _load(connection, project_id, input_id, 'gcai_input_manifest')
        if manifest['actor_id'] != actor_id:
            raise PersistenceError('GOVERNANCE_DENIED', 'manifest actor mismatch')
        statements = []
        for entry in manifest['statements']:
            purpose = 'evaluation' if entry['split'] == 'test' else 'induction'
            statement, permission_digest = permitted_statement(store, connection, project_id, entry['statement_id'], actor_id, purpose)
            if statement.digest_sha256 != entry['digest'] or permission_digest != entry['permission_digest']:
                raise PersistenceError('STALE_REVISION', 'statement permission changed')
            if entry['split'] == 'train':
                statements.append(statement)
    train = read_split(store, project_id, manifest['dataset_id'], manifest_digest=manifest['dataset_digest'],
                       split='train', use='generation', actor_id=actor_id)
    by_id = {a.annotation_id: (p,a) for p,a in train}
    reasons = []
    for entry in manifest['reasons']:
        pair, annotation = by_id.get(entry['annotation_id'], (None, None))
        if (annotation is None or annotation.origin != 'human' or not annotation.reason or
                annotation.digest_sha256 != entry['annotation_digest'] or pair.digest_sha256 != entry['pair_digest'] or
                sha256_bytes(annotation.reason.encode('utf-8')) != entry['reason_sha256']):
            raise PersistenceError('STALE_REVISION', 'reason is unavailable or changed')
        reasons.append((pair, annotation))
    return manifest, tuple(reasons), tuple(statements)
