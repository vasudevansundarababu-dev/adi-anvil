from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient

from anvil.api import app
from anvil.auth import hashed
from anvil.config import setting


def test_req_i6_personal_tokens_are_one_time_scoped_expiring_and_revocable():
    ws, other_ws, org, owner, viewer = (uuid4() for _ in range(5))
    slug, other_slug = "pat-" + ws.hex, "pat-" + other_ws.hex
    admin_cookie, viewer_cookie, csrf = (uuid4().hex for _ in range(3))
    with psycopg.connect(setting("MIGRATION_DATABASE_URL")) as db:
        db.execute("INSERT INTO anvil.organizations(id,name) VALUES(%s,'Token fixture')", (org,))
        for user, profile, session in [
            (owner, "admin", admin_cookie),
            (viewer, "viewer", viewer_cookie),
        ]:
            db.execute(
                "INSERT INTO anvil.users(id,org_id,issuer,subject,name) VALUES(%s,%s,'fixture',%s,%s)",
                (user, org, str(user), f"Fixture {profile}"),
            )
            db.execute(
                "INSERT INTO anvil.sessions(token_hash,user_id,csrf_hash) VALUES(%s,%s,%s)",
                (hashed(session), user, hashed(csrf)),
            )
        for workspace, url in [(ws, slug), (other_ws, other_slug)]:
            db.execute(
                "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'Fixture','dev')",
                (workspace, url),
            )
            for user, profile in [(owner, "admin"), (viewer, "viewer")]:
                db.execute(
                    "INSERT INTO admin.users(workspace_id,id,email,name,profile,status) VALUES(%s,%s,%s,%s,%s,'active')",
                    (workspace, user, f"{user}@example.invalid", f"Fixture {profile}", profile),
                )

    path = f"/api/v1/workspaces/{slug}/personal-api-tokens"
    other = f"/api/v1/workspaces/{other_slug}/personal-api-tokens"
    headers = {"Origin": setting("WEB_ORIGIN"), "X-CSRF-Token": csrf, "Idempotency-Key": "issue"}
    body = {
        "name": "Fixture automation",
        "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    }
    viewer_client, browser, script = (TestClient(app) for _ in range(3))
    viewer_client.cookies.set("anvil_session", viewer_cookie)
    browser.cookies.set("anvil_session", admin_cookie)
    assert viewer_client.post(path, headers=headers, json=body).status_code == 403
    assert browser.post(path, headers={"Idempotency-Key": "issue"}, json=body).status_code == 403
    assert browser.post(path, headers=headers, json={"name": "No expiry"}).status_code == 422
    created = browser.post(path, headers=headers, json=body)
    assert created.status_code == 201 and created.headers["cache-control"] == "no-store"
    result = created.json()["data"]
    token = result.pop("token")
    assert token.startswith("rlgym_pat_")
    repeated = browser.post(path, headers=headers, json=body)
    assert repeated.json()["data"] == result
    assert browser.post(path, headers=headers, json={**body, "name": "Mismatch"}).status_code == 409
    assert browser.get(path).json()["data"] == [result]
    with psycopg.connect(setting("MIGRATION_DATABASE_URL")) as db:
        assert db.execute(
            "SELECT token_sha256 FROM admin.personal_api_tokens WHERE id=%s", (result["id"],)
        ).fetchone() == (hashed(token),)
        assert db.execute(
            "SELECT response FROM infra.idempotency_keys WHERE client=%s AND key='issue'",
            (str(owner),),
        ).fetchone() == (result,)

    script.headers.update({"Authorization": f"Bearer {token}", "Idempotency-Key": "revoke"})
    identity = script.get("/api/v1/rlgym/me").json()["data"]
    assert identity["id"] == str(owner)
    assert [workspace["slug"] for workspace in identity["workspaces"]] == [slug]
    assert script.get(path).json()["data"] == [result]
    assert script.get(other).status_code == 401
    assert script.get(f"/api/v1/workspaces/{slug}/systems").status_code == 200
    expired = "rlgym_pat_" + uuid4().hex
    with psycopg.connect(setting("MIGRATION_DATABASE_URL")) as db:
        db.execute(
            """INSERT INTO admin.personal_api_tokens(workspace_id,id,owner_id,name,token_sha256,issued_at,expires_at)
                VALUES(%s,%s,%s,'Expired fixture',%s,now()-interval '2 days',now()-interval '1 day')""",
            (ws, uuid4(), owner, hashed(expired)),
        )
    assert script.get(path, headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    with psycopg.connect(setting("MIGRATION_DATABASE_URL")) as db:
        db.execute(
            "UPDATE admin.users SET profile='viewer' WHERE workspace_id=%s AND id=%s", (ws, owner)
        )
    assert script.get(path).status_code == 401
    with psycopg.connect(setting("MIGRATION_DATABASE_URL")) as db:
        db.execute(
            "UPDATE admin.users SET profile='admin' WHERE workspace_id=%s AND id=%s", (ws, owner)
        )
    item = path + f"/{result['id']}/revoke"
    assert script.post(item, json={}).status_code == 200
    assert script.get(path).status_code == 401
    assert next(row for row in browser.get(path).json()["data"] if row["id"] == result["id"])[
        "revoked_at"
    ]
