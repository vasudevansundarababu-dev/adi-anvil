CREATE TABLE catalog.eval_readiness_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  export_id text NOT NULL,
  eval_set jsonb NOT NULL,
  state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','succeeded')),
  progress jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
CREATE UNIQUE INDEX eval_readiness_active ON catalog.eval_readiness_jobs(workspace_id, project_id)
 WHERE state IN ('queued','running');
ALTER TABLE catalog.eval_readiness_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.eval_readiness_jobs
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE (state, progress) ON catalog.eval_readiness_jobs TO anvil_app;

CREATE TABLE catalog.eval_readiness_receipts (
  job_id uuid PRIMARY KEY REFERENCES catalog.eval_readiness_jobs,
  workspace_id uuid NOT NULL,
  receipt jsonb NOT NULL,
  sha256 char(64) NOT NULL
);
ALTER TABLE catalog.eval_readiness_receipts ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.eval_readiness_receipts
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER eval_readiness_receipts_append_only BEFORE UPDATE OR DELETE ON catalog.eval_readiness_receipts
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.eval_readiness_receipts TO anvil_app;
