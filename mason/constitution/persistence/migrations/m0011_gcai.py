"""Physical migration 0011: GCAI permissions and immutable artifacts."""
VERSION = 11
NAME = 'gcai'
STATEMENTS = (
    '''CREATE TABLE gcai_permissions (
        project_id TEXT NOT NULL, event_id TEXT NOT NULL, statement_id TEXT NOT NULL,
        sequence INTEGER NOT NULL, canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, event_id), FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE gcai_artifacts (
        project_id TEXT NOT NULL, artifact_id TEXT NOT NULL, artifact_type TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, artifact_id), FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE gcai_test_openings (
        project_id TEXT NOT NULL, protocol_id TEXT NOT NULL, canonical_json BLOB NOT NULL,
        digest_sha256 TEXT NOT NULL, PRIMARY KEY(project_id, protocol_id),
        FOREIGN KEY(project_id, protocol_id) REFERENCES gcai_artifacts(project_id, artifact_id))''',
    '''CREATE TABLE gcai_candidate_links (
        project_id TEXT NOT NULL, candidate_id TEXT NOT NULL, canonical_json BLOB NOT NULL,
        digest_sha256 TEXT NOT NULL, PRIMARY KEY(project_id, candidate_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE INDEX idx_gcai_permissions_statement ON gcai_permissions(project_id, statement_id, sequence)''',
)
