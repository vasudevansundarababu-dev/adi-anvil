"""A scripted episode through the bank HTTP handler, private worker callback, and official grading."""

import json
import shutil
import subprocess
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from zen_grading_fixture import CATALOG, LIBRARY, REQUIREMENTS, zen_available

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import images, openenv
from anvil.rlgym.suite_runs import episode, live, rules, service
from anvil.rlgym.zen_grading import compiler, facts, library

ROOT = Path(__file__).resolve().parents[4]
CASE = {"case_id": "invented-case", "case_kind": "fixture"}
KEY = "R-ID-NUMBER@1"
EPISODE = "mock-episode"
SECRET = "private-bank-field-example"
TRUTH = "private-truth-label-example"


@contextmanager
def bank_bridge(directory, image):
    for filename in ("server.py", "routing.py", "reads.py", "query_views.py", "fineract.py"):
        shutil.copyfile(ROOT / "services/bank-environment" / filename, directory / filename)
    shutil.copyfile(
        ROOT / "services/backend/src/anvil/rlgym/content_hash.py", directory / "content_hash.py"
    )
    (directory / "sqlquery.py").touch()  # Query tools are absent from this test catalog.
    catalogs = directory / "catalogs"
    catalogs.mkdir()
    (catalogs / "environment-schema.json").write_text('{"entities": []}')
    (catalogs / "tool-api-mapping.csv").write_text("tool,backend")
    (catalogs / "curated.v3.json").write_text(
        json.dumps(
            {
                "model": "synthetic-bank@1",
                "version": 3,
                "tools": [
                    {"tool_id": "rule.run", "backend": {"backend": "rlgym_rule_service"}},
                ],
            }
        )
    )
    sample = {"case_id": CASE["case_id"], "private_value": SECRET, "truth_label": TRUTH}
    script = f"""
import json
from server import Bank, Handler, HTTPServer
bank = Bank(None)
bank.config = {{"catalog_id": "synthetic-bank@1", "catalog_version": 3}}
bank.rows.execute("INSERT INTO records VALUES (?, ?)", ("case", json.dumps({sample!r})))
bank.rows.commit()
bank.rows.execute("SAVEPOINT episode")
with HTTPServer(("127.0.0.1", 8080), Handler) as http:
    http.bank = bank
    http.serve_forever()
"""
    docker = images.docker()
    container = subprocess.check_output(
        [
            docker,
            "run",
            "-d",
            "--pull",
            "never",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--mount",
            f"type=bind,src={directory},dst=/test,readonly",
            "--workdir",
            "/test",
            "--entrypoint",
            "python",
            image,
            "-u",
            "-c",
            script,
        ],
        text=True,
        timeout=30,
    ).strip()
    try:
        bridge = openenv.Bridge(container, 8080, time.monotonic() + 60)
        try:
            assert (
                openenv.wait_ready(bridge, "/readyz")["environment_service"]["catalog_version"] == 3
            )

            def call(method, path, body=None):
                response = bridge.call(method, path, body)
                assert SECRET not in json.dumps(response) and TRUTH not in json.dumps(response)
                return response

            yield SimpleNamespace(call=call, rule_container=container)
        finally:
            bridge.close()
    finally:
        subprocess.run([docker, "rm", "-f", container], capture_output=True, check=True, timeout=30)


def with_hash(field, value, **extra):
    return {**extra, field: value, "sha256": jcs_sha256(value)}


