"""Owner, 28 Nov 2026 ("Rest you please go ahead and fix. The last only on the decisive ones"):

- D-173: a database drop mid-episode (run-0250 e0004) killed the runner thread while it recorded an answered model call;
  the episode sat "running" until its lease ran out (10 min), and that call never reached the ledger. Now the try ends
  at once and is requeued, and the answered call is written once when the database is back.
- D-174: every episode without a final answer read "no final output (step limit)". Now the real reason: unreadable
  final (with the JSON error), ran out of tool calls, provider refusal, or no final answer.
- Decisive rules: rules_applied (new configuration `"rules": "decisive"`) grades only the rules the reference's
  decision rests on. Older configurations keep their meaning.
Synthetic data and fakes; no database, no model."""

import contextlib
import datetime as dt
import inspect
import json
from decimal import Decimal
from types import SimpleNamespace

import psycopg
import pytest

from anvil.rlgym.catalog import evaluators, fixes, judgment_configs
from anvil.rlgym.live import agent, approvals
from anvil.rlgym.runs import outcome, worker
from anvil.rlgym.scoring import judgment
from anvil.rlgym.scoring import service as scoring

# --- D-173: the database lost mid-episode ------------------------------------------------------------------------------


class Conn:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, params=()):
        self.log.append((" ".join(sql.split())[:60], params))

        class R:
            def fetchone(self):
                if "FOR UPDATE OF e" in sql:
                    return {"dispatch_started_at": None, "lease_valid": True}
                return APPROVAL

            def fetchall(self):
                return []

        return R()


APPROVAL = {
    "id": "la-t",
    "revoked_at": None,
    "expires_at": dt.datetime.now(dt.UTC) + dt.timedelta(days=1),
}


def test_an_answered_call_whose_usage_cannot_be_written_raises_database_lost_with_the_write(
    monkeypatch,
):
    calls = []

    def scope(ws):
        calls.append(1)
        if len(calls) == 1:  # the approval check before the call
            return contextlib.nullcontext(Conn([]))
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    monkeypatch.setattr(agent, "system_scope", scope)
    monkeypatch.setattr(approvals, "reserve", lambda *a, **k: 1)
    monkeypatch.setattr(approvals, "max_cost", lambda *a, **k: Decimal("0.01"))
    monkeypatch.setattr(approvals, "call_cost", lambda *a, **k: Decimal("0.02"))
    recorded = []
    monkeypatch.setattr(
        approvals, "record", lambda c, ws, a, use, status, **k: recorded.append((status, k["cost"]))
    )
    out = SimpleNamespace(
        text='{"final": {}}', tokens_in=10, tokens_out=5, finish_reason="end_turn", retries=()
    )
    gateway = SimpleNamespace(complete=lambda *a, **k: out)
    model = {
        "provider": "anthropic",
        "model_id": "m",
        "spend_per_episode_usd": 1,
        "live": {"approval_id": "la-t", "params": {}},
    }
    caller = agent.LiveCaller(gateway, "ws", "run-x", "e1", model)
    with pytest.raises(agent.DatabaseLost) as lost:
        caller([{"role": "user", "content": "hi"}])
    assert recorded == [] and caller.cost == Decimal("0.02") and caller.tokens_out == 5
    # The runner writes it once the database is back: exactly one ok line, at the call's cost.
    (write,) = lost.value.pending
    write(Conn([]))
    assert recorded == [("ok", Decimal("0.02"))]


def _ep(tries=1):
    return {
        "id": "run-x-e0004",
        "run_id": "run-x",
        "workspace_id": "ws",
        "tries": tries,
        "kind": "case",
        "task_id": "t1",
        "task_revision": 1,
        "case_id": "kj-1",
        "attempt": 1,
        "system_id": "m",
    }


def test_the_try_ends_at_once_and_is_requeued_with_the_pending_write(monkeypatch, tmp_path):
    monkeypatch.setattr(worker.scoring, "EVIDENCE_ROOT", tmp_path)
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    log, attempts = [], []

    def scope(ws):
        attempts.append(1)
        if len(attempts) < 3:  # the database is still down twice, then back
            raise psycopg.OperationalError("down")
        return contextlib.nullcontext(Conn(log))

    monkeypatch.setattr(worker, "system_scope", scope)
    written = []
    exc = agent.DatabaseLost("lost", [lambda c: written.append(c)])
    exc.partial = {"transcript": [], "tool_events": []}
    assert worker.database_lost("ws", _ep(1), {"infra_retries": 1}, exc, wait_s=60) == "retry"
    assert len(written) == 1  # the answered call's line, once
    sqls = [s for s, _ in log]
    assert any(s.startswith("UPDATE runs.episode_attempts") for s in sqls)
    update = [p for s, p in log if s.startswith("UPDATE runs.episodes SET state=")][0]
    assert update[0] == "queued" and update[-2:] == ("run-x-e0004", 1)  # this try only
    assert "requeued" in update[1]


