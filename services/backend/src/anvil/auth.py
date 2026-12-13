import base64
import hashlib
import secrets
import time
from urllib.parse import parse_qsl, urlencode

import httpx
from authlib.jose import JsonWebToken
from authlib.jose.errors import JoseError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse

from anvil.config import CLOUD, c4_oidc, setting
from anvil.db import one, transaction

router = APIRouter(prefix="/api/v1")
LOGOUT_PATH = "/api/v1/auth/logout"
LOGOUT_HINT_COOKIE = "anvil_logout_hint"
LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def cipher():
    return Fernet(
        base64.urlsafe_b64encode(hashlib.sha256(setting("ANVIL_SESSION_KEY").encode()).digest())
    )


def identity(request: Request):
    token = request.cookies.get("anvil_session", "")
    oidc = (setting("OIDC_ISSUER"), setting("OIDC_CLIENT_ID")) if c4_oidc() else None
    with transaction() as c:
        user = one(
            c,
            """SELECT u.id,u.name,s.csrf_hash,s.issued_at FROM anvil.sessions s
                        JOIN anvil.users u ON u.id=s.user_id WHERE s.token_hash=%s
                        AND u.active AND s.revoked_at IS NULL AND s.expires_at>now()
                        AND s.last_seen_at>now()-interval '30 minutes'
                        AND (s.oidc_issuer,s.oidc_client_id) IS NOT DISTINCT FROM (%s::text,%s::text)""",
            (hashed(token), *(oidc or (None, None))),
        )
        if not user:
            raise HTTPException(401, "Sign in required")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            if request.headers.get("origin") != setting("WEB_ORIGIN") or not secrets.compare_digest(
                hashed(request.headers.get("x-csrf-token", "")), user["csrf_hash"]
            ):
                raise HTTPException(403, "CSRF validation failed")
        c.execute(
            "UPDATE anvil.sessions SET last_seen_at=now() WHERE token_hash=%s", (hashed(token),)
        )
    return user


def project_roles(c, project, user):
    rows = c.execute(
        "SELECT role FROM anvil.memberships WHERE project_id=%s AND user_id=%s AND active",
        (project, user),
    ).fetchall()
    if not rows:
        raise HTTPException(404, "Project not found")
    return {r["role"] for r in rows}


def require(roles, *allowed):
    # Legacy resource APIs still name old permission categories. They are not active
    # membership roles and are never returned by /me or accepted for invitations.
    admin_actions = {"admin", "product-owner", "sales"}
    engineering_actions = {
        "rl-engineer",
        "researcher",
        "data-engineer",
        "advisor",
        "reviewer",
        "adjudicator",
    }
    requested = set(allowed)
    permitted = (
        "admin" in roles and bool(requested.intersection(admin_actions | engineering_actions))
    ) or ("rl-engineer" in roles and bool(requested.intersection(engineering_actions)))
    if not permitted:
        raise HTTPException(403, "Role does not permit this action")


@router.get("/auth/login")
def login():
    state, nonce, verifier = [secrets.token_urlsafe(32) for _ in range(3)]
    with transaction() as c:
        c.execute(
            "INSERT INTO anvil.oidc_login_attempts(state_hash,nonce_hash,verifier_cipher) VALUES(%s,%s,%s)",
            (hashed(state), hashed(nonce), cipher().encrypt(verifier.encode()).decode()),
        )
    params = {
        "client_id": setting("OIDC_CLIENT_ID"),
        "response_type": "code",
        "scope": "openid profile",
        "redirect_uri": setting("WEB_ORIGIN") + "/api/v1/auth/callback",
        "state": state,
        "nonce": nonce,
        "code_challenge_method": "S256",
        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode(),
    }
    if not c4_oidc():
        params["prompt"] = "login"
    response = RedirectResponse(
        setting("OIDC_ISSUER") + "/protocol/openid-connect/auth?" + urlencode(params)
    )
    response.set_cookie(
        "anvil_login",
        state,
        httponly=True,
        secure=CLOUD,
        samesite="lax",
        max_age=300,
        path="/api/v1/auth",
    )
    return response


