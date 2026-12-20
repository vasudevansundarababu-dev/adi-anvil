"""C4 fixtures run without a Keycloak instance, database, or application listener."""

import base64
import json
import time
from contextlib import contextmanager
from unittest.mock import Mock
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from authlib.jose import JsonWebKey, JsonWebToken
from fastapi import FastAPI
from fastapi.testclient import TestClient

from anvil import auth, config
from anvil.rlgym import common
from anvil.rlgym.admin import users

CLIENT = "rlgym-build"
ISSUER = config.C4_ISSUER
WEB = config.C4_ORIGIN
DB = "postgresql://fixture@127.0.0.1:55443/adi_gym_v3_build"


@pytest.fixture
def mode(monkeypatch):
    for name, value in {
        "RLGYM_C4_OIDC_ENABLED": "true",
        "ANVIL_ENV": "local",
        "WEB_ORIGIN": WEB,
        "OIDC_ISSUER": ISSUER,
        "OIDC_CLIENT_ID": CLIENT,
        "OIDC_CLIENT_SECRET": "fixture-client",
        "ANVIL_SESSION_KEY": "fixture-session-key-for-the-unit-tests",
        "DATABASE_URL": DB,
        "WORKER_DATABASE_URL": DB,
        "MIGRATION_DATABASE_URL": DB,
    }.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def provider(monkeypatch):
    key = JsonWebKey.generate_key("RSA", 2048, {"kid": "fixture"}, is_private=True)
    values = {}

    class FixtureHttp:
        def __init__(self, **kwargs):
            assert kwargs["follow_redirects"] is False
            assert kwargs["trust_env"] is False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def get(self, url):
            assert url == ISSUER + "/protocol/openid-connect/certs"
            return httpx.Response(
                200,
                json={"keys": [key.as_dict(is_private=False)]},
                request=httpx.Request("GET", url),
            )

        def post(self, url, data):
            assert url == ISSUER + "/protocol/openid-connect/token"
            assert data["client_id"] == CLIENT
            assert data["code_verifier"]
            return httpx.Response(
                200, json={"id_token": values["id_token"]}, request=httpx.Request("POST", url)
            )

    monkeypatch.setattr(auth.httpx, "Client", FixtureHttp)

    def signed(**fields):
        return (
            JsonWebToken(["RS256"])
            .encode(
                {"alg": "RS256", "kid": "fixture"},
                {
                    "iss": ISSUER,
                    "aud": CLIENT,
                    "iat": int(time.time()),
                    "sid": "realm-session",
                    **fields,
                },
                key,
            )
            .decode()
        )

    return signed, values


def fixture_app():
    app = FastAPI()
    app.include_router(auth.router)
    return TestClient(app)


def test_req_b04_c4_login_consumes_state_and_binds_existing_realm_session(
    mode, monkeypatch, provider
):
    connection = Mock()
    cache = {}

    def execute(sql, args):
        if "INSERT INTO anvil.oidc_login_attempts" in sql:
            state, nonce, verifier = args
            cache[state] = {"nonce_hash": nonce, "verifier_cipher": verifier}
        return Mock()

    def one(_connection, sql, args):
        if "UPDATE anvil.oidc_login_attempts" in sql:
            return cache.pop(args[0], None)
        if "SELECT id FROM anvil.users" in sql:
            assert args == (ISSUER, "person")
            return {"id": "fixture-person"}
        assert "FOR UPDATE" in sql
        return {"subject": None, "revoked_at": None}

    @contextmanager
    def transaction():
        yield connection

    connection.execute.side_effect = execute
    monkeypatch.setattr(auth, "transaction", transaction)
    monkeypatch.setattr(auth, "one", one)
    signed, values = provider
    with fixture_app() as client:
        start = client.get("/api/v1/auth/login", follow_redirects=False)
        query = parse_qs(urlsplit(start.headers["location"]).query)
        assert query["code_challenge_method"] == ["S256"]
        assert "prompt" not in query
        values["id_token"] = signed(
            sub="person", nonce=query["nonce"][0], exp=int(time.time()) + 60
        )
        path = "/api/v1/auth/callback"
        assert (
            client.get(
                path, params={"state": "wrong", "code": "fixture"}, follow_redirects=False
            ).status_code
            == 401
        )
        params = {"state": query["state"][0], "code": "fixture"}
        assert client.get(path, params=params, follow_redirects=False).status_code == 307
        inserts = [
            args
            for sql, args in (call.args for call in connection.execute.mock_calls)
            if "INSERT INTO anvil.sessions" in sql
        ]
        assert len(inserts) == 1
        assert inserts[0][1] == "fixture-person"
        assert inserts[0][3:] == (ISSUER, CLIENT, "realm-session")
        assert client.get(path, params=params, follow_redirects=False).status_code == 401

        monkeypatch.setattr(auth, "identity", Mock())
        response = client.post(auth.LOGOUT_PATH)
        assert response.status_code == 200
        query = parse_qs(urlsplit(response.json()["data"]["redirect"]).query)
        assert query == {
            "client_id": [CLIENT], "id_token_hint": [values["id_token"]],
            "post_logout_redirect_uri": [WEB + "/gym"],
        }
        assert any(
            "UPDATE anvil.sessions SET revoked_at=now() WHERE token_hash=%s" in call.args[0]
            for call in connection.execute.call_args_list
        )


