-- 26 Nov 2026: the key test stores the model ids its provider serves (names only, from the free model list the test
-- already calls), so a probe that fails on a model id can be checked against what the key can reach. Additive: one
-- nullable column and its timestamp; no row changes.
ALTER TABLE systems.provider_keys ADD COLUMN served_models jsonb;
ALTER TABLE systems.provider_keys ADD COLUMN served_models_at timestamptz;
