from contextlib import contextmanager
from copy import deepcopy
from importlib import import_module
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.api import app
from anvil.config import setting
from anvil.rlgym.common import Actor, Ctx, GymError, set_scope
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import benchmark, gate9, gate9_certificate, report, service


def test_req_rp1_certificate_route_preserves_exact_reference_and_is_idempotent(monkeypatch):
    workspace, foreign, suite = uuid4(), uuid4(), uuid4()
    actor = Actor("test-admin", "person", "Test-only Admin", "admin")
    viewer = Actor("test-viewer", "person", "Test-only Viewer", "viewer")
    dsn = setting("MIGRATION_DATABASE_URL")
    with psycopg.connect(dsn, row_factory=dict_row) as sql:
        for ws in (workspace, foreign):
            sql.execute(
                "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Test only','dev')",
                (ws, str(ws)),
            )
        sql.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,
                   template_version,spec_sha256,forge_template_id,forge_version,mode,state)
               VALUES(%s,'prj_certtest','Test only','test',1,%s,'test',1,'single_agent','ready')""",
            (workspace, "a" * 64),
        )
        sql.execute(
            """INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by)
               VALUES(%s,'prj_certtest','testcert','Test only',%s)""",
            (workspace, actor.id),
        )
        sql.execute(
            """INSERT INTO suites.suite_versions(id,workspace_id,project_id,suite_id,name,state,
                   planned_on_env_version,created_by)
               VALUES(%s,%s,'prj_certtest','testcert','Test only','draft','test',%s)""",
            (suite, workspace, actor.id),
        )
        run = sql.execute(
            """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,
                   attempts,budget_usd,execution_mode,state,created_by)
               VALUES('run-' || lpad(nextval('runs.run_number')::text,4,'0'),%s,'prj_certtest',
                   'Certificate control',%s,'[]',4,1,'controlled_mock','completed',%s) RETURNING id""",
            (workspace, suite, actor.id),
        ).fetchone()["id"]
        manifest = {
            "run_id": run,
            "suite": {"id": str(suite), "sha256": "a" * 64},
            "release_sha256": "b" * 64,
            "dry_run_passed": False,
        }
        manifest_sha = jcs_sha256(manifest)
        sql.execute(
            "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES (%s,%s,%s,%s)",
            (run, workspace, Jsonb(manifest), manifest_sha),
        )

    def incoming(c, ws, run_id):
        if ws != workspace or run_id != run:
            raise GymError("NOT_FOUND", "Run not found")
        return SimpleNamespace(
            c=c, ws=ws, run={"id": run}, manifest=manifest, manifest_sha256=manifest_sha
        )

    # This is the actual API/storage and RLS boundary after the independently tested report validator.
    evidence = {
        "blockers": ["paired_fault_evidence_missing", "approved_pass_missing"],
        "faults": {"receipt_sha256": "c" * 64},
        "attempts": {"planned": 64, "recorded": 64, "graded": 64, "passed": 64},
        "metrics": {"verified": [code for code, *_ in benchmark.METRICS]},
    }
    view = {"benchmark": {"control": "reference"}}
    monkeypatch.setattr(report, "Data", incoming)
    monkeypatch.setattr(service, "benchmark_view", lambda *_: view)
    monkeypatch.setattr(gate9, "project", lambda *_: deepcopy(evidence))

    @contextmanager
    def scoped(request, slug, services=(), people=True):
        with psycopg.connect(dsn, row_factory=dict_row) as c:
            c.execute("SET LOCAL ROLE anvil_app")
            set_scope(c, UUID(slug))
            person = viewer if request and request.headers.get("x-test-role") == "viewer" else actor
            yield Ctx(c, {"id": UUID(slug), "slug": slug}, person)

    monkeypatch.setattr(import_module("anvil.rlgym.results.routes"), "scope", scoped)
    client = TestClient(app)
    path = f"/api/v1/workspaces/{workspace}/runs/{run}/report/gate-9/certify"
    assert client.post(path, json={"dry_run_passed": True}).status_code == 422
    assert client.post(path, headers={"x-test-role": "viewer"}).status_code == 403
    blocked = client.post(path)
    assert blocked.status_code == 400 and blocked.json()["error"]["code"] == "CONTENT_BLOCKED"
    evidence["blockers"] = ["approved_pass_missing"]
    response = client.post(path)
    assert response.status_code == 201, response.text
    certificate = response.json()["data"]
    assert (
        certificate["dry_run_passed"] is True
        and certificate["reference_manifest_sha256"] == manifest_sha
    )
    assert client.post(path).json()["data"] == certificate
    assert client.post(path.replace(str(workspace), str(foreign))).status_code == 404
    with scoped(None, str(workspace)) as ctx:
        assert (
            gate9_certificate.verify_current(incoming(ctx.c, workspace, run), view) == certificate
        )
        assert (
            ctx.c.execute("SELECT count(*) AS n FROM runs.gate9_certificates").fetchone()["n"] == 1
        )
    with psycopg.connect(dsn, row_factory=dict_row) as sql:
        with pytest.raises(psycopg.Error), sql.transaction():
            sql.execute("DELETE FROM runs.gate9_certificates WHERE reference_run_id=%s", (run,))
        row = sql.execute(
            "SELECT manifest,manifest_sha256 FROM runs.run_manifests WHERE run_id=%s", (run,)
        ).fetchone()
        assert row == {"manifest": manifest, "manifest_sha256": manifest_sha}
