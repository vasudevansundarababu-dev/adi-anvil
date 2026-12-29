"""The grade_episode hook: with a pinned case answer, an episode is graded from its rule traces, with ZEN unavailable.

Data is made here, outside any database (principle 25). Nothing here names a template, project, bank or use case.
"""

import pytest
from test_zen_trace_grade_unit import play
from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS

from anvil.rlgym.zen_grading import library, service, trace_grade


class NoZen:
    """A ZEN runner that is not there: any table or expression run fails the test."""

    calls = 0

    def __call__(self, *a, **k):
        NoZen.calls += 1
        raise AssertionError("the trace grader ran a rule table")

    def expressions(self, *a, **k):
        NoZen.calls += 1
        raise AssertionError("the trace grader ran ZEN expressions")


def played(mistake=None):
    ans, traces, episode, records = play(mistake)
    trace = {
        "episode_id": episode["episode_id"],
        "timing": episode["timing"],
        "actions": [
            {
                "operation_id": a["action"],
                "arguments": {"evaluation_ids": a["evaluation_ids"], "items": a.get("items")},
            }
            for a in episode["actions"]
        ],
    }
    records["2"]["evaluation_ids"] = episode["decision"]["evaluation_ids"]
    return ans, traces, trace, records


def grade(mistake=None, judge=lambda *a, **k: 1.0):
    ans, traces, trace, records = played(mistake)
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    case = {"case_id": "C", "case_kind": "adult", "records": {}}
    return service.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        case,
        records,
        trace,
        NoZen(),
        judge=judge,
        answer=ans,
        rule_traces=traces,
    )


def test_hook_grades_from_traces_without_zen():
    NoZen.calls = 0
    rolled = grade()
    assert NoZen.calls == 0
    assert rolled["graded_by"] == trace_grade.SCHEMA
    assert rolled["score"] == 1 and rolled["outcome"]["passed"] is True
    assert [s["step"] for s in rolled["steps"]] == ["1", "2"]
    # Path 3 read the episode's own evidence: the step record's flag and the applied referral.
    rows = {e["rule"]: e for e in rolled["steps"][1]["trace_grade"]["episode_rules"]}
    assert rows["R-FLAG@1"]["right"] is True and rows["R-REFER@1"]["right"] is True


@pytest.mark.parametrize("mistake", ["wrong_value", "missing_rule", "extra_rule", "no_rule_behind"])
def test_hook_marks_each_planted_mistake(mistake):
    rolled = grade(mistake)
    assert rolled["score"] < 1


def test_hook_unapplied_referral_is_not_done():
    ans, traces, trace, records = played()
    for call in trace["actions"]:
        if call["operation_id"] == "case.refer":
            call["applied"] = False
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    rolled = service.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        {"case_id": "C", "case_kind": "adult", "records": {}},
        records,
        trace,
        NoZen(),
        judge=lambda *a, **k: 1.0,
        answer=ans,
        rule_traces=traces,
    )
    rows = {e["rule"]: e for e in rolled["steps"][1]["trace_grade"]["episode_rules"]}
    assert rows["R-REFER@1"]["right"] is False
    assert rolled["outcome"]["passed"] is False  # a required action not taken: not solved
