-- The eval plan's finding values come only from the arrived Setup brief (owner, 20 Dec): a version can now be made by
-- the RL Admin choosing a finding value from the brief ('finding') or by a new brief arriving ('setup_brief').
ALTER TABLE catalog.zen_plans DROP CONSTRAINT zen_plans_source_check;
ALTER TABLE catalog.zen_plans ADD CONSTRAINT zen_plans_source_check
  CHECK (source IN ('uploaded','association','authoring','finding','setup_brief'));

-- "Send back to Setup": the RL Admin sends steps, finding values or step meanings back to the PM with a reason. The
-- message is pushed to Authoring through the outbox (retried); Authoring may also pull it. It is answered when an
-- export with a later Setup revision arrives. Append-only.
CREATE TABLE catalog.zen_send_backs (
  id uuid PRIMARY KEY,
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  export_sha256 text NOT NULL,
  setup_revision integer NOT NULL,
  body jsonb NOT NULL,
  sha256 text NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

ALTER TABLE catalog.zen_send_backs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.zen_send_backs USING (workspace_id = infra.current_workspace())
  WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER zen_send_backs_append_only BEFORE UPDATE OR DELETE ON catalog.zen_send_backs
  FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.zen_send_backs TO anvil_app;
