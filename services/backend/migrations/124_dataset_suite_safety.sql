CREATE TABLE suites.dataset_safety_revisions (
    workspace_id uuid NOT NULL,
    project_id text NOT NULL,
    dataset_version_id uuid NOT NULL REFERENCES catalog.dataset_versions,
    revision integer NOT NULL CHECK (revision > 0),
    document jsonb NOT NULL,
    actor_id text NOT NULL,
    saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, dataset_version_id, revision),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
ALTER TABLE suites.dataset_safety_revisions ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON suites.dataset_safety_revisions
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON suites.dataset_safety_revisions TO anvil_app;
CREATE TRIGGER dataset_safety_revisions_immutable BEFORE UPDATE OR DELETE ON suites.dataset_safety_revisions
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
