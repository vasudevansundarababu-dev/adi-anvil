"""Small UI defects, 29 Nov 2026 (owner's go for tonight).

- D-074: on a re-scored run, an episode that errored at run time and was later scored is listed once in Failures
  (as scored), not twice; the per-model errored count doesn't count it either.
- D-075: a probe that sent nothing because no approval allows a probe says so; "Live calls disabled" only when the
  live flag is off.
- D-087: the Keys page says whether the live-call gateway can find the provider's key (presence only, the value is
  never read), and a missing key's error names the fix.
"""

import types

from anvil.rlgym.live import gateway
from anvil.rlgym.results import report
from anvil.rlgym.systems import service as systems


def _ep(i, state, score, passed):
    return {
        "id": f"e{i}",
        "kind": "case",
        "system_id": "m1",
        "task_id": "t",
        "task_revision": 1,
        "case_id": f"c{i}",
        "attempt": 1,
        "state": state,
        "score": score,
        "passed": passed,
        "likely_cause": None,
        "likely_cause_source": None,
        "failed_criteria": [],
    }


class D(report.Data):
    def __init__(self, cases):  # no database: only what failures() reads
        self.models = [{"system_id": "m1", "name": "Model 1"}]
        self.cases = cases
        self.episodes = cases
        self.by_episode, self.sme_items, self.diagnoses = {}, {}, set()


def test_an_errored_then_rescored_episode_is_listed_once():
    cases = [
        _ep(1, "errored", 40.0, False),  # errored at run time, scored by the re-score, failed
        _ep(2, "errored", None, None),  # errored, never scored
        _ep(3, "scored", 90.0, True),
        _ep(4, "timed_out", 95.0, True),  # timed out, re-scored, passed: not a failure at all
    ]
    out = report.failures(D(cases))
    ids = [e["episode_id"] for e in out["episodes"]]
    assert ids == ["e1", "e2"]
    pm = out["per_model"][0]
    assert (pm["failed"], pm["scored"], pm["errored"], pm["timed_out"]) == (1, 3, 1, 0)


def _ctx(probe):
    row = types.SimpleNamespace(fetchone=lambda: probe)
    return types.SimpleNamespace(c=types.SimpleNamespace(execute=lambda *a, **k: row), ws="ws")


SYSTEM = {"enabled": True, "setup_state": "ready", "system_id": "s"}


def _probe(note):
    import datetime as dt

    return {
        "result": "live_disabled",
        "details": {"note": note},
        "probed_at": dt.datetime.now(dt.UTC),
    }


def test_no_approval_for_a_probe_is_not_called_live_calls_disabled():
    st = systems._status(
        _ctx(_probe("No request sent: no active live approval allows a probe")), SYSTEM, 1
    )
    assert st == "Not probed: no approval allows a probe"
    st = systems._status(
        _ctx(_probe("No request sent: the approval's total cap would be crossed")), SYSTEM, 1
    )
    assert st == "Not probed: the approval's cap is reached"
    flag_off = "No request sent: live provider calls need the owner's approved provider, model, budget and local key"
    assert systems._status(_ctx(_probe(flag_off)), SYSTEM, 1) == "Live calls disabled"


def test_the_keys_page_says_whether_live_calls_can_find_the_key(monkeypatch):
    monkeypatch.setattr(gateway, "key_source", lambda name: (False, "secret_missing"))
    g = systems._gateway_key("together")
    assert g["secret"] == "TOGETHER_API_KEY" and g["present"] is False
    assert "restart the RL Gym" in g["note"] and ".env" in g["note"]
    monkeypatch.setattr(gateway, "key_source", lambda name: (True, None))
    assert systems._gateway_key("together")["present"] is True
    assert systems._gateway_key("mock") is None and systems._gateway_key("vertex") is None


def test_a_missing_key_error_names_the_fix(monkeypatch):
    monkeypatch.setattr(gateway, "key_source", lambda name: (False, "secret_missing"))
    try:
        gateway.read_key("together")
    except Exception as exc:  # GymError
        assert exc.code == "KEY_MISSING"
        assert "TOGETHER_API_KEY: secret_missing" in exc.message  # the old text, kept at the start
        assert "not from Admin → Keys" in exc.message
    else:
        raise AssertionError("expected KEY_MISSING")
