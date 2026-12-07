-- E-022 §0 (UC2–UC4 rehearsal, 1 Dec 2026): one body may be published under several identities. Studio serves "an
-- environment released again unchanged" and "two datasets with the same content" as separate envelopes with one body
-- hash, and by hash it serves one of them. catalog.content_items keeps one envelope per body (hash) and scope, so the
-- RL Gym refused aml-uc2-test-env@3 ("pinned as v3 is v2 by its hash") although the owner had published v3 with that
-- very body. This table keeps each further identity's own envelope of a stored body, verified as every envelope is and
-- read from the owner by id and version (contracts-e022 §0.3), so a pin is always loaded, and sent at reset, as pinned.
-- Additive only: one new table. No existing row, run, episode, receipt or score is changed.

CREATE TABLE catalog.content_identities(
 sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
 workspace_id uuid,
 content_type text NOT NULL CHECK (content_type ~ '^[a-z][a-z0-9_]{0,63}$'),
 content_id text NOT NULL CHECK (length(content_id) BETWEEN 1 AND 200),
 version text NOT NULL CHECK (length(version) BETWEEN 1 AND 40),
 owner_app text NOT NULL CHECK (owner_app IN ('studio', 'authoring', 'rlgym')),
 body_schema text NOT NULL,
 envelope jsonb NOT NULL,
 fetched_by text NOT NULL,
 fetched_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE NULLS NOT DISTINCT (sha256, workspace_id, content_type, content_id, version));

CREATE INDEX content_identities_by_id ON catalog.content_identities(content_type, content_id, version);

CREATE TRIGGER content_identities_final BEFORE UPDATE OR DELETE ON catalog.content_identities
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();

ALTER TABLE catalog.content_identities ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_or_own ON catalog.content_identities
 USING (workspace_id IS NULL OR workspace_id = infra.current_workspace())
 WITH CHECK (workspace_id IS NULL OR workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON catalog.content_identities TO anvil_app;
