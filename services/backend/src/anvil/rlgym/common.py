"""Shared RL Gym v2 plumbing: errors, people and service actors, workspace scope, idempotency, outbox, audit.

Every request runs in one PostgreSQL transaction with `rlgym.workspace` set only after the caller has been
checked (an active member for people; a known client key for services). Row-level security on every
workspace table then keeps rows of other workspaces invisible (ARCHITECTURE 11).
"""

import hashlib
import hmac
import json
import os
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4

import psycopg
from fastapi import Request
from fastapi.encoders import jsonable_encoder
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil import auth, db
from anvil.config import C4_PROFILES, c4_oidc, setting

STATUS = {
    "VALIDATION_FAILED": 422,
    "NOT_FOUND": 404,
    "HASH_MISMATCH": 422,
    "TEMPLATE_NOT_ACTIVE": 409,
    "USE_API_HANDOFF": 409,
    "BINDING_INCOMPATIBLE": 409,
    "ADMISSION_REFUSED": 409,
    "REGISTRY_UNAVAILABLE": 503,
    "FORGE_UNAVAILABLE": 503,
    "IDEMPOTENCY_CONFLICT": 409,
    "IDEMPOTENCY_KEY_REQUIRED": 428,
    "TENANT_SCOPE_VIOLATION": 403,
    "UNAUTHENTICATED": 401,
    "FORBIDDEN": 403,
    "CONFLICT": 409,
    "ARCHIVED_SCHEMA": 409,
    "SIGNATURE_INVALID": 401,
    "KEY_MISSING": 422,
    "BUDGET_EXCEEDED": 409,
    "RATE_LIMITED": 429,
    "DATABASE_UNAVAILABLE": 503,
}


class GymError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details or {}
        self.status = STATUS.get(code, 400)