def test_req_b04_c4_logout_applies_once_and_refuses_altered_or_unverified_body(
    mode, monkeypatch, provider
):
    receipts = {}
    connection = Mock()
    enter = Mock()

    @contextmanager
    def transaction():
        enter()
        yield connection

    def one(_connection, sql, args):
        if "INSERT INTO anvil.oidc_logout_receipts" in sql:
            if args[:3] in receipts:
                return None
            receipts[args[:3]] = args[3]
            return {"jti": args[2]}
        if "SELECT body_sha256" in sql:
            return {"body_sha256": receipts[args]}
        assert "FOR UPDATE" in sql
        return {"subject": "person", "revoked_at": None}

    monkeypatch.setattr(auth, "transaction", transaction)
    monkeypatch.setattr(auth, "one", one)
    signed, _ = provider
    fields = {"jti": "delivery", "sub": "person", "events": {auth.LOGOUT_EVENT: {}}}
    token = signed(**fields)

    def encode(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    unsigned = ".".join((encode({"alg": "none"}), encode(fields), ""))
    with fixture_app() as client:

        def send(value, suffix=""):
            return client.post(
                "/api/v1/auth/backchannel-logout",
                content=urlencode({"logout_token": value}) + suffix,
                headers={"content-type": "application/x-www-form-urlencoded"},
            )

        assert send(signed(**fields, nonce="invalid")).status_code == 401
        assert send(unsigned).status_code == 401
        enter.assert_not_called()
        assert send(token).status_code == 200
        assert send(token).status_code == 200
        assert send(token, "&scope=changed").status_code == 409
    revoked = [
        args
        for sql, args in (call.args for call in connection.execute.mock_calls)
        if "UPDATE anvil.sessions" in sql
    ]
    assert revoked == [(ISSUER, CLIENT, "realm-session")]


def test_req_a08_c4_rejects_outside_database_issuer_and_pilot_flags(mode, monkeypatch):
    assert config.environment() == "local"
    for option, value in (
        ("OIDC_ISSUER", ISSUER.replace("8280", "8180")),
        ("DATABASE_URL", DB.replace("55443", "49403")),
        ("RLGYM_PILOT_OIDC_ENABLED", "true"),
    ):
        with monkeypatch.context() as local:
            local.setenv(option, value)
            with pytest.raises(RuntimeError):
                config.environment()


def test_req_c4_live_provider_calls_allowed_other_pilot_flags_still_refused(mode, monkeypatch):
    """Owner, 20 Dec 2026: the build may make live model calls. The other three flags stay refused, and the isolated
    database is still required."""
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    assert config.environment() == "local"
    for flag in ("RLGYM_PILOT_OIDC_ENABLED", "RLGYM_SINGLE_OPERATOR_LIVE", "ANVIL_REAL_EMAIL_ENABLED"):
        with monkeypatch.context() as local:
            local.setenv(flag, "true")
            with pytest.raises(RuntimeError, match=f"{flag} must be false in the isolated C4 build"):
                config.environment()
    with monkeypatch.context() as local:
        local.setenv("DATABASE_URL", DB.replace("55443", "49403"))
        with pytest.raises(RuntimeError, match="isolated build database"):
            config.environment()
    with monkeypatch.context() as local:
        local.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "yes")
        with pytest.raises(RuntimeError, match="true or false"):
            config.environment()


def test_req_b05_c4_workspace_scope_excludes_viewer_and_does_not_use_service_for_people(
    mode, monkeypatch
):
    connection = Mock()
    result = connection.execute.return_value
    result.fetchone.side_effect = [
        {"id": "ws", "slug": "fixture"},
        {"profile": "viewer", "status": "active"},
    ]

    @contextmanager
    def connect():
        yield connection

    monkeypatch.setattr(common, "_connect", connect)
    monkeypatch.setattr(common, "_session_identity", lambda _: {"id": "person", "name": "Person"})
    request = Mock(headers={})
    with (
        pytest.raises(common.GymError, match="Not in this workspace"),
        common.scope(request, "fixture"),
    ):
        pytest.fail("Viewer must not receive workspace access")
    monkeypatch.setenv("RLGYM_FORGE_CLIENT_KEY", "fixture-key")
    with (
        pytest.raises(common.GymError, match="may not call"),
        common.scope(Mock(headers={"authorization": "Bearer fixture-key"}), "fixture"),
    ):
        pytest.fail("Machine transport must not act as a person")


def test_req_a05_c4_audit_takes_person_snapshot_and_empty_skill_fields(mode):
    connection = Mock()
    common.audit(
        connection,
        "workspace",
        common.Actor("person", "person", "Fixture Admin", "admin"),
        "suite.configured",
        "target",
        details={"actor_name": "client claim", "skill_name": "client claim"},
    )
    _, params = connection.execute.call_args.args
    assert params[:5] == ("workspace", "person", "person", "suite.configured", "target")
    assert params[-1].obj == {
        "actor_name": "Fixture Admin",
        "actor_role": "rl_admin",
        "skill_name": None,
        "skill_invocation_ref": None,
    }


def test_req_b05_c4_invitation_admits_only_an_existing_owner_registered_person(mode, monkeypatch):
    ctx = common.Ctx(
        Mock(), {"id": "ws"}, common.Actor("admin", "person", "Fixture Admin", "admin")
    )
    ctx.c.execute.return_value.fetchone.return_value = None
    keycloak_admin = Mock()
    monkeypatch.setattr(users, "_create_identity", keycloak_admin)
    body = {"username": "another", "email": "another@example.test", "name": "Another"}
    with pytest.raises(common.GymError, match="Unknown profile"):
        users.invite_user(ctx, {**body, "profile": "viewer"})
    with pytest.raises(common.GymError, match="registered build Keycloak account"):
        users.invite_user(ctx, {**body, "profile": "rl_engineer"})
    keycloak_admin.assert_not_called()
