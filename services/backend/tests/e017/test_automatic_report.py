import json
import os
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from conftest import seed_run
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from anvil.api import app
from anvil.config import ROOT
from anvil.rlgym.common import system_scope
from anvil.rlgym.results import efficiency, jobs, report, service
from anvil.rlgym.results import routes as report_routes
from anvil.rlgym.scoring import service as scoring
from anvil.rlgym.v3 import episode_records


def test_finished_pass_queues_summary_and_keeps_optional_export_scopes_separate(
    owner, ws, monkeypatch
):
    run = seed_run(
        owner, ws, models=[("model", "mock")], cases=["one"], laned=False, state="completed"
    )
    with system_scope(ws) as c:
        row = scoring.create_pass(c, ws, run, "initial", [], "test")
        scoring.finish_pass(c, ws, run, 1, {})
        assert jobs.list_jobs(c, ws, run)[0]["scope"] == "summary"
        first = jobs.enqueue(c, ws, run, "test")
        second = jobs.enqueue(c, ws, run, "test", "failed")
        duplicate = jobs.enqueue(c, ws, run, "test", "failed")
        assert first["scope"] == "summary" and second["id"] == duplicate["id"]
        assert jobs.cancel(c, ws, run, second["id"])["state"] == "cancelled"
        all_cases = jobs.enqueue(c, ws, run, "test", "all")

    seen = []

    def render(
        c, workspace, actor, run_id, export_scope, *, pass_id, before_publish, while_rendering
    ):
        assert workspace == ws and run_id == run and pass_id == row["id"]
        before_publish()
        while_rendering()
        seen.append(export_scope)
        return {"revision": 1}

    monkeypatch.setattr(service, "render_pdf", render)
    assert ws in {str(key) for key in jobs._workspaces()}
    monkeypatch.setattr(jobs, "_workspaces", lambda: [ws])
    jobs.tick()
    jobs.tick()
    assert seen == ["summary", "all"]
    with system_scope(ws) as c:
        listed = {entry["id"]: entry for entry in jobs.list_jobs(c, ws, run)}
    assert listed[first["id"]]["state"] == listed[all_cases["id"]]["state"] == "done"
    assert listed[second["id"]]["state"] == "cancelled"


@pytest.mark.skipif(
    os.environ.get("RLGYM_REPORT_PDF_TEST") != "1", reason="Headless Chrome PDF smoke is opt-in"
)
@pytest.mark.parametrize("with_efficiency", [False, True])
def test_req_rp1_report_endpoint_and_real_pdf_share_view_hash(
    owner, ws, monkeypatch, tmp_path, with_efficiency
):
    run = seed_run(
        owner, ws, models=[("model", "mock")], cases=["one"], laned=False, state="completed"
    )
    current = owner.execute(
        "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (run,)
    ).fetchone()
    manifest = current["manifest"]
    manifest["models"][0]["name"] = "Synthetic model"
    manifest["environment"]["seed_family"] = "synthetic"
    manifest.update(
        attempts=1,
        project={"id": "prj-e017", "name": "Fixture"},
        data_plan={"case_ids": ["one"]},
        suite={"name": "Fixture", "version": 1},
        template={"id": "test", "version": 1, "pass_mark": 75},
        evaluators=[],
        note="Synthetic report verification",
    )
    if with_efficiency:
        manifest["efficiency_schema"] = efficiency.SCHEMA
        manifest["bundle_sha256"] = "a" * 64
    owner.execute(
        "UPDATE runs.run_manifests SET manifest=%s WHERE run_id=%s", (Jsonb(manifest), run)
    )
    monkeypatch.setattr(service, "REPORT_ROOT", tmp_path)
    with system_scope(ws) as c:
        scoring.create_pass(c, ws, run, "initial", [], "test")
        if with_efficiency:
            fixture = ROOT / "contracts/studio-v3/fixtures/v3/aml-uc1/verdict.pass.expected.json"
            episode_records.store(
                c, ws, f"{run}-e0001", {episode_records.VERDICT: json.loads(fixture.read_bytes())}
            )
        scoring.finish_pass(c, ws, run, 1, manifest)
    jobs.process(ws)
    with system_scope(ws) as c:
        job = jobs.list_jobs(c, ws, run)[0]
        renders = service.renders(c, run)
    assert job["state"] == "done", job["error"]
    assert len(renders) == 1 and renders[0]["pages"] > 0

    @contextmanager
    def report_scope(request, workspace):
        assert workspace == ws
        with system_scope(ws) as conn:
            yield SimpleNamespace(c=conn, ws=ws)

    monkeypatch.setattr(report_routes, "scope", report_scope)
    response = TestClient(app).get(f"/api/v1/workspaces/{ws}/runs/{run}/report/benchmark")
    assert response.status_code == 200, response.text
    api = response.json()["data"]
    assert api["view_sha256"] == report.view_sha(api["view"]) == renders[0]["view_sha256"]
    if with_efficiency:
        assert api["view"]["governed"]["verdict_counts"].get("PASS", 0) > 0
    assert next(tmp_path.rglob("*.pdf")).read_bytes().startswith(b"%PDF")
