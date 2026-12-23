"""Migración física 0001: esquema local de repositorio y RunStore."""

from __future__ import annotations

VERSION = 1
NAME = "initial_constitution_repository_and_runs"

STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE projects (
        project_id TEXT PRIMARY KEY,
        canonical_json BLOB NOT NULL,
        digest_sha256 TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision >= 1),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE project_events (
        project_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence >= 1),
        revision INTEGER NOT NULL CHECK (revision >= 1),
        action TEXT NOT NULL CHECK (action IN ('create', 'append', 'replace')),
        entity_type TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        digest_sha256 TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, sequence),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    """
    CREATE TABLE sources (
        project_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        source_revision TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, source_id, source_revision),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_sources_project_sequence ON sources(project_id, sequence)",
    """
    CREATE TABLE document_revisions (
        project_id TEXT NOT NULL,
        document_id TEXT NOT NULL,
        revision_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, document_id, revision_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    """
    CREATE INDEX idx_document_revisions_project_sequence
        ON document_revisions(project_id, sequence)
    """,
    """
    CREATE TABLE evidence_spans (
        project_id TEXT NOT NULL,
        span_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, span_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_evidence_spans_project_sequence ON evidence_spans(project_id, sequence)",
    """
    CREATE TABLE principle_identities (
        project_id TEXT NOT NULL,
        principle_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, principle_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_principle_identities_project_sequence ON principle_identities(project_id, sequence)",
    """
    CREATE TABLE candidates (
        project_id TEXT NOT NULL,
        candidate_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, candidate_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_candidates_project_sequence ON candidates(project_id, sequence)",
    """
    CREATE TABLE principle_revisions (
        project_id TEXT NOT NULL,
        revision_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, revision_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_principle_revisions_project_sequence ON principle_revisions(project_id, sequence)",
    """
    CREATE TABLE relations (
        project_id TEXT NOT NULL,
        relation_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, relation_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_relations_project_sequence ON relations(project_id, sequence)",
    """
    CREATE TABLE conflicts (
        project_id TEXT NOT NULL,
        conflict_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, conflict_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_conflicts_project_sequence ON conflicts(project_id, sequence)",
    """
    CREATE TABLE review_decisions (
        project_id TEXT NOT NULL,
        event_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, event_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_review_decisions_project_sequence ON review_decisions(project_id, sequence)",
    """
    CREATE TABLE constitution_drafts (
        project_id TEXT NOT NULL,
        draft_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL,
        PRIMARY KEY (project_id, draft_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_constitution_drafts_project_sequence ON constitution_drafts(project_id, sequence)",
    """
    CREATE TABLE runs (
        project_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK (version >= 1),
        digest_sha256 TEXT NOT NULL,
        canonical_json BLOB NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (project_id, run_id),
        FOREIGN KEY (project_id) REFERENCES projects(project_id)
    )
    """,
    "CREATE INDEX idx_runs_project_created ON runs(project_id, created_at, run_id)",
    "CREATE INDEX idx_runs_project_status ON runs(project_id, version)",
)
