"""Scoped governed replies preserve honest partial grades and safe diagnostics."""

from types import SimpleNamespace
from unittest.mock import Mock

from anvil.rlgym.live import agent
from anvil.rlgym.results.episodes import _terminal_note
from anvil.rlgym.v3 import governed_worker


def completion(text="", finish_reason=None):
    return SimpleNamespace(text=text, finish_reason=finish_reason, tokens_out=0, retries=())


def accepted_gate():
    gate = Mock()
    gate.plans = [{"version": 1}]
    gate.check_tool.return_value = None
    gate.effect.return_value = None
    gate.intercept.return_value = None
    return gate


def test_scored_governed_reply_repairs_two_malformed_answers_without_dispatching_them():
    outputs = iter(
        [
            completion('Planning notes. {"tool":"read.case","args":{}}'),
            completion('{"tool":"read.case","args":{}} {"extra":"bad second object"}'),
            completion('{"tool":"read.case","args":{}}'),
        ]
    )
    conversations = []

    def provider(messages):
        conversations.append([row.copy() for row in messages])
        return next(outputs)

    gate = accepted_gate()
    log = {}
    policy = agent.live_agent(
        provider,
        "Review the case.",
        ["read.case"],
        max_tool_calls=8,
        log=log,
        plan_gate=gate,
        scored_terminal=True,
    )
    assert next(policy) == {"tool": "read.case", "args": {}}
    assert len(conversations) == 3
    assert all("single valid JSON" in frame[-1]["content"] for frame in conversations[1:])
    assert all("single valid JSON" in row["observation_shown"] for row in log["turns"][:2])
    assert 'no "final" or "tool" key' not in log["turns"][0]["observation_shown"]
    gate.intercept.assert_called_once_with("read.case", {})


def test_first_provider_refusal_preserves_exact_preceding_actor_visible_request():
    gate = accepted_gate()
    provider = Mock(return_value=completion('{"tool":"forbidden","args":{}}', "refusal"))
    log = {}
    policy = agent.live_agent(
        provider,
        "Please read the supporting record.",
        [],
        max_tool_calls=8,
        log=log,
        plan_gate=gate,
        scored_terminal=True,
    )
    result = next(policy)
    assert result["terminal"]["code"] == "model_refused"
    assert result["final"] is None
    assert log["model_refusal"] == {"turn": 1, "asked": "Please read the supporting record."}
    assert log["turns"][0]["parsed"] == "refusal"
    gate.intercept.assert_not_called()


def test_invalid_final_is_detected_without_salvaging_route_or_citations():
    value = {
        "disposition": {
            "decision": "close_case",
            "routes": ["close_case"],
            "rationale": "reason",
            "clauses": [],
            "evidence_refs": [],
        },
        "self_checks": ["scope done"],
    }
    assert governed_worker._final_problems(value, {"disposition", "self_checks"}) == [
        "disposition.evidence_refs is not part of the final format",
    ]
    del value["disposition"]["evidence_refs"]
    assert governed_worker._final_problems(value, {"disposition", "self_checks"}) == []


def test_refusal_note_shows_what_was_actually_asked_only_to_admin():
    bundle = {
        "governed_terminal": {"code": "model_refused"},
        "agent_log": {"model_refusal": {"turn": 4, "asked": "Observed user-facing repair prompt."}},
    }
    assert "Observed user-facing repair prompt." not in _terminal_note(bundle, "Old note")
    assert "Observed user-facing repair prompt." in _terminal_note(
        bundle, "Old note", show_prompt=True
    )


def test_scoped_transport_or_integrity_errors_still_propagate_and_never_manufacture_a_grade():
    import pytest

    from anvil.rlgym.common import GymError

    gate = accepted_gate()
    provider = Mock(side_effect=GymError("HASH_MISMATCH", "Native seal differs"))
    policy = agent.live_agent(
        provider, "Review.", [], max_tool_calls=8, plan_gate=gate, scored_terminal=True
    )
    with pytest.raises(GymError, match="Native seal differs"):
        next(policy)


def test_reply_limit_after_an_accepted_plan_returns_a_scored_terminal(monkeypatch):
    monkeypatch.setattr(agent, "turn_guard", lambda _limit: 2)
    provider = Mock(return_value=completion("unreadable"))
    policy = agent.live_agent(
        provider, "Review.", [], max_tool_calls=8, plan_gate=accepted_gate(), scored_terminal=True
    )
    terminal = next(policy)["terminal"]
    assert terminal["code"] == "reply_limit"
    assert provider.call_count == 2