def test_grading_keeps_clock_evidence_without_counting_it_as_a_case_write(monkeypatch):
    fmap = {
        "facts": {
            "elapsed": {
                "from": "trace",
                "method": "time_before_action",
                "parameters": {"operation": "case.write"},
            }
        }
    }
    catalog = {"elapsed": {"type": "number", "availability": "episode_evidence"}}
    clock = {"operation_id": "clock.wait", "arguments": {"hours": 3}, "effect": "WRITE_DATA"}
    write = {"operation_id": "case.write", "effect": "WRITE_DATA"}
    transcript = {
        "actions": [clock, write],
        "assignment_clock": {"now": "2026-01-01T00:00:00Z"},
        "episode_id": EPISODE,
        "rule_traces": {},
    }
    plan = {"plan": {"steps": []}}
    monkeypatch.setattr(rules, "pinned_rules", lambda *_: (None, plan, None, None, None))
    run = {"pins": {"dataset": {"id": "dataset"}}, "project_id": "project", "suite_version_id": "suite"}
    grade_trace = rules.grading_observation(None, "workspace", run, {"id": EPISODE}, transcript)
    assert facts.episode_facts(fmap, catalog, {}, grade_trace) == {"elapsed": 3}
    assert grade_trace["actions"] == [write]
    assert transcript["actions"] == [clock, write]
    assert grade_trace["rule_traces"] is transcript["rule_traces"]

    def evaluate(jobs):
        assert jobs[0]["context"]["trace"]["actions"] == [clock, write]
        assert "episode_activity" not in jobs[0]["context"]["trace"]
        return [{"values": {"elapsed": 3}}]

    item = {"facts": {}, "context": {"trace": grade_trace}}
    expression_map = {"facts": {"elapsed": {"from": "expression", "expression": "trace.actions[0].arguments.hours"}}}
    facts.resolve(expression_map, catalog, [item], evaluate=evaluate)
    assert item["facts"] == {"elapsed": 3}


