"""Physical migration 0019: immutable module, composition and language artifacts.

Version 0019 is intentionally allocated after the in-flight CAI-21 (0017) and
CAI-23 (0018) work on other branches; see docs/constitution/modules.md for the
integration-order note.
"""
VERSION = 19
NAME = "modules_overlays_languages"
STATEMENTS = (
    '''CREATE TABLE module_artifacts (
        project_id TEXT NOT NULL, artifact_type TEXT NOT NULL, artifact_id TEXT NOT NULL,
        subject_id TEXT, sequence INTEGER NOT NULL, canonical_json BLOB NOT NULL,
        digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, artifact_type, artifact_id),
        UNIQUE(project_id, sequence),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE INDEX idx_module_artifacts_subject
       ON module_artifacts(project_id, artifact_type, subject_id)''',
    '''CREATE INDEX idx_module_artifacts_type
       ON module_artifacts(project_id, artifact_type, sequence)''',
)
