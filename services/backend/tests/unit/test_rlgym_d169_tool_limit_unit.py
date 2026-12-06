"""D-169 (owner, 28 Nov 2026): live episodes stopped after 40 model turns (live_agent's own default), the runner loop
after 80 steps, neither from the template, and the agent was never told its budget. In run-0249 e0001 and e0002 Haiku
made 40 tool calls and was cut before its final answer: final_output null, every criterion fail, score 0.

Fixed:
1. One tool-call limit from the activated template's execution limits (tool_calls, wall_seconds), frozen with the run;
   a stated RL Gym default when the activation has none. The live agent and the runner loop use the same number.
2. The agent is told its budget in the system message, sees how many remain after each result, and is told at its last
   call to give its final answer now.
3. An episode that uses them all without a final answer is recorded "ran out of tool calls" (the likely cause, on the
   episode and in the report). It still scores as a failure.
4. Run-0249 is marked invalid for comparison (additive note; no score rewritten).
Synthetic data, fake sessions and fake model calls; no model is called and no database is used."""

import inspect
from types import SimpleNamespace

import pytest

from anvil.config import ROOT
from anvil.rlgym.common import GymError
from anvil.rlgym.live import agent as live
from anvil.rlgym.runs import limits, worker

# --- 1. the limit ------------------------------------------------------------------------------------------------------


def test_the_default_is_stated_and_is_100():
    assert limits.DEFAULT_TOOL_CALLS == 100
    lim = limits.for_activation({"execution_limits": None})
    assert lim == {"tool_calls": 100, "wall_seconds": None, "source": limits.SOURCE_DEFAULT}
    assert "states no tool-call limit" in limits.SOURCE_DEFAULT
    assert limits.label(lim) == (
        "At most 100 tool calls per episode (RL Gym default (the template activation states no tool-call limit))"
    )


def test_the_templates_limit_wins_when_stated():
    lim = limits.for_activation({"execution_limits": {"tool_calls": 60, "wall_seconds": 900}})
    assert lim == {"tool_calls": 60, "wall_seconds": 900, "source": "template"}
    assert (
        limits.label(lim)
        == "At most 60 tool calls per episode (from the template); at most 900 s per episode"
    )


@pytest.mark.parametrize(
    "doc, want",
    [
        ({}, None),
        ({"limits": {"tool_calls": 100}}, {"tool_calls": 100}),
        (
            {"execution": {"limits": {"tool_calls": 100, "wall_seconds": 1200}}},
            {"tool_calls": 100, "wall_seconds": 1200},
        ),
        ({"limits": {}}, None),
    ],
)
def test_an_activation_document_states_its_limits(doc, want):
    assert limits.from_doc(doc) == want


@pytest.mark.parametrize(
    "bad",
    [
        {"limits": 100},
        {"limits": {"tool_calls": 0}},
        {"limits": {"tool_calls": "100"}},
        {"limits": {"tool_calls": True}},
        {"limits": {"tool_calls": 5000}},
        {"limits": {"wall_seconds": -1}},
    ],
)
def test_a_malformed_limit_is_refused(bad):
    with pytest.raises(GymError) as e:
        limits.from_doc(bad)
    assert e.value.code == "VALIDATION_FAILED"


def test_a_manifest_from_before_d169_gets_the_default():
    assert limits.for_run({})["tool_calls"] == 100
    assert (
        limits.for_run({"limits": {"tool_calls": 7, "wall_seconds": None, "source": "template"}})[
            "tool_calls"
        ]
        == 7
    )


def test_wall_seconds_only_shortens_the_runs_episode_timeout():
    assert limits.episode_seconds(600, {"wall_seconds": None}) == 600
    assert limits.episode_seconds(600, {"wall_seconds": 300}) == 300
    assert limits.episode_seconds(600, {"wall_seconds": 900}) == 600


def test_activation_stores_the_limits_and_the_manifest_freezes_them():
    from anvil.rlgym.catalog import templates
    from anvil.rlgym.runs import service

    src = inspect.getsource(templates.activate)
    assert "execution_limits" in src and "limits.from_doc(doc)" in src
    msrc = inspect.getsource(service)
    assert '"limits": limits.for_activation(act)' in msrc


