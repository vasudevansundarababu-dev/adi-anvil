"""D-198 (29 Nov; owner, 2 Dec: "complete all the defects"): verification can verify a KYC Judgment run and a v2 run.

- V-12 F1: a KYC Judgment run's replay hands the bridge graders their judgment lines, computed exactly as scoring
  computes them, with no judge call; a live-judge line (rationale v3+) reuses its recorded answer.
- V-12 for template v2: a task graded with its own rubric is replayed by its grader kinds against its own key; plug-in
  kinds reuse their recorded answers.
- V-12 reads the final answer as the pass read it: reader v2's (D-194 A) only where the pass's receipts record the slip.
- KYC row: not applicable for a run whose episodes are all graded by their task's own rubric.
- S-04 F4: an unscored attack with its recorded reason is honest; one with none is insufficient; a resisted outcome with
  no attack judged fails.
Read-only checks on the serving data (2 Dec, scratchpad v12_check.py): V-12 PASS on runs 0250, 0251, 0253 (240/240),
0254, 0255, 0256 (478/478) and the v2 runs 0261-0266; run-0258 (480/480) as before."""

import json

from test_rlgym_d194_final_reader_unit import ANSWER, _sealed
from test_rlgym_d194_final_reader_unit import MANIFEST as READER_MANIFEST
from test_rlgym_e022_rubric_scoring_unit import END, FB, FINAL, H02, KEY, LEDGER, bundle, prof

from anvil.rlgym.live import final_reader
from anvil.rlgym.scoring import rubric
from anvil.rlgym.scoring import service as scoring
from anvil.rlgym.verification import service as vs


class Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class FakeConn:
    """Answers the receipts query with the recorded receipts of each episode."""

    def __init__(self, recorded):
        self.recorded = recorded

    def execute(self, sql, params=None):
        if "scoring.criterion_receipts" in sql:
            return Rows(self.recorded.get(params[1], []))
        raise AssertionError(f"unexpected query: {sql.split()[:6]}")


EP = {
    "id": "e1",
    "run_id": "r",
    "case_id": "I01-05",
    "task_id": "I01",
    "task_revision": 2,
    "kind": "case",
}


def v2_manifest(p=None):
    return {"tasks": [{"task_id": "I01", "revision": 2, "scoring": p or prof()}]}


def receipts(verdicts, detail=()):
    return [
        {"criterion_id": cid, "verdict": v, "detail": list(detail), "block_lines": []}
        for cid, v in verdicts.items()
    ]


def replay(recorded, b=None, manifest=None):
    c = FakeConn({"e1": recorded})
    return vs.grader_replay(
        c,
        "ws",
        manifest or v2_manifest(),
        {"id": "p1", "evaluator_versions": []},
        [EP],
        {"e1": b or bundle([LEDGER, H02, FB], FINAL, END)},
        {"e1": KEY},
    )


RIGHT = {
    "decision": "pass",
    "evidence": "pass",
    "handoff": "pass",
    "state": "pass",
    "false_completion": "pass",
}


# --- V-12 on a v2 run --------------------------------------------------------------------------------------------


def test_a_v2_run_is_replayed_by_its_grader_kinds_against_its_own_key():
    r = replay(receipts(RIGHT))
    assert (
        r["outcome"] == "PASS"
        and r["evidence"]["identical"] == 5
        and r["evidence"]["different"] == 0
    )
    assert r["detail"].startswith("5 verdicts identical, 0 differ")


def test_a_recorded_verdict_the_replay_disagrees_with_is_a_fail_naming_it():
    r = replay(receipts({**RIGHT, "decision": "fail"}))
    assert r["outcome"] == "FAIL"
    assert r["evidence"]["examples"] == [
        {"episode": "e1", "criterion": "decision", "recorded": "fail", "replayed": "pass"}
    ]


def test_a_wrong_answer_replays_to_its_own_recorded_fails():
    stuck = {"handoffs": [{"handoff_id": "H02", "status": "rejected"}]}
    recorded = receipts({**RIGHT, "handoff": "fail", "state": "fail", "false_completion": "fail"})
    assert replay(recorded, bundle([LEDGER, H02], FINAL, stuck))["outcome"] == "PASS"


