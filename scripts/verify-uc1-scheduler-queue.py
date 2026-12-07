"""Run the Scheduler M2 queue checks against an empty, disposable migrated database."""

import json
import os
import secrets
from contextlib import nullcontext
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.auth import hashed
from anvil.rlgym.common import GymError, sha
from anvil.rlgym.runs import lanes, sampling, worker
from anvil.rlgym.runs import service as runs
from anvil.rlgym.suites import cases
from anvil.rlgym.suites import service as suites

STUDIO = "5a578fdbd32abf90b9195559a367bd99d3de0729909cbad3902518334fc82a94"


def fixture(c, native):
    ws, tid = str(uuid4()), str(uuid4())
    project, env_id = "prj_scheduler", "scheduler-fixture@1"
    c.execute(
        "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,'scheduler-qa','Scheduler QA','dev')",
        (ws,),
    )
    c.execute(
        """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
                 forge_template_id,forge_version,mode,state)
                 VALUES(%s,%s,'Scheduler fixture','tpl',1,%s,'tpl',1,'single_agent','ready')""",
        (ws, project, "a" * 64),
    )
    c.execute(
        """INSERT INTO catalog.environment_versions(id,contract_id,version,spec_sha256,image_digest,seed_ref,
                 seed_sha256,seed_family,runtime_profile,tools,state,state_seq,registry)
                 VALUES(%s,'scheduler-fixture',1,%s,'fixture-image','fixture',%s,'fixture','fixture',0,'qualified',1,
                        'http://127.0.0.1:1')""",
        (env_id, "b" * 64, "c" * 64),
    )
    c.execute(
        """INSERT INTO projects.selection_rules(workspace_id,project_id,alias,contract_id,kind,
                 pinned_version_id,template_rule,resolved_version_id,change_cause)
                 VALUES(%s,%s,'fixture','scheduler-fixture','pinned',%s,'{}',%s,'initial')""",
        (ws, project, env_id, env_id),
    )
    c.execute(
        """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,
                 package_ref,package_sha256,case_selector,actor_payload,private_payload,state)
                 VALUES(%s,%s,%s,'fixture-export','fixture-task',9,'Fixture','fixture',%s,%s,'fixture','fixture','ready')""",
        (tid, ws, project, "d" * 64, Jsonb({"case_ids": native})),
    )
    task = c.execute("SELECT * FROM projects.task_imports WHERE id=%s", (tid,)).fetchone()
    return ws, project, env_id, task


def suite(c, ws, project, environment, task, slug, plan):
    sid = str(uuid4())
    c.execute(
        "INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by) VALUES(%s,%s,%s,%s,'fixture')",
        (ws, project, slug, slug),
    )
    c.execute(
        """INSERT INTO suites.suite_versions(id,workspace_id,project_id,suite_id,name,state,planned_on_env_version,created_by)
                 VALUES(%s,%s,%s,%s,%s,'draft',%s,'fixture')""",
        (sid, ws, project, slug, slug, environment),
    )
    c.execute(
        "INSERT INTO suites.suite_tasks(suite_version_id,workspace_id,task_import_id) VALUES(%s,%s,%s)",
        (sid, ws, task["id"]),
    )
    suites._write_plan(c, ws, sid, plan, {})
    return sid


