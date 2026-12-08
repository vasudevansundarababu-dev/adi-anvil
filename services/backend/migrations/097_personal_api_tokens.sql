CREATE TABLE admin.personal_api_tokens (
 workspace_id uuid NOT NULL,
 id uuid NOT NULL,
 owner_id uuid NOT NULL,
 name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
 token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[a-f0-9]{64}$'),
 issued_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL,
 revoked_at timestamptz,
 PRIMARY KEY (workspace_id, id),
 FOREIGN KEY (workspace_id, owner_id) REFERENCES admin.users(workspace_id, id),
 CHECK (issued_at < expires_at AND (revoked_at IS NULL OR issued_at <= revoked_at))
);
CREATE INDEX ON admin.personal_api_tokens (workspace_id, owner_id, issued_at DESC);
CREATE FUNCTION admin.personal_token_revoke_once() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL THEN
  RAISE EXCEPTION 'personal API token can only be revoked once';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER personal_token_revoke_once BEFORE UPDATE ON admin.personal_api_tokens
 FOR EACH ROW EXECUTE FUNCTION admin.personal_token_revoke_once();
CREATE TRIGGER personal_token_no_delete BEFORE DELETE ON admin.personal_api_tokens
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
ALTER TABLE admin.personal_api_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON admin.personal_api_tokens
 USING (workspace_id=infra.current_workspace()) WITH CHECK (workspace_id=infra.current_workspace());
GRANT SELECT, INSERT, UPDATE (revoked_at) ON admin.personal_api_tokens TO anvil_app;

CREATE FUNCTION admin.personal_api_identity(digest text)
 RETURNS TABLE(id uuid, name text, profile text, binding_approver boolean,
               workspace_id uuid, workspace_slug text, workspace_name text)
 LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
 SELECT member.id,member.name,member.profile,member.binding_approver,
        workspace.id,workspace.slug,workspace.name
 FROM admin.personal_api_tokens p
 JOIN admin.users member ON member.workspace_id=p.workspace_id AND member.id=p.owner_id
 JOIN anvil.users person ON person.id=member.id AND person.active
 JOIN admin.workspaces workspace ON workspace.id=p.workspace_id
 WHERE p.token_sha256=digest AND p.revoked_at IS NULL AND p.expires_at>now()
   AND member.status='active' AND member.profile='admin'
$$;
REVOKE ALL ON FUNCTION admin.personal_api_identity(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION admin.personal_api_identity(text) TO anvil_app;
