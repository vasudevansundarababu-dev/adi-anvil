-- M4: our own LLM judge (wording only), the family rule and the judge's calibration.
-- Every record a person or the judge produces is kept; versions, verdicts, labels, receipts and approvals never change.

-- Every model in the registry carries its maker family (principle 10 exception: no model judges its own family).
CREATE FUNCTION systems.maker_family(provider text, model_id text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT CASE
    WHEN m LIKE 'claude%' THEN 'anthropic'
    WHEN m LIKE 'gemini%' OR m LIKE 'gemma%' THEN 'google'
    WHEN m LIKE 'gpt%' OR m ~ '^o[0-9]' THEN 'openai'
    WHEN m LIKE 'mistral%' OR m LIKE 'mixtral%' OR m LIKE 'codestral%' OR m LIKE 'magistral%' THEN 'mistral'
    WHEN m LIKE 'llama%' OR org = 'meta-llama' THEN 'meta'
    WHEN org IN ('google') THEN 'google'
    WHEN org IN ('mistralai') THEN 'mistral'
    WHEN org IN ('qwen') THEN 'alibaba'
    WHEN org IN ('deepseek-ai') THEN 'deepseek'
    WHEN org <> '' THEN org
    WHEN lower(coalesce(provider, '')) IN ('anthropic') THEN 'anthropic'
    WHEN lower(coalesce(provider, '')) IN ('google', 'vertex') THEN 'google'
    WHEN lower(coalesce(provider, '')) = '' THEN 'unknown'
    ELSE lower(provider)
  END
  FROM (SELECT lower(regexp_replace(coalesce(model_id, ''), '^.*/', '')) AS m,
               lower(CASE WHEN position('/' IN coalesce(model_id, '')) > 0
                          THEN split_part(model_id, '/', 1) ELSE '' END) AS org) parts
$$;
ALTER TABLE systems.system_versions
  ADD COLUMN maker_family text GENERATED ALWAYS AS (systems.maker_family(provider, model_id)) STORED;

-- A judge version: the points, the pinned prompt and the pinned models. A change to any of them is a new version.
CREATE TABLE catalog.judge_versions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  step text NOT NULL,
  version int NOT NULL CHECK (version > 0),
  document jsonb NOT NULL,
  sha256 char(64) NOT NULL,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (workspace_id, project_id, step, version),
  UNIQUE (workspace_id, project_id, step, sha256),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

-- Saved verdicts, under the fingerprint of the text, the prompt and the model: nothing is paid for twice.
CREATE TABLE catalog.judge_verdicts (
  workspace_id uuid NOT NULL,
  fingerprint char(64) NOT NULL,
  document jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (workspace_id, fingerprint)
);

-- Calibration sets, one per judge family; a new set version is a new row (items added, never changed).
CREATE TABLE catalog.judge_sets (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  judge_version_id uuid NOT NULL REFERENCES catalog.judge_versions,
  judge_family text NOT NULL,
  set_version int NOT NULL CHECK (set_version > 0),
  document jsonb NOT NULL,
  sha256 char(64) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (judge_version_id, judge_family, set_version)
);

-- Labelling batches sent to Authoring over the trusted link. Only the delivery columns change.
CREATE TABLE catalog.judge_batches (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  set_id uuid NOT NULL REFERENCES catalog.judge_sets,
  kind text NOT NULL CHECK (kind IN ('label', 'cross_check', 'spot_check')),
  request jsonb NOT NULL,
  request_sha256 char(64) NOT NULL,
  state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'delivered', 'refused')),
  attempts int NOT NULL DEFAULT 0,
  last_error text,
  delivery jsonb,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- Labels as the SME gave them in Authoring, read back over the trusted link.
CREATE TABLE catalog.judge_labels (
  workspace_id uuid NOT NULL,
  batch_id uuid NOT NULL REFERENCES catalog.judge_batches,
  item_id text NOT NULL,
  labeller_id text NOT NULL,
  labeller_name text NOT NULL,
  labels jsonb NOT NULL,
  via text NOT NULL,
  labelled_at timestamptz NOT NULL,
  read_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (batch_id, item_id, labeller_id)
);

-- Calibration receipts: agreement with the SME on every point, per judge family.
CREATE TABLE catalog.judge_calibrations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  judge_version_id uuid NOT NULL REFERENCES catalog.judge_versions,
  set_id uuid NOT NULL REFERENCES catalog.judge_sets,
  judge_family text NOT NULL,
  passed boolean NOT NULL,
  receipt jsonb NOT NULL,
  sha256 char(64) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- The RL Admin's approval of a calibrated judge version, under their own name.
CREATE TABLE catalog.judge_approvals (
  judge_version_id uuid PRIMARY KEY REFERENCES catalog.judge_versions,
  workspace_id uuid NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  receipt jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- Step results scored by a judge, with the judge that scored them; re-scoring adds rows, never edits.
CREATE TABLE catalog.judge_results (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  judge_version_id uuid NOT NULL REFERENCES catalog.judge_versions,
  kind text NOT NULL CHECK (kind IN ('benchmark', 'rescore')),
  run_ref jsonb NOT NULL,
  agent_family text NOT NULL,
  judge_family text NOT NULL,
  verdict_fingerprint char(64),
  result jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['catalog.judge_versions','catalog.judge_verdicts','catalog.judge_sets','catalog.judge_batches',
    'catalog.judge_labels','catalog.judge_calibrations','catalog.judge_approvals','catalog.judge_results'] LOOP
    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY workspace_isolation ON %s USING (workspace_id = infra.current_workspace())
                    WITH CHECK (workspace_id = infra.current_workspace())', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['catalog.judge_versions','catalog.judge_verdicts','catalog.judge_sets','catalog.judge_labels',
    'catalog.judge_calibrations','catalog.judge_approvals','catalog.judge_results'] LOOP
    EXECUTE format('CREATE TRIGGER %s_append_only BEFORE UPDATE OR DELETE ON %s FOR EACH ROW
                    EXECUTE FUNCTION infra.forbid_change()', replace(t, 'catalog.', ''), t);
    EXECUTE format('GRANT SELECT, INSERT ON %s TO anvil_app', t);
  END LOOP;
END $$;
GRANT SELECT, INSERT, UPDATE (state, attempts, last_error, delivery) ON catalog.judge_batches TO anvil_app;
CREATE TRIGGER judge_batches_keep_request BEFORE DELETE ON catalog.judge_batches
  FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
