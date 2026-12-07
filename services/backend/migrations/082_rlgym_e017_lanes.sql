-- E-017 (owner, 29 Nov 2026: "We are moving to GCP for parallel runs"): one lane per model, each with its own worker
-- and environment instance; spend reserved under a row lock on every cap; provider-level pacing. Additive only: new
-- tables and one nullable column. No run, episode, receipt, score or approval is changed; a run started before this
-- migration has no lanes and runs exactly as before.

-- Runner settings per workspace. Maximum lanes at once (the owner: 4 locally); provider_rpm: requests per minute per
-- provider account ({"anthropic": 50}); a provider without a value is paced at the calling model's own rpm.
CREATE TABLE runs.runner_settings(
 workspace_id uuid PRIMARY KEY,
 max_lanes int NOT NULL DEFAULT 4 CHECK (max_lanes BETWEEN 1 AND 32),
 provider_rpm jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(provider_rpm) = 'object'),
 updated_by text,
 updated_at timestamptz NOT NULL DEFAULT now());

-- A lane: one model (system and version) in one run. Waiting until a slot under the cap is free, active while its
-- instance is up, done when it has nothing left to run.
CREATE TABLE runs.run_lanes(
 id text PRIMARY KEY,
 workspace_id uuid NOT NULL,
 run_id text NOT NULL REFERENCES runs.runs,
 system_id text NOT NULL,
 system_version int NOT NULL,
 state text NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting','active','done')),
 instance_id text REFERENCES runs.instances,
 note text,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 started_at timestamptz,
 finished_at timestamptz,
 UNIQUE (run_id, system_id, system_version));
CREATE INDEX run_lanes_open ON runs.run_lanes(workspace_id, state, created_at) WHERE state <> 'done';

-- The lane an instance serves (NULL: a run's single instance, as before E-017).
ALTER TABLE runs.instances ADD COLUMN lane_id text;

-- Spend reservations: before a paid call, its ceiling is reserved under a row lock on the approval (and the run), so
-- concurrent lanes, scorers and the generator can never cross a cap together. Settled when the call's real cost is
-- recorded in systems.live_calls; an unsettled reservation counts until it expires (a crashed call).
CREATE TABLE systems.live_reservations(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 workspace_id uuid NOT NULL,
 approval_id text NOT NULL,
 use text NOT NULL,
 run_id text,
 episode_id text,
 system_id text,
 amount_usd numeric NOT NULL CHECK (amount_usd >= 0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL,
 settled_at timestamptz);
CREATE INDEX live_reservations_open ON systems.live_reservations(workspace_id, approval_id) WHERE settled_at IS NULL;
CREATE INDEX live_reservations_run ON systems.live_reservations(workspace_id, run_id) WHERE settled_at IS NULL;

DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['runs.runner_settings','runs.run_lanes','systems.live_reservations'] LOOP
  EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', t);
  EXECUTE format('CREATE POLICY workspace_isolation ON %s USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace())', t);
 END LOOP; END $$;
GRANT SELECT, INSERT, UPDATE ON runs.runner_settings, runs.run_lanes, systems.live_reservations TO anvil_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA systems TO anvil_app;

-- Provider pacing: the next free request slot per provider account, shared by every lane, scorer and process on this
-- database (one provider key covers several models: Opus and Haiku share one Anthropic account). Not workspace data
-- (no rows of any workspace, only a time per provider name), so it is reached through two SECURITY DEFINER functions.
CREATE TABLE runs.provider_pacing(
 provider_key text PRIMARY KEY,
 next_slot_at timestamptz NOT NULL);
REVOKE ALL ON runs.provider_pacing FROM PUBLIC;

-- Claims the next slot for one request at `rpm` and returns how long to wait before sending it (seconds, >= 0).
CREATE FUNCTION runs.pacing_claim(key text, rpm numeric) RETURNS double precision
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = runs, pg_temp AS $$
 WITH slot AS (
  INSERT INTO runs.provider_pacing AS p(provider_key, next_slot_at)
  VALUES (key, clock_timestamp() + make_interval(secs => 60.0 / rpm))
  ON CONFLICT (provider_key) DO UPDATE
   SET next_slot_at = greatest(p.next_slot_at, clock_timestamp()) + make_interval(secs => 60.0 / rpm)
  RETURNING p.next_slot_at - make_interval(secs => 60.0 / rpm) AS at)
 SELECT greatest(0, extract(epoch FROM (at - clock_timestamp())))::double precision FROM slot $$;

-- After a 429 or an overload answer: nobody on this provider sends for `seconds` more.
CREATE FUNCTION runs.pacing_hold(key text, seconds numeric) RETURNS void
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = runs, pg_temp AS $$
 INSERT INTO runs.provider_pacing AS p(provider_key, next_slot_at)
 VALUES (key, clock_timestamp() + make_interval(secs => seconds))
 ON CONFLICT (provider_key) DO UPDATE
  SET next_slot_at = greatest(p.next_slot_at, clock_timestamp() + make_interval(secs => seconds)) $$;
REVOKE ALL ON FUNCTION runs.pacing_claim(text, numeric), runs.pacing_hold(text, numeric) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION runs.pacing_claim(text, numeric), runs.pacing_hold(text, numeric) TO anvil_app;
