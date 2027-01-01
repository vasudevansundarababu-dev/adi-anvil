"""JM (D32, owner 23 Dec 2026): the LLM judge matches meaning, and a point is met at a match of the threshold or more.

The threshold is data (the scoring profile, pinned in each judge version), code still checks the quote, the three runs
must agree on met or not met (else the SME decides), and the new prompt version is a new judge version that must pass
the SME's calibration before use. Mock judges only: no model is called and no key is read.
"""

import json
from pathlib import Path

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.judge import calibration as cal
from anvil.rlgym.judge import calibration_set as sets
from anvil.rlgym.judge.families import ANTHROPIC, GOOGLE
from anvil.rlgym.judge.prompt import PROMPT_VERSION, SYSTEM, SYSTEM_V1, prompt_record
from anvil.rlgym.judge.providers import MockJudge
from anvil.rlgym.judge.service import judge_text, pinned_threshold, step_result
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suite_runs import profile

POINT = [{"id": "r1", "text": "The case is referred to the sanctions team."}]
JUDGES = {ANTHROPIC: {"provider": "anthropic", "model": "claude-judge", "route": "direct-api"},
          GOOGLE: {"provider": "google", "model": "gemini-judge", "route": "direct-api"}}


def threshold():
    return sets.settings()["match_threshold"]


class Scripted:
    """A judge whose three runs give the scripted (match, quote) answers, one per run."""

    family, provider, model, route = ANTHROPIC, "mock", "scripted", "mock"

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def complete(self, system, user):
        match, quote = self.answers[self.calls % len(self.answers)]
        self.calls += 1
        self.last_usage = {"judge_tokens_in": 0, "judge_tokens_out": 0, "judge_cost_usd": 0}
        return json.dumps({"points": [{"id": "r1", "match": match, "quote": quote}], "instructions_seen": False,
                           "instructions_quote": ""})

    def record(self):
        return {"family": self.family, "provider": self.provider, "model": self.model, "route": self.route}


# ---- The prompt ------------------------------------------------------------------------------------------------------

def test_req_jm_prompt_v2_asks_for_a_meaning_match_and_the_quote():
    record = prompt_record()
    assert PROMPT_VERSION == 2 and record["version"] == 2 and record["system"] == SYSTEM
    assert "Judge meaning, not wording" in SYSTEM and '"match": <number from 0 to 1>' in SYSTEM
    assert "exact words" in SYSTEM and '"verdict"' not in SYSTEM
    assert "Judge wording only" in SYSTEM_V1 and "Judge wording only" not in SYSTEM
    # The judge does not decide met and is not told the threshold: code decides it from the pinned threshold.
    assert str(threshold()) not in SYSTEM and "threshold" not in SYSTEM.lower()


@pytest.mark.parametrize("name", ["OFAC desk", "sanctions team", "Q-US-SANCTIONS-DESK"])
def test_req_jm_different_words_with_the_same_meaning_are_met(name):
    """The owner's example: three ways of naming the same desk. The judge rates the meaning; code counts it met."""
    text = f"Escalated: the alert was sent to the {name} for review."
    judge = MockJudge(ANTHROPIC, meaning={"r1": [(name, 0.9)]})
    out = judge_text(text, POINT, judge, threshold=threshold())
    assert out["verdicts"]["r1"]["met"] is True and out["verdicts"]["r1"]["quote"] == name
    assert out["verdicts"]["r1"]["matches"] == [0.9, 0.9, 0.9] and not out["to_sme"]
    assert step_result(out)["passed"] is True and "meaning match of at least 0.8" in step_result(out)["reason"]


def test_req_jm_a_match_below_the_threshold_is_not_met():
    """D32, confirmed by the owner 24 Dec ("go with option 1, below 0.8 not met"): below the threshold is not met."""
    text = "The alert was discussed with a colleague."
    out = judge_text(text, POINT, MockJudge(ANTHROPIC, meaning={"r1": [("a colleague", 0.6)]}), threshold=threshold())
    assert out["verdicts"]["r1"] == {"met": False, "quote": None, "agreed": True, "matches": [0.6, 0.6, 0.6]}
    assert step_result(out)["passed"] is False


def test_req_jm_the_threshold_itself_is_met_and_just_below_is_not():
    t = threshold()
    text = "Sent to the sanctions team."
    assert judge_text(text, POINT, Scripted((t, "sanctions team")), threshold=t)["verdicts"]["r1"]["met"] is True
    below = round(t - 0.01, 2)
    assert judge_text(text, POINT, Scripted((below, "sanctions team")), threshold=t)["verdicts"]["r1"]["met"] is False


# ---- The threshold is data -------------------------------------------------------------------------------------------

