"""Physical migration 0007: immutable synthesis compositions and intrinsic reports."""
VERSION = 7
NAME = 'intrinsic_synthesis_validation'
STATEMENTS = (
    '''CREATE TABLE draft_compositions (
        project_id TEXT NOT NULL, composition_id TEXT NOT NULL, draft_id TEXT NOT NULL,
        sequence INTEGER NOT NULL, digest_sha256 TEXT NOT NULL, canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL, PRIMARY KEY(project_id, composition_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE INDEX idx_draft_compositions_draft ON draft_compositions(project_id, draft_id, sequence)''',
    '''CREATE TABLE intrinsic_validation_reports (
        project_id TEXT NOT NULL, report_id TEXT NOT NULL, draft_id TEXT NOT NULL,
        composition_id TEXT, draft_content_sha256 TEXT NOT NULL,
        sequence INTEGER NOT NULL, digest_sha256 TEXT NOT NULL, canonical_json BLOB NOT NULL,
        recorded_at TEXT NOT NULL, PRIMARY KEY(project_id, report_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE INDEX idx_intrinsic_reports_draft ON intrinsic_validation_reports(project_id, draft_id, sequence)''',
    '''CREATE INDEX idx_intrinsic_reports_content ON intrinsic_validation_reports(project_id, draft_id, draft_content_sha256, sequence)''',
)
