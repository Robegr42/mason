"""Physical migration 0003: immutable normalization runs and lineage."""

from __future__ import annotations

VERSION = 3
NAME = "normalization_runs"

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE normalization_runs (
        project_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, run_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    """
    CREATE INDEX idx_normalization_runs_project_sequence
        ON normalization_runs(project_id, sequence)
    """,
)
