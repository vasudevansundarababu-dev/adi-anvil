from anvil.rlgym.v3.fixture_trace import build
from anvil.rlgym.v3.plan_validate import assess, observed_action


def test_req_g4_fixture_trace_observes_actual_route_and_read_values():
    row = {
        "case": {"case_id": "fixture", "facts": {"record.field": "pinned"}},
        "truth": {
            "case_id": "fixture",
            "expected": [{"check_id": "record", "value": "pinned", "applies": True}],
            "valid_plan": {"steps": ["read:record.field", "check:record", "route:finish"]},
            "decision": "finish",
            "routes": ["finish"],
        },
        "problem": {"initial_facts": ["available-record.field"], "goal_routes": ["finish"]},
    }
    domain = {
        "actions": {
            "read:record.field": {
                "effect_class": "READ",
                "fields": ["record.field"],
                "target_type": "field",
                "target": "record.field",
                "requires": ["available-record.field"],
                "adds": ["known-record.field"],
                "deletes": [],
            },
            "check:record": {
                "effect_class": "CHECK",
                "fields": ["record.field"],
                "target_type": "check",
                "target": "record",
                "requires": ["known-record.field"],
                "adds": ["checked-record"],
                "deletes": [],
            },
            "route:finish": {
                "effect_class": "CASE_ACTION",
                "fields": ["case.route"],
                "target_type": "route",
                "target": "finish",
                "parameters": {"route": "finish"},
                "requires": ["checked-record"],
                "adds": ["route-finish"],
                "deletes": [],
            },
        },
    }
    checks = [
        {
            "id": "record",
            "reads_required": ["record.field"],
            "clauses": ["reference"],
            "result_type": "field_value",
        }
    ]
    result = build(
        row, {"sha256": "a" * 64}, domain, checks, [], "attempt-1", completion_kind="finish"
    )
    validated = assess(result.trace, result.execution, "fixture", "attempt-1")
    assert validated["execution"]["valid"] and validated["execution"]["goal_reached"]
    assert observed_action(
        validated,
        result.execution,
        {
            "action": "route:finish",
            "effect": "CASE_ACTION",
            "fields": {"case.route": "finish"},
        },
    )
    assert result.outputs["observation/fixture-call-1"] == {"fields": {"record.field": "pinned"}}
    observation = result.metric_observations[-1]
    assert observation["call_id"] == "fixture-call-3"
    assert observation["validation"] == "valid"
    assert observation["completion_kind"] == "finish"
    assert observation["elapsed_ms"] >= 0
    assert result.deferred_checks == ()

    from anvil.rlgym.v3 import dry_run

    incident = {
        "synthetic_control": True,
        "source_case_id": "fixture",
        "operation": "read:record.field",
        "incident": "retryable-read",
    }
    for retry in (True, False):
        interrupted = build(
            row,
            {"sha256": "a" * 64},
            domain,
            checks,
            [],
            "attempt-2",
            completion_kind="finish",
            recovery=incident,
            retry_recovery=retry,
        )
        assert dry_run._telemetry(interrupted)["incidents"] == [incident["incident"]]
        assert dry_run._recovered(interrupted, incident) is retry


def test_req_v5_review_history_records_only_observed_submission_and_independent_decision():
    from anvil.rlgym.v3.fixture_trace import _CaseState

    state = _CaseState(
        "fixture", "attempt-1", ["review"], [{"id": "review", "reviewer_role": "independent"}]
    )
    state.apply("submit-for-review", {"effect_class": "CASE_ACTION"}, "observed-submission")
    assert state.review["history"] == [
        {"status": "pending_review", "call_id": "observed-submission", "by": "agent"}
    ]
    state.apply(
        "review:review",
        {"effect_class": "SET_REVIEW_STATUS", "parameters": {"review_id": "review"}},
        "observed-decision",
    )
    assert state.review["history"][-1] == {
        "status": "approved",
        "call_id": "observed-decision",
        "by": "independent",
    }
    assert state.review["decision_call_id"] == "observed-decision"
