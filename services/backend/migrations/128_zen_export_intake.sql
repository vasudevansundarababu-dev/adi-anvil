-- What the RL Gym took from an arrived Authoring V4 export for library grading: the rule library (read and compiled
-- into catalog.zen_libraries), the Setup brief (step meanings, finding values, named values, time zone) and the SME's
-- data requests (listed for the RL Admin to send to Data Studio). One row per attempt; a failed attempt keeps its
-- reason and the RL Admin can take the export again. Append-only.
CREATE TABLE catalog.zen_export_intakes (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  export_sha256 text NOT NULL,
  library_id uuid REFERENCES catalog.zen_libraries,
  brief jsonb,
  data_requests jsonb NOT NULL DEFAULT '[]',
  result jsonb NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

ALTER TABLE catalog.zen_export_intakes ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.zen_export_intakes USING (workspace_id = infra.current_workspace())
  WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER zen_export_intakes_append_only BEFORE UPDATE OR DELETE ON catalog.zen_export_intakes
  FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.zen_export_intakes TO anvil_app;
