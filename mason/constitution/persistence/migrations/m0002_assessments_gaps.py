"""Migración física 0002: evaluaciones de evidencia y sugerencias de vacío."""

from __future__ import annotations

VERSION = 2
NAME = "evidence_assessments_and_gap_suggestions"

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE evidence_assessments (
        project_id TEXT NOT NULL,
        assessment_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, assessment_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    """
    CREATE INDEX idx_evidence_assessments_project_sequence
        ON evidence_assessments(project_id, sequence)
    """,
    """
    CREATE TABLE gap_suggestions (
        project_id TEXT NOT NULL,
        gap_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, gap_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    """
    CREATE INDEX idx_gap_suggestions_project_sequence
        ON gap_suggestions(project_id, sequence)
    """,
)
