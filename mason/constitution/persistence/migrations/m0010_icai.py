"""Physical migration 0010: frozen ICAI experiments and test consumption."""
VERSION = 10
NAME = 'icai'
STATEMENTS = (
    '''CREATE TABLE icai_generations (
        project_id TEXT NOT NULL, run_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, run_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE icai_experiments (
        project_id TEXT NOT NULL, experiment_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, experiment_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE icai_test_openings (
        project_id TEXT NOT NULL, experiment_id TEXT NOT NULL,
        digest_sha256 TEXT NOT NULL, canonical_json BLOB NOT NULL,
        PRIMARY KEY(project_id, experiment_id),
        FOREIGN KEY(project_id, experiment_id) REFERENCES icai_experiments(project_id, experiment_id))''',
    '''CREATE TABLE icai_results (
        project_id TEXT NOT NULL, experiment_id TEXT NOT NULL,
        digest_sha256 TEXT NOT NULL, canonical_json BLOB NOT NULL,
        PRIMARY KEY(project_id, experiment_id),
        FOREIGN KEY(project_id, experiment_id) REFERENCES icai_test_openings(project_id, experiment_id))''',
)
