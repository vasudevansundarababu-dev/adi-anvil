import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from anvil.rlgym.catalog import rule_studio_zen
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import compiler, rule_service
from anvil.rlgym.zen_grading.library import GradedRule
from anvil.rlgym.zen_grading.rule_service import RuleService, RuleStatusInput


def atom(fact, value):
    return {"fact": fact, "op": "eq", "value": value}


def compile_node(name, met, condition=None):
    rule = GradedRule(name, 1, name, "party", "case", condition, met, None, "", None)
    return rule.key, compiler.table(rule)[0]


@pytest.fixture
def rule_data():
    nodes = dict(
        [
            compile_node("R-SAMPLE", atom("checked", True), atom("applicable", True)),
            compile_node("R-DEPENDENT", atom("earlier_failure", True)),
            compile_node("R-EPISODE", atom("issued", True)),
        ]
    )
    pins = {key: jcs_sha256(compiler.jdm([node])) for key, node in nodes.items()}
    return pins, nodes


@pytest.fixture(autouse=True)
def offline_image(monkeypatch):
    monkeypatch.setattr(
        rule_studio_zen,
        "engine",
        lambda: {
            "id": "gorules-zen",
            "version": "1.0.0",
            "image": "sha256:" + "a" * 64,
        },
    )


@pytest.fixture
def fake_zen():
    calls = []

    def invoke(command, payload, timeout):
        job = json.loads(payload)
        calls.append(job)
        assert command[command.index("--network") + 1] == "none"
        [inputs] = job["inputs"]
        [node] = [n for n in json.loads(job["jdm"])["nodes"] if n["type"] == "decisionTableNode"]
        nid = node["id"]
        assert job["trace_node"] == nid
        if node["name"] == "R-SAMPLE@1":
            status, row = {
                True: ("satisfied", 0),
                False: ("not_satisfied", 1),
                None: ("missing", 2),
            }[inputs.get("checked")]
            if inputs.get("applicable") is False:
                status, row = "not_applicable", 3
        else:
            status, row = {
                True: ("satisfied", 0),
                False: ("not_satisfied", 1),
                None: ("missing", 2),
            }[inputs.get("earlier_failure")]
        return (
            0,
            json.dumps(
                {
                    "results": [
                        {
                            "result": {nid: status},
                            "zen_trace": {"id": nid, "input": inputs, "traceData": {"index": row}},
                        }
                    ]
                }
            ),
            "",
        )

    return invoke, calls


def service(rule_data, invoke, episode="episode"):
    return RuleService(
        episode,
        *rule_data,
        invoke=invoke,
        episode_facts={"issued"},
        rule_status_inputs={
            "earlier_failure": RuleStatusInput(
                frozenset({"R-SAMPLE@1"}),
                frozenset({"not_satisfied"}),
            )
        },
    )


def envelope(rule="R-SAMPLE@1", inputs=None, *, episode="episode", party="P1", role="applicant"):
    return {
        "episode_id": episode,
        "tool": "rule.run",
        "request": {
            "step": "check",
            "rule": rule,
            "party": {"id": party, "role": role},
            "inputs": {"applicable": True, "checked": True} if inputs is None else inputs,
        },
    }


@pytest.mark.parametrize(
    ("inputs", "result", "row"),
    [
        ({"applicable": True, "checked": True}, "pass", 1),
        ({"applicable": True, "checked": False}, "fail", 2),
        ({"applicable": True, "checked": None}, "missing_information", 3),
        ({"applicable": False}, "not_applicable", 4),
    ],
)
def test_reply_and_private_trace(rule_data, fake_zen, inputs, result, row):
    invoke, calls = fake_zen
    runner = service(rule_data, invoke)
    request = envelope(inputs=inputs)
    assert runner.request(request) == {"evaluation_id": "E-episode-1", "result": result}
    assert len(calls) == 1
    trace = runner.traces()["E-episode-1"]
    assert trace == {
        "schema": "adi.rule-trace.v1",
        "evaluation_id": "E-episode-1",
        "episode_id": "episode",
        "seq": 1,
        "step": "check",
        "rule": "R-SAMPLE@1",
        "table_sha256": rule_data[0]["R-SAMPLE@1"],
        "party": request["request"]["party"],
        "inputs": inputs,
        "result": result,
        "matched_row": row,
        "zen_trace": {
            "id": compiler.node_id("R-SAMPLE@1"),
            "input": inputs,
            "traceData": {"index": row - 1},
        },
        "at": trace["at"],
        "ms": trace["ms"],
    }
    assert datetime.fromisoformat(trace["at"]).tzinfo == UTC
    assert isinstance(trace["ms"], int) and trace["ms"] >= 0
    trace["inputs"].clear()
    assert runner.traces()["E-episode-1"]["inputs"] == inputs


