ALTER TABLE anvil.sessions ADD COLUMN oidc_issuer text;
ALTER TABLE anvil.sessions ADD COLUMN oidc_client_id text;
ALTER TABLE anvil.sessions ADD COLUMN oidc_sid text;
CREATE INDEX ON anvil.sessions (oidc_issuer, oidc_client_id, oidc_sid);

ALTER TABLE anvil.users ADD COLUMN oidc_username text;
ALTER TABLE anvil.users ADD COLUMN oidc_email text;
CREATE UNIQUE INDEX ON anvil.users (issuer, oidc_username) WHERE oidc_username IS NOT NULL;

CREATE TABLE anvil.oidc_realm_sessions (
 issuer text NOT NULL,
 client_id text NOT NULL,
 sid text NOT NULL,
 subject text,
 revoked_at timestamptz,
 PRIMARY KEY (issuer, client_id, sid)
);

CREATE TABLE anvil.oidc_logout_receipts (
 issuer text NOT NULL,
 client_id text NOT NULL,
 jti text NOT NULL,
 body_sha256 text NOT NULL,
 PRIMARY KEY (issuer, client_id, jti)
);

GRANT SELECT, INSERT, UPDATE ON anvil.oidc_realm_sessions TO anvil_app;
GRANT SELECT, INSERT ON anvil.oidc_logout_receipts TO anvil_app;
