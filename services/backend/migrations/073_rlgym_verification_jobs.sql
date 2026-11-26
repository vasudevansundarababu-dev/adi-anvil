-- Verification checks (reference agent, G-01 lookup, G-02 bulletin-blind, grader probes) run as background jobs with a
-- visible status, never inside one web request (the proxy dropped those after a while and showed an error although
-- the check finished). Additive: one new table; nothing existing changes. A job's state moves queued → running →
-- done | failed; its result stays in the check's own table.
CREATE TABLE verification.jobs(
 id text NOT NULL, workspace_id uuid NOT NULL, suite_version_id uuid NOT NULL,
 kind text NOT NULL CHECK (kind IN ('reference','lookup','bulletin_blind','probe_invents')),
 params jsonb NOT NULL DEFAULT '{}'::jsonb,
 state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','done','failed')),
 result_id text, error text, requested_by text,
 created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz,
 PRIMARY KEY (workspace_id, id));
CREATE INDEX verification_jobs_suite ON verification.jobs(workspace_id, suite_version_id, created_at DESC);
CREATE INDEX verification_jobs_queue ON verification.jobs(state, created_at) WHERE state IN ('queued','running');
ALTER TABLE verification.jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON verification.jobs USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE ON verification.jobs TO anvil_app;
