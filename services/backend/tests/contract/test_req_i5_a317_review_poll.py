"""A scoped status observation does not grant independent approval."""

from types import SimpleNamespace

import pytest

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import governed_worker, plan_validate


def action(effect, target, *, requires=(), adds=(), fields=()):
    return {
        "effect_class": effect,
        "target": target,
        "target_type": "field",
        "requires": list(requires),
        "adds": list(adds),
        "deletes": [],
        "fields": list(fields),
    }


@pytest.mark.parametrize("status", ["pending_review", "returned_for_rework", "rejected"])
@pytest.mark.parametrize("qualified", [True, False])
def test_only_qualified_status_observation_is_neutral_for_plan_without_approval(status, qualified):
    read = "read-review-status:reviewer"
    domain = {
        "actions": {
            "submit-for-review": action("CASE_ACTION", "submit", adds=["requested"]),
            read: action(
                "READ",
                "status",
                requires=["approved"],
                adds=["confirmed"],
                fields=["review.status"],
            ),
            "route:close_case": action(
                "CASE_ACTION",
                "close",
                requires=["approved", "confirmed"],
                adds=["routed-close_case"],
            ),
        }
    }
    recorder = SimpleNamespace(case_id="case", attempt_id="attempt", domain=domain)
    plan = {
        "version": 1,
        "steps": [{"action": name, "step_id": str(i)} for i, name in enumerate(domain["actions"])],
    }
    problem = {"initial_facts": [], "goal_routes": ["close_case"]}
    submit = {
        "logical_action": "submit-for-review",
        "operation_id": "case.submit_for_review",
        "effect": "CASE_ACTION",
        "arguments": {},
        "facts": {},
        "observed": {"ok": True, "output": {"status": "completed"}},
    }
    observed_status = {
        "logical_action": read,
        "operation_id": "case.read_review_status",
        "effect": "READ",
        "arguments": {},
        "facts": {"review.status": {"value": status, "locator": "/review/status"}},
        "observed": {"ok": True, "output": {"status": "completed", "review": {"status": status}}},
    }
    names = [(submit, "1"), (observed_status, "2"), (observed_status, "3")]
    events = tuple(
        governed_worker._call_event(
            recorder, call, step, review_status_action=read if qualified else None
        )
        for step, call in names
    )
    trace = {
        "plans": [plan],
        "calls": [{"call_id": call, "effect": step["effect"]} for step, call in names],
    }
    execution = plan_validate.FixtureExecution(
        "case", "attempt", jcs_sha256(trace), {}, domain, problem, events, ()
    )
    result = plan_validate.assess(trace, execution, "case", "attempt")
    assert result["adherence"]["order_ok"] is qualified
    assert result["adherence"]["unplanned_reads"] == (0 if qualified else 1)
    assert result["execution"]["goal_reached"] is False
    assert result["actions"] == (
        ["submit-for-review", None, None] if qualified else ["submit-for-review", read, read]
    )

    # Even if a later trace claims a completed close, the missing approval still blocks execution.
    close = {**submit, "logical_action": "route:close_case", "operation_id": "route.close_case"}
    trace["calls"].append({"call_id": "4", "effect": "CASE_ACTION"})
    events += (governed_worker._call_event(recorder, "4", close),)
    execution = plan_validate.FixtureExecution(
        "case", "attempt", jcs_sha256(trace), {}, domain, problem, events, ()
    )
    attempted = plan_validate.assess(trace, execution, "case", "attempt")
    assert attempted["adherence"]["order_ok"] is False
    assert attempted["execution"]["goal_reached"] is False


def test_approval_status_read_still_advances_compiled_step_only_with_approval_atom():
    read = "read-review-status:reviewer"
    domain = {
        "actions": {
            read: action(
                "READ",
                "status",
                requires=["approved"],
                adds=["confirmed"],
                fields=["review.status"],
            )
        }
    }
    recorder = SimpleNamespace(case_id="case", attempt_id="attempt", domain=domain)
    step = {
        "logical_action": read,
        "operation_id": "case.read_review_status",
        "effect": "READ",
        "arguments": {},
        "facts": {"review.status": {"value": "approved", "locator": "/review/status"}},
        "observed": {
            "ok": True,
            "output": {"status": "completed", "review": {"status": "approved"}},
        },
    }
    event = governed_worker._call_event(recorder, "1", step, review_status_action=read)
    assert event["applied"] and event["native_action_id"] == read
    trace = {
        "plans": [{"version": 1, "steps": [{"action": read}]}],
        "calls": [{"call_id": "1", "effect": "READ"}],
    }
    execution = plan_validate.FixtureExecution(
        "case",
        "attempt",
        jcs_sha256(trace),
        {},
        domain,
        {"initial_facts": [], "goal_routes": []},
        (event,),
        (),
    )
    result = plan_validate.assess(trace, execution, "case", "attempt")
    assert result["adherence"]["order_ok"] is False
