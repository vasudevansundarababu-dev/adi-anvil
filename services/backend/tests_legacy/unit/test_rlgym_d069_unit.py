"""D-069: Studio's /step observation carries `notices` on the call after a bulletin is published. The driver passes
them through; the live agent is shown them as one line before the observation and the turn records notices_shown;
the bundle's scenario_events lists them (notices_shown)."""

from test_rlgym_v2_openenv_unit import Sim, _bridge, _env

from anvil.rlgym.live import agent
from anvil.rlgym.runs import events, openenv

NOTICE = "Rule PH-PROOF-OF-ADDRESS has a new version (2), in force now. Read it with policy.read."


class NoticeSim(Sim):
    def call(self, method, path, body=None):
        out = super().call(method, path, body)
        if path == "/step" and out["status"] == 200 and self.calls == 2:
            out["body"]["observation"]["notices"] = [NOTICE]
        return out


def session():
    s = openenv.OpenEnvSession(None, openenv.recipe(_env()), None, bridge=_bridge(NoticeSim()))
    s.request({"op": "reset"})
    return s


def test_the_driver_passes_notices_through_and_adds_nothing_otherwise():
    s = session()
    first = s.request({"op": "call", "tool": "application.read", "args": {}})
    second = s.request({"op": "call", "tool": "application.read", "args": {}})
    assert "notices" not in first
    assert second["notices"] == [NOTICE]


def test_the_agent_sees_one_notice_line_before_the_observation():
    obs = {
        "ok": True,
        "state": "completed",
        "output": {"records": []},
        "sequence": 2,
        "notices": [NOTICE],
    }
    content, total, shown = agent.observation_message(obs)
    assert content.startswith("Notice: " + NOTICE + "\nObservation: ")
    assert content.count(NOTICE) == 1  # one line, not repeated inside the JSON
    assert shown == [NOTICE]
    assert total == len(content.split("Observation: ", 1)[1])


def test_two_notices_are_one_line_and_none_is_unchanged():
    obs = {"ok": True, "notices": ["A.", {"notice_id": "n-2", "summary": "B."}]}
    content, _total, shown = agent.observation_message(obs)
    assert content.splitlines()[0] == "Notice: A. B."
    assert shown == ["A.", "B."]
    plain = {"ok": True, "output": {"records": []}}
    content, total, shown = agent.observation_message(plain)
    assert content == "Observation: " + agent.render_observation(plain)[0] and shown == []


def test_the_bundle_records_notices_shown():
    transcript = [
        {
            "step": 6,
            "tool": "application.read",
            "observation": {"ok": True, "sequence": 6, "notices": [NOTICE]},
        }
    ]
    out = events.scenario_events({"end": {}}, transcript)
    assert out["notices_shown"] == [{"notice_id": None, "shown_at_sequence": 6, "text": NOTICE}]