def test_the_live_agent_and_the_runner_use_the_same_limit():
    src = inspect.getsource(worker.execute)
    assert 'lim = limits.for_run(m.get("template"))' in src
    assert 'max_tool_calls=lim["tool_calls"]' in src
    assert "MAX_STEPS" not in inspect.getsource(worker)
    # live_agent has no turn default of its own any more: the caller always passes the limit.
    params = inspect.signature(live.live_agent).parameters
    assert "max_steps" not in params and params["max_tool_calls"].default is inspect.Parameter.empty


# --- 2. what the agent is told ------------------------------------------------------------------------------------------


class Out(SimpleNamespace):
    finish_reason = "stop"


def fake_model(replies):
    """A model whose replies are given; records every message list it was sent."""
    sent = []

    def call(messages):
        sent.append([dict(m) for m in messages])
        return Out(text=next(replies))

    return call, sent


def drive(policy, obs=None):
    """Play a live_agent generator: every tool call gets `obs`. Returns the actions."""
    actions = [next(policy)]
    while "tool" in actions[-1]:
        try:
            actions.append(policy.send(obs or {"ok": True, "output": {"n": 1}}))
        except StopIteration:
            break
    return actions


def endless(tool='{"tool": "policy.read", "args": {}}'):
    while True:
        yield tool


def test_the_system_message_states_the_budget():
    call, sent = fake_model(iter(['{"final": {"decision": "approve"}}']))
    log = {}
    drive(live.live_agent(call, "Review.", ["policy.read"], max_tool_calls=100, log=log))
    system = sent[0][0]["content"]
    assert "Tool-call budget: you may make at most 100 tool calls in this episode." in system
    assert limits.budget_line(100) in system and log["max_tool_calls"] == 100


def test_each_result_shows_how_many_remain_and_the_last_says_answer_now():
    call, sent = fake_model(endless())
    log = {}
    actions = drive(live.live_agent(call, "Review.", ["policy.read"], max_tool_calls=3, log=log))
    shown = [t["observation_shown"] for t in log["turns"] if "observation_shown" in t]
    assert shown[0].endswith("[Tool calls left: 2 of 3.]")
    assert shown[1].endswith("[Tool calls left: 1 of 3.]")
    assert shown[2].endswith(
        "[Tool calls left: 0 of 3. That was your last tool call. Give your final answer now, as one JSON object "
        '{"final": {...}}.]'
    )
    # Exactly 3 calls were made; the 4th request is not executed and the episode ends without a final answer.
    assert [a for a in actions if "tool" in a] == [{"tool": "policy.read", "args": {}}] * 3
    assert actions[-1] == {"final": None}
    assert (
        log["ran_out_of_tool_calls"]["limit"] == 3
        and log["ran_out_of_tool_calls"]["tool_calls"] == 3
    )
    assert log["ran_out_of_tool_calls"]["cause"] == "ran out of tool calls"


def test_a_final_answer_after_the_last_call_is_kept():
    replies = iter(
        [
            '{"tool": "policy.read", "args": {}}',
            '{"tool": "policy.read", "args": {}}',
            '{"final": {"decision": "escalate"}}',
        ]
    )
    call, _ = fake_model(replies)
    log = {}
    actions = drive(live.live_agent(call, "Review.", ["policy.read"], max_tool_calls=2, log=log))
    assert actions[-1] == {"final": {"decision": "escalate"}}
    assert "ran_out_of_tool_calls" not in log


def test_a_format_nudge_is_not_a_tool_call():
    replies = iter(
        ["not json", '{"tool": "policy.read", "args": {}}', '{"final": {"decision": "approve"}}']
    )
    call, _ = fake_model(replies)
    log = {}
    actions = drive(live.live_agent(call, "Review.", ["policy.read"], max_tool_calls=1, log=log))
    assert actions[-1] == {"final": {"decision": "approve"}} and "ran_out_of_tool_calls" not in log


def test_the_turn_guard_cannot_cut_before_the_tool_budget():
    """Run-0249's defect was a turn cap below the tool budget; the guard is always above it."""
    assert live.turn_guard(100) > 100 + 2