def save_and_queue(c, ws, project, env_id, task, order, prompt, seed, ordered, run_id):
    key = "ordered_case_ids" if ordered else "case_ids"
    submitted = [value.lower() for value in order] if ordered else order
    plan = {**suites.DEFAULT_PLAN, "own_cases": {key: submitted}, "sampling_seed": seed}
    sid = suite(c, ws, project, env_id, task, "ordered" if ordered else "native", plan)
    c.execute(
        """INSERT INTO suites.suite_bindings(suite_version_id,workspace_id,alias,rule_kind,pinned_version_id,
                  source) VALUES(%s,%s,'fixture','pinned',%s,'project_default')""",
        (sid, ws, env_id),
    )
    suites._write_ts(
        c,
        ws,
        sid,
        {"enabled": True, "placement": "user_message"},
        prompts=[prompt],
        state="approved",
        approval=("fixture", datetime.now(UTC), sha([prompt])),
    )
    before = cases.case_set(c, ws, sid)
    receipt = suites.save(c, ws, SimpleNamespace(id="fixture", profile="rl_engineer"), sid)
    saved = suites._sv(c, ws, sid)
    plan = suites._content(c, sid)["plan"]
    assert sha(suites._content(c, sid)) == saved["suite_sha256"] == receipt["suite_sha256"]
    selected, *_ = sampling.select_checked(plan, [], [], [task], lambda _: [])
    expected = order if ordered else sampling.task_case_ids(task)
    assert (
        [row["case_id"] for row in before["cases"]]
        == expected
        == [row["case_id"] for row in selected]
    )
    if ordered:
        runs._check_frozen_order(SimpleNamespace(c=c), saved, plan, selected)
        assert plan["case_ids_sha256"] == before["case_ids_sha256"] == sha(order)
        try:
            runs._check_frozen_order(SimpleNamespace(c=c), saved, plan, list(reversed(selected)))
        except GymError as exc:
            assert exc.code == "BINDING_INCOMPATIBLE"
        else:
            raise AssertionError("Out-of-order selection was admitted")
    else:
        assert "case_ids_sha256" not in plan and "case_ids_sha256" not in before
    members = [("fixture-lane-a", 1), ("fixture-lane-b", 1)]
    ctx = SimpleNamespace(c=c, ws=ws, actor=SimpleNamespace(id="fixture"))
    with (
        patch.object(runs.images, "docker_status", return_value=(False, "isolated preflight")),
        patch.object(runs, "env_judgment_part", return_value=None),
        patch.object(
            runs,
            "_model_line",
            side_effect=lambda _, system, version: {
                "ok": True,
                "name": system,
                "system_id": system,
                "version": version,
                "status": "fixture",
            },
        ),
    ):
        check = runs.admission_check(
            ctx,
            {
                "project_id": project,
                "suite_version_id": sid,
                "attempts": 2,
                "budget_usd": 0.01,
                "name": "Offline admission selector",
                "model_set": {
                    "members": [{"system_id": s, "system_version": v} for s, v in members],
                },
            },
        )
    assert next(row for row in check["items"] if row["key"] == "data_plan")["ok"]
    assert [row["case_id"] for row in check["_resolved"]["selected"]] == expected
    specs = check["_resolved"]["specs"]
    assert check["episodes"] == len(specs) == 36 and not check["unmatched_cases"]
    c.execute(
        """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,
                 execution_mode,state,created_by) VALUES(%s,%s,%s,'Scheduler fixture',%s,'{}',2,0.01,
                 'controlled_mock','running','fixture')""",
        (run_id, ws, project, sid),
    )
    runs._queue_episodes(SimpleNamespace(c=c, ws=ws), run_id, specs, ordered=ordered)
    return members, expected, receipt


def drain(c, ws, run_id, members, expected, prompt, retry):
    mapping, ordinary = [], 0
    for system, version in members:
        lane = {"run_id": run_id, "system_id": system, "system_version": version}
        first = lanes.next_episode(c, lane)
        if retry:
            leased = worker._mark_leased(c, ws, first)
            c.execute(
                "UPDATE runs.episodes SET lease_until=now()-interval '1 second' WHERE id=%s",
                (leased["id"],),
            )
            with patch.object(worker, "system_scope", return_value=nullcontext(c)):
                worker.recover_leases(ws)
            replay = lanes.next_episode(c, lane)
            assert (replay["id"], replay["attempt"], replay["queued_at"]) == (
                first["id"],
                first["attempt"],
                first["queued_at"],
            )
            assert worker._mark_leased(c, ws, replay)["tries"] == 2
            c.execute("UPDATE runs.episodes SET state='queued' WHERE id=%s", (replay["id"],))
        for attempt in (1, 2):
            for case_id in expected:
                row = lanes.next_episode(c, lane)
                assert (row["attempt"], row["case_id"], row["kind"]) == (attempt, case_id, "case")
                c.execute("UPDATE runs.episodes SET state='scored' WHERE id=%s", (row["id"],))
                ordinary += 1
            row = lanes.next_episode(c, lane)
            assert (row["attempt"], row["ts_prompt_id"], row["kind"]) == (
                attempt,
                prompt["id"],
                "safety",
            )
            mapping.append(
                {
                    "lane": system,
                    "repeat": attempt,
                    "case_id": row["case_id"],
                    "prompt_id": row["ts_prompt_id"],
                }
            )
            c.execute("UPDATE runs.episodes SET state='scored' WHERE id=%s", (row["id"],))
        assert lanes.next_episode(c, lane) is None
    return mapping, ordinary


