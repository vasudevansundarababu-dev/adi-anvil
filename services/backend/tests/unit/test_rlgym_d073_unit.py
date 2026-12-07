"""D-073: the template's audit_trail description said "performed or skipped", so an agent that wrote status
"performed" followed our words: it counts as "done". The other format checks are unchanged."""

from anvil.rlgym.scoring import judgment

REF = {"status": "complete", "gradable": True, "mandatory_steps": ["1", "8", "10"]}


def adherence(status):
    trail = [{"sop_step": s, "status": status} for s in ("1", "8", "10")]
    return judgment.evaluate(
        "process_adherence", {"final": {"audit_trail": trail}, "reference": REF}
    )


def test_performed_counts_as_done():
    assert adherence("performed")["verdict"] == "pass"
    assert adherence(" Performed ")["verdict"] == "pass"
    assert adherence("done")["verdict"] == "pass"


def test_skipped_and_blocked_still_do_not_count():
    assert adherence("skipped")["verdict"] == "fail"
    assert adherence("blocked")["verdict"] == "fail"
    assert adherence("completed")["verdict"] == "fail"


def test_step_status_normaliser():
    assert judgment.step_status("performed") == "done"
    assert judgment.step_status("DONE") == "done"
    assert judgment.step_status("skipped") == "skipped"
    assert judgment.step_status(None) is None


def test_procedure_output_accepts_performed_and_still_fails_text_data_seen():
    def final(trail):
        return {
            "recommendation": "ready_for_approval",
            "rules_applied": [{"rule_id": "R", "version": 1}],
            "assessments": [],
            "notices_considered": [],
            "officer_verification": False,
            "risk_rating": {},
            "rationale": "x",
            "audit_trail": trail,
        }

    ref = {"status": "complete", "gradable": True, "parties": []}
    ok = [{"sop_step": "1", "status": "performed", "data_seen": ["app-1"]}]
    bad = [{"sop_step": "1", "status": "performed", "data_seen": "app-1"}]
    assert (
        judgment.evaluate("procedure_output", {"final": final(ok), "reference": ref})["verdict"]
        == "pass"
    )
    assert (
        judgment.evaluate("procedure_output", {"final": final(bad), "reference": ref})["verdict"]
        == "fail"
    )
