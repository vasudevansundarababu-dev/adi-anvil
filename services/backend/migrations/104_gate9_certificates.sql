-- Certification accompanies the immutable ordinary reference and paired fault evidence.
CREATE TABLE runs.gate9_certificates (
    workspace_id uuid NOT NULL REFERENCES admin.workspaces(id),
    reference_run_id text NOT NULL REFERENCES runs.runs(id),
    reference_manifest_sha256 char(64) NOT NULL REFERENCES runs.run_manifests(manifest_sha256),
    receipt_sha256 char(64) NOT NULL CHECK (receipt_sha256 ~ '^[a-f0-9]{64}$'),
    receipt jsonb NOT NULL CHECK (jsonb_typeof(receipt) = 'object'),
    issued_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workspace_id, reference_run_id)
);
CREATE TRIGGER gate9_certificates_final BEFORE UPDATE OR DELETE ON runs.gate9_certificates
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
ALTER TABLE runs.gate9_certificates ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON runs.gate9_certificates
    USING (workspace_id = infra.current_workspace())
    WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON runs.gate9_certificates TO anvil_app;
