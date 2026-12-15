CREATE TABLE catalog.dataset_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    project_id text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    document jsonb NOT NULL,
    sha256 char(64) NOT NULL,
    saved_by text NOT NULL,
    actor_name text NOT NULL,
    saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (workspace_id, project_id, version),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
ALTER TABLE catalog.dataset_versions ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.dataset_versions
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON catalog.dataset_versions TO anvil_app;
CREATE TRIGGER dataset_versions_immutable BEFORE UPDATE OR DELETE ON catalog.dataset_versions
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();

CREATE TABLE suites.dataset_pins (
    suite_version_id uuid PRIMARY KEY REFERENCES suites.suite_versions,
    workspace_id uuid NOT NULL,
    dataset_version_id uuid NOT NULL REFERENCES catalog.dataset_versions,
    document jsonb NOT NULL
);
ALTER TABLE suites.dataset_pins ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON suites.dataset_pins
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON suites.dataset_pins TO anvil_app;
CREATE TRIGGER suite_dataset_pins_immutable BEFORE UPDATE OR DELETE ON suites.dataset_pins
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
