"""run-0247 (Haiku v9 on KYC Judgment): the agent wrote its audit trail's facts_learnt as plain strings, and
evidence_faithfulness crashed ("'str' object has no attribute 'get'"), so the whole episode errored. A grader takes the
agent's output as it comes: an entry of the wrong shape is graded (a fact that can't be checked against a record is a
mismatch; a rule that can't be read is not read), never a crash. A check that still fails internally yields a blocked
line naming the error, and the other checks still run."""

from anvil.rlgym.scoring import judgment
from anvil.rlgym.scoring import service as scoring

TRANSCRIPT = [
    {
        "tool": "application.read",
        "observation": {
            "ok": True,
            "sequence": 1,
            "output": {"records": [{"application_id": "app-1", "state": "submitted"}]},
        },
    }
]


def test_string_facts_are_mismatches_not_a_crash():
    trail = [
        {
            "sop_step": "1",
            "status": "done",
            "data_seen": ["app-1"],
            "facts_learnt": ["the applicant is an adult"],
        }
    ]
    out = judgment.audit_faithfulness(trail, TRANSCRIPT, {}, [])
    assert out["fact_mismatches"] == [
        {"sop_step": "1", "fact": "the applicant is an adult", "value": None, "evidence": None}
    ]
    assert out["critical"] is False


def test_string_rules_and_entries_are_handled():
    trail = [
        "a free-text step",
        {
            "sop_step": "2",
            "status": "done",
            "data_seen": [],
            "rules_applied": ["PH-ID-DOCUMENTS v1"],
        },
    ]
    out = judgment.audit_faithfulness(trail, TRANSCRIPT, {}, [])
    assert out["rules_not_read"] == [
        {"sop_step": "2", "rule_id": "PH-ID-DOCUMENTS v1", "version": 0}
    ]


def test_a_check_that_fails_internally_is_blocked_and_the_others_run(monkeypatch):
    real = judgment.evaluate

    def boom(check, x):
        if check == "rationale":
            raise TypeError("unexpected shape")
        return real(check, x)

    monkeypatch.setattr(judgment, "evaluate", boom)
    configs = [
        ({"criterion_id": "rationale"}, {"config": {"grader": "kyc-judgment.g2.rationale"}}),
        (
            {"criterion_id": "procedure_output"},
            {"config": {"grader": "kyc-judgment.g2.procedure_output"}},
        ),
    ]
    lines = scoring.judgment_results(
        {},
        {"case_id": "c"},
        {"final_output": {"recommendation": "x"}},
        {"status": "complete"},
        None,
        configs,
    )
    assert lines["rationale.rationale"]["verdict"] == "blocked"
    assert "grader error" in str(lines["rationale.rationale"]["expected"])
    assert lines["procedure_output.procedure_output"]["verdict"] in ("pass", "fail")
