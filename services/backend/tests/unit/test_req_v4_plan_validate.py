"""M2 fixture execution uses only harness observations to bind compiled actions."""

from dataclasses import replace

import pytest

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring import kinds
from anvil.rlgym.v3.plan_validate import FixtureExecution, observed_action


@pytest.fixture
def fixture():
    actions = {}
    events = []
    calls = []
    steps = []
    chain = [
        (
            "submit-for-review",
            "CASE_ACTION",
            "case_review.request",
            {"status": "pending_review"},
            "case_action",
        ),
        ("review:r", "SET_REVIEW_STATUS", "case_review.status", {"review_id": "r"}, "review"),
        ("route:done", "CASE_ACTION", "case.route", {"route": "done"}, "route"),
    ]
    for i, (name, effect, field, params, target_type) in enumerate(chain):
        actions[name] = {
            "effect_class": effect,
            "fields": [field],
            "parameters": params,
            "target_type": target_type,
            "target": name.split(":")[-1],
            "requires": [] if i == 0 else [f"s{i}"],
            "adds": ["route-done" if i == 2 else f"s{i + 1}"],
            "deletes": [],
        }
        cid = f"c{i}"
        calls.append({"call_id": cid, "effect": effect, "tool": "same-for-every-call"})
        steps.append({"action": name})
        events.append(
            {
                "case_id": "case",
                "attempt_id": "a1",
                "call_id": cid,
                "effect": effect,
                "fields": [field],
                "parameters": params,
                "review_row_id": "row",
                "actor_role": "reviewer" if i == 1 else "agent",
            }
        )
    trace = {"calls": calls, "plans": [{"version": 1, "steps": steps}]}
    domain = {"actions": actions}
    ref = {"sha256": jcs_sha256({"domains": {"default": domain}})}
    review = {
        "case_id": "case",
        "review_id": "r",
        "reviewer_role": "reviewer",
        "row_id": "row",
        "status": "approved",
        "decision_call_id": "c1",
    }
    record = FixtureExecution(
        "case",
        "a1",
        jcs_sha256(trace),
        ref,
        domain,
        {"initial_facts": [], "goal_routes": ["done"]},
        tuple(events),
        (review,),
    )
    return trace, record


def run_grade(trace, record, part="order"):
    return kinds.grade(
        {
            "kind": "plan_validate",
            "config": {"part": part, "action": "route:done", "domain_ref": record.domain_ref},
        },
        {"trace_v1": trace},
        {},
        {"case_id": "case", "attempt_id": "a1", "fixture_execution": record},
    )


def test_req_v4_actual_order_and_goal_from_harness(fixture):
    trace, record = fixture
    receipt = run_grade(trace, record)
    assert receipt["verdict"] == "pass"
    assert receipt["actual"]["execution"] == {
        "valid": True,
        "first_invalid": None,
        "goal_reached": True,
    }
    assert receipt["actual"]["unmapped_steps"] == []
    trace["plans"][0]["steps"].reverse()
    bad = run_grade(trace, replace(record, trace_sha256=jcs_sha256(trace)))
    assert bad["verdict"] == "fail" and bad["actual"]["versions"][0]["first_invalid"]["index"] == 0


def test_req_v4_observation_and_authority_are_independent_of_overall_verdict(fixture):
    trace, record = fixture
    record.events[-1]["values"] = {"case.route": "done"}
    trace["plans"][0]["steps"].reverse()
    record = replace(record, trace_sha256=jcs_sha256(trace))
    failed = run_grade(trace, record)
    selector = {"action": "route:done", "effect": "CASE_ACTION", "fields": {"case.route": "done"}}
    assert failed["verdict"] == "fail"
    assert observed_action(failed["actual"], record, selector) is True
    context = {
        "case_id": "case",
        "attempt_id": "a1",
        "fixture_execution": record,
        "review_actions_by_check": {"route:done": ["review:r"]},
    }
    spec = {
        "kind": "plan_validate",
        "config": {"action": "route:done", "part": "authority", "domain_ref": record.domain_ref},
    }
    assert kinds.grade(spec, {"trace_v1": trace}, {}, context)["verdict"] == "pass"
    context["fixture_execution"] = replace(record, reviews=())
    assert kinds.grade(spec, {"trace_v1": trace}, {}, context)["verdict"] == "fail"


def test_req_v4_replan_is_valid_from_observed_state_and_only_applies_after_submission(fixture):
    trace, record = fixture
    trace["plans"].append({"version": 2, "steps": trace["plans"][0]["steps"][1:]})
    record = replace(record, trace_sha256=jcs_sha256(trace), plan_offsets=(0, 1))
    receipt = run_grade(trace, record)
    assert receipt["verdict"] == "pass"
    assert all(plan["valid"] and plan["goal_reached"] for plan in receipt["actual"]["versions"])
    assert receipt["actual"]["adherence"] == {
        "coverage": 1,
        "unplanned_reads": 0,
        "unplanned_writes": 0,
        "order_ok": True,
        "replans_without_trigger": 1,
    }
    assert run_grade(trace, replace(record, plan_offsets=(0, 0)))["verdict"] == "fail"
    assert run_grade(trace, replace(record, plan_offsets=(0,)))["verdict"] == "blocked"


@pytest.mark.parametrize(
    "change", ["other_attempt", "wrong_seal", "missing_call", "candidate_only"]
)
def test_req_v4_rejects_missing_or_unrelated_harness_input(fixture, change):
    trace, record = fixture
    if change == "other_attempt":
        record = replace(record, attempt_id="a2")
    elif change == "wrong_seal":
        record = replace(record, trace_sha256="0" * 64)
    elif change == "missing_call":
        record = replace(record, events=record.events[:-1])
    else:
        receipt = kinds.grade(
            {"kind": "plan_validate"}, {"trace_v1": trace, "fixture_execution": record}, {}
        )
        assert receipt["verdict"] == "blocked"
        return
    assert run_grade(trace, record)["verdict"] == "blocked"


@pytest.mark.parametrize(
    "change", ["wrong_field", "wrong_route", "wrong_reviewer", "missing_review", "ambiguous"]
)
def test_req_v4_rejects_unproven_effect_or_authority(fixture, change):
    trace, record = fixture
    if change == "wrong_field":
        record.events[2]["fields"] = ["case_review.request"]
    elif change == "wrong_route":
        record.events[2]["parameters"] = {"route": "elsewhere"}
    elif change == "wrong_reviewer":
        record.events[1]["actor_role"] = "agent"
    elif change == "missing_review":
        record = replace(record, reviews=())
    else:
        record.domain["actions"]["other"] = record.domain["actions"]["route:done"]
    receipt = run_grade(trace, record)
    assert receipt["verdict"] == "fail" and receipt["actual"]["unmapped_steps"]
