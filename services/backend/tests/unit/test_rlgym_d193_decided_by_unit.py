"""D-193 (owner 29 Nov, "Yes, go with your recommendation for D-193"; Studio generator 3.3.0): the reference's
decided_by narrows to the rules the outcome turns on (each issue's rules, the rating rules, routing). Passed gate checks
leave decided_by but stay in rules_applied. rules_applied v5 (decisive + decided_by) needs no code change: a missing
decisive rule or a rule that applies to nothing is still off; a gate rule cited or not has no effect."""

import pytest

from anvil.rlgym.catalog import evaluators, judgment_configs
from anvil.rlgym.scoring import judgment

V5 = {"grader": "kyc-judgment.g2.rules_applied", "rules": "decisive", "d184": ["decided_by"]}
CASES = {
    n: c
    for n, c in judgment_configs.d184_known_cases("rules_applied", V5).items()
    if n.startswith("d193_")
}


def line(case):
    lines = judgment_configs.known_case_lines("rules_applied", case, config=V5)
    return judgment.combine(lines)["verdict"], lines["rules_applied.rules_applied_decisive"]


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_d193_known_case_gives_its_expected_verdict_under_rules_applied_v5(name):
    got, ln = line(CASES[name])
    assert got == CASES[name]["expect"], (name, got, ln)


def test_the_d193_cases_cover_what_was_asked():
    assert {c["expect"] for c in CASES.values()} == {"pass", "partial", "fail"}
    assert len(CASES) == 8


def test_a_gate_rule_is_never_missing_and_citing_it_is_not_graded():
    _, ln = line(CASES["d193_right_passed_gate_rule_not_cited"])
    assert ln["actual"]["missing"] == []
    _, ln = line(CASES["d193_right_passed_gate_rule_cited"])
    assert ln["actual"]["not_graded"] == [{"rule_id": "R-KC-GATE-NAME-MATCH", "version": 1}]
    assert ln["actual"]["wrong"] == []


def test_a_missing_issue_or_rating_rule_and_a_rule_applying_to_nothing_are_each_off():
    assert line(CASES["d193_partial_issue_rule_missing"])[1]["actual"]["missing"] == [
        {"rule_id": "R-KC-ISSUE", "version": 1}
    ]
    assert line(CASES["d193_partial_rating_rule_missing"])[1]["actual"]["missing"] == [
        {"rule_id": "R-KC-RATING", "version": 1}
    ]
    assert line(CASES["d193_partial_rule_that_applies_to_nothing"])[1]["actual"]["wrong"] == [
        {"rule_id": "R-KC-APPLIES-TO-NOTHING", "version": 1}
    ]


def test_the_decisive_rules_are_exactly_decided_by_with_the_versions_rules_applied_gives():
    ref = CASES["d193_right_passed_gate_rule_not_cited"]["reference"]
    assert judgment.decisive_rules(ref, decided_by=True) == [
        ("R-KC-ISSUE", 1),
        ("R-KC-RATING", 1),
        ("R-KC-ROUTING", 1),
    ]
    # An empty decided_by is honoured (nothing decisive), not replaced by the issue rules.
    assert judgment.decisive_rules({**ref, "decided_by": []}, decided_by=True) == []


def test_a_new_rules_applied_fix_version_would_carry_the_d193_cases():
    assert set(CASES) <= set(evaluators.fix_known_cases(V5, {}, {}))
