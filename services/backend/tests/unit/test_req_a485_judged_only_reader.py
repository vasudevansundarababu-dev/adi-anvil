from unittest.mock import MagicMock

import pytest
from zen_grading_fixture import zen_available

from anvil.rlgym.judge import calibration
from anvil.rlgym.judge.families import ANTHROPIC, GOOGLE
from anvil.rlgym.judge.prompt import prompt_record
from anvil.rlgym.judge.providers import MockJudge
from anvil.rlgym.zen_grading import grader, library, service

POINT = "Explains the discrepancy."
RULE = "R-EXPLAIN@1"


def read_check(check, catalog=None):
    return library.read({
        "schema_version": library.FORMAT_WITH_CHECKS,
        "rules": [{"rule_id": "R-EXPLAIN", "versions": [{"version": 1, "requirement_check": check}]}],
    }, {"facts": catalog or []})


@pytest.mark.parametrize("met", [{}, {"met": None}, {"met": {}}], ids=["absent", "null", "empty-object"])
def test_req_a485_reader_requires_a_judged_part_when_met_is_empty(met):
    check = {"kind": "record", **met}
    accepted = read_check({**check, "judged": POINT})
    assert accepted.problems == []
    rule, = accepted.rules
    assert rule.met is None and rule.judged == POINT

    for empty in (check, {**check, "judged": "  "}):
        refused = read_check(empty)
        assert refused.rules == []
        assert refused.problems == [{"rule": RULE, "problem": "met is empty"}]


@pytest.mark.skipif(not zen_available(), reason="The offline ZEN verifier image is not built here")
@pytest.mark.parametrize("kind", ["case", "record", "action"])
def test_req_a485_grades_applicable_judged_only_rules_through_jm(kind, monkeypatch):
    intake = read_check({"kind": kind, "judged": POINT, "when": {"fact": "applies", "op": "eq", "value": True}},
                        [{"id": "applies", "type": "boolean"}])
    rule, = intake.rules
    rules = {rule.key: rule}
    plan = {"steps": [{
        "key": "1", "rules": [RULE], "outcome": True,
        "finding": {
            "rules": [{"when": [{"status": "satisfied"}], "value": "Deterministic finding"}],
            "otherwise": "Complete",
        },
    }]}
    run_zen = service.zen_runner()
    assert service.compile_library(intake, run_zen)["rules"][RULE]["passed"]
    expected = grader.expected(plan, rules, intake.catalog, [
        {"case_id": "in-scope", "facts": {"applies": True}},
        {"case_id": "out-of-scope", "facts": {"applies": False}},
    ], run_zen)
    assert expected["in-scope"]["steps"]["1"]["finding"] == "Complete"

    points = service.judged_points(plan, rules)["1"]
    assert points == [{"id": RULE, "text": POINT, "rule": RULE}]
    version = {"id": "fixture", "document": {
        "points": points, "prompt": prompt_record(),
        "settings": {"match_threshold": 0.8, "agreement_required": 0.95},
    }}
    connection = MagicMock()
    connection.execute.return_value.fetchall.return_value = [version]
    connection.execute.return_value.fetchone.return_value = None
    receipt = {"receipt": {"points": {RULE: {"rate": 1}}}}
    calibration_state = {
        ANTHROPIC: {"passed": True, "calibration": receipt},
        GOOGLE: {"passed": False, "calibration": receipt},
    }
    monkeypatch.setattr(calibration, "calibration_state", lambda *_: calibration_state)

    def query(sql, params):
        cursor = connection.execute.return_value
        if "INSERT INTO catalog.judge_results" in sql:
            row = {"judge_family": params[5], "result": params[7].obj}
            cursor = MagicMock()
            cursor.fetchone.return_value = row
        return cursor

    connection.execute.side_effect = query
    text = "The figures cover different periods."
    client = MockJudge(family=GOOGLE, meaning={RULE: [(text, 0.8)]})
    judge = service.library_judge(connection, "fixture", "fixture", plan, ANTHROPIC,
                                  {GOOGLE: client}, {GOOGLE: client.record()})

    def grade(case_id="in-scope"):
        return grader.grade_case(plan, rules, expected[case_id],
                                 {"1": {"finding": "Complete", "rationale": text}}, judge=judge)

    assert grade()["pending_judge"] == ["1"]
    assert grade("out-of-scope")["judge_requests"] == []
    assert client.calls == 0

    calibration_state[GOOGLE]["passed"] = True
    accepted = grade()
    assert accepted["outcome"]["passed"]
    assert accepted["steps"][0]["parts"] == {"evidence": 1}
    assert accepted["judge_requests"][0]["verdicts"] == {RULE: True}
    assert client.calls == 3

    client.meaning[RULE] = [(text, 0.79)]
    refused = grade()
    assert not refused["outcome"]["passed"]
    assert refused["steps"][0]["parts"] == {"evidence": 0}
    assert refused["judge_requests"][0]["verdicts"] == {RULE: False}
    assert client.calls == 6

    client.meaning[RULE] = [(text, 0.8)]
    client.bad_quote = True
    invalid_quote = grade()
    assert invalid_quote["pending_judge"] == ["1"]
    assert invalid_quote["judge_requests"][0]["undecided"] == [RULE]
    assert client.calls == 9

    client.bad_quote = False
    client.unstable = True
    pending = grade()
    assert pending["score"] is None
    assert pending["judge_requests"][0]["undecided"] == [RULE]
    assert client.calls == 12

    judge = service.library_judge(connection, "fixture", "fixture", plan, ANTHROPIC,
                                  {GOOGLE: client}, {GOOGLE: client.record()}, settled={("1", RULE): True})
    assert grade()["outcome"]["passed"]
    assert client.calls == 12
