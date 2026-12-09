CREATE TABLE runs.episode_records (
 workspace_id uuid NOT NULL,
 episode_id text NOT NULL REFERENCES runs.episodes,
 schema_id text NOT NULL CHECK (schema_id IN ('adi.trace.v1','adi.verdict.v1','adi.effective-binding.v2')),
 record_sha256 text NOT NULL CHECK (record_sha256 ~ '^[0-9a-f]{64}$'),
 document jsonb NOT NULL CHECK (jsonb_typeof(document)='object'),
 recorded_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (episode_id, schema_id)
);
CREATE INDEX ON runs.episode_records (workspace_id, record_sha256);
CREATE INDEX ON runs.episode_records (workspace_id, episode_id);
ALTER TABLE runs.episode_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON runs.episode_records
 USING (workspace_id=infra.current_workspace()) WITH CHECK (workspace_id=infra.current_workspace());
CREATE TRIGGER episode_records_final BEFORE UPDATE OR DELETE ON runs.episode_records
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON runs.episode_records TO anvil_app;
