"""Decision #120 (owner, 2 Jan 2027): "Filter at grading". A suite whose stored answers were computed before #110 still
expects rule versions not yet in force at the case clock. Grading now applies #110 to the stored answer it loads, with
make_case's own rules: the result is the answer make_case builds with #110, and an answer built with #110 is unchanged.

Fixtures only (the generic grading fixture): no model, database, network or ZEN."""

import copy

import pytest
from test_answers_in_force_unit import LATER, check, intake_with_later_version
from zen_grading_fixture import PLAN

from anvil.rlgym.zen_grading import answers, service

CLOCK = {"now": "2026-12-21T00:00:00", "time_zone": "UTC"}
MAPPED = {**copy.deepcopy(PLAN), "action_mapping": [{
    "trigger": "decision", "value": "Approve", "tools": ["case.refer"], "supports": ["R-ID-NUMBER@1", LATER]}]}


def made(plan, *, with_110, clock=CLOCK["now"]):
    intake = intake_with_later_version()
    rules = {rule.key: rule for rule in intake.rules}
    details = {"R-ID-NUMBER@1": [check({"id_number": "123"})], LATER: [check({"proof_age_days": 11})],
               "R-GUARDIAN@1": [check({"guardian_present": False}, "not_applicable")],
               "R-REFER@1": [check({"agent_referred": True})]}
    case = {"case_id": "C1", "records": {"env.case": [{"case_id": "C1", "clock_now": clock}]}}
    return answers.make_case(case, plan, rules, intake.catalog, {"facts": {}}, intake.many, details, {},
                             parties=[], guidance_versions={},
                             effective=intake.effective if with_110 else None)


def filtered(answer, plan, clock=CLOCK):
    intake = intake_with_later_version()
    return answers.in_force_rows(answer, answers.clock_case("C1", clock), plan, {r.key: r for r in intake.rules},
                            {"facts": {}}, intake.many, intake.effective)


@pytest.mark.parametrize("plan", [PLAN, MAPPED], ids=["plan", "plan-with-action-mapping"])
def test_a_stored_pre_110_answer_becomes_the_answer_make_case_builds_with_110(plan):
    stored = made(plan, with_110=False)
    assert LATER in {row["rule"] for row in stored["rules"]}
    graded = filtered(stored, plan)
    expected = made(plan, with_110=True)
    for field in ("rules", "guidance_rules", "missing_items", "required_actions"):
        assert graded[field] == expected[field], field
    assert [row["answer_evaluation"] for row in graded["rules"]] == [
        f"A-C1-{n:03d}" for n in range(1, len(graded["rules"]) + 1)]


def test_an_answer_built_with_110_or_a_case_past_the_date_is_unchanged():
    with_110 = made(PLAN, with_110=True)
    assert filtered(with_110, PLAN) is with_110
    late = made(PLAN, with_110=False, clock="2026-12-31T00:00:00")
    assert filtered(late, PLAN, {"now": "2026-12-31T00:00:00", "time_zone": "UTC"}) is late
    # No clock on the episode: every version is in force, as answers.in_force reads a missing clock.
    stored = made(PLAN, with_110=False)
    assert filtered(stored, PLAN, None) is stored


def test_grading_filters_at_the_episodes_assignment_clock():
    intake = intake_with_later_version()
    stored = made(PLAN, with_110=False)
    graded = service.in_force_answer(stored, "C1", {"assignment_clock": CLOCK}, PLAN, intake, {"facts": {}})
    assert LATER not in {row["rule"] for row in graded["rules"]}
    assert service.in_force_answer(stored, "C1", {}, PLAN, intake, {"facts": {}}) is stored
