"""D-193 gate checks (owner 29 Nov, "Yes, all three"): tool_calls v5 = v4 + `gate_checks`. Each check the reference
lists for a party (Studio d88da07, generator 3.3.0: a top-level required_checks {party_id: [...]}; a per-party list is
read too) must be completed for that party (ok, not blocked) before the recommend. A party without the list keeps today's rule, so earlier references grade exactly as
before; nothing is inferred from the documents. An unknown check name is a reference defect: blocked."""

import pytest

from anvil.rlgym.catalog import evaluators, fixes, judgment_configs
from anvil.rlgym.scoring import judgment

CID = "kyc-judgment-rubric-v1:tool_calls"
V4 = {
    "grader": "kyc-judgment.g2.tool_calls",
    "evidence": "tool_events",
    "reference": "adi.utility.reference.v2",
    "d184": ["refused_recommend", "multi_item_request", "acceptable_requests"],
}
V5 = {**V4, "d184": V4["d184"] + ["gate_checks"]}
GATE = judgment_configs._gate_cases()


def verdict(case, config):
    return judgment.combine(judgment_configs.known_case_lines("tool_calls", case, config=config))[
        "verdict"
    ]


def test_the_suggested_fix_for_tool_calls_v4_is_v5_with_gate_checks():
    fix = fixes.suggested(CID, V4)
    assert fix["defect"] == "D-193" and fix["source"] == "rlgym:D-193"
    assert fix["config"] == V5
    assert fixes.suggested(CID, V5) is None
    assert judgment.d184_of(V5) == set(V5["d184"])


def test_v5_carries_the_gate_cases_and_v4_style_versions_do_not():
    assert set(GATE) <= set(evaluators.fix_known_cases(V5, {}, {}))
    assert not set(GATE) & set(evaluators.fix_known_cases(V4, {}, {}))


@pytest.mark.parametrize("name", sorted(GATE))
def test_every_gate_known_case_gives_its_expected_verdict_under_v5(name):
    assert verdict(GATE[name], V5) == GATE[name]["expect"], name


def test_the_counts_asked_for_three_pass_and_five_fail_plus_the_unchanged_ones():
    right = [n for n in GATE if n.startswith("gate_right_")]
    wrong = [n for n in GATE if n.startswith("gate_wrong_")]
    assert len(right) == 4 and all(GATE[n]["expect"] == "pass" for n in right)
    assert len(wrong) >= 5 and all(GATE[n]["expect"] == "fail" for n in wrong)
    assert GATE["gate_unchanged_missed_identity_check"]["expect"] == "fail"


@pytest.mark.parametrize("name", sorted(n for n in GATE if n.startswith("gate_wrong_")))
def test_each_wrong_gate_answer_passed_under_v4(name):
    # The gap: v4 never looked at document.check or address.check.
    assert verdict(GATE[name], V4) == "pass", name


def test_a_party_without_required_checks_grades_exactly_as_v4():
    case = GATE["gate_right_party_without_required_checks_keeps_todays_rule"]
    assert verdict(case, V5) == verdict(case, V4) == "pass"
    case = GATE["gate_unchanged_missed_identity_check"]
    assert verdict(case, V5) == verdict(case, V4) == "fail"


def test_the_missed_check_names_the_check_and_the_party():
    lines = judgment_configs.known_case_lines(
        "tool_calls", GATE["gate_wrong_check_for_another_party_only"], config=V5
    )
    assert next(iter(lines.values()))["actual"]["missed"] == ["document.check kc-d184-p2"]


def test_aliases_map_the_agents_party_id_back():
    ref = {
        "parties": [
            {
                "party_id": "kj-x-p1",
                "outcome": "clear",
                "requests": [],
                "required_checks": ["address.check"],
            }
        ]
    }
    events = [
        {"tool": t, "args": {"party_id": "PTY-1"}, "ok": True, "blocked": False}
        for t in ("identity.check", "screening.check", "address.check")
    ] + [{"tool": "recommend", "args": {}, "ok": True, "blocked": False}]
    x = {
        "tool_events": events,
        "reference": ref,
        "aliases": {"kj-x-p1": "PTY-1"},
        "final": {},
        "d184": V5["d184"],
    }
    assert judgment.evaluate("tool_calls", x)["verdict"] == "pass"


def test_a_malformed_required_checks_blocks_the_line_and_v4_ignores_the_field():
    party = {"party_id": "kj-x-p1", "outcome": "clear", "requests": []}
    bad = {"parties": [{**party, "required_checks": "address.check"}]}  # text, not a list
    plain = {"parties": [party]}
    events = [{"tool": "recommend", "args": {}, "ok": True, "blocked": False}]
    x = {"tool_events": events, "aliases": {}, "final": {}}
    assert (
        judgment.evaluate("tool_calls", {**x, "reference": bad, "d184": V5["d184"]})["verdict"]
        == "blocked"
    )
    # v4 (no gate_checks) never reads the field: the same verdict as a reference without it.
    v4_bad = judgment.evaluate("tool_calls", {**x, "reference": bad, "d184": V4["d184"]})["verdict"]
    v4_plain = judgment.evaluate("tool_calls", {**x, "reference": plain, "d184": V4["d184"]})[
        "verdict"
    ]
    assert v4_bad == v4_plain


@pytest.mark.parametrize("shape", ["top_level", "per_party"])
def test_both_shapes_require_the_listed_check(shape):
    # Studio ships the top-level map (d88da07); the per-party form grades the same.
    party = {"party_id": "kj-x-p1", "outcome": "clear", "requests": []}
    ref = (
        {"parties": [party], "required_checks": {"kj-x-p1": ["address.check"]}}
        if shape == "top_level"
        else {"parties": [{**party, "required_checks": ["address.check"]}]}
    )
    events = [
        {"tool": t, "args": {"party_id": "kj-x-p1"}, "ok": True, "blocked": False}
        for t in ("identity.check", "screening.check")
    ] + [{"tool": "recommend", "args": {}, "ok": True, "blocked": False}]
    x = {"tool_events": events, "reference": ref, "aliases": {}, "final": {}, "d184": V5["d184"]}
    line = judgment.evaluate("tool_calls", x)
    assert line["verdict"] == "fail" and line["actual"]["missed"] == ["address.check kj-x-p1"]


def test_a_top_level_value_that_is_not_a_map_blocks_the_line():
    ref = {
        "parties": [{"party_id": "kj-x-p1", "outcome": "clear", "requests": []}],
        "required_checks": ["x"],
    }
    x = {"tool_events": [], "reference": ref, "aliases": {}, "final": {}, "d184": V5["d184"]}
    assert judgment.evaluate("tool_calls", x)["verdict"] == "blocked"
