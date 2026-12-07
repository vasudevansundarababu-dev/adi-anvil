-- D-206 (owner, 30 Nov 2026, on the run-0256 report's question "Is a partial on a gate criterion meant to fail the whole
-- case?": "No, only a fail"): a gate criterion fails the case only on a "fail" verdict. Each scoring pass records the gate
-- rule it scored with, so a pass and its report always agree:
-- - NULL: a pass from before D-206, scored with a gate failing on any verdict but pass. Its stored scores and its
--   report stay exactly as they are; only a re-score (a new pass) applies the new rule.
-- - 'fail_only': D-206, the default for every pass created from now on.
-- Additive: one nullable column, added without a default so existing passes stay NULL, then given its default.
ALTER TABLE scoring.scoring_passes ADD COLUMN gate_rule text CHECK (gate_rule IS NULL OR gate_rule = 'fail_only');
ALTER TABLE scoring.scoring_passes ALTER COLUMN gate_rule SET DEFAULT 'fail_only';
