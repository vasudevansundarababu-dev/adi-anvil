"""HTTP readback for the disposable fixture database with a temporary synthetic viewer."""

import hashlib
import secrets
from uuid import uuid4

from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from anvil.auth import hashed
from anvil.rlgym.common import require


def check_database(c):
    require(
        c.info.dbname == "gym_m2_fixture" and c.info.host in {"localhost", "127.0.0.1", "::1"},
        "FORBIDDEN",
        "A local disposable Gym database is required",
    )


def seed_fixture_ledger(c, ws):
    check_database(c)
    identity = f"scripted-fixture-usage-{ws}"
    # The usage ledger has a mandatory FK. This parent can never authorize a provider call.
    c.execute(
        """INSERT INTO systems.live_approvals(id,workspace_id,provider,model_id,uses,
             per_run_cap_usd,total_cap_usd,price_in_per_mtok_usd,price_out_per_mtok_usd,prices_note,
             approved_by,approved_at,expires_at,revoked_at,revoked_by,revoke_reason)
             VALUES (%s,%s,'openai','fixture-not-invoked',ARRAY['agent'],1,1,0,0,
             'Synthetic receipt storage only','fixture',now()-interval '2 days',now()-interval '1 day',
             now()-interval '1 day','fixture','Never callable') ON CONFLICT DO NOTHING""",
        (identity, ws),
    )
    return identity


def benchmark_http(c, ws, run_id):
    """Using the fixture admin connection, seed a viewer and exercise the actual report auth path."""
    from anvil.api import app
    from anvil.config import setting

    check_database(c)
    api_db = conninfo_to_dict(setting("DATABASE_URL"))
    require(
        api_db.get("dbname") == c.info.dbname
        and api_db.get("port", "5432") == str(c.info.port)
        and api_db.get("host") in {"127.0.0.1", "localhost", "::1"},
        "FORBIDDEN",
        "Report application must point at the same isolated database",
    )
    slug = c.execute("SELECT slug FROM admin.workspaces WHERE id=%s", (ws,)).fetchone()["slug"]
    user, org = uuid4(), uuid4()
    token = secrets.token_urlsafe(32)
    digest = hashed(token)
    with c.transaction():
        c.execute("INSERT INTO anvil.organizations(id,name) VALUES(%s,'Fixture')", (org,))
        c.execute(
            """INSERT INTO anvil.users(id,org_id,issuer,subject,name)
                     VALUES(%s,%s,'fixture',%s,'Fixture report reader')""",
            (user, org, str(user)),
        )
        c.execute(
            """INSERT INTO admin.users(id,workspace_id,email,name,profile,status)
                    VALUES(%s,%s,%s,'Fixture report reader','viewer','active')""",
            (user, ws, f"{user}@example.invalid"),
        )
        c.execute(
            """INSERT INTO anvil.sessions(token_hash,user_id,csrf_hash,expires_at)
                  VALUES(%s,%s,%s,now()+interval '2 minutes')""",
            (digest, user, hashed(secrets.token_urlsafe(32))),
        )
    c.commit()
    try:
        with TestClient(app) as http:
            url = f"/api/v1/workspaces/{slug}/runs/{run_id}/report/benchmark"
            require(
                http.get(url).status_code == 401, "CONFLICT", "Report route accepted unsigned read"
            )
            http.cookies.set("anvil_session", token)
            response = http.get(url)
            require(
                response.status_code == 200,
                "CONFLICT",
                f"Fixture report read returned {response.status_code}",
            )
            return response
    finally:
        c.execute("UPDATE anvil.sessions SET revoked_at=now() WHERE token_hash=%s", (digest,))
        c.commit()


def save_report(output, response):
    """Preserve exact HTTP bytes; report the M2 readback of the frozen skill vocabulary."""
    output.mkdir(parents=True, exist_ok=True)
    (output / "benchmark-report.json").write_bytes(response.content)
    data = response.json()["data"]
    from anvil.rlgym.results.skills import v3_vocabulary

    keys = v3_vocabulary()
    present = data.get("agent_skills", {})
    require(
        set(present) == set(keys), "CONFLICT", "Native report is missing its v3 skill vocabulary"
    )
    return {
        "report_file_sha256": hashlib.sha256(response.content).hexdigest(),
        "skill_surface": {
            "returned_profile_keys": sorted(present),
            "skills": [{"id": k, **present[k]} for k in keys],
            "scope": "Skill opportunities come from scripted fixture traces. Low case counts are unmeasured.",
        },
    }
