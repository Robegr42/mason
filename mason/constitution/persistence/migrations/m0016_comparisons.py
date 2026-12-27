"""Index evaluation artifacts by project and kind for local CAI-20 tracking."""
VERSION = 16
NAME = 'evaluation_artifact_tracking'
STATEMENTS = (
    'CREATE INDEX IF NOT EXISTS idx_evaluation_artifacts_project_type ON evaluation_artifacts(project_id, artifact_type, artifact_id)',
)
