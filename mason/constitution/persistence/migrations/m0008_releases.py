"""Physical migration 0008: immutable releases and lifecycle events."""
VERSION = 8
NAME = 'constitutional_releases'
STATEMENTS = (
    '''CREATE TABLE constitution_releases (
        project_id TEXT NOT NULL, release_id TEXT NOT NULL, version TEXT NOT NULL,
        sequence INTEGER NOT NULL, canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, release_id), UNIQUE(project_id, version),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE ratification_records (
        project_id TEXT NOT NULL, record_id TEXT NOT NULL, release_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, record_id), UNIQUE(project_id, release_id),
        FOREIGN KEY(project_id, release_id) REFERENCES constitution_releases(project_id, release_id))''',
    '''CREATE TABLE release_events (
        project_id TEXT NOT NULL, event_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        release_id TEXT NOT NULL, event_type TEXT NOT NULL, canonical_json BLOB NOT NULL,
        digest_sha256 TEXT NOT NULL, PRIMARY KEY(project_id, event_id), UNIQUE(project_id, sequence),
        FOREIGN KEY(project_id, release_id) REFERENCES constitution_releases(project_id, release_id))''',
    '''CREATE TABLE ratification_policy_bindings (
        project_id TEXT NOT NULL, event_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        policy_digest TEXT NOT NULL, canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, event_id), UNIQUE(project_id, sequence),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE active_releases (
        project_id TEXT NOT NULL PRIMARY KEY, release_id TEXT, revision INTEGER NOT NULL,
        FOREIGN KEY(project_id) REFERENCES projects(project_id),
        FOREIGN KEY(project_id, release_id) REFERENCES constitution_releases(project_id, release_id))''',
)
