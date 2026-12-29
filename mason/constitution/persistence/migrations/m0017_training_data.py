"""Explicit, append-only consent for training use of evaluation cases."""
VERSION = 17
NAME = 'training_data'
STATEMENTS = (
    '''CREATE TABLE training_case_consents (
        project_id TEXT NOT NULL, event_id TEXT NOT NULL, revision_id TEXT NOT NULL,
        sequence INTEGER NOT NULL, canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, event_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE INDEX idx_training_case_consents_revision
        ON training_case_consents(project_id, revision_id, sequence)''',
    '''CREATE TABLE training_artifacts (
        project_id TEXT NOT NULL, artifact_id TEXT NOT NULL, artifact_type TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, artifact_id), FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE training_reviews (
        project_id TEXT NOT NULL, review_id TEXT NOT NULL, target_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, review_id), FOREIGN KEY(project_id, target_id) REFERENCES training_artifacts(project_id, artifact_id))''',
    '''CREATE INDEX idx_training_reviews_target ON training_reviews(project_id, target_id, sequence)''',
)
