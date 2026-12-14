CREATE TABLE projects.v4_export_arrivals (
 workspace_id uuid NOT NULL REFERENCES admin.workspaces(id),
 authoring_project_id uuid NOT NULL,
 export_sha256 text NOT NULL CHECK (export_sha256 ~ '^[0-9a-f]{64}$'),
 project_name text,
 export_bytes bytea,
 refusal jsonb,
 retry_after timestamptz NOT NULL DEFAULT now(),
 discovered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (workspace_id, authoring_project_id, export_sha256)
);
ALTER TABLE projects.v4_export_arrivals ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON projects.v4_export_arrivals
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE ON projects.v4_export_arrivals TO anvil_app;
