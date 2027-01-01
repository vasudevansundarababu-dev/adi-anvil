ALTER TABLE catalog.judge_labels
  ADD COLUMN revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
  DROP CONSTRAINT judge_labels_pkey,
  ADD PRIMARY KEY (batch_id, item_id, labeller_id, revision);

ALTER TABLE catalog.judge_batches
  ADD COLUMN approval_reported_at timestamptz,
  DROP CONSTRAINT judge_batches_state_check,
  ADD CHECK (state IN ('pending', 'delivered', 'refused', 'withdrawn'));
GRANT UPDATE (approval_reported_at) ON catalog.judge_batches TO anvil_app;
UPDATE catalog.judge_batches
  SET state = 'refused'
  WHERE state = 'pending' AND kind = 'cross_check'
    AND last_error LIKE 'Authoring answered 409:%No other author is on this project%';

ALTER TABLE catalog.judge_approvals
  ADD COLUMN revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
  DROP CONSTRAINT judge_approvals_pkey,
  ADD PRIMARY KEY (judge_version_id, revision);
