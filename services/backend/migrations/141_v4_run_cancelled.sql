ALTER TABLE results.v4_runs DROP CONSTRAINT v4_runs_state_check;
ALTER TABLE results.v4_runs ADD CONSTRAINT v4_runs_state_check
    CHECK (state IN ('queued','running','graded','failed','cancelled'));

-- Earlier cancellations were represented by a failed run with this progress stage.
UPDATE results.v4_runs SET state = 'cancelled'
WHERE state = 'failed' AND progress->>'stage' = 'Cancelled';
