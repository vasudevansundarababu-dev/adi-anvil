-- Authoring's reply to a delivered "Send back to Setup" ({id, project_id, setup_url}), kept so the RL Gym can link to
-- the send-back on Authoring's Setup screen. One row per send-back; append-only.
CREATE TABLE catalog.zen_send_back_receipts (
  send_back_id uuid PRIMARY KEY REFERENCES catalog.zen_send_backs,
  workspace_id uuid NOT NULL,
  reply jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

ALTER TABLE catalog.zen_send_back_receipts ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.zen_send_back_receipts USING (workspace_id = infra.current_workspace())
  WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER zen_send_back_receipts_append_only BEFORE UPDATE OR DELETE ON catalog.zen_send_back_receipts
  FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.zen_send_back_receipts TO anvil_app;
