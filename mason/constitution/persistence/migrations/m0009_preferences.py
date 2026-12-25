"""Physical migration 0009: preference records and frozen datasets."""
VERSION = 9
NAME = 'preferences'
STATEMENTS = (
    '''CREATE TABLE preference_pairs (
        project_id TEXT NOT NULL, pair_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, pair_id), FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE preference_annotations (
        project_id TEXT NOT NULL, annotation_id TEXT NOT NULL, pair_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, annotation_id), FOREIGN KEY(project_id, pair_id) REFERENCES preference_pairs(project_id, pair_id))''',
    '''CREATE TABLE preference_consent_events (
        project_id TEXT NOT NULL, event_id TEXT NOT NULL, annotation_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, event_id), FOREIGN KEY(project_id, annotation_id) REFERENCES preference_annotations(project_id, annotation_id))''',
    '''CREATE TABLE preference_datasets (
        project_id TEXT NOT NULL, dataset_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, dataset_id), FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE INDEX idx_preference_annotations_pair ON preference_annotations(project_id, pair_id, sequence)''',
    '''CREATE INDEX idx_preference_consent_annotation ON preference_consent_events(project_id, annotation_id, sequence)''',
)
