CREATE TABLE catalog.compiled_bundles (
 workspace_id uuid NOT NULL REFERENCES admin.workspaces,
 activation_id uuid PRIMARY KEY,
 template_id text NOT NULL, version int NOT NULL CHECK (version > 0),
 template_version_id uuid NOT NULL,
 bundle_sha256 text NOT NULL CHECK (bundle_sha256 ~ '^[0-9a-f]{64}$'),
 protocol_sha256 text NOT NULL CHECK (protocol_sha256 ~ '^[0-9a-f]{64}$'),
 envelope jsonb NOT NULL, protocol jsonb NOT NULL, artifacts jsonb NOT NULL,
 receipt jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE (workspace_id, template_id, version), UNIQUE (workspace_id, template_version_id)
);
CREATE TRIGGER compiled_bundles_append_only BEFORE UPDATE OR DELETE ON catalog.compiled_bundles
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
ALTER TABLE catalog.compiled_bundles ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.compiled_bundles
 USING (workspace_id=infra.current_workspace()) WITH CHECK (workspace_id=infra.current_workspace());
GRANT SELECT, INSERT ON catalog.compiled_bundles TO anvil_app;
