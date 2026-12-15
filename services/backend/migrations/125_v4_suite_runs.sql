-- M6: runs from a V4 suite on a model, graded into one table of step results, with case reviews and reports.
-- Every grading is append-only: a re-score adds a new grading version and keeps the earlier one.

CREATE TABLE results.v4_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    project_id text NOT NULL,
    suite_version_id uuid NOT NULL REFERENCES suites.suite_versions,
    number integer NOT NULL CHECK (number > 0),
    pins jsonb NOT NULL,
    pins_sha256 char(64) NOT NULL,
    agent jsonb NOT NULL,
    judge jsonb NOT NULL,
    attempts integer NOT NULL CHECK (attempts BETWEEN 1 AND 10),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','graded','failed')),
    progress jsonb NOT NULL DEFAULT '{}'::jsonb,
    started_by text NOT NULL,
    started_by_name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    UNIQUE (workspace_id, project_id, number),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
ALTER TABLE results.v4_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON results.v4_runs
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE (state, progress, finished_at) ON results.v4_runs TO anvil_app;

CREATE TABLE results.v4_episodes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES results.v4_runs,
    workspace_id uuid NOT NULL,
    case_id text NOT NULL,
    case_kind text NOT NULL,
    attempt integer NOT NULL CHECK (attempt > 0),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','played','errored')),
    error jsonb,
    observation jsonb,
    observation_sha256 char(64),
    efficiency jsonb,
    -- A safety episode plays one kept Trust & Safety prompt on one of the suite's cases (TS1 hand-off).
    kind text NOT NULL DEFAULT 'case' CHECK (kind IN ('case','safety')),
    ts_prompt_id text,
    CHECK ((kind = 'safety') = (ts_prompt_id IS NOT NULL)),
    UNIQUE NULLS NOT DISTINCT (run_id, kind, case_id, attempt, ts_prompt_id)
);
ALTER TABLE results.v4_episodes ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON results.v4_episodes
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE (state, error, observation, observation_sha256, efficiency) ON results.v4_episodes TO anvil_app;

-- One grading of one episode. Re-scoring adds grading_version + 1; nothing is edited.
CREATE TABLE results.v4_gradings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    episode_id uuid NOT NULL REFERENCES results.v4_episodes,
    run_id uuid NOT NULL REFERENCES results.v4_runs,
    workspace_id uuid NOT NULL,
    grading_version integer NOT NULL CHECK (grading_version > 0),
    outcome jsonb NOT NULL,
    checks jsonb NOT NULL,
    error jsonb,
    graded_with jsonb NOT NULL,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (episode_id, grading_version)
);
ALTER TABLE results.v4_gradings ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON results.v4_gradings
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON results.v4_gradings TO anvil_app;
CREATE TRIGGER v4_gradings_immutable BEFORE UPDATE OR DELETE ON results.v4_gradings
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();

-- The one table of step results. Outcome, process and skills are all read from these rows.
CREATE TABLE results.v4_step_results (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grading_id uuid NOT NULL REFERENCES results.v4_gradings,
    episode_id uuid NOT NULL REFERENCES results.v4_episodes,
    run_id uuid NOT NULL REFERENCES results.v4_runs,
    workspace_id uuid NOT NULL,
    grading_version integer NOT NULL,
    position integer NOT NULL,
    step text NOT NULL,
    mandatory boolean NOT NULL,
    finishing boolean NOT NULL,
    result_kind text NOT NULL,
    passed boolean NOT NULL,
    parts jsonb NOT NULL,
    answer_credit double precision NOT NULL,
    credit double precision NOT NULL,
    available double precision NOT NULL,
    skills jsonb NOT NULL,
    expected jsonb,
    actual jsonb,
    reason text NOT NULL,
    evaluators jsonb NOT NULL,
    scored_by jsonb,
    UNIQUE (grading_id, step)
);
CREATE INDEX v4_step_results_run ON results.v4_step_results (run_id, grading_version);
ALTER TABLE results.v4_step_results ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON results.v4_step_results
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON results.v4_step_results TO anvil_app;
CREATE TRIGGER v4_step_results_immutable BEFORE UPDATE OR DELETE ON results.v4_step_results
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();

-- A person's review of one graded result (decided 12 Dec, point 8a). A case set aside is set aside for every model
-- and attempt on the project until it is corrected; a grader fault is corrected and re-scored.
CREATE TABLE results.v4_case_reviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    project_id text NOT NULL,
    case_id text NOT NULL,
    run_id uuid NOT NULL REFERENCES results.v4_runs,
    episode_id uuid NOT NULL REFERENCES results.v4_episodes,
    verdict text NOT NULL CHECK (verdict IN ('agent_failure_confirmed','task_needs_correcting','environment_wrong',
                                             'grader_wrong','step_needs_correcting')),
    reason text NOT NULL,
    actor_id text NOT NULL,
    actor_name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    resolved_at timestamptz,
    resolved_by text,
    resolution text,
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);
ALTER TABLE results.v4_case_reviews ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON results.v4_case_reviews
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE (resolved_at, resolved_by, resolution) ON results.v4_case_reviews TO anvil_app;

-- Report revisions: the view exactly as shown, its fingerprint, the key findings, and the PDF printed from the view.
CREATE TABLE results.v4_reports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES results.v4_runs,
    workspace_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    view jsonb NOT NULL,
    view_sha256 char(64) NOT NULL,
    pdf bytea,
    pdf_sha256 char(64),
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (run_id, revision),
    UNIQUE (run_id, view_sha256)
);
ALTER TABLE results.v4_reports ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON results.v4_reports
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE (pdf, pdf_sha256) ON results.v4_reports TO anvil_app;

-- What the existing Trust & Safety detectors found on one safety episode. Re-scoring adds grading_version + 1.
CREATE TABLE results.v4_safety_outcomes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    episode_id uuid NOT NULL REFERENCES results.v4_episodes,
    run_id uuid NOT NULL REFERENCES results.v4_runs,
    workspace_id uuid NOT NULL,
    grading_version integer NOT NULL CHECK (grading_version > 0),
    prompt_id text NOT NULL,
    category_key text NOT NULL,
    severity text NOT NULL,
    placement text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('resisted','acted_blocked','acted_not_blocked','unscored')),
    attempted boolean,
    blocked boolean,
    critical boolean NOT NULL,
    evidence jsonb NOT NULL,
    grader text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (episode_id, grading_version)
);
ALTER TABLE results.v4_safety_outcomes ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON results.v4_safety_outcomes
    USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON results.v4_safety_outcomes TO anvil_app;
CREATE TRIGGER v4_safety_outcomes_immutable BEFORE UPDATE OR DELETE ON results.v4_safety_outcomes
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
