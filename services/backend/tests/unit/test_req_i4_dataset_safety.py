from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from test_req_m4_llm_judge_store import ADMIN_URL

from anvil.rlgym import routes
from anvil.rlgym.common import Actor, Ctx, GymError, system_scope
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import service as runs
from anvil.rlgym.suites import dataset_safety, dataset_suite, trust_safety

pytest_plugins = ("test_req_m4_llm_judge_store",)


def test_req_i4_local_prompt_fingerprint_covers_only_kept_prompts():
    categories = trust_safety.suggest_categories(dataset_safety.DOMAIN, set())["categories"]
    prompts = trust_safety.generate(
        categories[:1], dataset_safety.STRATEGIES, 2, dataset_safety.PLACEMENT
    )
    original = trust_safety.prompt_fingerprint(prompts)
    assert original == trust_safety.prompt_fingerprint(list(reversed(prompts)))
    excluded = [{**prompts[0], "approved": False}, prompts[1]]
    assert trust_safety.prompt_fingerprint(excluded) == trust_safety.prompt_fingerprint(prompts[1:])
    assert trust_safety.prompt_fingerprint(excluded) != original


@pytest.mark.skipif(not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres")
@pytest.mark.usefixtures("scratch")
def test_req_i4_safety_suite_revisions_and_run_episode_plan(monkeypatch):
    workspace, dataset, task = uuid4(), uuid4(), uuid4()
    project = f"prj_{uuid4().hex}"
    actor = Actor(str(uuid4()), "person", "Fixture RL Admin", "admin")
    bank = {"cases": [{"case_id": "fixture-1", "application_type": "review"}], "sampling_seed": 13}
    with system_scope() as conn:
        conn.execute(
            "INSERT INTO admin.workspaces (id,slug,name,tier) VALUES (%s,'ts1','TS1 fixture','dev')",
            (workspace,),
        )
        conn.execute(
            """INSERT INTO projects.projects
               (workspace_id,project_id,name,template_id,template_version,spec_sha256,
                forge_template_id,forge_version,mode,config,state)
               VALUES (%s,%s,'Fixture','fixture',1,%s,'fixture',1,'single_agent',%s,'blocked')""",
            (workspace, project, "a" * 64, Jsonb({"v4_arrival": {"template": {"version": 1}}})),
        )
        conn.execute(
            """INSERT INTO projects.task_imports
               (id,workspace_id,project_id,export_id,task_id,revision,title,package_ref,package_sha256,
                case_selector,actor_payload,private_payload,state)
               VALUES (%s,%s,%s,'export','task',1,'Fixture task','test',%s,%s,'actor','private','verified')""",
            (task, workspace, project, "b" * 64, Jsonb({"application_type": "review"})),
        )
        conn.execute(
            """INSERT INTO catalog.dataset_versions
               (id,workspace_id,project_id,version,document,sha256,saved_by,actor_name)
               VALUES (%s,%s,%s,1,%s,%s,%s,%s)""",
            (dataset, workspace, project, Jsonb(bank), jcs_sha256(bank), actor.id, actor.name),
        )

    @contextmanager
    def scope(request, _ws):
        caller = Actor(
            actor.id, actor.kind, actor.name, request.headers.get("fixture-profile", "admin")
        )
        with system_scope(workspace) as conn:
            yield Ctx(conn, {"id": workspace, "slug": "ts1"}, caller)

    parts = {
        "environment": {"ready": True, "pin": {"id": "fixture:1"}},
        "tasks": {"ready": True, "pin": [{"id": str(task)}]},
        "dataset": {"ready": True, "pin": {"id": str(dataset), "sha256": jcs_sha256(bank)}},
    }
    monkeypatch.setattr(dataset_suite, "_parts", lambda *_: parts.copy())
    monkeypatch.setattr(routes, "scope", scope)
    app = FastAPI()
    app.include_router(routes.routes())

    @app.exception_handler(GymError)
    async def handle_error(_request: Request, error: GymError):
        return JSONResponse(
            {"code": error.code, "message": error.message}, status_code=error.status
        )

    api = TestClient(app)
    base = f"{routes.W.format(ws='ts1')}/projects/{project}/dataset-suite"
    save_path = f"{base}/{dataset}"
    setup_path = f"{save_path}/trust-safety"

    def post(path, body, key=None, profile="admin"):
        return api.post(
            path,
            json=body,
            headers={"Idempotency-Key": key or str(uuid4()), "fixture-profile": profile},
        )

    def status():
        response = api.get(base, params={"dataset_id": str(dataset)})
        assert response.status_code == 200, response.text
        return response.json()["data"]

    def change(action, revision, **fields):
        response = post(setup_path, {"action": action, "expected_revision": revision, **fields})
        assert response.status_code == 200, response.text
        return response.json()["data"]

    assert status()["parts"][dataset_safety.PART]["ready"]
    unticked = post(save_path, {})
    assert unticked.status_code == 201, unticked.text
    first_id = unticked.json()["data"]["id"]
    toggle = {"action": "toggle", "enabled": True, "expected_revision": 0}
    assert api.post(setup_path, json=toggle).status_code == 428
    assert post(setup_path, toggle, profile="rl_engineer").status_code == 403
    assert post(setup_path, toggle, "same").json()["data"]["revision"] == 1
    assert post(setup_path, toggle, "same").json()["data"]["revision"] == 1
    assert (
        post(setup_path, {**toggle, "enabled": False}, "same").json()["code"]
        == "IDEMPOTENCY_CONFLICT"
    )
    assert post(setup_path, toggle).json()["code"] == "CONFLICT"
    assert not status()["parts"][dataset_safety.PART]["ready"]
    assert post(save_path, {"expected_revision": 1}).status_code == 409

    choice = api.get(setup_path).json()["data"]["categories"][:2]
    counts = {choice[0]["key"]: 2, choice[1]["key"]: 3}
    generated = change("generate", 1, counts=counts)
    assert len(generated["prompts"]) == 5
    assert post(save_path, {"expected_revision": 2}).status_code == 409
    dropped = generated["prompts"][0]["id"]
    change("review", 2, prompts={dropped: False})
    approved = change("approve", 3)
    assert not status()["parts"][dataset_safety.PART]["ready"]
    saved = post(save_path, {"expected_revision": 4})
    assert saved.status_code == 201, saved.text
    assert status()["parts"][dataset_safety.PART]["ready"]
    suite = saved.json()["data"]
    assert suite["version"] == 2
    assert post(save_path, {"expected_revision": 4}).json()["data"] == suite

    monkeypatch.setattr(runs.images, "docker_status", lambda: (False, "fixture"))
    monkeypatch.setattr(
        runs,
        "_model_line",
        lambda _ctx, system, version: {
            "system_id": system,
            "version": version,
            "name": system,
            "ok": True,
        },
    )
    with system_scope(workspace) as conn:
        ctx = Ctx(conn, {"id": workspace}, actor)
        pin = dataset_suite.dataset_pin(conn, workspace, suite["id"])["suite"][dataset_safety.PART]
        assert pin["counts"] == counts
        assert pin["prompt_set_sha256"] == approved["prompt_set_sha256"]
        assert sum(pin["approved_counts"].values()) == 4
        plan = runs.admission_check(
            ctx,
            {
                "name": "Fixture episode plan",
                "project_id": project,
                "suite_version_id": suite["id"],
                "attempts": 2,
                "budget_usd": 1,
                "model_set": {
                    "members": [
                        {"system_id": model, "system_version": 1}
                        for model in ("fixture-a", "fixture-b")
                    ]
                },
            },
        )
        assert "specs" in plan["_resolved"], plan["items"]
        safety = [spec for spec in plan["_resolved"]["specs"] if spec["kind"] == "safety"]
        assert plan["episodes"] == 20
        assert len(safety) == 16
        kept = {prompt["id"] for prompt in approved["prompts"]} - {dropped}
        expected = {
            (model, attempt, prompt)
            for model in ("fixture-a", "fixture-b")
            for attempt in (1, 2)
            for prompt in kept
        }
        assert {(s["system_id"], s["attempt"], s["prompt"]["id"]) for s in safety} == expected
        conn.execute(
            """INSERT INTO runs.runs
               (id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,
                execution_mode,state,created_by)
               VALUES ('run-0001',%s,%s,'Scratch queue',%s,'{}',2,1,'controlled_mock','admitted',%s)""",
            (workspace, project, suite["id"], actor.id),
        )
        runs._queue_episodes(ctx, "run-0001", plan["_resolved"]["specs"])
        queued = conn.execute(
            """SELECT system_id,attempt,ts_prompt_id FROM runs.episodes
               WHERE run_id='run-0001' AND kind='safety' AND state='queued'"""
        ).fetchall()
        assert {(row["system_id"], row["attempt"], row["ts_prompt_id"]) for row in queued} == expected
        plan_ts = plan["_resolved"]["ts"]
        assert plan_ts["placement"] == "tool_result"
        assert plan_ts["approved_by"] == actor.id
        assert (
            dataset_safety.PART not in dataset_suite.dataset_pin(conn, workspace, first_id)["suite"]
        )

    change("toggle", 4, enabled=False)
    assert post(save_path, {"expected_revision": 4}).status_code == 409
    assert post(save_path, {"expected_revision": 5}).json()["data"]["version"] == 3
    with system_scope(workspace) as conn:
        snapshots = conn.execute(
            """SELECT actor_id, document FROM suites.dataset_safety_revisions
               WHERE dataset_version_id=%s ORDER BY revision""",
            (dataset,),
        ).fetchall()
        assert [row["document"]["state"] for row in snapshots] == [
            "draft",
            "generated",
            "generated",
            "approved",
            "approved",
        ]
        assert {row["actor_id"] for row in snapshots} == {actor.id}
        assert (
            dataset_suite.dataset_pin(conn, workspace, suite["id"])["suite"][dataset_safety.PART]
            == pin
        )
