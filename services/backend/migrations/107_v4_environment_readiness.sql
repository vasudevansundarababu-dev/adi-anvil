ALTER TABLE catalog.environment_versions
  ADD COLUMN schema_version text,
  ALTER COLUMN seed_ref DROP NOT NULL,
  ALTER COLUMN seed_sha256 DROP NOT NULL,
  ALTER COLUMN seed_family DROP NOT NULL;

ALTER TABLE catalog.environment_versions ADD CONSTRAINT environment_version_seed_identity CHECK (
  (schema_version IS NOT DISTINCT FROM 'adi.utility.environment.v2'
   AND seed_ref IS NULL AND seed_sha256 IS NULL AND seed_family IS NULL)
  OR
  (schema_version IS DISTINCT FROM 'adi.utility.environment.v2'
   AND seed_ref IS NOT NULL AND seed_sha256 IS NOT NULL AND seed_family IS NOT NULL)
);

CREATE FUNCTION catalog.environment_schema_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.schema_version IS DISTINCT FROM OLD.schema_version THEN
    RAISE EXCEPTION 'released environment version % is final', OLD.id;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER environment_schema_version_final BEFORE UPDATE ON catalog.environment_versions
 FOR EACH ROW EXECUTE FUNCTION catalog.environment_schema_version_guard();

CREATE TABLE catalog.environment_readiness_jobs(
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  version_id text NOT NULL,
  registry text NOT NULL,
  release_id text NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','succeeded','failed')),
  progress jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

CREATE UNIQUE INDEX environment_readiness_active
 ON catalog.environment_readiness_jobs(registry, version_id)
 WHERE state IN ('queued','running');
CREATE INDEX environment_readiness_project
 ON catalog.environment_readiness_jobs(workspace_id, project_id, created_at DESC);

ALTER TABLE catalog.environment_readiness_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.environment_readiness_jobs
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE ON catalog.environment_readiness_jobs TO anvil_app;

ALTER TABLE catalog.qualification_receipts ADD COLUMN probe_sha256 char(64);
ALTER TABLE catalog.qualification_receipts ADD COLUMN requested_by text;
