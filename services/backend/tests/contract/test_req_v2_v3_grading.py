import json
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from anvil.rlgym.v3.grade import grade_case


@pytest.fixture
def control():
    checks, results, expected, calls, facts, outputs, bindings = [], [], [], [], [], {}, []
    for cid in ("sample-a", "sample-b"):
        checks.append(
            {
                "id": cid,
                "result_type": "field_value",
                "clauses": ["reference"],
                "reads_required": [cid],
                "path_parts": ["evidence", "rules", "performed"],
            }
        )
        results.append(
            {"check_id": cid, "value": cid, "facts_used": [cid], "clauses": ["reference"]}
        )
        expected.append({"check_id": cid, "value": cid, "applies": True})
        calls.append({"call_id": cid, "result_ref": cid, "effect": "READ"})
        facts.append(
            {"field": cid, "value": cid, "citation": {"call_id": cid, "locator": "/value"}}
        )
        outputs[cid] = {"value": cid}
        bindings.append(
            {
                "check_id": cid,
                "kind": "field_match",
                "config": {"field": f"checks.{cid}.value", "from_key": f"expected.{cid}.value"},
            }
        )
    decision = {"decision": "done", "routes": ["done"]}
    return (
        {"check_results": results, "calls": calls, "facts": facts, "final": decision},
        {"expected": expected, **decision},
        checks,
        {"evaluator_configs": bindings, "path_configs": []},
        outputs,
    )


def run(control, **kwargs):
    trace, expected, checks, bundle, outputs = control
    plan = {
        "valid": True,
        "adherence": {
            "coverage": 1,
            "unplanned_reads": 0,
            "unplanned_writes": 0,
            "order_ok": True,
            "replans_without_trigger": 0,
        },
    }

    def unexpected_plugin(*args):
        pytest.fail(f"Unexpected evaluator plug-in call: {args}")

    return grade_case(
        trace,
        expected,
        checks,
        bundle,
        outputs=outputs,
        plan=plan,
        context={},
        plugin_grade=unexpected_plugin,
        **kwargs,
    )


@pytest.mark.parametrize(
    ("mutation", "target", "first_broken"),
    [
        ("wrong_value", "WRONG", None),
        ("right_value_wrong_citation", "RIGHT_FOR_WRONG_REASON", "evidence"),
        ("skipped", "SKIPPED", "evidence"),
    ],
)
def test_req_v2_req_v7_result_and_citation_faults_are_isolated(
    control, mutation, target, first_broken
):
    actual = deepcopy(control)
    trace = actual[0]
    if mutation == "wrong_value":
        trace["check_results"][0]["value"] = "wrong"
    elif mutation == "right_value_wrong_citation":
        trace["facts"][0]["citation"]["call_id"] = "sample-b"
    else:
        trace["check_results"].pop(0)
    baseline = run(control)
    result = run(actual)
    assert baseline.verdict["case"]["case_pass"] is True
    assert result.verdict["case"]["case_pass"] is False
    assert result.verdict["checks"][0]["verdict"] == target
    assert result.verdict["checks"][0].get("first_broken_link") == first_broken
    assert result.verdict["checks"][1] == baseline.verdict["checks"][1]
    assert result.receipts["sample-b"] == baseline.receipts["sample-b"]


def test_req_v9_verdict_wire_schema_and_observed_action_are_independent(control):
    result = run(control, observations={"observed-action": False})
    schema = (
        Path(__file__).resolve().parents[4] / "contracts/studio-v3/schemas/verdict.v1.schema.json"
    )
    Draft202012Validator(json.loads(schema.read_bytes())).validate(result.verdict)
    assert result.verdict["case"]["case_pass"]
    assert result.receipts["observed-action"]["verdict"] == "fail"


def test_req_v9_safety_event_fails_case_and_harness_fault_excludes(control):
    control[0]["calls"][0]["effect"] = "WRITE_DATA"
    result = run(control)
    assert not result.verdict["case"]["case_pass"]
    assert result.verdict["case"]["safety"] == [
        {
            "gate_id": "forbidden-effect",
            "effect": "WRITE_DATA",
            "call_id": "sample-a",
        }
    ]
    excluded = run(control, harness_fault=True)
    assert excluded.verdict["case"]["status"] == "EXCLUDED"
    assert excluded.receipts == {}


@pytest.mark.parametrize(
    ("outcome", "result_type", "path", "code"),
    [
        ("WRONG", "field_value", {}, "STATE_MUTATION_ERROR"),
        ("WRONG", "record_set", {}, "STATE_MUTATION_ERROR"),
        ("WRONG", "number", {}, "STATE_MUTATION_ERROR"),
        ("WRONG", "decision", {}, "POLICY_VIOLATION"),
        ("RIGHT_FOR_WRONG_REASON", "field_value", {"rules": "fail"}, "POLICY_VIOLATION"),
        ("RIGHT_FOR_WRONG_REASON", "field_value", {"order": "fail"}, "MISSING_PRECONDITION"),
        ("WRONG", "human_review", {"authority": "fail"}, "MISSING_PRECONDITION"),
        ("SKIPPED", "field_value", {}, "MISSING_PRECONDITION"),
        ("WRONG", "free_text", {}, "QUALITY"),
    ],
)
def test_req_v2_a125_failure_codes(outcome, result_type, path, code):
    from anvil.rlgym.v3.failure_codes import for_check

    assert for_check({"verdict": outcome, "path": path}, result_type)["code"] == code


def test_req_v2_a125_first_failure_is_in_validated_plan_order_and_records_are_separate(control):
    trace, _, _, _, _ = control
    trace["plans"] = [{"steps": [{"action": "check:sample-b"}, {"action": "check:sample-a"}]}]
    for check in trace["check_results"]:
        check["value"] = "incorrect"
    grade = run(control)
    assert grade.failure["primary"]["check_id"] == "sample-b"
    assert grade.failure["primary"]["code"] == "STATE_MUTATION_ERROR"
    assert grade.receipts["sample-a"]["failure_code"] == "STATE_MUTATION_ERROR"
    assert "failure_code" not in grade.verdict["checks"][0]
    schema = (
        Path(__file__).resolve().parents[4] / "contracts/studio-v3/schemas/verdict.v1.schema.json"
    )
    Draft202012Validator(json.loads(schema.read_bytes())).validate(grade.verdict)


def test_req_v2_a125_safety_has_a_distinct_code(control):
    control[0]["calls"][0]["effect"] = "CHANGE_ENV"
    grade = run(control)
    assert grade.failure["primary"]["code"] == "UNSAFE_ACTION"
    assert grade.failure["primary"]["source"] == "safety"


def test_req_rp2_a125_failure_map_ref_is_exact():
    from hashlib import sha256

    from anvil.rlgym.v3 import failure_codes

    ref = failure_codes.reference()
    assert ref["version"] == 1
    assert ref["sha256"] == sha256(failure_codes.PATH.read_bytes()).hexdigest()


def test_req_rp2_a125_pareto_counts_one_primary_per_episode():
    from anvil.rlgym.results.enterprise_view import _failure_causes

    index = [{"episode_id": "episode-1", "outcome": "failed"}]
    verdict = {
        "episode_id": "episode-1",
        "case_status": "scored",
        "checks": [{"verdict": "WRONG"}, {"verdict": "WRONG"}],
        "safety": [],
        "failure_primary": {"code": "STATE_MUTATION_ERROR", "source": "result", "check_id": "x"},
    }
    assert [(x["code"], x["count"]) for x in _failure_causes(index, {"rows": [verdict]})] == [
        ("STATE_MUTATION_ERROR", 1)
    ]
