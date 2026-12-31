CREATE TABLE catalog.rule_corrections (
    workspace_id uuid NOT NULL,
    project_id text NOT NULL,
    digest text NOT NULL,
    receipt jsonb NOT NULL,
    PRIMARY KEY (workspace_id, project_id, digest),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects ON DELETE CASCADE
);
ALTER TABLE catalog.rule_corrections ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.rule_corrections
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON catalog.rule_corrections TO anvil_app;
