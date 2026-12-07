CREATE TABLE results.report_jobs (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, run_id text NOT NULL REFERENCES runs.runs,
 pass_id uuid NOT NULL REFERENCES scoring.scoring_passes,
 scope text NOT NULL CHECK (scope IN ('summary', 'failed', 'all')),
 state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'done', 'failed', 'cancelled')),
 revision integer, error text, requested_by text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz
);
CREATE UNIQUE INDEX report_jobs_active ON results.report_jobs(workspace_id, run_id, pass_id, scope)
 WHERE state IN ('queued', 'running', 'done');
CREATE INDEX report_jobs_queue ON results.report_jobs(workspace_id, created_at) WHERE state='queued';
ALTER TABLE results.report_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON results.report_jobs
 USING (workspace_id=infra.current_workspace()) WITH CHECK (workspace_id=infra.current_workspace());
GRANT SELECT, INSERT, UPDATE ON results.report_jobs TO anvil_app;