def test_req_jm_the_threshold_is_read_from_the_scoring_profile(monkeypatch):
    assert profile.resolve({"id": "default", "version": 1})["judge_match_threshold"] == 0.8  # D32: the owner's 80%
    assert threshold() == profile.DEFAULT["judge_match_threshold"]
    text = "Sent to the sanctions team."
    judge = Scripted((0.85, "sanctions team"))
    assert judge_text(text, POINT, judge, threshold=0.8)["verdicts"]["r1"]["met"] is True
    assert judge_text(text, POINT, judge, threshold=0.9)["verdicts"]["r1"]["met"] is False
    monkeypatch.setitem(profile.DEFAULT, "judge_match_threshold", 0.9)
    assert sets.settings()["match_threshold"] == 0.9
    doc = sets.judge_document("p", "Refer", POINT, JUDGES)
    assert pinned_threshold(doc) == 0.9
    monkeypatch.delitem(profile.DEFAULT, "judge_match_threshold")
    with pytest.raises(GymError, match="does not set the judge's match threshold"):
        sets.settings()


def test_req_jm_a_change_to_the_threshold_is_a_new_judge_version(monkeypatch):
    before = jcs_sha256(sets.judge_document("p", "Refer", POINT, JUDGES))
    monkeypatch.setitem(profile.DEFAULT, "judge_match_threshold", 0.9)
    assert jcs_sha256(sets.judge_document("p", "Refer", POINT, JUDGES)) != before


def test_req_jm_no_threshold_constant_in_the_judge_code():
    root = Path(cal.__file__).parent
    for name in ("service.py", "prompt.py", "calibration.py", "calibration_set.py"):
        assert "0.8" not in (root / name).read_text(), name


@pytest.mark.parametrize("bad", [0, 1.5, -0.1, True, "0.8", None])
def test_req_jm_a_threshold_that_is_not_a_share_is_refused(bad):
    with pytest.raises(GymError, match="match threshold"):
        judge_text("text", POINT, Scripted((1, "text")), threshold=bad)


# ---- Quote check, three runs and the SME -----------------------------------------------------------------------------

def test_req_jm_a_high_match_whose_quote_is_not_in_the_text_is_thrown_out_and_goes_to_the_sme():
    out = judge_text("Sent to the OFAC desk.", POINT, Scripted((0.95, "the sanctions team")), threshold=threshold())
    assert out["to_sme"] == ["r1"] and out["verdicts"]["r1"]["met"] is None
    assert all("quote is not in the agent's text" in p for p in out["problems"])
    assert step_result(out)["passed"] is None and "The SME decides" in step_result(out)["reason"]


@pytest.mark.parametrize("match", ["0.9", True, 1.2, -0.5, None])
def test_req_jm_a_match_that_is_not_a_number_from_0_to_1_throws_the_run_out(match):
    out = judge_text("Sent to the OFAC desk.", POINT, Scripted((match, "OFAC desk")), threshold=threshold())
    assert out["to_sme"] == ["r1"] and "match was not a number from 0 to 1" in out["problems"][0]


def test_req_jm_three_runs_must_agree_on_met_or_the_sme_decides():
    text = "Sent to the OFAC desk."
    split = judge_text(text, POINT, Scripted((0.85, "OFAC desk"), (0.7, ""), (0.9, "OFAC desk")), threshold=threshold())
    assert split["to_sme"] == ["r1"] and split["verdicts"]["r1"]["matches"] == [0.85, 0.7, 0.9]
    # Different matches on the same side of the threshold agree.
    agree = judge_text(text, POINT, Scripted((0.85, "OFAC desk"), (0.95, "OFAC desk"), (0.9, "OFAC desk")),
                       threshold=threshold())
    assert not agree["to_sme"] and agree["verdicts"]["r1"]["met"] is True
    assert agree["runs"] == 3 and agree["temperature"] == 0 and agree["match_threshold"] == threshold()
    assert agree["prompt_version"] == 2


# ---- A new prompt version must pass calibration before use -----------------------------------------------------------

def _v1_document():
    doc = sets.judge_document("p", "Refer", POINT, JUDGES)
    body = {"version": 1, "system": SYSTEM_V1, "user": prompt_record()["user"]}
    return {**doc, "prompt": {**body, "sha256": jcs_sha256(body)}}


def test_req_jm_prompt_v2_makes_a_new_judge_version():
    current = sets.judge_document("p", "Refer", POINT, JUDGES)
    assert current["prompt"]["version"] == 2 and current["settings"]["match_threshold"] == threshold()
    assert jcs_sha256(current) != jcs_sha256(_v1_document())  # ensure_version makes version N+1, uncalibrated


