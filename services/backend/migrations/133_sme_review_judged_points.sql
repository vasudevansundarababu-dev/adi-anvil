-- Judge disagreements on the bank library's judged points go to the project's SME reviewer through the existing SME
-- review batch (owner via the coordinator, 20 Dec; item shape agreed with Authoring). A batch may now be for a V4
-- suite run, and an item may be one judged point of one V4 episode, decided "met" or "not_met". Existing V3 batches
-- and items are unchanged.
ALTER TABLE results.sme_review_batches ALTER COLUMN run_id DROP NOT NULL;
ALTER TABLE results.sme_review_batches ADD COLUMN v4_run_id uuid REFERENCES results.v4_runs;
ALTER TABLE results.sme_review_batches ADD CONSTRAINT sme_review_batches_one_run
  CHECK ((run_id IS NULL) <> (v4_run_id IS NULL));

ALTER TABLE results.sme_review_items ALTER COLUMN episode_id DROP NOT NULL;
ALTER TABLE results.sme_review_items ADD COLUMN v4_episode_id uuid REFERENCES results.v4_episodes;
ALTER TABLE results.sme_review_items ADD COLUMN kind text NOT NULL DEFAULT 'episode'
  CHECK (kind IN ('episode', 'judged_point'));
ALTER TABLE results.sme_review_items ADD COLUMN judged_point jsonb;
ALTER TABLE results.sme_review_items ADD CONSTRAINT sme_review_items_kind_shape
  CHECK ((kind = 'judged_point') = (v4_episode_id IS NOT NULL AND judged_point IS NOT NULL AND episode_id IS NULL)
         AND (kind = 'episode') = (episode_id IS NOT NULL));
ALTER TABLE results.sme_review_items DROP CONSTRAINT sme_review_items_decision_check;
ALTER TABLE results.sme_review_items ADD CONSTRAINT sme_review_items_decision_check
  CHECK (decision IS NULL OR (kind = 'episode' AND decision IN
           ('agent_failure','task_correction','rubric_correction','grader_wrong','environment_wrong'))
         OR (kind = 'judged_point' AND decision IN ('met','not_met')));
