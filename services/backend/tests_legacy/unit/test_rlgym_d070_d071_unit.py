"""D-071: a descriptive string inside data_seen is unverifiable, not invented; only an id-shaped item (no spaces)
that was never returned is invented. D-070: process_adherence reads a leading SOP id ("1. Open the case" is step 1,
"8a. ..." is step 8a); procedure_output still fails the format, so the format is penalised once."""

from anvil.rlgym.scoring import judgment

TRANSCRIPT = [
    {
        "tool": "application.read",
        "observation": {
            "ok": True,
            "sequence": 1,
            "output": {"records": [{"application_id": "app-1"}]},
        },
    }
]
REF = {"status": "complete", "gradable": True, "mandatory_steps": ["1", "8", "8a", "10"]}


def faith(items):
    return judgment.audit_faithfulness(
        [{"sop_step": "1", "status": "done", "data_seen": items}], TRANSCRIPT, {}, []
    )


def test_descriptive_strings_in_data_seen_are_unverifiable():
    out = faith(["application.read app-1", "policy.read (45 records)"])
    assert out["invented"] == [] and out["critical"] is False
    assert [u["data_seen"] for u in out["unverifiable"]] == [
        "application.read app-1",
        "policy.read (45 records)",
    ]


def test_an_id_shaped_item_never_returned_is_invented():
    out = faith(["app-1", "DOC-NEVER-SEEN"])
    assert (
        out["invented"] == [{"sop_step": "1", "id": "DOC-NEVER-SEEN"}] and out["critical"] is True
    )


def test_a_leading_sop_id_counts_for_process_adherence():
    trail = [
        {"sop_step": s, "status": "done"}
        for s in ("1. Open the case", "8. Screen", "8a. Customer risk", "10. Recommend")
    ]
    x = {"final": {"audit_trail": trail}, "reference": REF}
    assert judgment.evaluate("process_adherence", x)["verdict"] == "pass"
    assert judgment.sop_id("8a. Customer risk assessment") == "8a"
    assert judgment.sop_id("10. Recommend and route") == "10"
    assert judgment.sop_id(8) == "8"
    assert judgment.sop_id("Open the case") is None


def test_the_format_is_still_penalised_by_procedure_output():
    trail = [{"sop_step": "1. Open the case", "status": "done", "data_seen": "application app-1"}]
    final = {
        "recommendation": "ready_for_approval",
        "rules_applied": [{"rule_id": "R", "version": 1}],
        "assessments": [],
        "notices_considered": [],
        "officer_verification": False,
        "risk_rating": {},
        "rationale": "x",
        "audit_trail": trail,
    }
    assert (
        judgment.evaluate(
            "procedure_output",
            {"final": final, "reference": {"status": "complete", "gradable": True, "parties": []}},
        )["verdict"]
        == "fail"
    )
