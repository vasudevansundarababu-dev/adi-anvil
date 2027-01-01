"""Exercise the governed timeout policy with local fakes only."""

from unittest.mock import Mock

import pytest

from anvil.rlgym.live import agent, gateway


def caller(*effects, enabled=True):
    instance = agent.LiveCaller.__new__(agent.LiveCaller)
    instance.allow_read_timeout_retry = enabled
    instance._read_timeout_retried = False
    instance._call_once = Mock(side_effect=effects)
    instance.read_timeout_events = []
    return instance


def timeout():
    return gateway.ProviderReadTimeout()


def test_read_timeout_retry_reenters_same_governed_money_and_dispatch_boundary_once():
    result = object()
    guarded = caller(timeout(), result, timeout())
    messages = [{"role": "user", "content": "Recorded conversation"}]
    assert guarded(messages) is result
    with pytest.raises(agent.EpisodeStopped, match="already used"):
        guarded(messages)
    assert guarded._call_once.call_count == 3
    assert all(call.args[0] is messages for call in guarded._call_once.call_args_list)


def test_retry_cannot_bypass_fresh_budget_or_deadline_and_legacy_stays_strict():
    guarded = caller(timeout(), agent.CapReached("no remaining approved funds"))
    with pytest.raises(agent.EpisodeStopped, match="approved spend"):
        guarded([])
    assert guarded._call_once.call_count == 2
    legacy = caller(timeout(), object(), enabled=False)
    with pytest.raises(gateway.Ambiguous):
        legacy([])
    assert legacy._call_once.call_count == 1
    unknown_delivery = caller(gateway.Ambiguous("broken partial stream"), object())
    with pytest.raises(gateway.Ambiguous):
        unknown_delivery([])
    assert unknown_delivery._call_once.call_count == 1


def test_agent_stops_on_governed_deadline_before_a_later_reply_can_be_read():
    provider = Mock(side_effect=agent.EpisodeDeadline("Episode time limit reached."))
    log = {}
    result = next(
        agent.live_agent(
            provider, "Do the task.", [], max_tool_calls=10, log=log, governed_timeouts=True
        )
    )
    assert result == {"final": None, "terminal": log["terminal"]}
    assert log["terminal"]["code"] == "episode_deadline"
    assert "Stop" in log["terminal"]["reason"]
    provider.assert_called_once()


def test_episode_screen_note_reads_only_known_terminal_codes():
    from anvil.rlgym.results.episodes import _terminal_note

    assert _terminal_note(None, "Old note") == "Old note"
    assert _terminal_note({"governed_terminal": {"code": "made_up"}}, "Old note") == "Old note"
    assert _terminal_note(
        {"governed_terminal": {"code": "provider_read_timeout", "reason": "private text"}},
        "Old note",
    ) == (
        "The model provider did not answer in time. Gym graded the work recorded before the episode stopped."
    )


def test_typed_wall_limit_stops_dispatch_but_admin_requests_can_still_seal(monkeypatch):
    from anvil.rlgym.runs import openenv

    bridge = Mock()
    bridge.call.return_value = {
        "status": 409,
        "body": {"code": "CONFLICT", "details": {"limit": "wall_seconds"}},
    }
    bridge.ok.side_effect = [
        {"collections": {}},
        {"info": {"sealed_generation": 2, "sealed_sha256": "a" * 64}},
    ]
    now = Mock(return_value=5)
    monkeypatch.setattr(openenv.time, "monotonic", now)
    session = openenv.OpenEnvSession("example", {}, 7, bridge=bridge, governed_deadline=True)
    session._evidence = Mock(return_value={})
    with pytest.raises(agent.EpisodeDeadline, match="Studio reached"):
        session.request({"op": "call", "tool": "read.document"})
    bridge.call.assert_called_once()
    now.return_value = 8
    with pytest.raises(agent.EpisodeDeadline, match="before simulator dispatch"):
        session.request({"op": "call", "tool": "read.document"})
    bridge.call.assert_called_once()
    assert session.request({"op": "state"})["studio_sealed"]["generation"] == 2


def test_late_model_reply_cannot_reach_the_plan_gate(monkeypatch):
    now = Mock(side_effect=[1, 1, 6, 6])
    monkeypatch.setattr(agent.time, "monotonic", now)
    provider = Mock(
        return_value=Mock(text='{"tool":"submit_check","args":{}}', finish_reason=None, retries=())
    )
    gate = Mock()
    gate.check_tool.return_value = None
    log = {}
    actual = next(
        agent.live_agent(
            provider,
            "Do the task.",
            [],
            max_tool_calls=10,
            plan_gate=gate,
            log=log,
            governed_timeouts=True,
            episode_deadline=2,
        )
    )
    assert actual["terminal"]["code"] == "episode_deadline"
    assert log["turns"][0]["parsed"] == "after_episode_deadline"
    gate.intercept.assert_not_called()


def test_removed_pilot_deadline_refuses_before_gateway_is_constructed(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from anvil.rlgym.common import GymError
    from anvil.rlgym.runs import worker
    from anvil.rlgym.v3 import governed_worker

    gateway_factory = Mock()
    monkeypatch.setattr(worker, "GATEWAY_FACTORY", gateway_factory)
    monkeypatch.setattr(worker, "system_scope", lambda _ws: nullcontext(None))
    monkeypatch.setattr(governed_worker, "provider_available", lambda _models: True)
    monkeypatch.setattr(
        governed_worker,
        "resolve_live_grading",
        lambda *_args: SimpleNamespace(actor_procedure={"signed": True}),
    )
    model = {"system_id": "local_model", "version": 2, "live": {"temporary": True}}
    run = {"episode_timeout_s": 600, "execution_mode": "live"}
    manifest = {"models": [model], "episode_deadline_profile": {"wall_seconds": 120}}
    # A-597: a run sealed with the removed pinned pilot deadline cannot start new episodes.
    with pytest.raises(GymError, match="removed pinned pilot deadline"):
        worker._execute_governed(
            "workspace",
            {"system_id": "local_model", "system_version": 2},
            run,
            manifest,
            {},
            {},
            None,
        )
    gateway_factory.assert_not_called()


def test_empty_native_timeout_can_score_without_a_fabricated_plan():
    from anvil.rlgym.plugins.contract import jcs_sha256
    from anvil.rlgym.v3 import plan_validate

    trace = {"plans": [], "check_results": [], "calls": []}
    execution = plan_validate.FixtureExecution(
        "case",
        "attempt",
        jcs_sha256(trace),
        {},
        {"actions": {}},
        {"initial_facts": [], "goal_routes": ["terminal"]},
        (),
        (),
        (),
    )
    with pytest.raises(ValueError, match="harness plan"):
        plan_validate.assess(trace, execution, "case", "attempt")
    partial = plan_validate.assess(trace, execution, "case", "attempt", allow_empty_terminal=True)
    assert partial["versions"] == []
    assert not partial["execution"]["goal_reached"]
