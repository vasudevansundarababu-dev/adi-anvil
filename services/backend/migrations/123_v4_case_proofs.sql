ALTER TABLE catalog.eval_readiness_jobs
    ADD COLUMN dataset_version_id uuid REFERENCES catalog.dataset_versions;

CREATE TABLE catalog.dataset_request_jobs (
    request_id text PRIMARY KEY REFERENCES catalog.inbox_items,
    workspace_id uuid NOT NULL,
    project_id text NOT NULL,
    actor_id text NOT NULL,
    actor_name text NOT NULL,
    actor_profile text NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','succeeded','failed')),
    progress jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
ALTER TABLE catalog.dataset_request_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.dataset_request_jobs
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE (state,progress) ON catalog.dataset_request_jobs TO anvil_app;

CREATE TABLE catalog.dataset_request_receipts (
    request_id text PRIMARY KEY REFERENCES catalog.dataset_request_jobs,
    workspace_id uuid NOT NULL,
    receipt jsonb NOT NULL,
    sha256 char(64) NOT NULL
);
ALTER TABLE catalog.dataset_request_receipts ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.dataset_request_receipts
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON catalog.dataset_request_receipts TO anvil_app;
CREATE TRIGGER dataset_request_receipts_immutable BEFORE UPDATE OR DELETE ON catalog.dataset_request_receipts
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
