-- D-082 (26 Nov 2026): actions that make live calls (re-score, draft re-score, evaluator fix version and known-case
-- tests, model Test now, key test) run as background jobs with a visible status, never inside one web request (the
-- proxy cut a 70 s re-score and the page showed "JSON not valid" although it finished). Additive: one new table;
-- nothing existing changes. A job moves queued -> running -> done | failed; the action's own rows (pass, version,
-- receipt) are written by the action itself, in its own transaction.
CREATE TABLE runs.action_jobs(
 id text NOT NULL, workspace_id uuid NOT NULL,
 kind text NOT NULL CHECK (kind IN ('rescore','draft_rescore','evaluator_fix','evaluator_test','system_probe','key_test')),
 subject text NOT NULL,
 params jsonb NOT NULL DEFAULT '{}'::jsonb,
 state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','done','failed')),
 result jsonb, error text, error_code text, requested_by text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(), started_at timestamptz, finished_at timestamptz,
 PRIMARY KEY (workspace_id, id));
CREATE INDEX action_jobs_subject ON runs.action_jobs(workspace_id, kind, subject, created_at DESC);
CREATE INDEX action_jobs_queue ON runs.action_jobs(state, created_at) WHERE state IN ('queued','running');
-- At most one open job per action and subject: a second click or a reload gets the open one (enforced here too).
CREATE UNIQUE INDEX action_jobs_one_open ON runs.action_jobs(workspace_id, kind, subject) WHERE state IN ('queued','running');
ALTER TABLE runs.action_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON runs.action_jobs USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE ON runs.action_jobs TO anvil_app;
