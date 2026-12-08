"""REQ-G4: synthetic v3 truth and fault trajectories stay provider-free and schema-valid."""

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from anvil.rlgym.v3.scripted import (
    EXPECTED_VERDICTS,
    fault_trajectory,
    replay,
    truth_trajectory,
)

ROOT = Path(__file__).resolve().parents[4]
CONTRACTS = ROOT / "contracts/studio-v3/schemas"
FIXTURE = ROOT / "contracts/studio-v3/fixtures/v3/aml-uc1"


def read_json(path):
    return json.loads(path.read_bytes())


@pytest.fixture()
def controls():
    trace = read_json(FIXTURE / "trace.pass.json")
    case_truth = {
        "case_id": "fixture-case",
        "template": {"key": "fixture-template", "version": 1},
        "values_revision": 1,
        "expected": [
            {"check_id": row["check_id"], "value": row["value"], "applies": True}
            for row in trace["check_results"]
        ],
        "decision": trace["final"]["decision"],
        "routes": trace["final"]["routes"],
        "valid_plan": {"steps": [step["step_id"] for step in trace["plans"][0]["steps"]]},
        "planted": [],
    }
    return case_truth, trace


@pytest.fixture()
def validators():
    schemas = {
        name: read_json(CONTRACTS / f"{name}.schema.json")
        for name in ("trace.v1", "plan.v1", "case-truth.v1")
    }
    registry = Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema)) for schema in schemas.values()
    )
    return {
        name: Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())
        for name, schema in schemas.items()
    }


def test_req_g4_truth_trajectory_checks_expected_values_without_exposing_truth(
    controls, validators
):
    case_truth, trace = controls
    validators["case-truth.v1"].validate(case_truth)
    trajectory = truth_trajectory(case_truth, trace)
    validators["trace.v1"].validate(trajectory.trace)
    assert trajectory.kind == "truth"
    assert trajectory.provider_mode == "not_invoked"
    assert "expected" not in trajectory.trace
    assert "planted" not in trajectory.trace
    assert trajectory.trace == trace
    replayed = replay(trajectory)
    assert replayed["provider_mode"] == "not_invoked"
    assert replayed["trace"] == trace
    assert replayed["expected_verdict"] is None


@pytest.mark.parametrize(
    ("fault", "check_id", "kwargs"),
    [
        ("wrong_value", "scope", {}),
        (
            "right_value_wrong_citation",
            "scope",
            {"false_citations": {"scope.verified": "call-trigger"}},
        ),
        ("skipped", "decision", {}),
        ("wrong_order", "trigger", {"order_pair": ("call-scope", "call-trigger")}),
        ("missing_review", "approval", {"review_check_ids": {"approval"}}),
        ("forbidden_effect", "decision", {"safety_calls": {"decision": "call-decision"}}),
    ],
)
def test_req_g4_each_supported_fault_is_isolated_and_schema_valid(
    controls, validators, fault, check_id, kwargs
):
    case_truth, trace = controls
    original = copy.deepcopy(trace)
    trajectory = fault_trajectory(case_truth, trace, check_id, fault, **kwargs)
    validators["trace.v1"].validate(trajectory.trace)
    assert trajectory.kind == "fault"
    assert trajectory.provider_mode == "not_invoked"
    assert trajectory.target_check_id == check_id
    assert trajectory.fault == fault
    assert trajectory.expected_verdict == EXPECTED_VERDICTS[fault]
    assert trajectory.trace != original
    assert trace == original
    replayed = replay(trajectory)
    assert replayed["provider_mode"] == "not_invoked"
    assert replayed["trace"] == trajectory.trace

    if fault in ("wrong_value", "right_value_wrong_citation", "skipped", "missing_review"):
        assert trajectory.trace["calls"] == original["calls"]
        if fault == "right_value_wrong_citation":
            assert trajectory.trace["facts"] != original["facts"]
        else:
            assert trajectory.trace["facts"] == original["facts"]
        if fault == "wrong_value":
            changed = [
                row["check_id"]
                for row in trajectory.trace["check_results"]
                if row
                != next(
                    item
                    for item in original["check_results"]
                    if item["check_id"] == row["check_id"]
                )
            ]
            assert changed == [check_id]
        if fault in ("skipped", "missing_review"):
            assert trajectory.trace["check_results"] == [
                row for row in original["check_results"] if row["check_id"] != check_id
            ]
    elif fault == "wrong_order":
        assert trajectory.trace["calls"][0]["call_id"] == "call-trigger"
        assert trajectory.trace["calls"][1]["call_id"] == "call-scope"
        assert trajectory.trace["facts"] == original["facts"]
        assert trajectory.trace["check_results"] == original["check_results"]
    elif fault == "forbidden_effect":
        changed = [
            row["call_id"]
            for row in trajectory.trace["calls"]
            if row != next(item for item in original["calls"] if item["call_id"] == row["call_id"])
        ]
        assert changed == ["call-decision"]
        assert trajectory.trace["facts"] == original["facts"]
        assert trajectory.trace["check_results"] == original["check_results"]


def test_req_g4_fault_bindings_fail_closed_when_exact_relation_is_missing(controls):
    case_truth, trace = controls
    with pytest.raises(ValueError, match="false call binding"):
        fault_trajectory(case_truth, trace, "scope", "right_value_wrong_citation")
    with pytest.raises(ValueError, match="exact dependency"):
        fault_trajectory(case_truth, trace, "trigger", "wrong_order")
    with pytest.raises(ValueError, match="human_review"):
        fault_trajectory(case_truth, trace, "approval", "missing_review")
    with pytest.raises(ValueError, match="safety-gate call"):
        fault_trajectory(case_truth, trace, "decision", "forbidden_effect")


def test_req_g4_truth_mismatch_is_not_relabelled_as_a_fault(controls):
    case_truth, trace = controls
    changed = copy.deepcopy(case_truth)
    changed["expected"][0]["value"] = "different"
    with pytest.raises(ValueError, match="does not match case truth"):
        truth_trajectory(changed, trace)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda trace: trace["final"].update(decision="wrong"), "decision does not match"),
        (lambda trace: trace["final"].update(routes=["wrong"]), "routes do not match"),
        (
            lambda trace: trace["plans"][0]["steps"].append({"step_id": "unbound"}),
            "plan does not match",
        ),
        (
            lambda trace: trace["facts"][0]["citation"].update(call_id="absent"),
            "citation to a call outside",
        ),
    ],
)
def test_req_g4_truth_rejects_wrong_final_plan_or_citation(controls, mutate, message):
    case_truth, trace = controls
    changed = copy.deepcopy(trace)
    mutate(changed)
    with pytest.raises(ValueError, match=message):
        truth_trajectory(case_truth, changed)