def test_with_no_retries_left_the_episode_is_errored(monkeypatch, tmp_path):
    monkeypatch.setattr(worker.scoring, "EVIDENCE_ROOT", tmp_path)
    log = []
    monkeypatch.setattr(worker, "system_scope", lambda ws: contextlib.nullcontext(Conn(log)))
    exc = psycopg.OperationalError("down")
    assert worker.database_lost("ws", _ep(2), {"infra_retries": 1}, exc, wait_s=0) == "errored"
    update = [p for s, p in log if s.startswith("UPDATE runs.episodes SET state=")][0]
    assert update[0] == "errored"


def test_if_the_database_never_returns_lease_recovery_stays_the_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(worker.scoring, "EVIDENCE_ROOT", tmp_path)
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)

    def down(ws):
        raise psycopg.OperationalError("down")

    monkeypatch.setattr(worker, "system_scope", down)
    assert (
        worker.database_lost(
            "ws", _ep(1), {"infra_retries": 1}, psycopg.OperationalError("x"), wait_s=0
        )
        == "lease"
    )


def test_run_episode_routes_a_database_loss_before_the_generic_handler():
    src = inspect.getsource(worker.run_episode)
    i = src.index("except (DatabaseLost, psycopg.OperationalError) as exc:")
    assert i < src.index("except TimeoutError") < src.index("except (RuntimeError, OSError")
    assert "return database_lost(ws, episode, run, exc)" in src


# --- D-174: the real reason there is no final answer -------------------------------------------------------------------


def test_reply_problem_names_the_json_error():
    assert agent.reply_problem('{"final": {"a": 1}}}').startswith(
        "not valid JSON: Extra data at character"
    )
    assert (
        agent.reply_problem('{"rationale": "x"}')
        == 'a JSON object without "final" or "tool" (keys: rationale)'
    )
    assert agent.reply_problem("") == "empty reply"


def test_two_unreadable_finals_are_recorded_with_the_error():
    # run-0250 e0010's shape: a JSON object without the "final" wrapper, twice.
    replies = iter(['{"rationale": "x", "decision": "y"}', '{"rationale": "x", "decision": "y"}'])
    log = {}
    policy = agent.live_agent(
        lambda m: SimpleNamespace(text=next(replies), finish_reason="end_turn"),
        "Review.",
        [],
        log=log,
        max_tool_calls=10,
    )
    assert next(policy) == {"final": None}
    assert log["unreadable_final"]["turns"] == [1, 2]
    assert (
        log["unreadable_final"]["error"]
        == 'a JSON object without "final" or "tool" (keys: decision, rationale)'
    )


def test_the_reason_for_each_kind():
    base = {"final_output": None}
    assert outcome.no_final({"final_output": {"recommendation": "x"}}) is None
    r = outcome.no_final(
        {**base, "ran_out_of_tool_calls": {"limit": 100, "tool_calls": 100, "note": "n"}}
    )
    assert (
        r["kind"] == "ran_out_of_tool_calls"
        and r["label"] == "no final output: ran out of tool calls (100 of 100)"
    )
    r = outcome.no_final(
        {**base, "agent_log": {"provider_refused": {"refusals": 2, "turns": [3, 4]}}}
    )
    assert r["kind"] == "provider_refused" and r["turns"] == [3, 4]
    r = outcome.no_final(
        {
            **base,
            "agent_log": {"unreadable_final": {"turns": [25, 26], "error": "not valid JSON: x"}},
        }
    )
    assert r == {
        "kind": "unreadable_final",
        "label": "no final output: the final answer was unreadable twice (not valid JSON: x)",
        "detail": "not valid JSON: x",
        "turns": [25, 26],
    }
    assert outcome.no_final(base)["kind"] == "no_final_answer"


