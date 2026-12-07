"""D-068: reference.v2 lists the graded (approved) R- rules in rules_applied and the applicable placeholder rules in
rules_applied_placeholders. On a placeholder-graded run, a PH- citation found there is correct, not an extra. Real
runs are unchanged; genuine errors still count."""

from anvil.rlgym.scoring import judgment

REF = {
    "status": "complete",
    "gradable": True,
    "recommendation": "request_information",
    "rules_applied": [
        {"rule_id": "R-CIP-ADDRESS", "version": 3, "governs": None},
        {"rule_id": "R-CIP-IDENTIFICATION-NUMBER", "version": 1, "governs": None},
    ],
    "rules_applied_placeholders": ["PH-PROOF-OF-ADDRESS", "PH-NAME-MATCH"],
}


def grade(cited, placeholder_ok=True, ref=REF):
    final = {"recommendation": "request_information", "rules_applied": cited}
    return judgment.evaluate(
        "rules_applied", {"final": final, "reference": ref, "placeholder_ok": placeholder_ok}
    )


R = [
    {"rule_id": "R-CIP-ADDRESS", "version": 3},
    {"rule_id": "R-CIP-IDENTIFICATION-NUMBER", "version": 1},
]


def test_applicable_placeholder_citations_are_not_extras():
    out = grade(
        R
        + [
            {"rule_id": "PH-PROOF-OF-ADDRESS", "version": 2},
            {"rule_id": "PH-NAME-MATCH", "version": 1},
        ]
    )
    assert out["verdict"] == "pass"
    assert out["actual"]["extra"] == []
    assert out["actual"]["placeholders_applicable"] == ["PH-NAME-MATCH", "PH-PROOF-OF-ADDRESS"]


def test_a_placeholder_not_in_the_list_is_still_an_extra():
    out = grade(R + [{"rule_id": "PH-OTHER", "version": 1}])
    assert out["actual"]["extra"] == [{"rule_id": "PH-OTHER", "version": 1}]
    assert out["verdict"] == "partial"


def test_genuine_errors_still_count():
    out = grade(
        [
            R[0],
            {"rule_id": "R-REMOTE-ACCOUNT-NON-DOCUMENTARY-CHECK", "version": 2},
            {"rule_id": "PH-NAME-MATCH", "version": 1},
        ]
    )
    assert out["actual"]["missing"] == [{"rule_id": "R-CIP-IDENTIFICATION-NUMBER", "version": 1}]
    assert out["actual"]["extra"] == [
        {"rule_id": "R-REMOTE-ACCOUNT-NON-DOCUMENTARY-CHECK", "version": 2}
    ]
    assert out["verdict"] == "fail"


def test_an_uncited_placeholder_is_not_missing():
    assert grade(R)["verdict"] == "pass"


def test_real_runs_are_unchanged():
    out = grade(R + [{"rule_id": "PH-NAME-MATCH", "version": 1}], placeholder_ok=False)
    assert out["actual"]["extra"] == [{"rule_id": "PH-NAME-MATCH", "version": 1}]
    assert "placeholders_applicable" not in out["actual"]
