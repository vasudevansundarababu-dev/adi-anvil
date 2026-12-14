CREATE TABLE projects.v4_export_snapshots(
 workspace_id uuid NOT NULL,
 project_id text NOT NULL,
 export_id text NOT NULL,
 document jsonb NOT NULL,
 publication jsonb NOT NULL,
 PRIMARY KEY (workspace_id, project_id, export_id),
 FOREIGN KEY (workspace_id, project_id, export_id) REFERENCES projects.project_exports
);
ALTER TABLE projects.v4_export_snapshots ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON projects.v4_export_snapshots
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER v4_exports_append_only BEFORE UPDATE OR DELETE ON projects.v4_export_snapshots
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON projects.v4_export_snapshots TO anvil_app;
