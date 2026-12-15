CREATE TABLE catalog.standard_evaluator_confirmations (
    workspace_id uuid NOT NULL REFERENCES admin.workspaces,
    evaluator_sha256 text NOT NULL CHECK (evaluator_sha256 ~ '^[0-9a-f]{64}$'),
    actor_id text NOT NULL,
    actor_name text NOT NULL,
    confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, evaluator_sha256)
);

ALTER TABLE catalog.standard_evaluator_confirmations ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.standard_evaluator_confirmations
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER standard_evaluator_confirmations_immutable
    BEFORE UPDATE OR DELETE ON catalog.standard_evaluator_confirmations
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.standard_evaluator_confirmations TO anvil_app;
