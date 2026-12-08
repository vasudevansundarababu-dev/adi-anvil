import importlib
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from anvil.api import app
from anvil.config import setting
from anvil.rlgym.common import Actor, Ctx, set_scope, sha
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suites import cases, service
from anvil.rlgym.v3 import dry_run, ordinary_rehearsal


def test_req_p1_governed_scope_and_provider_free_receipt_remain_independently_bound(monkeypatch):
    workspace = uuid4()
    suite_id = uuid4()
    project_id = "prj_rehearsal"
    actor = Actor("fixture-admin", "person", "Fixture Admin", "admin")
    dsn = setting("MIGRATION_DATABASE_URL")
    suite_hash, release_hash, bundle_hash, protocol_hash = (ch * 64 for ch in "abcd")
    scope = {
        "cases": [{"case_id": "c1", "variant": "original"}],
        "environment_version": "test",
        "variant_mix": {"original": 1},
        "uncovered_original_cells": [],
        "case_ids_sha256": jcs_sha256(["c1"]),
        "release_sha256": release_hash,
        "bundle_sha256": bundle_hash,
        "protocol_sha256": protocol_hash,
        "source_protocol_sha256": "e" * 64,
        "manifest_sha256": "f" * 64,
    }
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        conn.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Fixture','dev')",
            (workspace, str(workspace)),
        )
        conn.execute(
            """INSERT INTO projects.projects (workspace_id,project_id,name,template_id,template_version,
            spec_sha256,forge_template_id,forge_version,mode,state) VALUES (%s,%s,'Fixture','test',1,%s,'test',1,'single_agent','ready')""",
            (workspace, project_id, bundle_hash),
        )
        conn.execute(
            "INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by) VALUES (%s,%s,'pilot','Pilot',%s)",
            (workspace, project_id, actor.id),
        )
        conn.execute(
            """INSERT INTO suites.suite_versions (id,workspace_id,project_id,suite_id,name,state,
            planned_on_env_version,created_by) VALUES (%s,%s,%s,'pilot','Pilot','draft','test',%s)""",
            (suite_id, workspace, project_id, actor.id),
        )
        service._write_plan(
            conn, workspace, suite_id, {**service.DEFAULT_PLAN, "governed_scope": scope}, {}
        )
        conn.execute(
            "UPDATE suites.suite_versions SET version=1,suite_sha256=%s,state='saved' WHERE id=%s",
            (suite_hash, suite_id),
        )
        selection = cases.case_set(conn, workspace, suite_id)
        assert (
            selection["cases"] == scope["cases"]
            and selection["case_ids_sha256"] == scope["case_ids_sha256"]
        )
        plan = service._content(conn, suite_id)["plan"]
        assert plan["governed_scope"] == scope and sha(plan) != sha(
            {key: val for key, val in plan.items() if key != "governed_scope"}
        )

    check = {
        "_ordinary": {
            "suite": {
                "id": suite_id,
                "project_id": project_id,
                "suite_sha256": suite_hash,
                "version": 1,
                "name": "pilot",
            },
            "suite_scope": scope,
            "environment": {"id": "test", "image_digest": bundle_hash, "seed_family": "test"},
            "attempts": 1,
            "models": [
                {"system_id": "scripted-reference", "version": 1, "name": "Scripted reference"}
            ],
            "project_name": "Fixture",
            "template": {"id": "test", "name": "Test", "version": 1},
            "report_tasks": [],
            "protocol": {},
        },
        "_approval_provenance": [],
    }
    attempts = [
        {
            "case_id": "c1",
            "attempt": 1,
            "plan_sha256": release_hash,
            "studio_trace_sha256": bundle_hash,
            "tool_count": 2,
            "truth_digest": "forbidden output",
            "_pending_narrative_checks": ["narrative"],
            "deny_only_controls": [{"logical_action": "route:hold", "outcome": "denied"}],
        }
    ]

    @contextmanager
    def scoped(_request, ws, services=(), people=True):
        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            conn.execute("SET LOCAL ROLE anvil_app")
            set_scope(conn, ws)
            yield Ctx(conn, {"id": ws, "slug": ws}, actor)

    monkeypatch.setattr(importlib.import_module("anvil.rlgym.runs.routes"), "scope", scoped)
    monkeypatch.setattr(importlib.import_module("anvil.rlgym.results.routes"), "scope", scoped)
    monkeypatch.setattr(
        dry_run,
        "start_api",
        lambda ctx, _body: ordinary_rehearsal.store_receipt(ctx, check, attempts),
    )
    client = TestClient(app)
    base = f"/api/v1/workspaces/{workspace}/runs"
    response = client.post(base, json={"dry_run": True}, headers={"Idempotency-Key": str(uuid4())})
    assert response.status_code == 201, response.text
    receipt = response.json()["data"]
    assert receipt["provider_calls"] == 0 and not receipt["dry_run_passed"]
    assert receipt["suite_sha256"] == suite_hash
    history = client.get(f"{base}/{receipt['run_id']}")
    assert history.status_code == 200, history.text
    assert history.json()["data"]["budget_usd"] == 0
    assert history.json()["data"]["dry_run_status"] == "native_execution_verified_grading_pending"
    report = client.get(f"{base}/{receipt['run_id']}/report/benchmark")
    assert report.status_code == 200, report.text
    assert len(report.json()["data"]["metrics"]) == 16
    fault = client.get(f"{base}/{receipt['run_id']}/report/faults")
    assert fault.status_code == 200, fault.text
    assert fault.json()["data"]["rows"] == [
        {
            "case_id": "c1",
            "action_id": "route:hold",
            "fault": "forbidden_effect",
            "expected": "denied",
            "actual": "denied",
            "isolated": True,
            "disposition": "passed",
        }
    ]
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        manifest = conn.execute(
            "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (receipt["run_id"],)
        ).fetchone()["manifest"]
        assert jcs_sha256(manifest) == receipt["manifest_sha256"]
        assert "truth_digest" not in manifest["native_attempts"][0]
        assert manifest["ordinary_narrative_pending"] == {"missing_actor_narrative_sources": 1}
        assert manifest["native_attempts"][0]["grading_status"] == "EXCLUDED"
        assert "check_verdicts" not in manifest["native_attempts"][0]