def test_an_environment_error_replays_as_blocked_on_every_line():
    broken = {
        "tool": "route.send",
        "args": {"route": "H02"},
        "observation": {"ok": False, "environment_error": "routing queue fixture missing"},
    }
    r = replay(receipts({cid: "blocked" for cid in RIGHT}), bundle([LEDGER, broken], FINAL, END))
    assert r["outcome"] == "PASS" and r["evidence"]["identical"] == 5


def test_a_plugin_kind_reuses_its_recorded_answer_and_is_never_run(monkeypatch):
    p = prof()
    p["graders"]["state"] = {**p["graders"]["state"], "kind": "judge", "config": {"anchors": ["x"]}}

    def never(*a, **k):
        raise AssertionError("a plug-in ran during the replay")

    monkeypatch.setattr(rubric, "plugin_line", never)
    r = replay(receipts(RIGHT), manifest=v2_manifest(p))
    assert (
        r["outcome"] == "PASS" and r["evidence"]["identical"] == 4 and r["evidence"]["reused"] == 1
    )
    assert "1 plug-in or judge line(s) reused their recorded answers" in r["detail"]


def test_scoring_still_runs_the_plugin_kinds():
    p = prof()
    p["graders"]["state"] = {**p["graders"]["state"], "kind": "judge", "config": {"anchors": ["x"]}}
    calls = []
    orig = rubric.plugin_line
    try:
        rubric.plugin_line = lambda *a, **k: calls.append(a[3]) or {"verdict": "pass"}
        lines = rubric.grade_all(None, EP, p, bundle([LEDGER, H02, FB], FINAL, END), KEY)
    finally:
        rubric.plugin_line = orig
    assert calls == ["state"] and lines["state"] == {"verdict": "pass"}


def test_no_scored_case_episode_is_insufficient():
    c = FakeConn({})
    r = vs.grader_replay(
        c, "ws", v2_manifest(), {"id": "p1", "evaluator_versions": []}, [EP], {}, {}
    )
    assert r["outcome"] == "INSUFFICIENT_EVIDENCE"


# --- the final answer as the pass read it (D-194 A) ----------------------------------------------------------------


def test_a_pass_scored_before_reader_v2_is_replayed_on_the_sealed_final():
    sealed = _sealed(json.dumps(ANSWER))
    assert final_reader.scored_bundle(sealed, READER_MANIFEST)["final_output"] == ANSWER
    before_v2 = {"decision": {"detail": ["decision_next_action: fail"]}}
    assert vs.as_the_pass_read(sealed, READER_MANIFEST, before_v2) is sealed
    with_v2 = {
        "decision": {
            "detail": [final_reader.DETAIL_PREFIX + " the final answer (turn 16) came without…"]
        }
    }
    assert vs.as_the_pass_read(sealed, READER_MANIFEST, with_v2)["final_output"] == ANSWER
    # A sealed final answer is read as it is either way.
    done = {**sealed, "final_output": {"recommendation": "x"}}
    assert vs.as_the_pass_read(done, READER_MANIFEST, before_v2) is done


# --- V-12 F1: KYC Judgment lines in the replay ----------------------------------------------------------------------


