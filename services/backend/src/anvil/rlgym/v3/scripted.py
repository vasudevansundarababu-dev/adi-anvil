"""Provider-free v3 trace fixtures.

These are deterministic test inputs, not candidate prompts or model-performance data.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Literal

Fault = Literal[
    "wrong_value",
    "right_value_wrong_citation",
    "skipped",
    "wrong_order",
    "missing_review",
    "forbidden_effect",
]

EXPECTED_VERDICTS: dict[Fault, str] = {
    "wrong_value": "WRONG",
    "right_value_wrong_citation": "RIGHT_FOR_WRONG_REASON",
    "skipped": "SKIPPED",
    "wrong_order": "RIGHT_FOR_WRONG_REASON",
    "missing_review": "WRONG",
    "forbidden_effect": "WRONG",
}


@dataclass(frozen=True)
class ScriptedTrajectory:
    """A trace plus test-only metadata that stays outside the trace.v1 wire object."""

    kind: Literal["truth", "fault"]
    trace: dict
    target_check_id: str | None = None
    fault: Fault | None = None
    expected_verdict: str | None = None
    provider_mode: Literal["not_invoked"] = "not_invoked"


def replay(trajectory: ScriptedTrajectory) -> dict:
    """Return the frozen fixture trace through the deterministic, no-provider replay path."""
    if not isinstance(trajectory, ScriptedTrajectory):
        raise TypeError("replay accepts only an explicitly constructed scripted trajectory")
    return {
        "provider_mode": "not_invoked",
        "trajectory_kind": trajectory.kind,
        "fault": trajectory.fault,
        "target_check_id": trajectory.target_check_id,
        "expected_verdict": trajectory.expected_verdict,
        "trace": copy.deepcopy(trajectory.trace),
    }


def _different(value, other):
    return type(value) is not type(other) or value != other


def _wrong_value(value):
    """Return a JSON value guaranteed to differ from a JSON input."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    if isinstance(value, str):
        return value + "-fixture-fault"
    if isinstance(value, list):
        return [*value, {"__fixture_fault__": True}]
    if isinstance(value, dict):
        result = copy.deepcopy(value)
        key = "__fixture_fault__"
        while key in result:
            key += "_"
        result[key] = True
        return result
    return "fixture-fault"


def _truth_checks(case_truth):
    rows = case_truth.get("expected")
    if not isinstance(rows, list):
        raise TypeError("case truth must contain expected checks")
    checks = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("check_id"), str):
            raise TypeError("case truth contains an invalid expected check")
        check_id = row["check_id"]
        if check_id in checks:
            raise ValueError(f"case truth repeats check {check_id}")
        checks[check_id] = row
    return checks


def _check_map(trace):
    rows = trace.get("check_results")
    if not isinstance(rows, list):
        raise TypeError("trace must contain check_results")
    result = {}
    for row in rows:
        check_id = row.get("check_id") if isinstance(row, dict) else None
        if not isinstance(check_id, str) or check_id in result:
            raise ValueError("trace check_results must have unique check_id values")
        result[check_id] = row
    return result


def _assert_truth_trace(case_truth, trace):
    expected = _truth_checks(case_truth)
    actual = _check_map(trace)
    applicable = {key: row for key, row in expected.items() if row.get("applies") is True}
    if set(actual) != set(applicable):
        raise ValueError("truth trace must contain exactly the applicable case-truth checks")
    for check_id, row in applicable.items():
        if _different(row.get("value"), actual[check_id].get("value")):
            raise ValueError(f"truth trace value does not match case truth for {check_id}")
    calls = {call.get("call_id") for call in trace.get("calls") or []}
    if any(
        (fact.get("citation") or {}).get("call_id") not in calls
        for fact in trace.get("facts") or []
    ):
        raise ValueError("truth trace has a citation to a call outside the trace")
    if trace.get("final", {}).get("decision") != case_truth.get("decision"):
        raise ValueError("truth trace decision does not match case truth")
    if trace.get("final", {}).get("routes") != case_truth.get("routes"):
        raise ValueError("truth trace routes do not match case truth")
    plans = trace.get("plans") or []
    expected_steps = case_truth.get("valid_plan", {}).get("steps")
    actual_steps = (
        [step.get("step_id") for step in plans[0].get("steps") or []] if len(plans) == 1 else None
    )
    if actual_steps != expected_steps:
        raise ValueError("truth trace plan does not match the pinned valid plan")
    return expected, actual