def test_req_jm_a_judge_version_from_the_earlier_prompt_is_refused_until_made_again_and_calibrated():
    with pytest.raises(GymError, match="made under judge prompt v1") as refused:
        pinned_threshold(_v1_document())
    assert refused.value.details == {"judge_prompt_version": 1, "current_prompt_version": 2}
    no_threshold = sets.judge_document("p", "Refer", POINT, JUDGES)
    no_threshold["settings"] = {k: v for k, v in no_threshold["settings"].items() if k != "match_threshold"}
    with pytest.raises(GymError, match="no pinned match threshold"):
        pinned_threshold(no_threshold)
    stale = {"id": "v1", "version": 1, "sha256": "0" * 64, "document": _v1_document()}
    configured = {ANTHROPIC: {"model": "claude-judge"}, GOOGLE: {"model": "gemini-judge"}}
    clients = {f: MockJudge(f) for f in (ANTHROPIC, GOOGLE)}
    # Scoring a run with it is refused before any judge call or database write (the step waits for the judge).
    with pytest.raises(GymError, match="made under judge prompt v1"):
        cal.score_step(None, "ws", stale, {"run_id": "r"}, "Sent to the OFAC desk.", ANTHROPIC, clients, configured)
    assert clients[GOOGLE].calls == 0
    # Calibrating it is refused too: a new version is made under prompt v2 and calibrated for both families.
    with pytest.raises(GymError, match="made under judge prompt v1"):
        cal.calibrate(None, "ws", stale, ANTHROPIC, clients[ANTHROPIC], "admin")


def test_req_jm_the_calibration_receipt_pins_the_prompt_version_and_threshold(monkeypatch):
    """Calibration for one family runs the exam under the version's pinned threshold and records it."""
    version = {"id": "v2", "version": 2, "sha256": "1" * 64, "document": sets.judge_document("p", "Refer", POINT, JUDGES)}
    items = [
        {"item_id": "a", "split": "exam", "narrative": "On the case is referred to the sanctions team: yes.",
         "designed": {"r1": True}},
        {"item_id": "b", "split": "exam", "narrative": "Nothing was referred.", "designed": {"r1": False}},
    ]
    set_row = {"id": "s", "set_version": 1, "sha256": "2" * 64,
               "document": {"items": items, "writer": {"family": GOOGLE, "model": "w"}}}
    saved = {}

    class C:
        def execute(self, sql, args=None):
            if "INSERT INTO catalog.judge_calibrations" in sql:
                saved["receipt"] = args[5].obj
            return self

        def fetchone(self):
            return None

    monkeypatch.setattr(sets, "latest_set", lambda *a: set_row)
    revisions = [{"batch_id": "b1", "item_id": "a", "labeller_id": "sme", "revision": 2}]
    monkeypatch.setattr(cal, "label_snapshot", lambda *a: ({"a": {"r1": True}, "b": {"r1": False}}, revisions, 1))
    cal.calibrate(C(), "ws", version, ANTHROPIC, MockJudge(ANTHROPIC), "admin")
    assert saved["receipt"]["label_revisions"] == revisions
    assert saved["receipt"]["labels_differ_from_design"] == 1
    receipt = saved["receipt"]
    assert receipt["prompt_version"] == 2 and receipt["match_threshold"] == threshold()
    assert receipt["points"]["r1"]["rate"] == 1.0 and receipt["passed"] is True


# ---- Context passes through unchanged (A-454: Codex's ER sends env__<table> rows) ------------------------------------

def test_req_jm_any_context_key_reaches_the_prompt_unchanged():
    import inspect

    from anvil.rlgym.judge.prompt import user_message

    assert list(inspect.signature(judge_text).parameters)[:4] == ["text", "points", "client", "context"]
    context = {"env__referrals": [{"queue": "Q-US-SANCTIONS-DESK", "note": "<sent>"}], "any_key_at_all": 7}
    seen = []

    class Recording(Scripted):
        def complete(self, system, user):
            seen.append(user)
            return super().complete(system, user)

    out = judge_text("Sent to the OFAC desk.", POINT, Recording((0.9, "OFAC desk")), context, threshold=threshold())
    assert out["verdicts"]["r1"]["met"] is True and len(seen) == 3
    head, agent = seen[0].split("<agent_text>", 1)
    assert '"env__referrals"' in head and "Q-US-SANCTIONS-DESK" in head and '"any_key_at_all": 7' in head
    assert "\\u003csent\\u003e" in head and "<sent>" not in head  # escaped, so it cannot close the agent's text
    assert "env__" not in agent
    assert user_message(POINT, "t", "plain words").split("<agent_text>")[0].endswith("plain words\n\n")


def test_req_jm_a_quote_from_the_recorded_environment_rows_is_found():
    """ER (#153) appends the episode's env rows to the judged text, as JSON with < and > escaped. A quote the judge
    takes from those rows is checked against the same text, so it is found; words in neither are not."""
    rows = {"env__referrals": [{"queue": "Q-US-SANCTIONS-DESK", "reason": "name <match>"}]}
    evidence = ("The alert was escalated." + "\n\nRecorded environment rows:\n"
                + json.dumps(rows, sort_keys=True, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e"))
    found = judge_text(evidence, POINT, Scripted((0.9, '"queue": "Q-US-SANCTIONS-DESK"')), threshold=threshold())
    assert found["verdicts"]["r1"]["met"] is True and not found["to_sme"]
    escaped = judge_text(evidence, POINT, Scripted((0.9, "name \\u003cmatch\\u003e")), threshold=threshold())
    assert escaped["verdicts"]["r1"]["met"] is True
    missing = judge_text(evidence, POINT, Scripted((0.9, "Q-UK-SANCTIONS-DESK")), threshold=threshold())
    assert missing["to_sme"] == ["r1"]
