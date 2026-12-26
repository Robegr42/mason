"""Physical migration 0012: active inquiries, rounds and events."""
VERSION = 12
NAME = 'active_learning'
STATEMENTS = (
    '''CREATE TABLE active_inquiries (
        project_id TEXT NOT NULL, inquiry_id TEXT NOT NULL, canonical_json BLOB NOT NULL,
        digest_sha256 TEXT NOT NULL, PRIMARY KEY(project_id, inquiry_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE active_pools (
        project_id TEXT NOT NULL, pool_id TEXT NOT NULL, canonical_json BLOB NOT NULL,
        digest_sha256 TEXT NOT NULL, PRIMARY KEY(project_id, pool_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE active_rounds (
        project_id TEXT NOT NULL, round_id TEXT NOT NULL, canonical_json BLOB NOT NULL,
        digest_sha256 TEXT NOT NULL, PRIMARY KEY(project_id, round_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE active_events (
        project_id TEXT NOT NULL, event_id TEXT NOT NULL, inquiry_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL, PRIMARY KEY(project_id, event_id),
        FOREIGN KEY(project_id, inquiry_id) REFERENCES active_inquiries(project_id, inquiry_id))''',
    '''CREATE INDEX idx_active_events_inquiry ON active_events(project_id, inquiry_id, sequence)''',
)
