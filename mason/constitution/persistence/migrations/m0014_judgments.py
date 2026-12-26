"""Physical migration 0014: append-only judging, calibration and reports (CAI-18)."""
VERSION = 14
NAME = 'evaluation_judgments'
STATEMENTS = (
    '''CREATE TABLE judgment_runs (
        project_id TEXT NOT NULL, run_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, run_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE principle_judgments (
        project_id TEXT NOT NULL, judgment_id TEXT NOT NULL, run_id TEXT,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, judgment_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE ab_comparisons (
        project_id TEXT NOT NULL, comparison_id TEXT NOT NULL, run_id TEXT,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, comparison_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE human_calibration_labels (
        project_id TEXT NOT NULL, label_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, label_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE judgment_reports (
        project_id TEXT NOT NULL, report_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, report_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE INDEX idx_principle_judgments_run ON principle_judgments(project_id, run_id)''',
    '''CREATE INDEX idx_ab_comparisons_run ON ab_comparisons(project_id, run_id)''',
)
