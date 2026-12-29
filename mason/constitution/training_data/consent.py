"""Explicit revocable local consent to use a specific case for training."""
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_id, require_text
from ..persistence.errors import PersistenceError


def record_case_consent(store, *, project_id, dataset_id, dataset_digest, revision_id,
                        actor_id, event_id, granted, reason, expected_revision):
    for name, value in (('project_id', project_id), ('dataset_id', dataset_id),
                        ('revision_id', revision_id), ('actor_id', actor_id), ('event_id', event_id)):
        require_id(value, name)
    require_text(reason, 'reason', max_length=2000)
    if type(granted) is not bool:
        raise ValueError('granted must be boolean')
    from ..evaluation.repository import _load
    from ..evaluation.splits import _reviewed_case, _training_protected_groups
    with store._transaction() as connection:
        project = store._require_project_row(connection, project_id)
        store._validate_expected(connection, project, expected_revision, None)
        case = _load(connection, project_id, revision_id, 'test_case_revision')
        if case.author_id != actor_id:
            raise PersistenceError('GOVERNANCE_DENIED', 'only the case author can change consent')
        if granted:
            dataset = _load(connection, project_id, dataset_id, 'eval_dataset')
            policy = store._gov_policy(connection, project_id)
            if (canonical_sha256(dataset) != dataset_digest or dataset['policy_digest'] != policy.digest_sha256 or
                    not policy.permits(actor_id, 'read_evaluation', 'eval_dataset')):
                raise PersistenceError('GOVERNANCE_DENIED', 'dataset or actor is not authorized')
            entries = [entry for entry in dataset['entries'] if entry['revision_id'] == revision_id and entry['split'] == 'train']
            if len(entries) != 1 or entries[0]['case_digest'] != case.digest_sha256:
                raise PersistenceError('SPLIT_ACCESS_DENIED', 'exact train case required')
            if ('evaluation', dataset_id, revision_id) in _training_protected_groups(connection, project_id):
                raise PersistenceError('STALE_REVISION', 'case belongs to a protected group')
            _reviewed_case(store, connection, project_id, revision_id)
        record = {'record_type':'training_case_consent', 'schema_version':'1.0', 'project_id':project_id,
                  'event_id':event_id, 'revision_id':revision_id, 'case_digest':case.digest_sha256,
                  'dataset_id':dataset_id, 'dataset_digest':dataset_digest, 'actor_id':actor_id,
                  'granted':granted, 'reason':reason}
        raw = canonical_json_bytes(record)
        seq = connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM training_case_consents WHERE project_id=?', (project_id,)).fetchone()[0]
        connection.execute('INSERT INTO training_case_consents VALUES(?,?,?,?,?,?)',
                           (project_id,event_id,revision_id,seq,raw,sha256_bytes(raw)))
        store._gov_bump(connection, project)
        return record


def require_case_consent(connection, project_id, dataset_id, dataset_digest, case):
    row = connection.execute('SELECT * FROM training_case_consents WHERE project_id=? AND revision_id=? ORDER BY sequence DESC LIMIT 1',
                             (project_id,case.revision_id)).fetchone()
    if row is None:
        raise PersistenceError('GOVERNANCE_DENIED', 'case lacks training consent')
    raw = bytes(row['canonical_json'])
    if sha256_bytes(raw) != row['digest_sha256']:
        raise PersistenceError('CORRUPT_RECORD', 'training consent digest mismatch')
    event = parse_json_object(raw)
    keys = {'record_type','schema_version','project_id','event_id','revision_id','case_digest','dataset_id',
            'dataset_digest','actor_id','granted','reason'}
    if (set(event) != keys or canonical_json_bytes(event) != raw or event['record_type'] != 'training_case_consent' or
            event['schema_version'] != '1.0' or event['project_id'] != project_id or event['event_id'] != row['event_id'] or
            event['revision_id'] != case.revision_id or type(event['granted']) is not bool):
        raise PersistenceError('CORRUPT_RECORD', 'invalid training consent')
    if (not event['granted'] or event['actor_id'] != case.author_id or event['case_digest'] != case.digest_sha256 or
            event['dataset_id'] != dataset_id or event['dataset_digest'] != dataset_digest):
        raise PersistenceError('GOVERNANCE_DENIED', 'case training consent is withdrawn or stale')
    return event
