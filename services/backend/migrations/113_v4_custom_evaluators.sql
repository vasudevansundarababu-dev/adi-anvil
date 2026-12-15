-- Custom Python evaluators (EVALS-DESIGN section 5). Versions, check receipts and people's actions are append-only.
CREATE TABLE catalog.custom_evaluators (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  need_key char(64) NOT NULL,
  project_id text NOT NULL,
  step text NOT NULL,
  field text NOT NULL,
  result_kind text NOT NULL,
  need jsonb NOT NULL,
  created_by_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (workspace_id, need_key),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
ALTER TABLE catalog.custom_evaluators ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.custom_evaluators
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER custom_evaluators_append_only BEFORE UPDATE OR DELETE ON catalog.custom_evaluators
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.custom_evaluators TO anvil_app;

CREATE TABLE catalog.custom_evaluator_versions (
  evaluator_id uuid NOT NULL REFERENCES catalog.custom_evaluators,
  version integer NOT NULL CHECK (version > 0),
  workspace_id uuid NOT NULL,
  based_on integer,
  origin text NOT NULL CHECK (origin IN ('model_draft','code_redraft','card_edit','notebook_edit')),
  card jsonb NOT NULL,
  code text NOT NULL,
  explanation jsonb NOT NULL,
  examples jsonb NOT NULL,
  faults jsonb NOT NULL,
  models jsonb NOT NULL,
  sha256 char(64) NOT NULL,
  created_by_id text NOT NULL,
  created_by_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (evaluator_id, version)
);
ALTER TABLE catalog.custom_evaluator_versions ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.custom_evaluator_versions
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER custom_evaluator_versions_append_only BEFORE UPDATE OR DELETE ON catalog.custom_evaluator_versions
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.custom_evaluator_versions TO anvil_app;

CREATE TABLE catalog.custom_evaluator_checks (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  evaluator_id uuid NOT NULL,
  version integer NOT NULL,
  workspace_id uuid NOT NULL,
  receipt jsonb NOT NULL,
  sha256 char(64) NOT NULL,
  actor_name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (evaluator_id, version) REFERENCES catalog.custom_evaluator_versions
);
ALTER TABLE catalog.custom_evaluator_checks ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.custom_evaluator_checks
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER custom_evaluator_checks_append_only BEFORE UPDATE OR DELETE ON catalog.custom_evaluator_checks
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.custom_evaluator_checks TO anvil_app;

-- People's steps, each under the person's own name: the SME's confirmations, the RL Admin's approval and the
-- second person's code review.
CREATE TABLE catalog.custom_evaluator_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  evaluator_id uuid NOT NULL,
  version integer NOT NULL,
  workspace_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('example_confirmed','approved','code_reviewed')),
  item integer,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  actor_role text NOT NULL,
  details jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (evaluator_id, version) REFERENCES catalog.custom_evaluator_versions
);
CREATE UNIQUE INDEX custom_evaluator_events_once ON catalog.custom_evaluator_events
 (evaluator_id, version, kind, coalesce(item, 0));
ALTER TABLE catalog.custom_evaluator_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.custom_evaluator_events
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER custom_evaluator_events_append_only BEFORE UPDATE OR DELETE ON catalog.custom_evaluator_events
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.custom_evaluator_events TO anvil_app;

CREATE TABLE catalog.custom_evaluator_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  evaluator_id uuid NOT NULL REFERENCES catalog.custom_evaluators,
  workspace_id uuid NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  request jsonb NOT NULL,
  state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','succeeded','failed')),
  progress jsonb NOT NULL DEFAULT '{}'::jsonb,
  error text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX custom_evaluator_jobs_active ON catalog.custom_evaluator_jobs(evaluator_id)
 WHERE state IN ('queued','running');
ALTER TABLE catalog.custom_evaluator_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.custom_evaluator_jobs
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE (state, progress, error) ON catalog.custom_evaluator_jobs TO anvil_app;