@router.get("/auth/callback")
def callback(request: Request, state: str = "", code: str = ""):
    if not state or not secrets.compare_digest(state, request.cookies.get("anvil_login", "")):
        raise HTTPException(401, "Invalid login state")
    with transaction() as c:
        attempt = one(
            c,
            """UPDATE anvil.oidc_login_attempts SET consumed_at=now()
                         WHERE state_hash=%s AND consumed_at IS NULL AND expires_at>now() RETURNING *""",
            (hashed(state),),
        )
    if not attempt:
        raise HTTPException(401, "Expired or reused login")
    try:
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
            token = client.post(
                setting("OIDC_ISSUER") + "/protocol/openid-connect/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": setting("OIDC_CLIENT_ID"),
                    "client_secret": setting("OIDC_CLIENT_SECRET"),
                    "redirect_uri": setting("WEB_ORIGIN") + "/api/v1/auth/callback",
                    "code_verifier": cipher().decrypt(attempt["verifier_cipher"].encode()).decode(),
                },
            )
            token.raise_for_status()
            jwks = client.get(setting("OIDC_ISSUER") + "/protocol/openid-connect/certs")
            jwks.raise_for_status()
            id_token = token.json()["id_token"]
            claims = JsonWebToken(["RS256"]).decode(
                id_token,
                jwks.json(),
                claims_options={
                    "iss": {"essential": True, "value": setting("OIDC_ISSUER")},
                    "aud": {"essential": True, "value": setting("OIDC_CLIENT_ID")},
                    "exp": {"essential": True},
                    "sub": {"essential": True},
                    "nonce": {"essential": True},
                },
            )
            claims.validate(leeway=5)
            if not secrets.compare_digest(hashed(claims["nonce"]), attempt["nonce_hash"]):
                raise ValueError("nonce")
            if c4_oidc() and (
                claims["aud"] != setting("OIDC_CLIENT_ID")
                or claims.get("azp", claims["aud"]) != claims["aud"]
                or "events" in claims
                or not isinstance(claims.get("iat"), int)
                or not valid_id(claims.get("sid"))
                or not valid_id(claims["sub"])
            ):
                raise ValueError("C4 identity")
    except Exception:
        raise HTTPException(401, "OIDC verification failed") from None
    session, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    with transaction() as c:
        user = one(
            c,
            "SELECT id FROM anvil.users WHERE issuer=%s AND subject=%s AND active",
            (claims["iss"], claims["sub"]),
        )
        if not user:
            raise HTTPException(403, "Invitation required")
        if c4_oidc():
            oidc = (claims["iss"], setting("OIDC_CLIENT_ID"), claims["sid"])
            row = lock_realm_session(c, oidc)
            if row["revoked_at"] is not None or row["subject"] not in (None, claims["sub"]):
                raise HTTPException(401, "Keycloak session ended")
            c.execute(
                "UPDATE anvil.oidc_realm_sessions SET subject=%s WHERE (issuer,client_id,sid)=(%s,%s,%s)",
                (claims["sub"], *oidc),
            )
            c.execute(
                """INSERT INTO anvil.sessions(token_hash,user_id,csrf_hash,oidc_issuer,oidc_client_id,oidc_sid)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (hashed(session), user["id"], hashed(csrf), *oidc),
            )
        else:
            c.execute(
                "INSERT INTO anvil.sessions(token_hash,user_id,csrf_hash) VALUES(%s,%s,%s)",
                (hashed(session), user["id"], hashed(csrf)),
            )
    response = RedirectResponse("/")
    response.delete_cookie("anvil_login", path="/api/v1/auth", secure=CLOUD)
    response.set_cookie(
        "anvil_session", session, httponly=True, secure=CLOUD, samesite="lax", max_age=28800
    )
    response.set_cookie(
        "anvil_csrf", csrf, httponly=False, secure=CLOUD, samesite="lax", max_age=28800
    )
    if c4_oidc():
        response.set_cookie(
            LOGOUT_HINT_COOKIE,
            cipher().encrypt(f"{hashed(session)}:{id_token}".encode()).decode(),
            path=LOGOUT_PATH,
            httponly=True,
            secure=CLOUD,
            samesite="lax",
            max_age=28800,
        )
    return response


@router.post("/auth/logout")
def logout(request: Request):
    identity(request)
    session_hash = hashed(request.cookies.get("anvil_session", ""))
    with transaction() as c:
        c.execute(
            "UPDATE anvil.sessions SET revoked_at=now() WHERE token_hash=%s",
            (session_hash,),
        )
    result = {"signed_out": True}
    if c4_oidc():
        params = {
            "client_id": setting("OIDC_CLIENT_ID"),
            "post_logout_redirect_uri": setting("WEB_ORIGIN") + "/gym",
        }
        sealed_hint = request.cookies.get(LOGOUT_HINT_COOKIE)
        if sealed_hint:
            try:
                bound_hash, _, hint = cipher().decrypt(sealed_hint, ttl=28800).decode().partition(":")
                if secrets.compare_digest(bound_hash, session_hash) and hint:
                    params["id_token_hint"] = hint
            except InvalidToken:
                pass
        result["redirect"] = (
            setting("OIDC_ISSUER") + "/protocol/openid-connect/logout?" + urlencode(params)
        )
    response = JSONResponse({"data": result})
    response.delete_cookie("anvil_session", secure=CLOUD)
    response.delete_cookie("anvil_csrf", secure=CLOUD)
    if c4_oidc():
        response.headers["Cache-Control"] = "no-store"
        response.delete_cookie(LOGOUT_HINT_COOKIE, path=LOGOUT_PATH, httponly=True, secure=CLOUD)
    return response


def valid_id(value):
    return isinstance(value, str) and 0 < len(value) <= 255


def lock_realm_session(c, key):
    c.execute(
        "INSERT INTO anvil.oidc_realm_sessions(issuer,client_id,sid) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
        key,
    )
    return one(
        c,
        "SELECT subject,revoked_at FROM anvil.oidc_realm_sessions WHERE (issuer,client_id,sid)=(%s,%s,%s) FOR UPDATE",
        key,
    )


def verify_logout(token, issuer, client_id):
    with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as client:
        response = client.get(issuer + "/protocol/openid-connect/certs")
        response.raise_for_status()
        jwks = response.json()
    claims = JsonWebToken(["RS256"]).decode(
        token,
        jwks,
        claims_options={
            "iss": {"essential": True, "value": issuer},
            "aud": {"essential": True, "value": client_id},
            "iat": {"essential": True},
        },
    )
    claims.validate(leeway=5)
    now = int(time.time())
    events = claims.get("events")
    if (
        type(claims["iat"]) is not int
        or not now - 300 <= claims["iat"] <= now + 5
        or not isinstance(events, dict)
        or not isinstance(events.get(LOGOUT_EVENT), dict)
        or "nonce" in claims
        or not valid_id(claims.get("sid"))
        or not valid_id(claims.get("jti"))
        or ("sub" in claims and not valid_id(claims["sub"]))
    ):
        raise ValueError("Invalid logout claims")
    return claims


def consume_logout(body: bytes):
    issuer, client_id = setting("OIDC_ISSUER"), setting("OIDC_CLIENT_ID")
    try:
        fields = parse_qsl(body.decode("utf-8"), strict_parsing=True, max_num_fields=8)
        tokens = [value for name, value in fields if name == "logout_token"]
        if len(tokens) != 1 or not tokens[0]:
            raise ValueError("Expected one logout token")
        claims = verify_logout(tokens[0], issuer, client_id)
    except (ValueError, httpx.HTTPError, JoseError):
        raise HTTPException(401, "OIDC logout verification failed") from None
    receipt = issuer, client_id, claims["jti"]
    key = issuer, client_id, claims["sid"]
    digest = hashlib.sha256(body).hexdigest()
    with transaction() as c:
        inserted = one(
            c,
            """INSERT INTO anvil.oidc_logout_receipts(issuer,client_id,jti,body_sha256)
               VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING jti""",
            (*receipt, digest),
        )
        if not inserted:
            previous = one(
                c,
                "SELECT body_sha256 FROM anvil.oidc_logout_receipts WHERE (issuer,client_id,jti)=(%s,%s,%s)",
                receipt,
            )
            if not secrets.compare_digest(previous["body_sha256"], digest):
                raise HTTPException(409, "Logout delivery body changed")
            return
        row = lock_realm_session(c, key)
        if row["subject"] is not None and claims.get("sub", row["subject"]) != row["subject"]:
            raise HTTPException(401, "Keycloak logout subject did not match")
        c.execute(
            "UPDATE anvil.oidc_realm_sessions SET revoked_at=COALESCE(revoked_at,now()) WHERE (issuer,client_id,sid)=(%s,%s,%s)",
            key,
        )
        c.execute(
            """UPDATE anvil.sessions SET revoked_at=now()
               WHERE (oidc_issuer,oidc_client_id,oidc_sid)=(%s,%s,%s) AND revoked_at IS NULL""",
            key,
        )


@router.post("/auth/backchannel-logout")
async def backchannel_logout(request: Request):
    if not c4_oidc():
        raise HTTPException(404, "Not found")
    if (
        request.headers.get("content-type", "").split(";", 1)[0]
        != "application/x-www-form-urlencoded"
    ):
        raise HTTPException(415, "Expected a form-encoded logout token")
    body = await request.body()
    if len(body) > 16 * 1024:
        raise HTTPException(413, "Logout request too large")
    await run_in_threadpool(consume_logout, body)
    return JSONResponse({})


@router.get("/me")
def me(request: Request):
    from anvil.workspace_access import project_access

    user = identity(request)
    with transaction(user=user["id"]) as c:
        projects = c.execute(
            """SELECT p.id,p.name,array_agg(m.role) roles FROM anvil.projects p
                             JOIN anvil.memberships m ON m.project_id=p.id
                             WHERE m.user_id=%s AND m.active GROUP BY p.id,p.name ORDER BY p.name""",
            (user["id"],),
        ).fetchall()
        for project in projects:
            c.execute("SELECT set_config('anvil.project',%s,true)", (str(project["id"]),))
            project["workspace_access"] = project_access(
                c, project["id"], user["id"], project["roles"]
            )
    return {"data": {"id": user["id"], "name": user["name"], "projects": projects}}