@pytest.mark.parametrize(
    ("request_body", "refusal"),
    [
        (envelope("R-SAMPLE"), "no_version"),
        (envelope("R-SAMPLE@8"), "unpinned_version"),
        (envelope("R-UNAVAILABLE@1"), "unknown_rule"),
        (envelope(episode="another"), "bad_inputs"),
        (envelope(role="unknown"), "bad_inputs"),
        (envelope(inputs={"private-looking-input": False}), "bad_inputs"),
        (envelope(inputs={"checked": float("nan")}), "bad_inputs"),
        (envelope("R-DEPENDENT@1", {"earlier_failure": True}), "bad_inputs"),
        (envelope("R-EPISODE@1", {"issued": True}), "bad_inputs"),
    ],
)
def test_refusals_do_not_run_zen_or_create_traces(rule_data, fake_zen, request_body, refusal):
    invoke, calls = fake_zen
    runner = service(rule_data, invoke)
    reply = runner.request(request_body)
    assert set(reply) == {"refused", "message"}
    assert reply["refused"] == refusal
    assert "private-looking-input" not in reply["message"]
    assert runner.traces() == {}
    assert calls == []
    assert runner.request(envelope())["evaluation_id"] == "E-episode-1"


def test_rule_status_uses_latest_call_for_same_episode_and_party(rule_data, fake_zen):
    invoke, calls = fake_zen
    runner = service(rule_data, invoke)
    dependent = envelope("R-DEPENDENT@1", {})
    assert runner.request(dependent)["result"] == "missing_information"
    runner.request(envelope(inputs={"applicable": True, "checked": False}))
    assert (
        runner.request(envelope("R-DEPENDENT@1", {}, party="P2"))["result"] == "missing_information"
    )
    assert (
        runner.request(envelope("R-DEPENDENT@1", {}, role="joint_owner"))["result"]
        == "missing_information"
    )
    assert runner.request(dependent)["result"] == "pass"
    assert calls[-1]["inputs"] == [{"earlier_failure": True}]
    another = service(rule_data, invoke, episode="another")
    assert (
        another.request(envelope("R-DEPENDENT@1", {}, episode="another"))["result"]
        == "missing_information"
    )
    runner.request(envelope())
    assert runner.request(dependent)["result"] == "fail"
    assert calls[-1]["inputs"] == [{"earlier_failure": False}]


def test_pins_are_verified_and_tables_copied(rule_data, fake_zen):
    pins, nodes = rule_data
    with pytest.raises(ValueError, match="rule pin"):
        service(({**pins, "R-SAMPLE@1": "bad-digest"}, nodes), fake_zen[0])
    runner = service(rule_data, fake_zen[0])
    nodes["R-SAMPLE@1"]["content"]["rules"].clear()
    assert runner.request(envelope())["result"] == "pass"


def test_parallel_calls_have_unique_sequences(rule_data, fake_zen):
    runner = service(rule_data, fake_zen[0])
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(runner.request, [envelope()] * 12))
    assert {reply["evaluation_id"] for reply in replies} == {f"E-episode-{n}" for n in range(1, 13)}
    assert [row["seq"] for row in runner.traces().values()] == list(range(1, 13))


def test_environment_http_callback_and_engine_failure(rule_data, fake_zen):
    invoke, _ = fake_zen

    def flaky_zen(command, payload, timeout):
        if json.loads(payload)["inputs"] == [{}]:
            return 1, "", "internal engine detail"
        return invoke(command, payload, timeout)

    runner = service(rule_data, flaky_zen)
    app = FastAPI()
    app.include_router(rule_service.router(runner))
    with TestClient(app) as client:
        route = rule_service.ROUTE
        denied = client.post(route, json=envelope(episode="other"))
        assert denied.status_code == 200
        assert denied.json() == rule_service.BAD_INPUTS
        assert client.post(route, content="{").json() == rule_service.BAD_INPUTS
        error = client.post(route, json=envelope(inputs={}))
        assert error.status_code == 503
        assert "internal engine detail" not in error.text
        assert runner.traces() == {}
        success = client.post(route, json=envelope())
        assert success.status_code == 200
        assert success.json() == {"evaluation_id": "E-episode-1", "result": "pass"}


def test_real_zen_node_trace_when_engine_is_installed(rule_data):
    pytest.importorskip("zen")

    def local_zen(command, payload, timeout):
        proc = subprocess.run(
            [sys.executable, "-c", command[-1]],
            input=payload,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr

    runner = service(rule_data, local_zen)
    assert runner.request(envelope()) == {"evaluation_id": "E-episode-1", "result": "pass"}
    assert (
        runner.request(envelope(inputs={"applicable": True, "checked": False}))["result"] == "fail"
    )
    assert (
        runner.request(envelope(inputs={"applicable": True, "checked": None}))["result"]
        == "missing_information"
    )
    assert runner.request(envelope(inputs={"applicable": False}))["result"] == "not_applicable"
    traces = runner.traces()
    assert [row["matched_row"] for row in traces.values()] == [1, 2, 3, 4]
    assert traces["E-episode-1"]["zen_trace"]["input"] == {"applicable": True, "checked": True}
