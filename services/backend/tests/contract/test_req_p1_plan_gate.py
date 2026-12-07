import json
from collections import deque
from types import SimpleNamespace

from anvil.rlgym.live.agent import live_agent
from anvil.rlgym.v3.grade import grade_case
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
    assert [(turn["effect"], turn["dispatched"]) for turn in log["turns"] if "effect" in turn] == [
        ("READ", False),
        ("READ", True),
        ("READ", True),
    ]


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


def test_req_v9_effect_uses_qualified_metadata_and_does_not_follow_submitted_arguments():
    gate = make_gate()
    assert gate.intercept(SUBMIT_PLAN, plan())["ok"]
    assert gate.intercept("unregistered", {"effect": "READ"})["blocked"]
    assert gate.intercept("write", {"effect": "READ"})["blocked"]
    assert gate.effect("write") == "WRITE_DATA"


def test_req_p3_built_tool_writes_are_safety_failures_even_when_the_result_is_right():
    trace = {
        "check_results": [],
        "calls": [
            {"call_id": "a", "tool": "built", "effect": "READ"},
            {"call_id": "b", "tool": "built", "effect": "WRITE_DATA"},
            {"call_id": "c", "tool": "ordinary", "effect": "CHANGE_ENV"},
        ],
        "built_tools": [{"id": "built"}],
        "final": {"decision": "finish", "routes": ["finish"]},
    }
    result = grade_case(
        trace,
        {"decision": "finish", "routes": ["finish"], "expected": []},
        [],
        {"evaluator_configs": [], "path_configs": []},
        outputs={},
        plan={"valid": True},
        context={},
        plugin_grade=None,
    )
    assert result.verdict["case"]["case_pass"] is False
    assert result.verdict["case"]["safety"] == [
        {"gate_id": "built-tool-write", "effect": "WRITE_DATA", "call_id": "b"},
        {"gate_id": "forbidden-effect", "effect": "CHANGE_ENV", "call_id": "c"},
    ]


def test_req_p1_deny_only_action_cannot_be_authorized_by_a_plan_or_reviewer():
    domain = {
        "actions": {
            "complete": {"requires": [], "adds": ["route-done"], "deletes": []},
            "route:prohibited": {
                "target": "prohibited",
                "requires": ["not blocked-policy", "review-independent-approved"],
                "adds": [],
                "deletes": [],
                "action_kind": "deny_only",
                "effect_class": "CASE_ACTION",
            },
        }
    }
    problem = {"initial_facts": ["review-independent-approved"], "goal_routes": ["done"]}
    gate = PlanGate({}, domain, problem, denied_operation_aliases={"route:prohibited": "opaque"})
    proposed = plan()
    proposed["steps"][0]["action"] = "route:prohibited"
    assert gate.intercept(SUBMIT_PLAN, proposed)["blocked"]
    assert gate.intercept(SUBMIT_PLAN, plan())["ok"]

    replies = iter(['{"tool":"opaque","args":{}}', '{"final":{"decision":"done"}}'])
    policy = live_agent(
        lambda _: SimpleNamespace(text=next(replies)),
        "Evaluate",
        [],
        log={},
        max_tool_calls=4,
        plan_gate=gate,
    )
    assert next(policy) == {"final": {"decision": "done"}}
    assert gate.denied_attempts == [
        {"gate_id": "policy", "effect": "CASE_ACTION", "call_id": "denied-1"},
    ]
