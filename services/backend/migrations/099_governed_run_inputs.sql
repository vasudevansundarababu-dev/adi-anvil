CREATE TABLE runs.governed_run_inputs (
 workspace_id uuid NOT NULL,
 run_id text PRIMARY KEY REFERENCES runs.runs,
 inputs_sha256 text NOT NULL CHECK (inputs_sha256 ~ '^[0-9a-f]{64}$'),
 document jsonb NOT NULL CHECK (jsonb_typeof(document)='object')
);
ALTER TABLE runs.governed_run_inputs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON runs.governed_run_inputs
 USING (workspace_id=infra.current_workspace()) WITH CHECK (workspace_id=infra.current_workspace());
CREATE TRIGGER governed_run_inputs_final BEFORE UPDATE OR DELETE ON runs.governed_run_inputs
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON runs.governed_run_inputs TO anvil_app;
