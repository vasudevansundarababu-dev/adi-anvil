"""D-067: KYC Judgment's rationale criterion is a deterministic format check; no model judges its quality (spec §7
calls for a judge from another model family; v8 used gemini-3.8-flash). Every place that shows it says so."""

from anvil.rlgym.results import scorer
from anvil.rlgym.scoring import judgment

LABEL = "format check only (names the decision + cites a rule); quality not judged by a model"


def test_the_rationale_line_carries_the_label():
    line = judgment.evaluate(
        "rationale",
        {
            "final": {
                "recommendation": "ready_for_approval",
                "rationale": "x",
                "rules_applied": [],
            },
            "reference": {"status": "complete", "gradable": True},
        },
    )
    assert line["actual"]["judge"] == LABEL
    assert judgment.RATIONALE_LABEL == LABEL


def test_the_scorer_description_says_so():
    d = scorer.describe({"grader": "kyc-judgment.g2.rationale"}, None)
    assert LABEL in d["scored_by"]
    assert d["judges"] == []
