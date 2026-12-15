CREATE TABLE catalog.rule_studio_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  export_id text NOT NULL,
  rule_sha256 text NOT NULL,
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  source jsonb NOT NULL,
  draft jsonb,
  state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','succeeded')),
  progress jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
CREATE UNIQUE INDEX rule_studio_active ON catalog.rule_studio_jobs(workspace_id, rule_sha256)
 WHERE state IN ('queued','running');

CREATE TABLE catalog.rule_studio_drafts (
  id uuid PRIMARY KEY REFERENCES catalog.rule_studio_jobs,
  workspace_id uuid NOT NULL,
  rule_sha256 text NOT NULL,
  project_id text NOT NULL,
  draft jsonb NOT NULL,
  decision_sha256 text,
  receipt jsonb NOT NULL,
  receipt_sha256 text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX rule_studio_drafts_text ON catalog.rule_studio_drafts
 (workspace_id, rule_sha256, created_at DESC, id DESC);

CREATE TABLE catalog.rule_studio_reviews (
  workspace_id uuid NOT NULL,
  draft_id uuid NOT NULL REFERENCES catalog.rule_studio_drafts,
  action text NOT NULL CHECK (action IN ('code_review','approved')),
  actor_id text NOT NULL,
  actor_name text NOT NULL,
  project_id text NOT NULL,
  decision_sha256 text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (draft_id, action)
);

CREATE TABLE catalog.rule_studio_suite_receipts (
  workspace_id uuid NOT NULL,
  project_id text NOT NULL,
  export_id text NOT NULL,
  draft_id uuid NOT NULL REFERENCES catalog.rule_studio_drafts,
  dataset_sha256 text NOT NULL,
  cases_sha256 text NOT NULL,
  vectors jsonb NOT NULL,
  receipt jsonb NOT NULL,
  receipt_sha256 text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (workspace_id, project_id, export_id, draft_id, dataset_sha256),
  FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

ALTER TABLE catalog.rule_studio_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE catalog.rule_studio_drafts ENABLE ROW LEVEL SECURITY;
ALTER TABLE catalog.rule_studio_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE catalog.rule_studio_suite_receipts ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.rule_studio_jobs
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE POLICY workspace_isolation ON catalog.rule_studio_drafts
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE POLICY workspace_isolation ON catalog.rule_studio_reviews
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE POLICY workspace_isolation ON catalog.rule_studio_suite_receipts
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER rule_studio_drafts_append_only BEFORE UPDATE OR DELETE ON catalog.rule_studio_drafts
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
CREATE TRIGGER rule_studio_reviews_append_only BEFORE UPDATE OR DELETE ON catalog.rule_studio_reviews
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
CREATE TRIGGER rule_studio_suite_receipts_append_only
 BEFORE UPDATE OR DELETE ON catalog.rule_studio_suite_receipts
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT, UPDATE (state, progress) ON catalog.rule_studio_jobs TO anvil_app;
GRANT SELECT, INSERT ON catalog.rule_studio_drafts, catalog.rule_studio_reviews TO anvil_app;
GRANT SELECT, INSERT ON catalog.rule_studio_suite_receipts TO anvil_app;
