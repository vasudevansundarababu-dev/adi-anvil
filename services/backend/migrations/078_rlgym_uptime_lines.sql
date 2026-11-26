-- Hourly endpoints (26 Nov 2026): the meter is never below HF's bill. A scale-to-zero wake and the idle tail after a
-- run's last call are uptime, metered at the approval's hourly price and charged to the run on their own lines:
-- use 'uptime' (beside agent, judge, generator, probe, key_test) and status 'estimate' for the idle tail (beside ok,
-- error, ambiguous, refused). Additive: both CHECKs only widen; no row changes.
ALTER TABLE systems.live_calls DROP CONSTRAINT live_calls_use_check,
  ADD CONSTRAINT live_calls_use_check CHECK (use = ANY (ARRAY['agent','judge','generator','probe','key_test','uptime']));
ALTER TABLE systems.live_calls DROP CONSTRAINT live_calls_status_check,
  ADD CONSTRAINT live_calls_status_check CHECK (status = ANY (ARRAY['ok','error','ambiguous','refused','estimate']));
