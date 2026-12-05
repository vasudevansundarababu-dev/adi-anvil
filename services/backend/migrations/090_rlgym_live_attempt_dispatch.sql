-- A live attempt may have reached the provider after this marker is committed.
ALTER TABLE runs.episode_attempts ADD COLUMN dispatch_started_at timestamptz;
-- Keep dispatched spend reserved past expiry until the attempt settles or recovery conservatively accounts for it.
ALTER TABLE systems.live_reservations ADD COLUMN attempt_try int;
