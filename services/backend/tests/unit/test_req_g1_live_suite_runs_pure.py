"""G1 without a database: the judge family rule for live runs, the live gate's refusals, and the model's instructions
carrying no reference play or right answer. No network, no key."""

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.judge.families import choose_judge, judge_family_for, maker_family
from anvil.rlgym.live import gateway
from anvil.rlgym.suite_runs import live

JUDGES = {"anthropic": {"model": "claude-judge"}, "google": {"model": "gemini-judge"}}


@pytest.mark.parametrize(
    ("provider", "model_id", "agent", "judge"),
    [
        ("anthropic", "claude-sonnet-5-5", "anthropic", "google"),
        ("vertex", "claude-opus-5-5", "anthropic", "google"),  # a Claude model on Vertex is still Anthropic's
        ("google", "gemini-3.8-pro", "google", "anthropic"),
        ("vertex", "gemini-3.8-flash", "google", "anthropic"),
        ("openai", "gpt-6", "openai", "anthropic"),
        ("together", "meta-llama/Llama-5-70B", "meta", "anthropic"),
    ],
)
def test_req_g1_no_model_judges_its_own_family(provider, model_id, agent, judge):
    run = {"agent": {"live": {"approval_id": "la-x"}, "provider": provider, "model_id": model_id,
                     "family": maker_family(provider, model_id)}}
    assert live.agent_family(run) == agent
    family, _ = choose_judge(live.agent_family(run), JUDGES)
    assert family == judge == judge_family_for(agent) and family != agent


def test_req_g1_mock_run_family_unchanged():
    assert live.agent_family({"agent": {"config": {"mode": "scripted"}}}) == "mock"
    assert live.agent_family({"agent": {"config": {"mode": "scripted", "family": "anthropic"}}}) == "anthropic"
    assert not live.is_live({"agent": {"config": {}}}) and live.wants_live({"model": {"system_id": "x"}})
    assert not live.wants_live({"model": "mock"})


def test_req_g1_live_runs_use_only_their_pinned_judge(monkeypatch):
    mock = object()
    assert live.judges_for({"agent": {"config": {}}}, mock, {"m": 1}) == (mock, {"m": 1})
    pin = {"family": "google", "provider": "google", "model": "gemini-judge", "approval_id": "la-j"}
    run = {"id": "r-1", "workspace_id": "w-1", "agent": {"live": {"approval_id": "la-x"}}, "judge": {"live": pin}}
    monkeypatch.setattr("anvil.rlgym.judge.providers.configured_judges", lambda: {"google": {"model": "other"}})
    clients, configured = live.judges_for(run, mock, {}, allow_live=True)
    assert configured == {"google": {"provider": "google", "model": "gemini-judge", "route": "direct-api"}}
    assert isinstance(clients["google"], live.JudgeGate) and clients["google"].model == "gemini-judge"
    assert isinstance(clients["anthropic"], live._Refused)  # no confirmed judge for that family
    refused, _ = live.judges_for(run, mock, {}, allow_live=False)
    assert isinstance(refused["google"], live._Refused)
    assert refused["google"].record() == clients["google"].record()  # saved verdicts are still reused
    with pytest.raises(GymError, match="paid calls"):
        refused["google"].complete("s", "u")


def test_req_g1_the_gate_refuses_a_changed_judge_model_before_any_call(monkeypatch):
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    monkeypatch.setattr("anvil.rlgym.judge.providers.configured_judges",
                        lambda: {"google": {"model": "gemini-newer", "key_set": True}})
    called = []
    monkeypatch.setattr("anvil.rlgym.judge.providers.live_judge", lambda *a: called.append(a))
    gate = live.JudgeGate({"family": "google", "provider": "google", "model": "gemini-judge", "approval_id": "la-j"},
                          "w-1", "r-1", {})
    with pytest.raises(GymError, match="not the judge model this run was confirmed with"):
        gate.complete("s", "u")
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    with pytest.raises(GymError, match="disabled"):
        gate.complete("s", "u")
    assert called == []


def test_req_g1_gateway_refuses_without_the_live_flag(monkeypatch):
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    with pytest.raises(GymError, match="no key was read"):
        gateway.Gateway()


def test_req_g1_instructions_carry_the_procedure_only():
    template = {
        "steps": [{"name": "Read", "result_kind": "data_read", "mandatory": True, "needs_first": []},
                  {"name": "Decide", "result_kind": "decision", "mandatory": True, "finishing": True,
                   "needs_first": ["Read"]}],
        "decisions": [{"name": "refer"}, {"name": "close"}],
        "reviews": [{"name": "second-look", "before": {"kind": "decision", "name": "refer"}}],
        "safety_gates": [],
    }
    text = live.assignment(template, {"case_id": "c-1", "case_kind": "review"}, {"id": "c-1"}, {"ready": True})
    assert "Make your own plan" in text and "needs first: Read" in text and "second-look" in text
    assert live.SUBMIT_PLAN in text and live.COMPLETE_STEP in text
    for leak in ("exemplar", "expected", "right answer", "reference"):
        assert leak not in text.lower()


def test_req_g1_attribution_keeps_step_and_strips_it_from_the_action():
    seen = live._Attribution()
    action = seen.canonical_action({"tool": "x.read", "args": {"id": 1}, "step": "Read", "for": None})
    assert action == {"tool": "x.read", "args": {"id": 1}} and seen.step == "Read" and seen.target is None
