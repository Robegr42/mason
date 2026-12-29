"""Append-only reviewed formalizations and evaluation results (CAI-23)."""
VERSION = 18
NAME = 'formalization'
STATEMENTS = (
    '''CREATE TABLE formalization_results (
        project_id TEXT NOT NULL, result_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, result_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
)