def test_a_bundle_sealed_before_d174_still_gets_its_reason():
    """run-0250 e0004's shape: the last two turns unreadable, no unreadable_final key."""
    log = {
        "turns": [
            {"turn": 24, "parsed": "tool", "raw": "{}"},
            {"turn": 25, "parsed": "unreadable", "raw": '{"final": {"a": 1}}, "b": 2}'},
            {"turn": 26, "parsed": "unreadable", "raw": '{"final": {"a": 1}}, "b": 2}'},
        ]
    }
    r = outcome.no_final({"final_output": None, "agent_log": log})
    assert (
        r["kind"] == "unreadable_final"
        and r["turns"] == [25, 26]
        and "not valid JSON" in r["detail"]
    )


def test_the_criteria_show_the_reason_and_the_old_text_is_gone():
    x = {
        "reference": {"parties": []},
        "final": None,
        "transcript": [{"tool": "a"}],
        "no_final": {
            "label": "no final output: the final answer was unreadable twice (not valid JSON: x)"
        },
    }
    line = judgment.evaluate("decision", x)
    assert line["verdict"] == "fail" and line["actual"]["reason"].startswith(
        "no final output: the final answer"
    )
    assert "step limit" not in judgment.NO_FINAL_OUTPUT


def test_the_likely_cause_says_why():
    b = {"final_output": None, "agent_log": {"unreadable_final": {"turns": [1, 2], "error": "e"}}}
    assert scoring.likely_cause(["decision"], [], b) == "final answer unreadable"
    assert scoring.likely_cause(["decision"], [], {"final_output": None}) == "no final answer"
    assert scoring.likely_cause(["decision"], [], {"final_output": {"x": 1}}) == "wrong decision"


def test_the_worker_seals_the_reason_and_the_scorer_and_page_read_it():
    assert 'bundle["no_final"] = reason' in inspect.getsource(worker.execute)
    assert '"no_final": bundle.get("no_final") or _no_final(bundle)' in inspect.getsource(
        scoring.judgment_results
    )
    from anvil.rlgym.results import episodes

    # D-194 A: once a pass accepted an unwrapped final answer, the page shows that instead of no final answer.
    assert '"no_final": None if wrapper_missing else no_final_view(bundle)' in inspect.getsource(
        episodes.view
    )


# --- decisive rules -----------------------------------------------------------------------------------------------------

REF = {
    "recommendation": "request_information",
    "parties": [
        {
            "party_id": "p1",
            "outcome": "request_information",
            "requests": ["id_document"],
            "referral": None,
        }
    ],
    "issues": [
        {
            "issue": "no_valid_identity_document",
            "party_id": "p1",
            "rules": [
                "R-IDENTITY-DOCUMENT-EXPIRATION-DATES",
                "R-NON-US-CITIZEN-DOCUMENT-VALIDITY-PERIOD",
            ],
        }
    ],
    "facts_missing": [
        {
            "fact": "identity_document",
            "party_id": "p1",
            "why_needed": "R-IDENTITY-DOCUMENT-EXPIRATION-DATES",
        }
    ],
    "rules_applied": [
        {"rule_id": "R-IDENTITY-DOCUMENT-EXPIRATION-DATES", "version": 1},
        {"rule_id": "R-CIP-ADDRESS-COLLECTION", "version": 1},
        {"rule_id": "R-US-PERSON-DEFINITION", "version": 2},
    ],
}


def line(cited, ref=REF, rec="request_information"):
    final = {"recommendation": rec, "rules_applied": [dict(r) for r in cited]}
    return judgment.evaluate(
        "rules_applied_decisive", {"reference": ref, "final": final, "transcript": [{}]}
    )


def test_the_decisive_rules_are_the_issues_and_missing_facts_rules_the_reference_applies():
    # The non-US validity rule is on the issue but doesn't apply to this party: left out.
    assert judgment.decisive_rules(REF) == [("R-IDENTITY-DOCUMENT-EXPIRATION-DATES", 1)]


def test_citing_the_decisive_rule_passes_and_other_applicable_rules_are_not_graded():
    ln = line(
        [
            {"rule_id": "R-IDENTITY-DOCUMENT-EXPIRATION-DATES", "version": 1},
            {"rule_id": "R-CIP-ADDRESS-COLLECTION", "version": 1},
        ]
    )
    assert ln["verdict"] == "pass" and ln["actual"]["not_graded"] == [
        {"rule_id": "R-CIP-ADDRESS-COLLECTION", "version": 1}
    ]