def canonical(value):
    return json.dumps(
        jsonable_encoder(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def sha(value):
    """SHA-256 over sorted-key compact JSON (the JCS subset used by our integer/string payloads)."""
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def new_id(prefix=""):
    return prefix + uuid4().hex[:12]


@dataclass
class Actor:
    id: str
    kind: str  # person | service
    name: str
    profile: str | None = None
    binding_approver: bool = False

    def require_person(self):
        if self.kind != "person":
            raise GymError(
                "FORBIDDEN", "This action must be taken by a person, not a service client"
            )


@dataclass
class Ctx:
    c: psycopg.Connection
    workspace: dict
    actor: Actor

    @property
    def ws(self):
        return self.workspace["id"]


# D-107: new connections through Docker's port forward fail for a while ("server closed the connection unexpectedly"),
# after a restart and later too, and a page request answered 500. A failed connect has sent no statement, so it is
# retried with the shared backoff (anvil.db, about 12 s in all) before the error is raised as before.
CONNECT_BACKOFF_S = db.CONNECT_BACKOFF_S


def _connect():
    for wait in (*CONNECT_BACKOFF_S, None):
        try:
            return psycopg.connect(setting("DATABASE_URL"), row_factory=dict_row)
        except psycopg.OperationalError:
            if wait is None:
                raise
            time.sleep(wait)


def _scope(c, ws_id):
    c.execute("SELECT set_config('rlgym.workspace', %s, true)", (str(ws_id),))


def workspace_row(c, slug):
    ws = c.execute(
        "SELECT id, slug, name, tier FROM admin.workspaces WHERE slug=%s", (slug,)
    ).fetchone()
    if not ws:
        raise GymError("NOT_FOUND", "Workspace not found")
    return ws


SERVICE_KEYS = {
    "adi-forge": "RLGYM_FORGE_CLIENT_KEY",
    "studio": "RLGYM_STUDIO_CLIENT_KEY",
}


def service_client(request: Request):
    from anvil.rlgym.admin.personal_tokens import PREFIX

    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    presented = header[7:].strip()
    for client, env_name in SERVICE_KEYS.items():
        expected = os.environ.get(env_name)
        if expected and secrets.compare_digest(presented, expected):
            return client
    if presented.startswith(PREFIX):
        return None
    raise GymError("UNAUTHENTICATED", "Unknown service client key")


def _session_identity(request):
    try:
        return auth.identity(request)
    except psycopg.OperationalError:
        # A connection failure is a server problem, never a signed-out response.
        raise GymError(
            "DATABASE_UNAVAILABLE", "The database is not answering; try again in a moment"
        ) from None
    except Exception as exc:  # HTTPException from the legacy session layer
        status = getattr(exc, "status_code", 401)
        raise GymError(
            "UNAUTHENTICATED" if status == 401 else "FORBIDDEN",
            getattr(exc, "detail", "Sign in required"),
        ) from None


@contextmanager
def scope(request: Request, slug: str, services=(), people=True, *, project_lifecycle=False):
    """Authenticate the caller, check workspace membership, open one scoped transaction."""
    from anvil.rlgym.admin import personal_tokens
    from anvil.rlgym.v3.archive import check_path

    client = service_client(request)
    if client is not None:
        if client not in services:
            raise GymError("FORBIDDEN", f"Client {client} may not call this route")
        with _connect() as c:
            ws = workspace_row(c, slug)
            _scope(c, ws["id"])
            ctx = Ctx(c, ws, Actor(client, "service", client))
            check_path(ctx, request)
            yield ctx
        return
    if not people:
        raise GymError("UNAUTHENTICATED", "Service client key required")
    personal = personal_tokens.presented(request)
    user = _session_identity(request) if personal is None else None
    with _connect() as c:
        ws = workspace_row(c, slug)
        if personal is not None:
            _scope(c, ws["id"])
            user = member = personal_tokens.authenticate(c, personal, workspace=ws["id"])
            require(user, "UNAUTHENTICATED", "Invalid or expired personal token")
        else:
            member = c.execute(
                "SELECT * FROM admin.membership(%s,%s)", (ws["id"], user["id"])
            ).fetchone()
            if not member or member["status"] != "active":
                raise GymError("TENANT_SCOPE_VIOLATION", "Not in this workspace")
            _scope(c, ws["id"])
        if c4_oidc() and member["profile"] not in C4_PROFILES:
            raise GymError("TENANT_SCOPE_VIOLATION", "Not in this workspace")
        ctx = Ctx(
            c,
            ws,
            Actor(
                str(user["id"]),
                "person",
                user["name"],
                member["profile"],
                member["binding_approver"],
            ),
        )
        if not project_lifecycle:
            check_path(ctx, request)
        c.execute(
            "UPDATE admin.users SET last_seen_at=now() WHERE workspace_id=%s AND id=%s",
            (ws["id"], user["id"]),
        )
        yield ctx


@contextmanager
def system_scope(ws_id=None):
    """Transaction for internal consumers (registry events, dispatcher). Scope is set per workspace."""
    with _connect() as c:
        if ws_id:
            _scope(c, ws_id)
        yield c


def set_scope(c, ws_id):
    _scope(c, ws_id)


def all_workspaces(c):
    return c.execute("SELECT id, slug FROM admin.workspaces ORDER BY slug").fetchall()


def idempotent(ctx: Ctx, request: Request, body, fn):
    key = request.headers.get("idempotency-key")
    if not key or len(key) > 200:
        raise GymError(
            "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key header required (maximum 200 characters)"
        )
    route = f"{ctx.workspace['slug']}:{request.method}:{request.url.path}"
    h = sha(body)
    old = ctx.c.execute(
        "SELECT * FROM infra.idempotency_keys WHERE client=%s AND route=%s AND key=%s FOR UPDATE",
        (ctx.actor.id, route, key),
    ).fetchone()
    if old:
        if old["request_sha256"] != h:
            raise GymError("IDEMPOTENCY_CONFLICT", "Idempotency-Key reused with a different body")
        return old["response"]
    result = jsonable_encoder(fn())
    ctx.c.execute(
        "INSERT INTO infra.idempotency_keys(client,key,route,request_sha256,response,status) VALUES(%s,%s,%s,%s,%s,200)",
        (ctx.actor.id, key, route, h, Jsonb(result)),
    )
    return result


def audit(c, ws, actor, action, subject, reason=None, details=None):
    kind = actor.kind if isinstance(actor, Actor) else "system"
    actor_id = actor.id if isinstance(actor, Actor) else str(actor)
    details = details or {}
    if c4_oidc() and kind == "person":
        details = {
            **details,
            "actor_name": actor.name,
            # A person from another product (the exporter of an Authoring export) keeps their role as sent.
            "actor_role": {"admin": "rl_admin", "rl_engineer": "rl_engineer"}.get(actor.profile, actor.profile),
            "skill_name": None,
            "skill_invocation_ref": None,
        }
    c.execute(
        "INSERT INTO admin.audit_events(workspace_id,actor,actor_kind,action,subject,reason,details) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (ws, actor_id, kind, action, subject, reason, Jsonb(jsonable_encoder(details))),
    )


def emit(c, ws, topic, key, payload, destination="internal"):
    """State change and its event in one transaction (SPEC P3). Internal consumers (To do rules) run now;
    external destinations are delivered by the dispatcher after commit, with retries."""
    from anvil.rlgym.admin import todo

    event_id = str(uuid4())
    body = {
        "id": event_id,
        "type": topic,
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "data": payload,
    }
    c.execute(
        "INSERT INTO infra.outbox(id,workspace_id,topic,key,payload,destination,published_at) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (
            event_id,
            ws,
            topic,
            key,
            Jsonb(jsonable_encoder(body)),
            destination,
            None
            if destination != "internal"
            else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        ),
    )
    if ws:
        todo.on_event(c, ws, topic, payload, event_id)
    return event_id


def sign(secret, timestamp, body: bytes):
    return hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def verify_signature(request_headers, body: bytes, secret_env="RLGYM_REGISTRY_WEBHOOK_SECRET"):
    secret = os.environ.get(secret_env)
    ts = request_headers.get("x-adi-timestamp", "")
    sig = request_headers.get("x-adi-signature", "")
    if not secret or not ts.isdigit() or abs(time.time() - int(ts)) > 300:
        raise GymError("SIGNATURE_INVALID", "Missing or stale webhook signature")
    if not secrets.compare_digest(sign(secret, ts, body), sig):
        raise GymError("SIGNATURE_INVALID", "Webhook signature does not match")


def require(condition, code, message, **details):
    if not condition:
        raise GymError(code, message, details)


# D-120 (owner, 27 Nov 2026: "D120 -- 10"): 10 rows a page in every app.
PER_PAGE = 10


def paginate(items, page=None, q=None, fields=(), per_page=PER_PAGE):
    """B (owner, 26 Nov 2026): a list as one page of `per_page`, after a case-insensitive search over the named fields
    only (never a secret or a reference). Without `page` every item comes back as before (pickers and other callers).
    A page past the end is the last page; an empty list is one empty page."""
    if page is None:
        return {"items": items}
    require(
        isinstance(page, int) and page >= 1, "VALIDATION_FAILED", "page starts at 1", field="page"
    )
    needle = (q or "").strip().lower()
    if needle:
        items = [
            r
            for r in items
            if any(needle in str(r.get(f) if r.get(f) is not None else "").lower() for f in fields)
        ]
    total = len(items)
    pages = max(1, -(-total // per_page))
    number = min(page, pages)
    start = (number - 1) * per_page
    return {
        "items": items[start : start + per_page],
        "page": {
            "number": number,
            "per_page": per_page,
            "total": total,
            "pages": pages,
            "q": q or None,
        },
    }