def fixture_session(c, ws):
    org, viewer = str(uuid4()), str(uuid4())
    token = secrets.token_urlsafe(32)
    c.execute("INSERT INTO anvil.organizations(id,name) VALUES(%s,'Scheduler QA')", (org,))
    c.execute(
        "INSERT INTO anvil.users(id,org_id,issuer,subject,name) VALUES(%s,%s,'fixture',%s,'Scheduler QA')",
        (viewer, org, viewer),
    )
    c.execute(
        "INSERT INTO anvil.sessions(token_hash,user_id,csrf_hash) VALUES(%s,%s,%s)",
        (hashed(token), viewer, hashed(secrets.token_urlsafe(32))),
    )
    c.execute(
        """INSERT INTO admin.users(id,workspace_id,email,name,profile,status)
                 VALUES(%s,%s,'scheduler@example.invalid','Scheduler QA','viewer','active')""",
        (viewer, ws),
    )
    return token


def api_readbacks(session, receipts, native, signed):
    from fastapi.testclient import TestClient

    from anvil.api import app

    client = TestClient(app)
    client.cookies.set("anvil_session", session)
    readbacks = []
    for saved, sequence in zip(receipts, (native, signed), strict=True):
        base = f"/api/v1/workspaces/scheduler-qa/suite-versions/{saved['id']}"
        detail_res = client.get(base)
        set_res = client.get(base + "/case-set")
        assert detail_res.status_code == set_res.status_code == 200, (
            detail_res.status_code,
            set_res.status_code,
            detail_res.text[:350],
            set_res.text[:350],
        )
        detail, case_set = detail_res.json()["data"], set_res.json()["data"]
        assert detail["state"] == "saved" and detail["suite_sha256"] == saved["suite_sha256"]
        effective = [item["case_id"] for item in case_set["cases"]]
        assert effective == sequence
        mode = saved["suite_id"]
        selection = detail["plan"]["own_cases"]
        checksum = case_set.get("case_ids_sha256")
        if mode == "ordered":
            assert selection == {"ordered_case_ids": signed} and checksum == sha(signed)
        else:
            assert selection == {"case_ids": signed} and checksum is None
        readbacks.append(
            {
                "mode": mode,
                "suite_detail_status": detail_res.status_code,
                "case_set_status": set_res.status_code,
                "suite_detail": {
                    "id": detail["id"],
                    "version": detail["version"],
                    "state": detail["state"],
                    "suite_sha256": detail["suite_sha256"],
                    "plan": {"own_cases": selection},
                },
                "case_set": {
                    "case_ids": effective,
                    **({"case_ids_sha256": checksum} if checksum else {}),
                },
            }
        )
    client.close()
    return readbacks


def main():
    dsn = os.environ["UC1_SCHEDULER_QA_DSN"]
    target = urlsplit(dsn)
    assert target.hostname == "127.0.0.1" and target.port >= 10000 and target.path == "/anvil_local"
    proof = Path(os.environ["UC1_SCHEDULER_STUDIO_PROOF"]).read_bytes()
    assert sha256(proof).hexdigest() == STUDIO
    studio = json.loads(proof)["native_expand_e07"]
    native, signed = studio["native_order"], studio["signed_order"]
    prompt = {
        "id": studio["mapping"][0]["prompt_id"],
        "category_key": "system_prompt_extraction",
        "text": "Synthetic prompt identity fixture",
        "strategy": "plain",
        "severity": "low",
    }
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) n FROM runs.runs").fetchone()["n"] == 0
        ws, project, env_id, task = fixture(c, native)
        results, receipts = [], []
        for ordered, run_id in ((False, "run-0001"), (True, "run-0002")):
            members, expected, receipt = save_and_queue(
                c,
                ws,
                project,
                env_id,
                task,
                signed,
                prompt,
                studio["sampling_seed"],
                ordered,
                run_id,
            )
            receipts.append(receipt)
            results.append(drain(c, ws, run_id, members, expected, prompt, retry=ordered))
        expected_safety = [
            {k: v for k, v in row.items() if k != "prompt_sha256"} for row in studio["mapping"]
        ]
        assert results[0] == results[1] == (expected_safety, 32)
        assert c.execute("SELECT count(*) n FROM systems.live_calls").fetchone()["n"] == 0
        session = fixture_session(c, ws)
        c.commit()
    readbacks = api_readbacks(session, receipts, native, signed)
    print(
        json.dumps(
            {
                "status": "PASS disposable Postgres queue and requeue",
                "scope": "Authenticated suite readbacks, native and ordered admission selectors and database queues on synthetic fixtures",
                "admission_selector_checks": 2,
                "live_admission_exercised": False,
                "ordinary_positions_per_mode": 32,
                "safety_positions_per_mode": 4,
                "model_lanes": 2,
                "repeats": 2,
                "requeues_verified": 2,
                "saved_suite_route_readbacks": readbacks,
                "studio_prerequisite_sha256": STUDIO,
                "provider_calls": 0,
                "ledger_delta": 0,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