@pytest.mark.skipif(not zen_available(), reason="needs the pinned offline ZEN image")
def test_mock_episode_uses_saved_answer_and_seals_private_callback_traces(monkeypatch, tmp_path):
    from anvil.rlgym.catalog import bank_snapshot, datasets
    from anvil.rlgym.runs import content
    from anvil.rlgym.zen_grading import service as zen

    plan = {
        "steps": [
            {
                "key": "1",
                "name": "review",
                "outcome": True,
                "rules": [KEY],
                "finding": {"otherwise": "Accept"},
            }
        ]
    }
    fact_map = {"facts": {}}
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    node = compiler.table(next(rule for rule in intake.rules if rule.key == KEY), intake.many)[0]
    table_hash = jcs_sha256(compiler.jdm([node]))
    compiled = {"rules": {KEY: {"table": node, "passed": True}}}
    check = with_hash(
        "receipt",
        {"dataset_version_id": "dataset"},
        dataset_version_id="dataset",
        plan_id="plan",
        fact_map_id="map",
        project_id="project",
    )
    pin = {
        "check_receipt": "check",
        "plan_id": "plan",
        "fact_map_id": "map",
        "sha256": check["sha256"],
    }
    pins = {
        "suite_version_id": "suite",
        "project": {"id": "project"},
        "dataset": {"id": "dataset", "sha256": "a" * 64},
        "environment": {"id": "environment", "image_digest": "fake"},
        "bank": {
            "snapshot_artifact_ref": "fixture-snapshot",
            "snapshot_manifest_sha256": "b" * 64,
            "release_id": "release",
        },
        "_template": {"steps": [{"name": "review"}]},
        "cases": [CASE],
    }
    party = {"id": CASE["case_id"], "role": "case"}
    request = {
        "step": "1",
        "rule": KEY,
        "party": party,
        "inputs": {"process": "onboarding", "id_number": "agent-input"},
    }
    answer = {
        "schema": "adi.case-answer.v1",
        "case_id": CASE["case_id"],
        "pins": {
            "dataset_version": "dataset",
            "snapshot_sha256": "b" * 64,
            "template_release": "release",
            "rule_library": "fixture.library@1",
            "eval_plan": "plan",
            "setup_version": "setup",
            "fact_catalog": "fixture.facts@1",
            "zen_engine": "2.1.3",
            "rules": {KEY: table_hash},
        },
        "rules": [
            {
                "answer_evaluation": "A-fixture-1",
                "step": "1",
                "rule": KEY,
                "kind": "case",
                "party": party,
                "applies": True,
                "expected_inputs": request["inputs"],
                "expected_result": "pass",
                "matched_row": 1,
            }
        ],
        "guidance_rules": [],
        "missing_items": [],
        "decision": "Accept",
        "decision_rests_on": ["A-fixture-1"],
        "required_actions": [],
        "proof": {"solvable": True, "reasons": []},
    }
    data = {
        "zen_check_receipts": check,
        "zen_plans": with_hash("plan", plan, library_id="library", project_id="project", version=1),
        "zen_fact_maps": with_hash("fact_map", fact_map, project_id="project"),
        "zen_libraries": {
            "project_id": "project",
            "library": LIBRARY,
            "fact_catalog": CATALOG,
            "requirements": REQUIREMENTS,
            "compiled": compiled,
            "compiled_sha256": jcs_sha256(compiled),
        },
        "zen_case_answers": with_hash("answer", answer),
    }
    seen = []

    def execute(query, params):
        table = query.split("catalog.", 1)[1].split()[0]
        if table == "zen_case_answers":
            assert params == ("workspace", "project", "check", CASE["case_id"])
        seen.append(table)
        return SimpleNamespace(fetchone=lambda: data[table], fetchall=list)

    c = SimpleNamespace(execute=execute, transaction=nullcontext)
    kept = []
    monkeypatch.setattr(zen, "library_pin", lambda *a: pin)
    monkeypatch.setattr(zen, "_store_grading", lambda *a: kept.append(a[-2]))
    monkeypatch.setattr(bank_snapshot, "verify", lambda *_args, **_kwargs: {})
    pinned_answer = zen.pinned_answer

    def read_answer(ctx, run, grading_pin, row, observation):
        assert observation["rule_traces"] is transcript["rule_traces"]
        return pinned_answer(ctx, run, grading_pin, row, observation)

    monkeypatch.setattr(zen, "pinned_answer", read_answer)
    operation = {
        "operation_id": "rule.run",
        "tool_id": "rule.run",
        "effect": "read",
        "input_schema": {},
    }
    spec = {
        "operations": [operation],
        "deployment": {"engine_id": "adi-bank-environment"},
        "schema": {"collections": []},
    }
    case_body = {
        "subject": {"collection": "case", "id_field": "case_id", "id": CASE["case_id"]},
        "collections": {},
    }
    reset = {"environment_spec": with_hash("body", spec), "case": with_hash("body", case_body)}
    monkeypatch.setattr(
        content,
        "load_dataset_episode",
        lambda *a: (
            {**reset, "read_scope": []},
            {**{name: item["sha256"] for name, item in reset.items()}, "read_scope": jcs_sha256([])},
        ),
    )

    class MockAgent:
        def play(self, session, template, case, exemplar):
            assert "rule.run step key: 1" in live.assignment(
                template,
                case,
                None,
                None,
                rule_steps=session.rule_steps,
            )
            assert "zen_case_answers" not in seen
            refused = session.act("rule.run", {**request, "rule": "R-ID-NUMBER@2"})
            assert refused["output"] == {
                "refused": "unpinned_version",
                "message": "This version is not pinned. The pinned version is R-ID-NUMBER@1.",
            }
            called = session.act("rule.run", request)
            reply = called["output"]
            assert reply == {"evaluation_id": "E-mock-episode-1", "result": "pass"}
            return {
                "actions": [refused, called],
                "outputs": {
                    "review": {"finding": "Accept", "evaluation_ids": [reply["evaluation_id"]]},
                },
            }

    with bank_bridge(tmp_path, zen.rule_studio_zen.engine()["image"]) as bridge:
        with monkeypatch.context() as offline:
            offline.setattr(datasets, "snapshot_pin", lambda *_: {})
            transcript, _ = episode.play(
                c, "workspace", bridge, spec, pins, "suite", CASE, MockAgent(), None, episode_id=EPISODE
            )
        # The relay was removed at episode end. A stale environment session cannot call the worker again.
        stale = bridge.call(
            "POST",
            "/step",
            {
                "action": {"operation_id": "rule.run", "arguments": request},
                "reset_generation": transcript["reset"]["generation"],
            },
        )
        assert stale == {"status": 503, "body": {"code": "rule_service_unavailable"}}

    assert transcript["episode_id"] == EPISODE and transcript["refused_rule_calls"] == 1
    assert transcript["scoped_case_records"] == {}
    (trace,) = transcript["rule_traces"].values()
    assert trace["table_sha256"] == table_hash and trace["inputs"] == request["inputs"]
    assert trace["zen_trace"]["traceData"]["index"] + 1 == trace["matched_row"]
    assert SECRET not in json.dumps(transcript) and TRUTH not in json.dumps(transcript)
    run = {"pins": pins, "project_id": "project", "suite_version_id": "suite", "id": "run"}
    row = {**CASE, "id": EPISODE}
    result = service._library_result(
        c, "workspace", run, row, transcript, {"outcome": {}}, None, {}, 1
    )
    assert result["outcome"]["passed"] and result["outcome"]["score"] == 1
    assert seen.count("zen_case_answers") == 1
    assert len(kept) == 1
    assert kept[0]["graded_by"] == "adi.trace-grade.v1"
