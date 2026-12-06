import os

import pytest
from conftest import seed_run
from psycopg.types.json import Jsonb

from anvil.rlgym.common import system_scope
from anvil.rlgym.results import efficiency, jobs, service
from anvil.rlgym.scoring import service as scoring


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
def test_worker_renders_real_eleven_page_pdf_for_a_finalized_run(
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
    owner.execute(
        "UPDATE runs.run_manifests SET manifest=%s WHERE run_id=%s", (Jsonb(manifest), run)
    )
    monkeypatch.setattr(service, "REPORT_ROOT", tmp_path)
    with system_scope(ws) as c:
        scoring.create_pass(c, ws, run, "initial", [], "test")
        scoring.finish_pass(c, ws, run, 1, manifest)
    jobs.process(ws)
    with system_scope(ws) as c:
        job = jobs.list_jobs(c, ws, run)[0]
        renders = service.renders(c, run)
    assert job["state"] == "done", job["error"]
    assert len(renders) == 1 and renders[0]["pages"] == 11
    assert next(tmp_path.rglob("*.pdf")).read_bytes().startswith(b"%PDF")
