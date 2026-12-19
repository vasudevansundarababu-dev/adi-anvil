-- Deterministic grading from the bank's rule library (RL Gym). Every row is append-only: a change is a new row.
CREATE TABLE catalog.zen_libraries (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  schema_version text NOT NULL,
  library jsonb NOT NULL,
  fact_catalog jsonb NOT NULL,
  requirements jsonb,
  sha256 char(64) NOT NULL,
  compiled jsonb NOT NULL,
  compiled_sha256 char(64) NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
CREATE INDEX zen_libraries_latest ON catalog.zen_libraries (workspace_id, project_id, created_at DESC);

CREATE TABLE catalog.zen_plans (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  library_id uuid NOT NULL REFERENCES catalog.zen_libraries,
  version integer NOT NULL CHECK (version > 0),
  source text NOT NULL CHECK (source IN ('uploaded','association','authoring')),
  plan jsonb NOT NULL,
  sha256 char(64) NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
CREATE INDEX zen_plans_latest ON catalog.zen_plans (workspace_id, project_id, created_at DESC);
CREATE UNIQUE INDEX zen_plans_version ON catalog.zen_plans (workspace_id, project_id, version);

-- Each association change by the RL Admin: an existing library rule added to, removed from or moved between steps.
-- The change makes the next eval-plan version; suites made earlier keep the version they pinned.
CREATE TABLE catalog.zen_plan_changes (
  plan_id uuid PRIMARY KEY REFERENCES catalog.zen_plans,
  from_plan_id uuid NOT NULL REFERENCES catalog.zen_plans,
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  action text NOT NULL CHECK (action IN ('associate','disassociate','move')),
  rule_key text NOT NULL,
  from_step text,
  to_step text,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE catalog.zen_plan_approvals (
  plan_id uuid NOT NULL REFERENCES catalog.zen_plans,
  kind text NOT NULL CHECK (kind IN ('plan','sort')),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  plan_sha256 char(64) NOT NULL,
  compiled_sha256 char(64) NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (plan_id, kind)
);

CREATE TABLE catalog.zen_fact_maps (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  fact_map jsonb NOT NULL,
  sha256 char(64) NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
CREATE INDEX zen_fact_maps_latest ON catalog.zen_fact_maps (workspace_id, project_id, created_at DESC);

CREATE TABLE catalog.zen_check_receipts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  dataset_version_id uuid NOT NULL REFERENCES catalog.dataset_versions,
  plan_id uuid NOT NULL REFERENCES catalog.zen_plans,
  fact_map_id uuid NOT NULL REFERENCES catalog.zen_fact_maps,
  receipt jsonb NOT NULL,
  sha256 char(64) NOT NULL,
  blocked boolean NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
CREATE INDEX zen_check_receipts_latest ON catalog.zen_check_receipts
  (workspace_id, project_id, dataset_version_id, created_at DESC);

CREATE TABLE catalog.zen_gradings (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  plan_id uuid NOT NULL REFERENCES catalog.zen_plans,
  fact_map_id uuid NOT NULL REFERENCES catalog.zen_fact_maps,
  case_id text NOT NULL,
  episode_ref text,
  result jsonb NOT NULL,
  sha256 char(64) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
CREATE INDEX zen_gradings_case ON catalog.zen_gradings (workspace_id, project_id, case_id, created_at DESC);

-- "Describe a scenario": the in-app model's proposal (catalog facts and allowed values only) and the text it could not
-- place. The RL Admin's judgement of each fact is kept with the situation that is sent.
CREATE TABLE catalog.zen_scenarios (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  description text NOT NULL,
  proposal jsonb NOT NULL,
  model jsonb NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

-- A data request made from structured situations (fact = value, number of cases); each situation becomes one Data
-- Studio request (inbox item). No right answer is typed: the rules work it out when the cases arrive.
CREATE TABLE catalog.zen_data_requests (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  plan_id uuid NOT NULL REFERENCES catalog.zen_plans,
  situations jsonb NOT NULL,
  requests jsonb NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['zen_libraries','zen_plans','zen_plan_approvals','zen_fact_maps','zen_check_receipts',
                           'zen_gradings','zen_plan_changes','zen_scenarios','zen_data_requests'] LOOP
    EXECUTE format('ALTER TABLE catalog.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY workspace_isolation ON catalog.%I USING (workspace_id = infra.current_workspace())'
                   ' WITH CHECK (workspace_id = infra.current_workspace())', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON catalog.%I'
                   ' FOR EACH ROW EXECUTE FUNCTION infra.forbid_change()', t || '_append_only', t);
    EXECUTE format('GRANT SELECT, INSERT ON catalog.%I TO anvil_app', t);
  END LOOP;
END $$;
