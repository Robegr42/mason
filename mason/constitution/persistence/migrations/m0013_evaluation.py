"""Physical migration 0013: evaluation artifacts, reviews and test openings."""
VERSION = 13
NAME = 'evaluation_cases'
STATEMENTS = (
    '''CREATE TABLE evaluation_artifacts (
        project_id TEXT NOT NULL, artifact_id TEXT NOT NULL, artifact_type TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, artifact_id), FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE evaluation_fingerprints (
        project_id TEXT NOT NULL, dataset_id TEXT NOT NULL, revision_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, dataset_id, revision_id),
        FOREIGN KEY(project_id, dataset_id) REFERENCES evaluation_artifacts(project_id, artifact_id))''',
    '''CREATE TABLE evaluation_reviews (
        project_id TEXT NOT NULL, review_id TEXT NOT NULL, target_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, review_id), FOREIGN KEY(project_id, target_id) REFERENCES evaluation_artifacts(project_id, artifact_id))''',
    '''CREATE TABLE evaluation_test_openings (
        project_id TEXT NOT NULL, protocol_id TEXT NOT NULL, canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, protocol_id), FOREIGN KEY(project_id, protocol_id) REFERENCES evaluation_artifacts(project_id, artifact_id))''',
    '''CREATE INDEX idx_evaluation_reviews_target ON evaluation_reviews(project_id, target_id, sequence)''',
)
