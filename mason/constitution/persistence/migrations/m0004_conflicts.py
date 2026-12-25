"""Physical migration 0004: immutable conflict analysis runs."""
VERSION = 4
NAME = "conflict_runs"
STATEMENTS = (
    """CREATE TABLE conflict_runs (
        project_id TEXT NOT NULL, run_id TEXT NOT NULL, sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL, canonical_json BLOB NOT NULL, recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, run_id), FOREIGN KEY (project_id) REFERENCES projects(project_id))""",
    "CREATE INDEX idx_conflict_runs_project_sequence ON conflict_runs(project_id, sequence)",
)
