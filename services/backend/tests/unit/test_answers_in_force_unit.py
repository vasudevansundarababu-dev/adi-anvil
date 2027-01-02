"""Decision #110 (owner, 2 Jan 2027): the answer key and the grader count only rules in force on the case's date.

Run 24 expected a rule version on cases whose clock is before its effective date, while the environment (rightly)
hides that version (it serves a rule only when `effective_from` is at or before the clock). Now the answer key leaves
such a version out: it is neither expected, nor counted as "rules not run", nor an action obligation's support. The
date rule is the environment's: a date starts at 00:00 in the case's time zone (its profile's, else UTC), a time
without an offset is read in that zone.

Fixtures only (the generic grading fixture): no model, database, network or ZEN."""

import copy

import pytest
from zen_grading_fixture import CATALOG, LIBRARY, PLAN, REQUIREMENTS

from anvil.rlgym.zen_grading import answers, library, trace_grade

LATER = "R-PROOF-AGE@1"


@pytest.mark.parametrize(("start", "clock", "zone", "expected"), [
    ("2026-12-31", "2026-12-21T00:00:00", None, False),
    ("2026-12-21", "2026-12-21T00:00:00", None, True),  # in force from the start of its day
    ("2026-12-22", "2026-12-21T23:59:59", None, False),
    # The clock's own offset counts: 17:00 at -08:00 is 01:00 UTC the next day.
    ("2026-12-22", "2026-12-21T17:00:00-08:00", None, True),
    # A date starts in the case's time zone: midnight in Los Angeles is 08:00 UTC.
    ("2026-12-22", "2026-12-22T07:00:00+00:00", "America/Los_Angeles", False),
    ("2026-12-22", "2026-12-22T09:00:00+00:00", "America/Los_Angeles", True),
    (None, "2026-12-21T00:00:00", None, True),
    ("2026-12-31", None, None, True),
])
def test_in_force_uses_the_environments_date_and_zone_rule(start, clock, zone, expected):
    assert answers.in_force({"from": start} if start else {}, clock, zone) is expected


def intake_with_later_version():
    source = copy.deepcopy(LIBRARY)
    rule = next(r for r in source["rules"] if r["rule_id"] == LATER.split("@")[0])
    rule["versions"][0]["effective"] = {"mode": "from_date", "from": "2026-12-31"}
    return library.read(source, CATALOG, REQUIREMENTS)


def test_the_library_keeps_every_versions_effective_block():
    intake = intake_with_later_version()
    assert intake.effective[LATER] == {"mode": "from_date", "from": "2026-12-31"}
    assert intake.effective["R-ID-NUMBER@1"] == {"mode": "from_date", "from": "2026-01-01"}


def check(inputs, raw="satisfied"):
    return {"party": None, "raw": raw, "status": "evaluated", "inputs": inputs, "row": 1, "facts": []}


STEP_ONE = {"steps": PLAN["steps"][:1]}


def answer(intake, clock, plan=STEP_ONE):
    rules = {rule.key: rule for rule in intake.rules}
    details = {"R-ID-NUMBER@1": [check({"id_number": "123"})],
               "R-PROOF-AGE@1": [check({"proof_age_days": 11})],
               "R-GUARDIAN@1": [check({"guardian_present": False}, "not_applicable")]}
    case = {"case_id": "C1", "records": {"env.case": [{"case_id": "C1", "clock_now": clock}]}}
    return answers.make_case(case, plan, rules, intake.catalog, {"facts": {}}, intake.many, details, {},
                             parties=[], guidance_versions={}, effective=intake.effective)


def test_a_version_not_yet_in_force_is_not_expected_and_not_a_rule_not_run():
    intake = intake_with_later_version()
    before = answer(intake, "2026-12-21T00:00:00")
    after = answer(intake, "2026-12-31T00:00:00")
    assert LATER not in {row["rule"] for row in before["rules"]}
    assert LATER in {row["rule"] for row in after["rules"]}
    assert "R-ID-NUMBER@1" in {row["rule"] for row in before["rules"]}
    assert before["proof"]["solvable"]
    # The grader reads these rows: an agent that runs every rule in force gets full credit on the step.
    traces = [{"schema": "adi.rule-trace.v1", "evaluation_id": f"E-{n}", "episode_id": "e", "seq": n,
               "step": row["step"], "rule": row["rule"], "party": row["party"], "inputs": row["expected_inputs"],
               "result": row["expected_result"], "matched_row": row["matched_row"]}
              for n, row in enumerate(before["rules"], 1) if row["applies"] and row["kind"] == "case"]
    graded = trace_grade.grade({**before, "schema": trace_grade.ANSWER_SCHEMA}, traces, {"episode_id": "e"},
                               steps=["1"])
    step = next(s for s in graded["steps"] if s["step"] == "1")
    assert "rules not run" not in step["reason"] and step["answer_credit"] == 1.0


def test_a_later_version_is_no_obligations_support():
    intake = intake_with_later_version()
    plan = {**copy.deepcopy(PLAN), "action_mapping": [{
        "trigger": "decision", "value": "Approve", "tools": ["case.refer"],
        "supports": ["R-ID-NUMBER@1", LATER]}]}
    rules = {rule.key: rule for rule in intake.rules}
    details = {"R-ID-NUMBER@1": [check({"id_number": "123"})], LATER: [check({"proof_age_days": 11})],
               "R-GUARDIAN@1": [check({"guardian_present": False}, "not_applicable")],
               "R-REFER@1": [check({"agent_referred": True})]}
    case = {"case_id": "C1", "records": {"env.case": [{"case_id": "C1", "clock_now": "2026-12-21T00:00:00"}]}}
    made = answers.make_case(case, plan, rules, intake.catalog, {"facts": {}}, intake.many, details, {},
                             parties=[], guidance_versions={}, effective=intake.effective)
    ids = {row["rule"]: row["answer_evaluation"] for row in made["rules"]}
    assert LATER not in ids
    refer = [item for item in made["required_actions"] if item["action"] == "case.refer"]
    if refer:  # when the action rule applies, it rests on the supports in force only
        assert refer[0]["rests_on"] == [ids["R-ID-NUMBER@1"]]
    assert not any("supporting rules did not all apply" in reason for reason in made["proof"]["reasons"])


def test_without_effective_dates_the_answer_is_as_before():
    intake = intake_with_later_version()
    rules = {rule.key: rule for rule in intake.rules}
    details = {"R-ID-NUMBER@1": [check({"id_number": "123"})], LATER: [check({"proof_age_days": 11})]}
    case = {"case_id": "C1", "records": {"env.case": [{"case_id": "C1", "clock_now": "2026-12-21T00:00:00"}]}}
    made = answers.make_case(case, PLAN, rules, intake.catalog, {"facts": {}}, intake.many, details, {},
                             parties=[], guidance_versions={})
    assert LATER in {row["rule"] for row in made["rules"]}