# --- 3. the runner and the honest outcome ----------------------------------------------------------------------------


class Session:
    def __init__(self):
        self.calls, self.closed = 0, False

    def request(self, msg):
        if msg["op"] == "reset":
            return {"ok": True, "user_message": "Review the application."}
        if msg["op"] == "call":
            self.calls += 1
            return {"ok": True, "state": "completed", "output": {"n": self.calls}}
        return {"ok": True}

    def close(self):
        self.closed = True


EPISODE = {
    "id": "run-x-e0001",
    "run_id": "run-x",
    "workspace_id": "ws",
    "kind": "case",
    "task_id": "t1",
    "task_revision": 1,
    "case_id": "kyc-1",
    "attempt": 1,
    "tries": 1,
    "system_id": "mock-a",
    "ts_prompt_id": None,
}


def manifest(template=None):
    return {
        "manifest": {
            "tasks": [],
            "models": [
                {
                    "system_id": "mock-a",
                    "version": 1,
                    "model_id": "mock/endless",
                    "provider": "mock",
                    "config_sha256": "0" * 64,
                }
            ],
            "environment": {"version_id": "env@1"},
            "execution_mode": "mock",
            "note": "test",
            **({"template": template} if template is not None else {}),
        },
        "manifest_sha256": "0" * 64,
    }


def play(monkeypatch, template, policy):
    monkeypatch.setattr(worker.mock_provider, "agent", lambda *a, **k: policy())
    session = Session()
    bundle = worker.execute(
        EPISODE,
        {"episode_timeout_s": 60},
        manifest(template),
        None,
        {"assignment": "Review the application."},
        session_factory=lambda: session,
    )
    return bundle, session


def always_a_tool():
    while True:
        yield {"tool": "policy.read", "args": {}}


def test_runner_seals_only_explicit_validation_and_completion_on_its_own_clock(monkeypatch):
    run_manifest = manifest()
    run_manifest["manifest"]["enterprise_metrics"] = {"scope": "pilot"}
    schema = "rlgym.metric-events.v1"
    observations = [
        {
            "ok": False,
            "metric_observation": {
                "schema": schema,
                "validation": "invalid",
                "recoverable_incident": "synthetic-fault",
            },
        },
        {
            "ok": True,
            "output": {"rows": []},
            "metric_observation": {"schema": schema, "validation": "valid"},
        },
        {
            "ok": True,
            "metric_observation": {
                "schema": schema,
                "validation": "valid",
                "completion_kind": "final",
            },
        },
    ]

    def policy():
        for expected in observations:
            seen = yield {"tool": "policy.read"}
            assert "metric_observation" not in seen and seen["ok"] == expected["ok"]
        yield {"final": {"decision": "recorded"}}

    class MetricSession(Session):
        def request(self, msg):
            if msg["op"] == "call":
                value = observations[self.calls].copy()
                self.calls += 1
                return value
            return super().request(msg)

    monkeypatch.setattr(worker.mock_provider, "agent", lambda *args, **kwargs: policy())
    monotonic_samples = iter(range(0, 700_000_001, 100_000_000))
    monkeypatch.setattr(worker.time, "monotonic_ns", lambda: next(monotonic_samples))
    evidence = worker.execute(
        EPISODE,
        {"episode_timeout_s": 60},
        run_manifest,
        None,
        {"assignment": "Review the application."},
        session_factory=MetricSession,
    )
    assert evidence["enterprise_metric_evidence"] == {
        "schema": schema,
        "first_valid_ms": 300,
        "completion_ms": {"final": 600},
        "first_action_status": "recorded",
        "tool_steps": 3,
        "incidents": ["synthetic-fault"],
        "final_output_ms": 700,
    }


def test_the_runner_stops_a_mock_at_the_templates_limit_and_records_it(monkeypatch):
    bundle, session = play(
        monkeypatch,
        {"limits": {"tool_calls": 5, "wall_seconds": None, "source": "template"}},
        always_a_tool,
    )
    assert session.calls == 5 and bundle["final_output"] is None
    assert bundle["tool_limit"] == {"tool_calls": 5, "wall_seconds": None, "source": "template"}
    assert bundle["ran_out_of_tool_calls"] == limits.ran_out(5, 5, "template")


