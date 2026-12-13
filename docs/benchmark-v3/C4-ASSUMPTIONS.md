# C4 RL Gym source references

Baseline d580591a.

- services/backend/src/anvil/auth.py:26–49,81–193 handles existing OIDC login state, PKCE, session cookies and CSRF. The C4 login reuses a realm session without the older explicit login prompt.
- services/backend/src/anvil/config.py:12–16,59–77 and scripts/local.py:82–95 describe the older local and pilot issuer settings. C4 uses the B0.2 standalone port assignments and its own validated issuer.
- services/backend/migrations/001_core.sql:5–24,155 records identity and session tables and their privileges. services/backend/alembic/versions/104_gate9_certificates.py establishes migration sequence 104.
- services/backend/migrations/039_rlgym_foundation.sql:24–39,290–301 enforces workspace membership and supplies the append-only audit writer's table and server timestamp.
- services/backend/src/anvil/rlgym/common.py:162–210,261–266 resolves person and machine identities by route and workspace, and writes audit events.
- services/backend/src/anvil/rlgym/admin/users.py:211–255,268–428 and services/backend/src/anvil/rlgym/routes.py:986–1003 supply existing workspace membership operations. In C4 the Keycloak account is registered by the owner and a Gym Admin adds the workspace grant.
- apps/web/src/components/rlgym/RLGym.tsx:183–190 and apps/web/src/components/rlgym/api.ts:126–169 expose sign-out and the CSRF-protected mutation client.
- A-358 creates the signed logout callback exception. [Back-Channel Logout](https://openid.net/specs/openid-connect-backchannel-1_0-final.html#Validation) defines token validation.