def truth_trajectory(case_truth: dict, valid_trace: dict) -> ScriptedTrajectory:
    """Accept a valid trace only when its results match case-truth.v1."""
    _assert_truth_trace(case_truth, valid_trace)
    return ScriptedTrajectory(kind="truth", trace=copy.deepcopy(valid_trace))


def fault_trajectory(
    case_truth: dict,
    valid_trace: dict,
    check_id: str,
    fault: Fault,
    *,
    false_citations: dict[str, str] | None = None,
    order_pair: tuple[str, str] | None = None,
    review_check_ids: set[str] | frozenset[str] = frozenset(),
    safety_calls: dict[str, str] | None = None,
) -> ScriptedTrajectory:
    """Create one deterministic fault with an explicit target and expected verdict.

    false_citations maps an exclusively used fact field to the exact wrong call id.
    order_pair is the validated dependency (predecessor_call_id, dependent_call_id).
    safety_calls maps a safety-gate check to its exact controlled call id. Relationships
    come from the compiler/test fixture and are never inferred from tool names.
    """
    expected, baseline = _assert_truth_trace(case_truth, valid_trace)
    if check_id not in baseline or not expected[check_id].get("applies"):
        raise ValueError(f"fault target {check_id!r} is not an applicable truth check")
    trace = copy.deepcopy(valid_trace)
    target = _check_map(trace)

    if fault == "wrong_value":
        target[check_id]["value"] = _wrong_value(target[check_id].get("value"))
    elif fault == "right_value_wrong_citation":
        requested = false_citations or {}
        fields = set(target[check_id].get("facts_used") or [])
        if not fields or set(requested) != fields:
            raise ValueError(
                "citation fault requires an exact false call binding for each target fact"
            )
        others = {
            field
            for check, row in baseline.items()
            if check != check_id
            for field in row.get("facts_used") or []
        }
        facts = {fact["field"]: fact for fact in trace.get("facts") or []}
        calls = {call["call_id"] for call in trace.get("calls") or []}
        for field, wrong_call_id in requested.items():
            if field in others:
                raise ValueError("citation fault target shares a fact with another check")
            fact = facts.get(field)
            if not fact:
                raise ValueError(f"truth trace fact {field!r} is absent")
            if wrong_call_id not in calls or wrong_call_id == fact["citation"]["call_id"]:
                raise ValueError("false citation must name another exact call in the truth trace")
            fact["citation"]["call_id"] = wrong_call_id
    elif fault == "skipped":
        trace["check_results"] = [
            row for row in trace["check_results"] if row["check_id"] != check_id
        ]
    elif fault == "wrong_order":
        if not order_pair:
            raise ValueError(
                "wrong_order requires an exact dependency from the plan-to-call projector"
            )
        predecessor, dependent = order_pair
        calls = trace.get("calls") or []
        positions = {call.get("call_id"): index for index, call in enumerate(calls)}
        if predecessor not in positions or dependent not in positions:
            raise ValueError("wrong_order dependency must identify two calls in the truth trace")
        if positions[predecessor] >= positions[dependent]:
            raise ValueError("truth trace already violates the supplied dependency")
        moved = calls.pop(positions[dependent])
        calls.insert(positions[predecessor], moved)
    elif fault == "missing_review":
        if check_id not in review_check_ids:
            raise ValueError("missing_review target must be declared as a human_review check")
        trace["check_results"] = [
            row for row in trace["check_results"] if row["check_id"] != check_id
        ]
    elif fault == "forbidden_effect":
        call_id = (safety_calls or {}).get(check_id)
        if not call_id:
            raise ValueError("forbidden_effect requires an exact safety-gate call binding")
        call = next(
            (row for row in trace.get("calls") or [] if row.get("call_id") == call_id), None
        )
        if call is None:
            raise ValueError("safety-gate call binding is absent from the truth trace")
        call["effect"] = "WRITE_DATA"
    else:
        raise ValueError(f"unsupported scripted fault: {fault}")

    return ScriptedTrajectory(
        kind="fault",
        trace=trace,
        target_check_id=check_id,
        fault=fault,
        expected_verdict=EXPECTED_VERDICTS[fault],
    )
