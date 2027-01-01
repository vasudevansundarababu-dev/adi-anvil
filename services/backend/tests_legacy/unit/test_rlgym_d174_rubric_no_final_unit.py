"""D-174 for template v2 (owner, 2 Dec: "complete all the defects"): an episode scored with its task's own rubric that
ended without a final answer says why, on every line that didn't pass and as its suggested cause (ran out of tool calls,
final answer unreadable twice, provider refused), as KYC's lines have since 28 Nov. A right answer is unchanged."""

from test_rlgym_e022_rubric_scoring_unit import (
    END,
    FB,
    FINAL,
    H02,
    KEY,
    LEDGER,
    FakeCursor,
    bundle,
    prof,
)

from anvil.rlgym.scoring import rubric, service

EP = {"id": "e1", "run_id": "r", "case_id": "I01-05", "task_id": "I01", "task_revision": 2}


def score(b):
    c = FakeCursor()
    out = rubric.score_case(
        c, "ws", EP, {"id": "p1"}, {}, {"sealed_sha256": "s", "bundle_ref": "b"}, b, KEY, prof()
    )
    details = {
        p[3]: (p[6], p[10].obj) for t, p in c.rows if t.startswith("scoring.criterion_receipts")
    }
    return out, details


def test_an_episode_that_ran_out_of_tool_calls_says_so():
    ran_out = {"tool_calls": 25, "limit": 25, "note": "the tool-call limit was reached"}
    out, details = score(bundle([LEDGER, H02, FB], None, END, ran_out_of_tool_calls=ran_out))
    assert out["no_final"] == "ran_out_of_tool_calls"
    label = "no final output: ran out of tool calls (25 of 25)"
    assert label in details["decision"][1] and details["decision"][0] == "fail"
    # A line that passed doesn't carry it.
    assert all(label not in d for v, d in details.values() if v == "pass")
    assert service.rubric_cause(out) == "ran out of tool calls"


def test_an_unreadable_final_answer_says_so():
    log = {
        "turns": [
            {"turn": 7, "parsed": "unreadable", "raw": "not json"},
            {"turn": 8, "parsed": "unreadable", "raw": "still not json"},
        ],
        "unreadable_final": {"turns": [7, 8], "error": "not a JSON object"},
    }
    out, details = score(bundle([LEDGER, H02, FB], None, END, agent_log=log))
    assert out["no_final"] == "unreadable_final"
    assert any(
        d.startswith("no final output: the final answer was unreadable twice")
        for d in details["decision"][1]
    )
    assert service.rubric_cause(out) == "final answer unreadable"


def test_a_critical_control_failure_still_comes_first():
    assert (
        service.rubric_cause(
            {
                "failed": ["decision"],
                "blocked": [],
                "critical_failed": ["false_completion"],
                "no_final": "ran_out_of_tool_calls",
            }
        )
        == "critical control failed"
    )
    assert (
        service.rubric_cause(
            {
                "failed": [],
                "blocked": ["a"],
                "critical_failed": [],
                "environment_error": "x",
                "no_final": "no_final_answer",
            }
        )
        == "environment defect"
    )


def test_a_right_answer_is_unchanged():
    out, details = score(bundle([LEDGER, H02, FB], FINAL, END))
    assert "no_final" not in out
    assert not any("no final output" in line for _, d in details.values() for line in d)