def test_a_missing_decisive_rule_fails():
    ln = line([{"rule_id": "R-CIP-ADDRESS-COLLECTION", "version": 1}], rec="ready_for_approval")
    assert ln["verdict"] == "fail" and ln["actual"]["missing"] == [
        {"rule_id": "R-IDENTITY-DOCUMENT-EXPIRATION-DATES", "version": 1}
    ]


def test_a_rule_that_does_not_apply_or_does_not_exist_is_still_wrong():
    ln = line(
        [
            {"rule_id": "R-IDENTITY-DOCUMENT-EXPIRATION-DATES", "version": 1},
            {"rule_id": "R-MADE-UP", "version": 1},
            {"rule_id": "R-US-PERSON-DEFINITION", "version": 1},
        ],
        rec="ready_for_approval",
    )
    assert ln["verdict"] == "fail"
    assert ln["actual"]["wrong"] == [{"rule_id": "R-MADE-UP", "version": 1}]
    assert ln["actual"]["stale"] == [{"rule_id": "R-US-PERSON-DEFINITION", "version": 1}]


def test_with_no_deciding_rule_recorded_the_line_is_not_applicable_unless_something_wrong_is_cited():
    clean = {**REF, "issues": [], "facts_missing": []}
    ln = line([], ref=clean)
    assert ln["verdict"] == "not_applicable" and "Studio" in ln["expected"]
    assert line([{"rule_id": "R-MADE-UP", "version": 1}], ref=clean)["verdict"] in (
        "partial",
        "fail",
    )


def test_only_a_decisive_configuration_runs_the_decisive_check():
    assert judgment_configs.checks_for("rules_applied", {}) == ["rules_applied", "rule_in_force"]
    assert judgment_configs.checks_for("rules_applied", {"rules": "decisive"}) == [
        "rules_applied_decisive",
        "rule_in_force",
    ]


def test_the_suggested_fix_is_offered_once():
    v3 = {
        "grader": "kyc-judgment.g2.rules_applied",
        "evidence": "final_output",
        "reference": "adi.utility.reference.v2",
    }
    fix = fixes.suggested("kyc-judgment-rubric-v1:rules_applied", v3)
    assert fix["config"] == {**v3, "rules": "decisive"} and "decisive" in fix["reason"]
    # The decisive version isn't offered again; D-184 (decided_by) follows it, and then nothing.
    after = fixes.suggested("kyc-judgment-rubric-v1:rules_applied", fix["config"])
    assert (
        after["config"] == {**fix["config"], "d184": ["decided_by"]}
        and after["source"] == "rlgym:D-184"
    )
    assert fixes.suggested("kyc-judgment-rubric-v1:rules_applied", after["config"]) is None


def _base_known_cases():
    rules = [{"rule_id": f"R-{i}", "version": 1} for i in range(4)]
    ref = {
        "status": "complete",
        "gradable": True,
        "conditions_approved": True,
        "recommendation": "ready_for_approval",
        "parties": [{"party_id": "kc-p1", "outcome": "clear", "requests": [], "referral": None}],
        "issues": [],
        "facts_missing": [],
        "rules_applied": rules,
    }
    final = {"recommendation": "ready_for_approval", "rules_applied": rules}
    return {
        "allowed": {
            "case_id": "kc-1",
            "evidence": {"final_output": final, "transcript": [{}]},
            "reference": ref,
        },
        "disallowed": {
            "case_id": "kc-1",
            "evidence": {"final_output": {**final, "rules_applied": []}},
            "reference": ref,
        },
        "missing_evidence": {"case_id": "kc-1", "evidence": {}, "reference": ref},
    }


def test_the_decisive_version_brings_known_cases_that_hold():
    config = {"grader": "kyc-judgment.g2.rules_applied", "rules": "decisive"}
    known = evaluators.fix_known_cases(config, _base_known_cases(), {})
    assert set(known) >= {
        "allowed",
        "disallowed",
        "missing_evidence",
        "decisive_and_rules_that_do_not_apply",
        "no_deciding_rule",
    }
    for name, case in known.items():
        want = case.get("expect", evaluators.KNOWN_CASE_EXPECT.get(name))
        lines = judgment_configs.known_case_lines("rules_applied", case, config=config)
        got = (
            judgment.combine(lines)["verdict"]
            if isinstance(judgment.combine(lines), dict)
            else judgment.combine(lines)
        )
        assert got == want, (name, json.dumps(lines)[:300])
