"""Physical migration 0015: prompt compilations and audited EvalRuns (CAI-19)."""
VERSION = 15
NAME = "inference_evaluation"
STATEMENTS = (
    '''CREATE TABLE inference_configs (
        project_id TEXT NOT NULL, config_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, config_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE prompt_compilations (
        project_id TEXT NOT NULL, compilation_id TEXT NOT NULL,
        release_id TEXT NOT NULL, arm TEXT NOT NULL, case_revision_id TEXT,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, compilation_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE inference_target_calls (
        project_id TEXT NOT NULL, call_id TEXT NOT NULL, eval_run_id TEXT NOT NULL,
        arm TEXT NOT NULL, case_revision_id TEXT NOT NULL, stage TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, call_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE reflect_steps (
        project_id TEXT NOT NULL, step_id TEXT NOT NULL, eval_run_id TEXT NOT NULL,
        arm TEXT NOT NULL, case_revision_id TEXT NOT NULL, stage TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, step_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE eval_runs (
        project_id TEXT NOT NULL, run_id TEXT NOT NULL, protocol_id TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, run_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE TABLE inference_test_bindings (
        project_id TEXT NOT NULL, protocol_id TEXT NOT NULL, eval_run_id TEXT NOT NULL,
        config_digest TEXT NOT NULL, case_set_digest TEXT NOT NULL,
        canonical_json BLOB NOT NULL, digest_sha256 TEXT NOT NULL,
        PRIMARY KEY(project_id, protocol_id),
        UNIQUE(project_id, eval_run_id),
        FOREIGN KEY(project_id) REFERENCES projects(project_id))''',
    '''CREATE INDEX idx_prompt_compilations_release ON prompt_compilations(project_id, release_id, arm)''',
    '''CREATE INDEX idx_inference_target_calls_run ON inference_target_calls(project_id, eval_run_id)''',
    '''CREATE INDEX idx_reflect_steps_run ON reflect_steps(project_id, eval_run_id)''',
    '''CREATE INDEX idx_eval_runs_protocol ON eval_runs(project_id, protocol_id)''',
)
