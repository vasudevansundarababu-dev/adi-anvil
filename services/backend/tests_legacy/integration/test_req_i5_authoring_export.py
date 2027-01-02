import importlib
from contextlib import contextmanager
from uuid import uuid4

import httpx
import psycopg
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.api import app
from anvil.config import setting
from anvil.rlgym.common import Actor, Ctx, set_scope
from anvil.rlgym.plugins.contract import jcs, jcs_sha256


def test_req_i5_authoring_export_pulls_canonical_bytes_and_seals_scoped_reference_receipt(
    monkeypatch,
):
    workspace, foreign, author, task = [uuid4() for _ in range(4)]
    gym_project = f"prj_{uuid4().hex[:8]}"
    bundle = "a" * 64
    version = 2
    authored = {
        "title": "Synthetic task",
        "scenario": "Inspect the approved synthetic case",
        "type_sections": [],
        "procedure_rows": [],
        "human_reviews": [],
        "coverage": ["coverage-fixture"],
    }
    dataset = {"alias": "synthetic", "version": 1, "sha256": "b" * 64}
    coverage = {
        "schema_id": "adi.forge.benchmark-coverage.v3",
        "project_id": str(author),
        "task_id": str(task),
        "bundle_sha256": bundle,
        "submission_version": 1,
        "coverage_rows": authored["coverage"],
        "dataset": dataset,
    }
    payload = {
        "schema_version": "adi.forge.project-export.v3",
        "project_id": str(author),
        "template": {"key": "synthetic", "version": version, "bundle_sha256": bundle},
        "values": {"revision": 1, "sha256": "c" * 64},
        "policy_library": {"revision": 1, "sha256": "d" * 64},
        "sme_signoffs": [
            {"signoff_id": str(uuid4()), "scope": scope, "sha256": "e" * 64}
            for scope in ("procedure", "coverage_attestation")
        ],
        "tasks": [
            {
                "task_id": str(task),
                "revision": 1,
                "approved_record_id": str(uuid4()),
                "coverage_approval_id": str(uuid4()),
                "coverage_approval_sha256": jcs_sha256(coverage),
                "coverage_rows": authored["coverage"],
                "authored": authored,
                "dataset": dataset,
                "revision_chain": [
                    {
                        "revision": 1,
                        "sha256": jcs_sha256({"bundle_sha256": bundle, "authored": authored}),
                    }
                ],
            }
        ],
    }
    export = jcs_sha256(payload)
    dsn = setting("MIGRATION_DATABASE_URL")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        for ws in (workspace, foreign):
            conn.execute(
                "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Fixture','dev')",
                (ws, str(ws)),
            )
        env = {"template": {"key": "synthetic", "sha256": "f" * 64}}
        conn.execute(
            """INSERT INTO catalog.compiled_bundles(workspace_id,activation_id,template_id,version,template_version_id,bundle_sha256,
               protocol_sha256,envelope,protocol,artifacts,receipt) VALUES(%s,%s,'synthetic',%s,%s,%s,%s,%s,'{}','{}',%s)""",
            (
                workspace,
                uuid4(),
                version,
                uuid4(),
                bundle,
                "9" * 64,
                Jsonb(env),
                Jsonb({"state": "active"}),
            ),
        )
    routes = importlib.import_module("anvil.rlgym.routes")

    @contextmanager
    def scoped(request, ws, services=(), people=True, *, project_lifecycle=False):
        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            conn.execute("SET LOCAL ROLE anvil_app")
            set_scope(conn, ws)
            actor = (
                Actor("fixture-admin", "person", "Fixture Admin", "admin")
                if people
                else Actor("adi-forge", "service", "Fixture Forge")
            )
            yield Ctx(conn, {"id": ws, "slug": ws}, actor)

    monkeypatch.setattr(routes, "scope", scoped)
    real_client = httpx.Client
    app_client = TestClient(app)
    observed = []

    def forge(request):
        observed.append((request.method, request.url.path))
        assert request.url.host == "127.0.0.1"
        assert request.url.path == f"/api/v1/integrations/anvil/exports/projects/{author}/{export}"
        return httpx.Response(
            200, content=jcs(payload).encode(), headers={"X-ADI-Content-SHA256": export}
        )

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(forge), **kwargs),
    )
    base = f"/api/v1/workspaces/{workspace}/projects/{gym_project}/exports"
    cmd = {"authoring_project_id": str(author), "export_sha256": export}
    create = app_client.post(base + "/pull", json=cmd, headers={"Idempotency-Key": str(uuid4())})
    assert create.status_code == 201, create.text
    stored = create.json()["data"]
    assert stored["receipt"]["state"] == "imported"
    replay = app_client.post(base + "/pull", json=cmd, headers={"Idempotency-Key": str(uuid4())})
    assert replay.json()["data"] == stored
    assert len(observed) == 1
    readback = app_client.get(f"{base}/{export}/receipt")
    assert (
        readback.status_code == 200
        and jcs_sha256(readback.json())
        == readback.headers["X-ADI-Content-SHA256"]
        == stored["receipt_sha256"]
    )
    assert (
        app_client.get(f"{base.replace(str(workspace), str(foreign))}/{export}/receipt").status_code
        == 404
    )
    pushed = app_client.post(base, json=payload, headers={"Idempotency-Key": str(uuid4())})
    assert pushed.status_code == 409 and pushed.json()["error"]["code"] == "USE_API_HANDOFF"
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        notification = conn.execute(
            "SELECT payload FROM infra.outbox WHERE workspace_id=%s AND topic='forge.export_receipt'",
            (workspace,),
        ).fetchone()["payload"]["data"]
        assert notification == {
            "export_sha256": export,
            "receipt_id": stored["receipt"]["receipt_id"],
            "receipt_sha256": stored["receipt_sha256"],
        }
        assert (
            conn.execute(
                "SELECT state FROM projects.task_imports WHERE workspace_id=%s", (workspace,)
            ).fetchone()["state"]
            == "verified"
        )
        conn.execute(
            """INSERT INTO admin.audit_events(workspace_id,actor,actor_kind,action,subject)
               VALUES (%s,'fixture-admin','person','project.deleted',%s)""",
            (workspace, gym_project),
        )

    for path, document in ((base, payload), (base + "/pull", cmd)):
        refused = app_client.post(path, json=document, headers={"Idempotency-Key": str(uuid4())})
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "ARCHIVED_SCHEMA"
    assert len(observed) == 1