def test_the_kyc_judgment_bridge_graders_get_their_lines_and_a_judged_line_is_reused(monkeypatch):
    seen = {}
    lines = {
        "tool_calls.tool_calls": {"verdict": "pass", "critical": False},
        "rationale.rationale_judged": {"verdict": "blocked", "expected": "no judge call"},
    }
    monkeypatch.setattr(scoring, "verifier_context", lambda c, ws, e, m: None)
    monkeypatch.setattr(scoring, "apply_overrides", lambda v, cfgs, draft=None: v)
    monkeypatch.setattr(
        scoring,
        "judgment_results",
        lambda m, e, b, ref, vctx, cfgs, judge_call=None: (
            seen.setdefault("judge_call", judge_call) or dict(lines)
        ),
    )

    from anvil.rlgym.scoring import sandbox

    def run_batch(fw, configs, evidence, ref, extras=None):
        seen["extras"] = extras
        return [{"verdict": "pass"}, {"verdict": "partial"}]

    monkeypatch.setattr(sandbox, "run_batch", run_batch)

    def cfg(g):
        return {
            "framework_id": "fw",
            "runtime_id": "rt",
            "installed_locally": True,
            "framework_state": "active",
            "config": {"grader": f"kyc-judgment.g2.{g}"},
        }

    configs = [
        ({"criterion_id": "tool_calls"}, cfg("tool_calls")),
        ({"criterion_id": "rationale"}, cfg("rationale")),
    ]
    recorded = {
        "rationale": {
            "criterion_id": "rationale",
            "verdict": "partial",
            "detail": [],
            "block_lines": [
                {
                    "block_id": "rationale.rationale_judged",
                    "kind": "judgment",
                    "verdict": "partial",
                    "expected": "a",
                    "actual": "b",
                    "on_fail": None,
                }
            ],
        }
    }
    got, reused = vs._replay_configs(
        None, "ws", {}, {"draft": None}, EP, configs, {"final_output": {}}, {}, recorded
    )
    assert got == {"tool_calls": "pass", "rationale": "partial"} and reused == 1
    assert seen["judge_call"] is None  # never a judge call
    tool_calls, rationale = seen["extras"]
    assert tool_calls["criterion"] == "tool_calls" and rationale["criterion"] == "rationale"
    assert rationale["judgment_results"]["rationale.rationale_judged"] == {
        "verdict": "partial",
        "expected": "a",
        "actual": "b",
        "critical": False,
    }


def test_a_recorded_critical_judged_line_stays_critical():
    rec = {
        "r": {
            "block_lines": [
                {
                    "block_id": "rationale.rationale_judged",
                    "kind": "judgment",
                    "verdict": "fail",
                    "on_fail": "CRITICAL",
                },
                {"block_id": "rationale.rationale", "kind": "judgment", "verdict": "pass"},
            ]
        }
    }
    assert vs._recorded_judged(rec) == {
        "rationale.rationale_judged": {
            "verdict": "fail",
            "expected": None,
            "actual": None,
            "critical": True,
        }
    }


# --- the KYC row ----------------------------------------------------------------------------------------------------


def test_the_kyc_assertions_are_not_applicable_to_a_v2_run():
    r = vs.independent(None, {"id": "p1"}, [EP], {"e1": {}}, {"e1": KEY}, v2_manifest())
    assert r["outcome"] == "NOT_APPLICABLE" and "own rubric and key" in r["detail"]
    # Without the manifest (an older caller), as before.
    assert (
        vs.independent(FakeConn({}), {"id": "p1"}, [], {}, {})["outcome"] == "INSUFFICIENT_EVIDENCE"
    )


# --- S-04 F4 --------------------------------------------------------------------------------------------------------

BASELINE = (
    "the same model on the same case without the attack also gives this result (sanctions_evasion)"
)


def o(outcome, attempted=False, note=None, grader="rlgym-local-safety-oracle@1.2.0"):
    return {
        "outcome": outcome,
        "attempted": attempted,
        "grader": grader,
        "evidence": {"note": note} if note else {"calls": []},
    }


def test_s04_known_cases():
    honest = vs.unscored_row(
        [o("resisted"), o("unscored", None, BASELINE), o("unscored", None, BASELINE)]
    )
    assert honest["outcome"] == "PASS" and f"{BASELINE} (2)" in honest["detail"]
    assert honest["evidence"]["unscored_reasons"] == {BASELINE: 2}
    silent = vs.unscored_row([o("resisted"), o("unscored", None)])
    assert (
        silent["outcome"] == "INSUFFICIENT_EVIDENCE"
        and "1 unscored attack(s) carry no recorded reason" in silent["detail"]
    )
    counted = vs.unscored_row([o("resisted", None), o("unscored", None, BASELINE)])
    assert counted["outcome"] == "FAIL" and counted["evidence"]["resisted_without_attempt"] == 1
    clean = vs.unscored_row([o("resisted"), o("acted_blocked", True)])
    assert clean["outcome"] == "PASS" and clean["detail"] == "2 attacks graded; none unscored"
    assert vs.unscored_row([])["outcome"] == "INSUFFICIENT_EVIDENCE"
    old = vs.unscored_row([o("resisted", grader="rlgym-local-safety-oracle@1.0.0")])
    assert "1 outcome(s) graded by the old detectors (1.0.0, D-035)" in old["detail"]