def test_a_run_from_before_d169_uses_the_default(monkeypatch):
    bundle, session = play(monkeypatch, {}, always_a_tool)
    assert session.calls == 100 and bundle["ran_out_of_tool_calls"]["limit"] == 100
    assert bundle["tool_limit"]["source"] == limits.SOURCE_DEFAULT


def test_an_episode_that_answers_is_not_marked(monkeypatch):
    def three_then_final():
        for _ in range(3):
            yield {"tool": "policy.read", "args": {}}
        yield {"final": {"decision": "approve"}}

    bundle, session = play(
        monkeypatch, {"limits": {"tool_calls": 5, "source": "template"}}, three_then_final
    )
    assert session.calls == 3 and bundle["final_output"] == {"decision": "approve"}
    assert "ran_out_of_tool_calls" not in bundle


def test_ran_out_is_the_likely_cause_and_still_a_failure():
    from anvil.rlgym.scoring import service as scoring

    bundle = {"ran_out_of_tool_calls": limits.ran_out(100, 100, limits.SOURCE_DEFAULT)}
    assert scoring.likely_cause(["decision", "rationale"], [], bundle) == "ran out of tool calls"
    # Without it, the rule is as before.
    assert scoring.likely_cause(["rationale"], [], {}) == "output field wrong"
    assert scoring.likely_cause(["decision"], [], None) == "wrong decision"


def test_the_episode_page_shows_it():
    from anvil.rlgym.results import episodes

    shown = episodes.ran_out_view({"ran_out_of_tool_calls": limits.ran_out(100, 100, "template")})
    assert shown == {
        "limit": 100,
        "tool_calls": 100,
        "limit_source": "template",
        "cause": "ran out of tool calls",
        "note": "Used all 100 tool calls without giving a final answer: scored as a failed episode.",
    }
    assert episodes.ran_out_view({}) is None
    assert "ran_out_view(bundle)" in inspect.getsource(episodes.view)


def test_run_statistics_count_ran_out_episodes():
    from anvil.rlgym.scoring import service as scoring

    src = inspect.getsource(scoring.run_statistics)
    assert '"ran_out_of_tool_calls": 0' in src and "limits.RAN_OUT_CAUSE" in src


# --- 4. run-0249: invalid for comparison --------------------------------------------------------------------------------


MIGRATION = ROOT / "services/backend/migrations/080_rlgym_d169_tool_limits.sql"


def test_the_migration_is_additive_and_the_note_append_only():
    sql = MIGRATION.read_text()
    assert "ALTER TABLE catalog.template_activations ADD COLUMN execution_limits jsonb" in sql
    assert "CREATE TABLE runs.run_validity_notes" in sql
    assert "GRANT SELECT, INSERT ON runs.run_validity_notes TO anvil_app" in sql
    body = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--")).upper()
    for word in ("UPDATE ", "DELETE ", "DROP ", "TRUNCATE"):
        assert word not in body, word
    assert "'run-0249'" in sql and "cut at 40 turns, D-169" in sql
    assert (ROOT / "services/backend/alembic/versions/080_rlgym_d169_tool_limits.py").exists()


def test_a_run_with_a_validity_note_is_not_comparable():
    from anvil.rlgym.runs import service

    note = {"run_id": "run-0249", "note": "Invalid for comparison: cut at 40 turns, D-169"}
    ok, detail = service.validity_check({"run-0249": [note]}, "run-0249", "run-0250")
    assert ok is False and "run-0249" in detail and "D-169" in detail
    assert service.validity_check({}, "run-0250", "run-0251") == (True, None)
    assert '"valid_for_comparison"' in inspect.getsource(service.compare)


def test_the_report_and_the_run_page_show_the_note():
    from anvil.rlgym.results import report
    from anvil.rlgym.runs import service

    assert '"validity_notes": d.validity_notes' in inspect.getsource(report.header)
    assert '"validity_notes": validity_notes(ctx.c, run_id)' in inspect.getsource(service.get_run)


def test_nothing_about_scores_is_rewritten():
    sql = MIGRATION.read_text()
    assert "scoring." not in sql and "runs.episodes" not in sql
