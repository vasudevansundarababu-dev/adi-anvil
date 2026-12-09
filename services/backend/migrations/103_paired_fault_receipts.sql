-- Diagnostics are stored beside the frozen reference, never in its sealed manifest.
CREATE TABLE runs.paired_fault_receipts (
    workspace_id uuid NOT NULL REFERENCES admin.workspaces(id),
    reference_run_id text NOT NULL REFERENCES runs.runs(id),
    reference_manifest_sha256 char(64) NOT NULL REFERENCES runs.run_manifests(manifest_sha256),
    metric_id text NOT NULL CHECK (metric_id ~ '^E(0[1-9]|1[0-6])$'),
    receipt_sha256 char(64) NOT NULL CHECK (receipt_sha256 ~ '^[a-f0-9]{64}$'),
    receipt jsonb NOT NULL CHECK (jsonb_typeof(receipt) = 'object'),
    issued_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, reference_run_id, metric_id)
);
CREATE TRIGGER paired_fault_receipts_final BEFORE UPDATE OR DELETE ON runs.paired_fault_receipts
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
ALTER TABLE runs.paired_fault_receipts ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON runs.paired_fault_receipts
    USING (workspace_id = infra.current_workspace())
    WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON runs.paired_fault_receipts TO anvil_app;
