"""Workspace Admin tokens with one-time disclosure and a revocable hash record."""

import secrets
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder

from anvil.auth import hashed
from anvil.rlgym.common import audit, idempotent, require

PREFIX = "rlgym_pat_"
PUBLIC = "id,name,issued_at,expires_at,revoked_at"


def presented(request):
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    return token if token.startswith(PREFIX) else None


def authenticate(c, token, *, workspace=None):
    member = c.execute("SELECT * FROM admin.personal_api_identity(%s)", (hashed(token),)).fetchone()
    if member and (workspace is None or member["workspace_id"] == workspace):
        return member
    return None


def _admin(ctx):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "A workspace Admin is required")


def list_tokens(ctx):
    _admin(ctx)
    rows = ctx.c.execute(
        f"""SELECT {PUBLIC} FROM admin.personal_api_tokens
             WHERE workspace_id=%s AND owner_id=%s ORDER BY issued_at DESC, id DESC""",
        (ctx.ws, ctx.actor.id),
    ).fetchall()
    return jsonable_encoder(rows)


def _mutate(ctx, request, body, fn):
    key = request.headers.get("idempotency-key")
    if key and len(key) <= 200:
        ctx.c.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"personal-api-token:{ctx.ws}:{ctx.actor.id}:{request.url.path}:{key}",),
        )
    return idempotent(ctx, request, body, fn)


def issue(ctx, request, body):
    _admin(ctx)
    label = body.get("name")
    expiry = body.get("expires_at")
    require(
        isinstance(label, str) and 0 < len(label.strip()) <= 100,
        "VALIDATION_FAILED",
        "Enter a token name",
    )
    require(isinstance(expiry, str), "VALIDATION_FAILED", "A token expiry is required")
    try:
        expires_at = datetime.fromisoformat(expiry)
    except ValueError:
        expires_at = datetime.min
    token = None

    def store():
        nonlocal token
        require(
            expires_at.tzinfo is not None and expires_at > datetime.now(UTC),
            "VALIDATION_FAILED",
            "The token expiry must include a time zone and be in the future",
        )
        token = PREFIX + secrets.token_urlsafe(32)
        token_id = uuid4()
        row = ctx.c.execute(
            f"""INSERT INTO admin.personal_api_tokens(workspace_id,id,owner_id,name,token_sha256,expires_at)
                 VALUES(%s,%s,%s,%s,%s,%s) RETURNING {PUBLIC}""",
            (ctx.ws, token_id, ctx.actor.id, label.strip(), hashed(token), expires_at),
        ).fetchone()
        audit(ctx.c, ctx.ws, ctx.actor, "personal_api_token.issued", str(token_id))
        return row

    metadata = _mutate(ctx, request, body, store)
    return {**metadata, **({"token": token} if token else {})}


def revoke(ctx, request, body, token_id: UUID):
    _admin(ctx)
    return _mutate(ctx, request, body, lambda: _revoke(ctx, token_id))


def _revoke(ctx, token_id):
    condition = "workspace_id=%s AND owner_id=%s AND id=%s"
    params = (ctx.ws, ctx.actor.id, token_id)
    row = ctx.c.execute(
        f"""UPDATE admin.personal_api_tokens SET revoked_at=now()
            WHERE {condition} AND revoked_at IS NULL RETURNING {PUBLIC}""",
        params,
    ).fetchone()
    if row:
        audit(ctx.c, ctx.ws, ctx.actor, "personal_api_token.revoked", str(token_id))
        return row
    row = ctx.c.execute(
        f"SELECT {PUBLIC} FROM admin.personal_api_tokens WHERE {condition}", params
    ).fetchone()
    require(row, "NOT_FOUND", "Personal token not found")
    return row
