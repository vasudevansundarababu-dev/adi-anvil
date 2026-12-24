CREATE TABLE catalog.zen_private_case_checks (
    workspace_id uuid NOT NULL,
    project_id text NOT NULL,
    plan_id uuid NOT NULL REFERENCES catalog.zen_plans,
    dataset_version_id uuid NOT NULL REFERENCES catalog.dataset_versions,
    report jsonb NOT NULL,
    PRIMARY KEY (workspace_id, project_id, plan_id, dataset_version_id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

CREATE TABLE catalog.zen_scenario_reviews (
    workspace_id uuid NOT NULL,
    project_id text NOT NULL,
    plan_id uuid NOT NULL,
    dataset_version_id uuid NOT NULL,
    variation_id text NOT NULL,
    decision text NOT NULL CHECK (decision IN ('approved', 'rejected')),
    actor_id text NOT NULL,
    actor_name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, plan_id, dataset_version_id, variation_id),
    FOREIGN KEY (workspace_id, project_id, plan_id, dataset_version_id)
        REFERENCES catalog.zen_private_case_checks
);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['zen_private_case_checks','zen_scenario_reviews'] LOOP
    EXECUTE format('ALTER TABLE catalog.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY workspace_isolation ON catalog.%I USING (workspace_id = infra.current_workspace())'
                   ' WITH CHECK (workspace_id = infra.current_workspace())', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON catalog.%I'
                   ' FOR EACH ROW EXECUTE FUNCTION infra.forbid_change()', t || '_append_only', t);
    EXECUTE format('GRANT SELECT, INSERT ON catalog.%I TO anvil_app', t);
  END LOOP;
END $$;
