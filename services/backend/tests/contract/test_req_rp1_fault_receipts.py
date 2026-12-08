from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.v3 import fault_receipts


class RunRows:
    def __init__(self, receipt):
        self.receipt = receipt

    def execute(self, _sql, params):
        result = {"receipt": self.receipt} if params == ("workspace", "run-1") else None
        return SimpleNamespace(fetchone=lambda: result)


def test_req_rp1_fault_rows_preserve_actual_controls_and_never_emit_payloads():
    measured = {
        "case_id": "c1",
        "check_id": "check",
        "fault": "wrong_value",
        "expected": "WRONG",
        "actual": "WRONG",
        "isolated": True,
        "reason": "internal grader text",
        "value": "secret",
    }
    receipt = fault_receipts.seal(
        [measured, {**measured, "actual": "unavailable", "isolated": False}]
    )
    first = fault_receipts.page(RunRows(receipt), "workspace", "run-1", 0, 1)
    assert (
        first["total"] == 2
        and first["next_offset"] == 1
        and first["receipt_sha256"] == receipt["sha256"]
    )
    assert first["rows"] == [
        {key: value for key, value in measured.items() if key not in {"reason", "value"}}
        | {"disposition": "passed"}
    ]
    second = fault_receipts.page(RunRows(receipt), "workspace", "run-1", 1, 1)
    assert second["next_offset"] is None and second["rows"][0]["disposition"] == "unavailable"
    assert fault_receipts.page(RunRows(None), "workspace", "run-1", 0, 1)["status"] == "unavailable"
    with pytest.raises(GymError, match="Run not found"):
        fault_receipts.page(RunRows(receipt), "other-workspace", "run-1", 0, 1)
    receipt["controls"][1]["actual"] = "WRONG"
    with pytest.raises(GymError, match="failed verification"):
        fault_receipts.page(RunRows(receipt), "workspace", "run-1", 0, 1)


def test_req_rp1_synthetic_skill_controls_count_distinct_graded_cases_only():
    from anvil.rlgym.v3 import trace_skills

    n = trace_skills.configuration()["minimum_cases"]
    controls = [
        {
            "case_id": f"observed-{i}",
            "check_id": "check",
            "fault": "wrong_value",
            "expected": "WRONG",
            "actual": "WRONG",
            "isolated": True,
            "skill_verdicts": [{"skill": "tool_call", "verdict": "WRONG"}],
            "failure_code": "STATE_MUTATION_ERROR",
            "failure_source": "result",
            "trajectory_failure": {
                "code": "MISSING_PRECONDITION",
                "source": "path:order",
                "check_id": "private",
            },
        }
        for i in range(n)
    ]
    controls += [
        {**controls[0], "fault": "wrong_order"},
        {**controls[0], "case_id": "unreliable", "isolated": False},
    ]
    result = fault_receipts.seal(controls, source="synthetic_control")
    fetched = fault_receipts.page(RunRows(result), "workspace", "run-1", 0, 2)
    assert fetched["evidence_scope"] == "synthetic_control"
    assert fetched["rows"][0]["failure_code"] == "STATE_MUTATION_ERROR"
    assert fetched["synthetic_skill_profile"]["tool_call"] == {
        "status": "measured",
        "value": 0.0,
        "denominator": n,
        "reason": None,
    }
    assert fetched["synthetic_skill_profile"]["rule_application"]["status"] == "unmeasured"
    assert fault_receipts.synthetic_summary({"fault_controls": result}) is None
    summary = fault_receipts.synthetic_summary(
        {"synthetic_control": True, "fault_controls": result}
    )
    assert summary["failure_counts"] == {"MISSING_PRECONDITION": n + 1}
    assert summary["failure_code_mapping"]["sha256"]
    assert fetched["rows"][0]["trajectory_failure"] == {
        "code": "MISSING_PRECONDITION",
        "source": "path:order",
    }
