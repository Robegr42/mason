"""Physical migration 0005: immutable conflict witness assessments."""
VERSION = 5
NAME = 'conflict_witnesses'
STATEMENTS = (
    '''CREATE TABLE conflict_witnesses (
        project_id TEXT NOT NULL, witness_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL, canonical_json BLOB NOT NULL, recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, witness_id), FOREIGN KEY (project_id) REFERENCES projects(project_id))''',
    'CREATE INDEX idx_conflict_witnesses_project_sequence ON conflict_witnesses(project_id, sequence)',
)
