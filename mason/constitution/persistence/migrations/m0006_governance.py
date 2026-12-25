"""Physical migration 0006: local governance policy, task and audit log."""
VERSION = 6
NAME = 'local_governance'
STATEMENTS = (
    '''CREATE TABLE governance_policies (
        project_id TEXT NOT NULL, sequence INTEGER NOT NULL, policy_digest TEXT NOT NULL,
        canonical_json BLOB NOT NULL, PRIMARY KEY(project_id, sequence),
        UNIQUE(project_id, policy_digest), FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE governance_tasks (
        project_id TEXT NOT NULL, task_id TEXT NOT NULL, target_type TEXT NOT NULL,
        target_id TEXT NOT NULL, target_digest TEXT NOT NULL, policy_digest TEXT NOT NULL,
        canonical_json BLOB NOT NULL, state TEXT NOT NULL, assigned_actor TEXT,
        PRIMARY KEY(project_id, task_id), FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE UNIQUE INDEX idx_governance_open_task ON governance_tasks(project_id,target_type,target_id,target_digest,policy_digest)
       WHERE state IN ('queued','claimed','deferred')''',
    '''CREATE TABLE governance_events (
        project_id TEXT NOT NULL, event_id TEXT NOT NULL, task_id TEXT, sequence INTEGER NOT NULL,
        actor_id TEXT NOT NULL, event_type TEXT NOT NULL, canonical_json BLOB NOT NULL,
        digest_sha256 TEXT NOT NULL, PRIMARY KEY(project_id,event_id),
        UNIQUE(project_id, sequence), FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    'CREATE INDEX idx_governance_events_task ON governance_events(project_id,task_id,sequence)',
    '''CREATE TABLE governance_artifacts (
        project_id TEXT NOT NULL, artifact_id TEXT NOT NULL, artifact_type TEXT NOT NULL,
        sequence INTEGER NOT NULL, canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id,artifact_id), UNIQUE(project_id,sequence),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
)
