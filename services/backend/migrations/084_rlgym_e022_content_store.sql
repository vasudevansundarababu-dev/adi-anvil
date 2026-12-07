-- E-022 §5 / contracts-e022 §0 and §11 (owner approved E-021 and E-022, 30 Nov 2026): a content-addressed, append-only
-- store for versioned content the RL Gym fetched by hash and verified (RFC 8785 JCS), so admission can refuse missing or
-- mismatched content before a run starts and every episode's reset sends exactly the pinned bodies.
-- Additive only: one new table. No existing row, run, episode, receipt or score is changed.
--
-- workspace_id NULL: content shared by every workspace (Studio's environment specs and dataset cases, like
-- catalog.environment_versions). Not NULL: a workspace's own content (Authoring's, when sent as envelopes).
-- A stored envelope is final: it is never changed or deleted (the same guard as references and receipts).

CREATE TABLE catalog.content_items(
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
 UNIQUE NULLS NOT DISTINCT (sha256, workspace_id));

CREATE INDEX content_items_by_id ON catalog.content_items(content_type, content_id, version);

CREATE TRIGGER content_items_final BEFORE UPDATE OR DELETE ON catalog.content_items
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();

ALTER TABLE catalog.content_items ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_or_own ON catalog.content_items
 USING (workspace_id IS NULL OR workspace_id = infra.current_workspace())
 WITH CHECK (workspace_id IS NULL OR workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON catalog.content_items TO anvil_app;
