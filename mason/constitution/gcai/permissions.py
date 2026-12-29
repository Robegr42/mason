"""Append-only, purpose-specific permissions for direct statements."""
from dataclasses import dataclass
from mason.contracts.canonical import canonical_json_bytes, parse_json_object, sha256_bytes
from ..core.fields import require_hash, require_id
from ..governance.artifacts import StatementInput
from ..persistence.errors import PersistenceError


@dataclass(frozen=True, slots=True, kw_only=True)
class StatementPermission:
    project_id: str
    event_id: str
    statement_id: str
    statement_digest: str
    actor_id: str
    purposes: tuple[str, ...]
    revoked: bool = False

    def __post_init__(self):
        for key in ('project_id', 'event_id', 'statement_id', 'actor_id'):
            require_id(getattr(self, key), key)
        require_hash(self.statement_digest, 'statement_digest')
        if (type(self.purposes) is not tuple or tuple(sorted(set(self.purposes))) != self.purposes or
                not set(self.purposes) <= {'induction', 'evaluation', 'training'} or type(self.revoked) is not bool or
                (self.revoked and self.purposes)):
            raise ValueError('invalid permission purposes or revocation')

    def to_dict(self):
        return {'record_type': 'gcai_statement_permission', 'schema_version': '1.0',
                'project_id': self.project_id, 'event_id': self.event_id, 'statement_id': self.statement_id,
                'statement_digest': self.statement_digest, 'actor_id': self.actor_id,
                'purposes': list(self.purposes), 'revoked': self.revoked}


def _current_statement(store, connection, project_id, statement_id, actor_id):
    statement = store._gov_artifact(connection, project_id, statement_id, StatementInput)
    policy = store._gov_policy(connection, project_id)
    if not policy.roles_for(actor_id):
        raise PersistenceError('GOVERNANCE_DENIED', 'actor has no assigned role')
    store._gov_check_statement_visibility(connection, statement, actor_id)
    if not statement.consent or statement.objections or store._gov_statement_descendants(connection, project_id, statement_id):
        raise PersistenceError('STALE_REVISION', 'statement is withdrawn, objected or superseded')
    return statement


def record_permission(store, event, *, expected_revision=None, expected_digest=None):
    if not isinstance(event, StatementPermission):
        raise ValueError('StatementPermission required')
    with store._transaction() as connection:
        row = store._require_project_row(connection, event.project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        statement = _current_statement(store, connection, event.project_id, event.statement_id, event.actor_id)
        if statement.actor_id != event.actor_id or statement.digest_sha256 != event.statement_digest:
            raise PersistenceError('GOVERNANCE_DENIED', 'only the statement author can set its exact permission')
        sequence = connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM gcai_permissions WHERE project_id=?', (event.project_id,)).fetchone()[0]
        raw = canonical_json_bytes(event.to_dict())
        connection.execute('INSERT INTO gcai_permissions(project_id,event_id,statement_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                           (event.project_id,event.event_id,event.statement_id,sequence,raw,sha256_bytes(raw)))
        return store._gov_bump(connection, row)


def permitted_statement(store, connection, project_id, statement_id, actor_id, purpose):
    if purpose not in ('induction', 'evaluation', 'training'):
        raise ValueError('unsupported statement purpose')
    statement = _current_statement(store, connection, project_id, statement_id, actor_id)
    row = connection.execute('SELECT canonical_json,digest_sha256 FROM gcai_permissions WHERE project_id=? AND statement_id=? ORDER BY sequence DESC LIMIT 1', (project_id,statement_id)).fetchone()
    if row is None or sha256_bytes(bytes(row['canonical_json'])) != row['digest_sha256']:
        raise PersistenceError('GOVERNANCE_DENIED', 'statement lacks purpose permission')
    data = parse_json_object(bytes(row['canonical_json']))
    if (data.get('record_type') != 'gcai_statement_permission' or data.get('schema_version') != '1.0' or
            data.get('project_id') != project_id or data.get('statement_id') != statement_id or
            data['statement_digest'] != statement.digest_sha256 or data['actor_id'] != statement.actor_id or
            data['revoked'] or purpose not in data['purposes']):
        raise PersistenceError('GOVERNANCE_DENIED', 'statement purpose is not authorized')
    return statement, row['digest_sha256']
