-- Re-check, 20 Dec. A step whose judged part waits for the judge is stored as pending on its step-result row; the
-- case is not counted until it is complete. The SME settles a judge disagreement on a library rule's judged part
-- here, under their own name; the case is then completed as the next grading version. Append-only.
ALTER TABLE results.v4_step_results ADD COLUMN pending_judge boolean NOT NULL DEFAULT false;

CREATE TABLE catalog.zen_judge_settlements (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  run_id uuid NOT NULL,
  episode_id uuid NOT NULL,
  step text NOT NULL,
  rule_key text NOT NULL,
  met boolean NOT NULL,
  reason text NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (workspace_id, episode_id, step, rule_key),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

ALTER TABLE catalog.zen_judge_settlements ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.zen_judge_settlements USING (workspace_id = infra.current_workspace())
  WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER zen_judge_settlements_append_only BEFORE UPDATE OR DELETE ON catalog.zen_judge_settlements
  FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.zen_judge_settlements TO anvil_app;
