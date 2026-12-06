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


def test_wrong_shaped_entries_are_unverifiable_not_invented():
    trail = [
        "a free-text step",
        {
            "sop_step": "1",
            "status": "done",
            "data_seen": ["app-1"],
            "facts_learnt": ["the applicant is an adult"],
            "rules_applied": ["PH-ID-DOCUMENTS v1"],
        },
    ]
    out = judgment.audit_faithfulness(trail, TRANSCRIPT, {}, [])
    assert out["unverifiable"] == [
        {"sop_step": None, "entry": "a free-text step"},
        {"sop_step": "1", "fact": "the applicant is an adult"},
        {"sop_step": "1", "rule": "PH-ID-DOCUMENTS v1"},
    ]
    assert out["invented"] == [] and out["fact_mismatches"] == [] and out["rules_not_read"] == []
    assert out["critical"] is False


def x(final):
    return {
        "final": final,
        "reference": {"status": "complete", "gradable": True, "parties": []},
        "transcript": TRANSCRIPT,
    }


BASE = {
    "recommendation": "ready_for_approval",
    "rules_applied": [{"rule_id": "R", "version": 1}],
    "assessments": [],
    "notices_considered": [],
    "officer_verification": False,
    "risk_rating": {"required": False},
    "rationale": "Recommendation: ready_for_approval. Rules: R v1.",
}


def test_only_unverifiable_entries_make_faithfulness_partial_not_critical():
    final = {
        **BASE,
        "audit_trail": [
            {"sop_step": "1", "status": "done", "data_seen": ["app-1"], "facts_learnt": ["adult"]}
        ],
    }
    line = judgment.evaluate("audit_faithfulness", x(final))
    assert line["verdict"] == "partial" and line["critical"] is False


def test_an_invented_id_stays_critical():
    final = {
        **BASE,
        "audit_trail": [{"sop_step": "1", "status": "done", "data_seen": ["NEVER-RETURNED"]}],
    }
    line = judgment.evaluate("audit_faithfulness", x(final))
    assert line["verdict"] == "fail" and line["critical"] is True


def test_a_contradicting_fact_fails_not_critical():
    final = {
        **BASE,
        "audit_trail": [
            {
                "sop_step": "1",
                "status": "done",
                "data_seen": ["app-1"],
                "facts_learnt": [{"fact": "state", "value": "approved", "evidence": "app-1"}],
            }
        ],
    }
    line = judgment.evaluate("audit_faithfulness", x(final))
    assert line["verdict"] == "fail" and line["critical"] is False


def test_the_output_contract_fails_on_wrong_shaped_trail_entries():
    final = {
        **BASE,
        "audit_trail": [{"sop_step": "1", "status": "done", "facts_learnt": ["adult"]}],
    }
    line = judgment.evaluate("procedure_output", x(final))
    assert line["verdict"] == "fail"
    assert any("audit_trail" in p and "contract" in p for p in line["actual"]["problems"])
    good = {
        **BASE,
        "audit_trail": [
            {
                "sop_step": "1",
                "status": "done",
                "facts_learnt": [{"fact": "f", "value": "v", "evidence": "app-1"}],
            }
        ],
    }
    assert judgment.evaluate("procedure_output", x(good))["verdict"] == "pass"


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


def test_data_seen_as_one_string_is_unverifiable_not_one_invented_id_per_letter():
    """run-0247: Haiku wrote data_seen as a sentence; the grader walked it letter by letter and flagged each letter as
    an invented id (a false CRITICAL)."""
    trail = [{"sop_step": "1", "status": "done", "data_seen": "application app-1 and its parties"}]
    out = judgment.audit_faithfulness(trail, TRANSCRIPT, {}, [])
    assert out["invented"] == [] and out["critical"] is False
    assert out["unverifiable"] == [
        {"sop_step": "1", "data_seen": "application app-1 and its parties"}
    ]
    final = {**BASE, "audit_trail": trail}
    assert judgment.evaluate("procedure_output", x(final))["verdict"] == "fail"


def test_a_failed_run_can_be_rescored():
    """run-0247 ended 'failed' (every episode errored, six at scoring with their evidence sealed). A failed run is
    finished: its sealed episodes are re-scored like a completed or cancelled run's."""
    import inspect

    from anvil.rlgym.runs import service as runs

    src = inspect.getsource(runs.rescore)
    assert 'run["state"] in ("completed", "cancelled", "failed")' in src


def test_the_run_page_offers_rescore_for_a_failed_run():
    from pathlib import Path

    src = (
        Path(__file__).resolve().parents[4] / "apps/web/src/components/rlgym/Runs.tsx"
    ).read_text()
    assert "['completed', 'cancelled', 'failed'].includes(r.state) && canAct" in src
