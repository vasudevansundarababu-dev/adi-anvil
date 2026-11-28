-- D-169 (owner, 28 Nov 2026): one tool-call limit per episode, from the activated template; and run-0249 marked
-- invalid for comparison. Additive only: one nullable column, one new append-only table and one note row; no
-- existing row is changed or removed, and no score, episode, approval or receipt is touched.

-- The template's execution limits ({tool_calls, wall_seconds?}) when its activation document states them. NULL for
-- every activation before 28 Nov: Studio's activation document did not carry them (RL Gym's stated default applies).
ALTER TABLE catalog.template_activations ADD COLUMN execution_limits jsonb;

-- Notes that mark a run invalid for comparison. Append-only: the app may read and add, never change or remove.
CREATE TABLE runs.run_validity_notes(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 workspace_id uuid NOT NULL,
 run_id text NOT NULL REFERENCES runs.runs(id),
 note text NOT NULL,
 cause text NOT NULL,
 created_by text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE INDEX run_validity_notes_run ON runs.run_validity_notes(workspace_id, run_id, created_at);
ALTER TABLE runs.run_validity_notes ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON runs.run_validity_notes USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON runs.run_validity_notes TO anvil_app;

-- Run-0249 (owner, cancelled 28 Nov): its live episodes were cut at 40 model turns before a final answer. Added only
-- if the run exists here (a fresh database has none).
INSERT INTO runs.run_validity_notes(workspace_id, run_id, note, cause, created_by)
SELECT workspace_id, id,
       'Invalid for comparison: cut at 40 turns, D-169. Live episodes stopped after 40 model turns (not the '
       || 'template''s limit) before a final answer; their scores are kept as recorded and never compared.',
       'D-169', 'owner (relayed 28 Nov 2026: "cancelled, go fix D-169")'
FROM runs.runs WHERE id = 'run-0249';
