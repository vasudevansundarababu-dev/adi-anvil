from contextlib import contextmanager
from copy import deepcopy
from importlib import import_module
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
from anvil.rlgym.v3 import fault_pair, fault_receipts


def test_req_rp1_paired_native_fault_store_keeps_frozen_reference_and_reports_partial_scope(
    monkeypatch,
):
    # This tests the sink and HTTP projection after the calculator, not diagnostic issuance.
    workspace, other, suite = uuid4(), uuid4(), uuid4()
    project = "prj_faultcontrol"
    manifest = {"run_id": "diagnostic-only", "dry_run_passed": False, "provider_calls": 0}
    manifest_sha = jcs_sha256({**manifest, "workspace": str(workspace)})
    dsn = setting("MIGRATION_DATABASE_URL")
    actor = Actor("fixture-admin", "person", "Fixture Admin", "admin")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        for ws in (workspace, other):
            conn.execute(
                "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Fixture','dev')",
                (ws, str(ws)),
            )
        conn.execute(
            """INSERT INTO projects.projects (workspace_id,project_id,name,template_id,template_version,
                   spec_sha256,forge_template_id,forge_version,mode,state)
               VALUES(%s,%s,'Fixture','test',1,%s,'test',1,'single_agent','ready')""",
            (workspace, project, "a" * 64),
        )
        conn.execute(
            """INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by)
               VALUES(%s,%s,'pilot','Pilot',%s)""",
            (workspace, project, actor.id),
        )
        conn.execute(
            """INSERT INTO suites.suite_versions(id,workspace_id,project_id,suite_id,name,state,
                   planned_on_env_version,created_by) VALUES(%s,%s,%s,'pilot','Pilot','draft','test',%s)""",
            (suite, workspace, project, actor.id),
        )
        run = conn.execute(
            """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,
                   budget_usd,execution_mode,state,created_by)
               VALUES('run-' || lpad(nextval('runs.run_number')::text,4,'0'),%s,%s,'diagnostic',%s,
                   '[]',4,1,'controlled_mock','completed',%s) RETURNING id""",
            (workspace, project, suite, actor.id),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES (%s,%s,%s,%s)",
            (run, workspace, Jsonb(manifest), manifest_sha),
        )
    body = {
        "schema_id": fault_pair.SCHEMA,
        "reference_run_id": run,
        "reference_manifest_sha256": manifest_sha,
        "case_id": "scoped-control",
        "attempt": 1,
        "target": "E01",
        "scope_sha256": "a" * 64,
        "suite_sha256": "b" * 64,
        "actual_path": "isolated",
        "calculator": {"benchmark.py": "c" * 64},
        "changed_cells": ["E01"],
        "rounded_display_tied": False,
        "exact_target": {"before": "1", "after": "1/2"},
        "before": {"E01": {"value": 100.0}},
        "after": {"E01": {"value": 50.0}},
        "comparison_runs": {
            name: {
                "run_id": f"run-{index:04}",
                "manifest_sha256": "d" * 64,
                "view_sha256": "e" * 64,
                "private_trace": "do-not-leak",
            }
            for index, name in enumerate(("baseline", "perturbed"), 1000)
        },
    }

    def checked_source(_c, ws, reference_run_id, target):
        assert ws == workspace and reference_run_id == run
        pair = {**deepcopy(body), "target": target}
        pair["sha256"] = jcs_sha256(pair)
        return pair

    monkeypatch.setattr(fault_pair, "issue", checked_source)

    @contextmanager
    def scoped(_request, ws, services=(), people=True):
        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            conn.execute("SET LOCAL ROLE anvil_app")
            set_scope(conn, UUID(ws))
            yield Ctx(conn, {"id": UUID(ws), "slug": ws}, actor)

    monkeypatch.setattr(import_module("anvil.rlgym.results.routes"), "scope", scoped)
    client = TestClient(app)
    route = f"/api/v1/workspaces/{workspace}/runs/{run}/report/faults"
    assert client.get(route).json()["data"]["status"] == "unavailable"
    with scoped(None, str(workspace)) as ctx:
        initial = fault_receipts.persist_paired(ctx.c, workspace, run, [{"target": "E01"}])
        assert fault_receipts.persist_paired(ctx.c, workspace, run, [{"target": "E01"}]) == initial
        body["exact_target"] = {"before": "1", "after": "1/4"}
        with pytest.raises(GymError, match="already exists"):
            fault_receipts.persist_paired(
                ctx.c, workspace, run, [{"target": "E13"}, {"target": "E01"}]
            )
        assert (
            ctx.c.execute("SELECT count(*) AS n FROM runs.paired_fault_receipts").fetchone()["n"]
            == 1
        )
        with pytest.raises(psycopg.Error), ctx.c.transaction():
            ctx.c.execute("UPDATE runs.paired_fault_receipts SET metric_id='E13'")
    output = client.get(route).json()["data"]
    assert output["paired_coverage"] == {"verified_targets": ["E01"], "required_targets": 16}
    assert output["rows"][0]["comparison"]["exact_target"] == {"before": "1", "after": "1/2"}
    assert "do-not-leak" not in str(output)
    other_route = route.replace(str(workspace), str(other))
    assert client.get(other_route).status_code == 404
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        with pytest.raises(psycopg.Error), conn.transaction():
            conn.execute(
                "UPDATE runs.paired_fault_receipts SET metric_id='E13' WHERE reference_run_id=%s",
                (run,),
            )
        assert (
            conn.execute(
                "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (run,)
            ).fetchone()["manifest"]
            == manifest
        )
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM systems.live_calls WHERE workspace_id=%s", (workspace,)
            ).fetchone()["n"]
            == 0
        )

        forged = fault_receipts.seal_paired(conn, workspace, run, [{"target": "E13"}])
        conn.execute(
            """INSERT INTO runs.paired_fault_receipts(workspace_id,reference_run_id,
                   reference_manifest_sha256,metric_id,receipt_sha256,receipt)
               VALUES(%s,%s,%s,'E13',%s,%s)""",
            (workspace, run, manifest_sha, "f" * 64, Jsonb(forged)),
        )
    assert client.get(route).status_code == 422
