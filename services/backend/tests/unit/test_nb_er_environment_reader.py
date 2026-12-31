"""Task ER coverage using invented environment rows and a scripted K1-style replay."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from zen_grading_fixture import zen_available

from anvil.rlgym.judge import calibration
from anvil.rlgym.judge.prompt import prompt_record
from anvil.rlgym.judge.service import judge_text
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.suite_runs import episode
from anvil.rlgym.suite_runs.mock_agent import EpisodeError
from anvil.rlgym.zen_grading import answers, fact_expr, facts, library, service, trace_grade


def action(operation_id, *, applied=True, output=None, **arguments):
    return {"operation_id": operation_id, "applied": applied, "arguments": arguments, "output": output}


@pytest.mark.parametrize(("unit", "expected"), [("months", 12), ("days", 365)])
def test_argument_span_longest_applied_call_and_as_of(unit, expected):
    span = facts.TRACE_METHODS["argument_span"]
    params = {"operation": ["records.list"], "unit": unit, "as_of": "2026-12-20"}
    short = action("records.list", **{"from": "2026-10-01"})
    long = action("records.list", **{"from": "2025-12-01", "to": "2026-12-01"})
    refused = action("records.list", applied=False)
    assert span({"actions": [long, short, refused, action("other")]}, params) == expected
    assert span({"actions": [short]}, params) == (2 if unit == "months" else 80)


def test_argument_span_missing_call_and_whole_history():
    span = facts.TRACE_METHODS["argument_span"]
    params = {"operation": "records.list"}
    assert span({"actions": []}, params) is None
    assert span({"actions": [action("records.list")]}, params) == float("inf")
    catalog = {"window": {"type": "number", "availability": "episode_evidence"}}
    fmap = {"facts": {"window": {"from": "trace", "method": "argument_span", "parameters": params}}}
    result = facts.episode_facts(fmap, catalog, {}, {"actions": [action("records.list")]})
    assert jcs(result)
    assert result["window"] > 3_652_059


def test_arguments_within_only_considers_applied_matching_calls():
    within = facts.TRACE_METHODS["arguments_within"]
    params = {"operation": "record.find", "allowed": ["name", "region"]}
    good = action("record.find", name="Example", region="North")
    bad = action("record.find", name="Example", extra="other")
    assert within({"actions": [good, {**bad, "applied": False}, action("other", extra=True)]}, params)
    assert not within({"actions": [good, bad]}, params)
    assert within({"actions": []}, params)


def test_recorded_facts_disagree_ignores_unknown_or_equal_facts():
    assert facts.recorded_facts_disagree({"1": {"facts": {"region": "West"}}}, {"region": "East"})
    assert not facts.recorded_facts_disagree(
        {"1": {"facts": {"region": "East", "extra": 1, "unknown": "guess"}}},
        {"region": "East", "unknown": None},
    )
    assert facts.recorded_facts_disagree(
        {"1": {"facts": {"quantity": 0}}, "2": {"facts": {"quantity": 1}}}, {"quantity": 0},
    )
    catalog = {"disagreement": {"type": "boolean", "availability": "episode_evidence"}}
    fmap = {"facts": {"disagreement": {"from": "trace", "method": "recorded_facts_disagree"}}}
    assert facts.check_map(fmap, catalog) == []
    assert facts.episode_facts(
        fmap, catalog, {"1": {"facts": {"region": "West"}}}, {}, case_facts={"region": "East"},
    ) == {"disagreement": True}


def test_time_before_action_uses_simulated_waits_and_first_applied_match():
    elapsed = facts.TRACE_METHODS["time_before_action"]
    params = {"operation": ["handoff.send"], "where": {"queue": "target"}}
    match = action("handoff.send", queue="target")
    trace = {"assignment_clock": {"now": "2026-11-02T10:00:00", "time_zone": "UTC"},
             "actions": [
                 {**match, "applied": False},
                 action("clock.wait", minutes=15),
                 action("handoff.send", queue="somewhere"),
                 action("clock.wait", hours=1, applied=False),
                 action("clock.wait", hours=7, output={"status": "denied"}),
                 action("clock.wait", until="2026-11-02T11:30:00Z"),
                 match,
                 action("clock.wait", hours=8),
                 match,
             ]}
    assert elapsed(trace, params) == 1.5
    assert elapsed({"actions": [match]}, params) == 0
    assert elapsed({"actions": [action("clock.wait", hours=24)]}, params) is None


def test_business_days_between_uses_calendar_data_and_local_dates():
    calendar = {"weekend": [5, 6], "holidays": ["2026-11-09"], "time_zone": "America/Los_Angeles"}
    start, end = "2026-11-06", "2026-11-10T01:00:00-08:00"
    expr = {"business_days_between": [start, end]}
    assert fact_expr.check(expr) == []
    assert fact_expr.evaluate(expr, {}, {"calendar": calendar}) == 2
    assert fact_expr.evaluate({"business_days_between": [end, start, {"const": calendar}]}, {}) == -2
    assert fact_expr.evaluate({"business_days_between": [start, start]}, {}, {"calendar": calendar}) == 0
    assert fact_expr.evaluate(expr, {}) is None
    assert fact_expr.evaluate(expr, {}, {"calendar": {**calendar, "from": "2026-11-08"}}) is None
    assert fact_expr.check({"business_days_between": [start]})


@pytest.mark.parametrize(("name", "expr", "expected", "empty"), [
    ("sent", {"exists": {"rows": "env__handoffs", "where": {"code": "send"}}}, True, False),
    ("routed", {"or": [{"exists": {"rows": "env__referrals",
                                  "test": {"eq": [{"field": "queue"}, {"setup": "target"}]}}},
                       {"exists": {"rows": "env__handoffs",
                                   "test": {"eq": [{"field": "queue"}, {"setup": "target"}]}}}]}, True, False),
    ("latest", {"last": {"values": "env__decisions.choice"}}, "send", None),
    ("complete", {"and": [{"exists": {"rows": "env__requests"}},
                          {"eq": [{"count": {"rows": "env__requests"}},
                                  {"count": {"rows": "env__requests", "test": {"ne": [
                                      {"coalesce": [{"field": "reason"}, {"const": ""}]}, {"const": ""}]}}}]}]},
     True, False),
    ("forbidden", {"exists": {"rows": "env__changes"}}, False, False),
])
def test_environment_expression_patterns(name, expr, expected, empty):
    catalog = {name: {"type": "boolean" if isinstance(expected, bool) else "string",
                      "availability": "episode_evidence"}}
    fmap = {"facts": {name: {"from": "expr", "expr": expr}}, "setup": {"target": "Blue Desk"}}
    rows = {"env__handoffs": [{"code": "send", "queue": "Blue Desk"}], "env__referrals": [],
            "env__decisions": [{"choice": "hold"}, {"choice": "send"}],
            "env__requests": [{"reason": "read supporting note"}], "env__changes": []}
    assert facts.check_map(fmap, catalog) == []
    assert facts.episode_facts(fmap, catalog, {}, {}, env_rows=rows)[name] == expected
    assert facts.episode_facts(fmap, catalog, {}, {}).get(name) == empty


class ReplayBridge:
    def __init__(self):
        self.rows = []
        self.calls = []

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        if path == "/reset":
            self.rows = []
            return {"status": 200, "body": {"observation": {"ready": True, "reset_generation": 7}}}
        if path == "/step":
            assert body["reset_generation"] == 7
            assert body["action"]["operation_id"] == "handoff.send"
            self.rows.append(dict(body["action"]["arguments"]))
            return {"status": 200, "body": {"observation": {"state": "completed", "output": {"status": "completed"}}}}
        assert (method, path) == ("GET", "/state")
        return {"status": 200, "body": {"reset_generation": 7, "collections": {"env.handoffs": self.rows}}}


@pytest.mark.parametrize(("response", "message"), [
    ({"status": 503, "body": {"collections": {}}}, "did not return"),
    ({"status": 200, "body": {"reset_generation": 8, "collections": {}}}, "different episode"),
    ({"status": 200, "body": {}}, "no end state"),
])
def test_end_state_refuses_an_error_or_a_snapshot_for_the_wrong_episode(response, message):
    bridge = MagicMock()
    bridge.call.return_value = response
    with pytest.raises(EpisodeError, match=message):
        episode.Session(bridge, {}, 7, {}).end_state()


def test_scripted_k1_snapshot_replay_feeds_rules_and_mock_judge(monkeypatch):
    assert zen_available(), "The pinned offline ZEN verifier image is required for the replay"
    bridge = ReplayBridge()
    monkeypatch.setattr(episode.content, "load_dataset_episode", lambda *_: (
        {"case": {"sha256": "fixture", "body": {}}}, {},
    ))
    monkeypatch.setattr(episode.content, "check_echo", lambda *_: {})

    def play(session, *_):
        assert session.observation == {"ready": True, "reset_generation": 7}
        act = session.act("handoff.send", {"queue": "Blue Desk"})
        assert act["output"] == {"status": "completed"}
        return {"actions": [act], "outputs": {"1": {
            "finding": "Complete", "rationale": "Forwarded for review", "evaluation_ids": ["E-replay-1"],
        }}}

    case = {"case_id": "example", "case_kind": "person", "records": {"input": [{"internal": "fixture-bank-field"}]}}
    pins = {"environment": {"id": "fixture", "image_digest": "fixture"},
            "dataset": {"id": "fixture", "sha256": "fixture"}, "_template": {}}
    transcript, _ = episode.play(None, "fixture", bridge, {}, pins, "fixture", case, SimpleNamespace(play=play), None)
    transcript["episode_id"] = "replay"
    assert bridge.calls == [("POST", "/reset"), ("POST", "/step"), ("GET", "/state")]
    assert transcript["end_snapshot"] == {"env.handoffs": [{"queue": "Blue Desk"}]}
    kept = json.loads(jcs(transcript))
    assert jcs_sha256(kept) == jcs_sha256(transcript)
    assert jcs_sha256({**kept, "end_snapshot": {}}) != jcs_sha256(kept)
    catalog = {"handoff_required": {"type": "boolean", "availability": "case_data"},
               "sent": {"type": "boolean", "availability": "episode_evidence"},
               "route": {"type": "string", "availability": "episode_evidence"},
               "span": {"type": "number", "availability": "episode_evidence"}}
    fmap = {"facts": {
        "handoff_required": {"from": "setup", "value": True},
        "sent": {"from": "expr", "expr": {"exists": {"rows": "env__handoffs"}}},
        "route": {"from": "expression", "expression": 'env__handoffs[0].queue'},
        "span": {"from": "trace", "method": "argument_span", "parameters": {"operation": "handoff.send"}},
    }}
    rules = [
        library.GradedRule("R-HANDOFF", 1, "R-HANDOFF", "case", "case", None,
                           {"fact": "handoff_required", "op": "eq", "value": True}, None, "", None,
                           facts=["handoff_required"]),
        library.GradedRule("R-ROW", 1, "R-ROW", "case", "action", None,
                           {"fact": "sent", "op": "eq", "value": True}, "Names the receiving desk", "", None),
        library.GradedRule("R-ROUTE", 1, "R-ROUTE", "case", "action", None,
                           {"fact": "route", "op": "eq", "value": "Blue Desk"}, None, "", None),
        library.GradedRule("R-SPAN", 1, "R-SPAN", "case", "action", None,
                           {"fact": "span", "op": "lte", "value": 30}, None, "", None),
    ]
    plan = {"steps": [{"key": "1", "name": "Decide", "rules": [r.key for r in rules],
                       "finding": {"rules": [], "otherwise": "Complete"}, "outcome": True}]}
    intake = SimpleNamespace(catalog=catalog, rules=rules, many=frozenset(), derived={}, guidance={})
    runner = service.zen_runner()
    assert facts.check_map(fmap, catalog) == []
    batch = answers.CaseBatch([case])
    answers.evaluate(batch, intake, plan, fmap, runner, [])
    answer = batch.documents[case["case_id"]]
    rule_traces = [{
        "schema": "adi.rule-trace.v1", "evaluation_id": "E-replay-1", "episode_id": "replay", "seq": 1,
        "step": "1", "rule": "R-HANDOFF@1", "table_sha256": answer["pins"]["rules"]["R-HANDOFF@1"],
        "party": {"id": case["case_id"], "role": "case"}, "inputs": {"handoff_required": True}, "result": "pass",
    }]
    seen = []
    client = MagicMock()
    client.record.return_value = {"provider": "mock", "model": "fixture"}
    client.last_usage = {}

    def complete(_system, user):
        seen.append(user)
        has_desk = "Blue Desk" in user
        assert "fixture-bank-field" not in user
        return json.dumps({"points": [{"id": "R-ROW@1", "match": 1 if has_desk else 0,
                                       "quote": "Blue Desk" if has_desk else ""}]})

    client.complete.side_effect = complete
    version = {
        "id": "fixture",
        "document": {
            "points": [{"id": "R-ROW@1", "text": "Names the receiving desk"}],
            "prompt": prompt_record(),
            "settings": {"match_threshold": 0.8},
        },
    }
    monkeypatch.setattr(service, "calibrated_version", lambda *_: version)
    monkeypatch.setattr(calibration, "judge", lambda _c, _ws, text, points, mock, context, *, threshold: {
        **judge_text(text, points, mock, context, threshold=threshold), "reused": False, "fingerprint": "fixture",
    })
    connection = MagicMock()
    connection.execute.side_effect = lambda _sql, params: SimpleNamespace(fetchone=lambda: {
        "judge_family": params[5], "result": params[7].obj,
    })
    judge = service.library_judge(connection, "fixture", "fixture", plan, "anthropic",
                                  {"google": client}, {"google": client.record()})

    def grade(trace):
        result = service.grade_episode(
            intake, plan, fmap, case, service.step_records(trace), trace, runner,
            judge=judge, answer=answer, rule_traces=rule_traces,
        )
        assert result["graded_by"] == trace_grade.SCHEMA
        return result["steps"][0]["trace_grade"]

    previous = grade({k: v for k, v in kept.items() if k != "end_snapshot"})
    replay = grade(kept)
    assert {row["rule"]: row["status"] for row in previous["episode_rules"]} == {
        "R-ROW@1": "not_satisfied", "R-ROUTE@1": "not_satisfied", "R-SPAN@1": "not_satisfied",
    }
    assert {row["rule"]: row["status"] for row in replay["episode_rules"]} == {
        "R-ROW@1": "satisfied", "R-ROUTE@1": "satisfied", "R-SPAN@1": "not_satisfied",
    }
    assert [row["evaluation_id"] for row in replay["rules_called"]["right"]] == ["E-replay-1"]
    assert previous["guidance"][0]["credit"] == 0
    assert replay["guidance"][0]["credit"] == 1
    assert len(seen) == 6
    assert all("env__handoffs" in user for user in seen[3:])
