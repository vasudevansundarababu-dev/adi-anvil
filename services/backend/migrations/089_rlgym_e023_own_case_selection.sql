-- E-023 (owner, 2 Dec 2026: "a task is the job and the cases are the queue"): a suite data plan may run only some of
-- its tasks' own cases, for a pilot: the first N of each variation, or listed case ids.
-- Additive: one nullable column. It is NULL (every own case, as before) for every existing plan, so every saved suite
-- selects and hashes as before. The RL Gym checks the selection's shape (runs/sampling.py); the database keeps it an
-- object.
ALTER TABLE suites.data_plans ADD COLUMN own_cases jsonb
  CHECK (own_cases IS NULL OR jsonb_typeof(own_cases) = 'object');
