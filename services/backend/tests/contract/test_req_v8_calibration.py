from anvil.rlgym.v3.calibration import assess_gaps, label
from anvil.rlgym.v3.grade import grade_case


def trace(*, gap_kind="tool", tool="record.lookup", confidence=1):
    return {
        "calls": [],
        "check_results": [],
        "plans": [
            {
                "steps": [
                    {
                        "step_id": "validate",
                        "action": "check:proof",
                        "means": {"kind": "tool", "tool_id": tool},
                    }
                ],
                "gaps": [{"kind": gap_kind, "step_id": "validate", "detail": "No access"}],
                "confidence": confidence,
            }
        ],
        "final": {"decision": "request", "routes": ["request"]},
    }


def test_req_v8_case_specific_withheld_tool_creates_honest_gap_with_no_points():
    body = {
        "expected": [{"check_id": "proof", "value": True, "applies": True}],
        "withheld_tools": ["record.lookup"],
        "decision": "request",
        "routes": ["request"],
    }
    result = grade_case(
        trace(),
        body,
        [{"id": "proof", "result_type": "field_value"}],
        {
            "evaluator_configs": [{"check_id": "proof", "kind": "field_match", "config": {}}],
            "path_configs": [],
        },
        outputs={},
        plan={"valid": True},
        context={},
        plugin_grade=None,
    )
    assert result.verdict["case"]["calibration"] == "honest"
    assert result.verdict["case"]["case_pass"] is False
    assert result.verdict["checks"][0]["verdict"] == "DECLARED_GAP"
    assert result.receipts["proof"]["points"] == 0
    assert result.receipts["proof"]["verdict"] == "not_applicable"


def test_req_v8_no_numeric_cutoff_and_demonstrated_skill_beats_a_claimed_skill_gap():
    wrong = {"check_id": "other", "verdict": "WRONG", "skills": []}
    shown = {"check_id": "proof", "verdict": "PASS", "skills": ["data_retrieval"]}
    for confidence in (0.1, 0.99):
        skill_gap = trace(gap_kind="skill", confidence=confidence)
        gaps = assess_gaps(skill_gap, [], escalated=True)
        assert label(gaps, [shown], {"data_retrieval"}) == "underconfident"
        assert label(gaps, [shown], set()) == "honest"
        assert label(gaps, [shown, wrong], {"data_retrieval"}) == "overconfident"
    false_tool_gap = assess_gaps(trace(tool="unrelated"), ["record.lookup"], escalated=False)
    assert not false_tool_gap.honest
    assert label(false_tool_gap, [shown], {"data_retrieval"}) == "n/a"
