-- One kept library grading per episode, pinned eval plan, fact map and grading version (review fix, 20 Dec): opening
-- the case page, or two runs of the grader at once, never writes a second row. A later grading version (a re-score,
-- or a judged part completed) is its own row.
ALTER TABLE catalog.zen_gradings ADD COLUMN grading_version integer NOT NULL DEFAULT 1;
CREATE UNIQUE INDEX zen_gradings_once ON catalog.zen_gradings
  (workspace_id, episode_ref, plan_id, fact_map_id, grading_version) WHERE episode_ref IS NOT NULL;
