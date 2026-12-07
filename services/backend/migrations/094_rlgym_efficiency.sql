ALTER TABLE systems.live_calls
  ADD COLUMN report_usage jsonb,
  ADD COLUMN episode_try integer CHECK (episode_try > 0);
