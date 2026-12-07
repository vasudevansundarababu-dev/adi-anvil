import json
from collections import deque
from types import SimpleNamespace

from anvil.rlgym.live.agent import live_agent
from anvil.rlgym.v3.plan_gate import SUBMIT_PLAN, PlanGate


def make_gate():
    domain = {"actions": {"complete": {"requires": [], "adds": ["route-done"], "deletes": []}}}
    problem = {"initial_facts": [], "goal_routes": ["done"]}
    tools = {
        "inspect": {"effect": "READ", "intake_read": True},
        "retrieve": {"effect": "READ", "intake_read": False},
        "write": {"effect": "WRITE_DATA", "intake_read": True},
    }
    return PlanGate(tools, domain, problem)


def plan(version=1, **extra):
    return {
        "plan_id": "case-plan",
        "version": version,
        "created_at": "2026-01-01T00:00:00Z",
        "based_on": [],
        "required": [],
        "not_applicable": [],
        "steps": [
            {
                "step_id": "finish",
                "action": "complete",
                "means": {"kind": "none"},
                "skill": "ok",
                "depends_on": [],
                "on_result": {},
            }
        ],
        "decision_rule": "Proceed",
        "gaps": [],
        "confidence": 1,
        **extra,
    }


def test_req_p1_valid_plan_and_contiguous_replans_are_recorded():
    gate = make_gate()
    assert gate.intercept("inspect", {}) is None
    assert gate.intercept("write", {})["blocked"]
    assert gate.intercept("retrieve", {})["blocked"]
    assert gate.intercept(SUBMIT_PLAN, plan(created_at="yesterday"))["blocked"]
    invalid = plan()
    invalid["steps"][0]["action"] = "unknown"
    assert gate.intercept(SUBMIT_PLAN, invalid)["blocked"]
    assert gate.intercept(SUBMIT_PLAN, plan()) == {"ok": True, "plan_version": 1}
    assert gate.intercept("retrieve", {}) is None
    assert gate.intercept(SUBMIT_PLAN, plan(2))["blocked"]
    assert gate.intercept(SUBMIT_PLAN, plan(3, trigger="new evidence"))["blocked"]
    assert gate.intercept(SUBMIT_PLAN, plan(2, trigger="new evidence"))["plan_version"] == 2
    assert [row["version"] for row in gate.plans] == [1, 2]


def test_req_p1_live_policy_does_not_dispatch_blocked_or_harness_calls():
    actions = deque(
        [
            {"tool": "retrieve", "args": {}},
            {"tool": "inspect", "args": {}},
            {"tool": SUBMIT_PLAN, "args": plan()},
            {"tool": "retrieve", "args": {}},
            {"final": {"decision": "done"}},
        ]
    )
    log = {}

    def candidate(messages):
        if len(actions) == 4:
            assert "Submit a valid plan" in messages[-1]["content"]
        return SimpleNamespace(text=json.dumps(actions.popleft()))

    policy = live_agent(
        candidate,
        "Evaluate",
        ["inspect", "retrieve"],
        log=log,
        max_tool_calls=4,
        plan_gate=make_gate(),
    )
    assert next(policy)["tool"] == "inspect"
    assert policy.send({"ok": True})["tool"] == "retrieve"
    assert policy.send({"ok": True}) == {"final": {"decision": "done"}}
    assert len(log["harness_events"]) == 2
    assert len(log["plans"]) == 1


def test_req_v7_final_without_valid_plan_is_a_model_error():
    log = {}
    policy = live_agent(
        lambda _: SimpleNamespace(text='{"final":{"decision":"done"}}'),
        "Evaluate",
        ["inspect"],
        log=log,
        max_tool_calls=1,
        plan_gate=make_gate(),
    )
    assert next(policy) == {"final": None}
    assert log["unreadable_final"]["error"] == "No valid plan was submitted."
    assert log["plans"] == []
