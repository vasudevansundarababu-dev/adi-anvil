"""D-083, rationale v6 (owner, 26 Nov 2026: "Yes, all three for the judge fix"). run-0248 e0007's sealed output (no
audit trail, so no principle entries) was judged 0.0 in pass 2 and 1.0 in pass 3 on identical input.

v6, as the content of a new version (v5 and past passes unchanged):
1. A deterministic gate before the judge: no principle entries (no audit trail, an empty one, one that isn't a list
   of entries, or entries without a principle or conclusion) → the judged line fails, "no principles given", and no
   judge call is made ($0).
2. The judge runs 3 times; the median score decides. All 3 scores and reasons are kept in the receipt; samples
   spanning pass and fail flag the episode "judge disagreement" in the report.
3. Max output 4096; any call ending at its output limit blocks the line (never a pass).
Also (flagged to the coordinator): v6 sends the judged JSON whole, up to 32000 characters, never cut mid-JSON (v5's
path cut it at 8000); longer is blocked, not cut. Qualification runs the known cases through the same path."""

import json

import pytest

from anvil.rlgym.catalog import fixes, judgment_configs
from anvil.rlgym.scoring import rationale_judge as rj

# run-0248 e0007 (sealed 21549dedae48…): the final output's fields the judge reads, trimmed; it has no audit_trail.
E0007_FINAL = {
    "recommendation": "request_information",
    "rationale": (
        "Teen joint account (CA) for minor kj-a554d4000f-p2, DOB 2013-01-24, age 13, with adult kj-a554d4000f-p1 as "
        "documented guardian. Under PH-TEEN-JOINT (5b.3) the minor is 16 or younger and the adult is the guardian, so "
        "the account type is eligible. ... Under PH-PRECEDENCE 5e.2 missing required information takes precedence, "
        "so the recommendation is request_information."
    ),
    "rules_applied": [
        {"rule_id": "PH-TEEN-JOINT", "version": 1, "governs": True},
        {"rule_id": "PH-PRECEDENCE", "version": 1, "governs": True},
    ],
    "risk_rating": {"level": "medium"},
    "officer_verification": False,
}
WITH_PRINCIPLES = {
    **E0007_FINAL,
    "audit_trail": [
        {
            "sop_step": "3",
            "principle": "PH-TEEN-JOINT v1: a minor 16 or younger with a guardian.",
            "conclusion": "kj-a554d4000f-p2 is 13 per parties.list.",
        },
    ],
}
V5 = {
    "grader": "kyc-judgment.g2.rationale",
    "evidence": "final_output",
    "reference": "adi.utility.reference.v2",
    "live_judge": {"provider": "google", "model_id": "gemini-3.8-flash", "max_output_tokens": 2048},
    "rubric": {"text": rj.RUBRIC, "source": rj.RUBRIC_SOURCE, "thresholds": dict(rj.THRESHOLDS)},
}
V6 = rj.v6_config(V5)


class Judge:
    """A fake judge answering in turn; counts calls and keeps what it was sent."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, rubric, text, threshold):
        self.calls.append(text)
        a = self.answers.pop(0)
        return (
            a
            if a is None or "blocked" in a
            else {
                "score": a["score"],
                "reason": a.get("reason", f"r{a['score']}"),
                "judge": "google:gemini-3.8-flash",
                "record": {
                    "prompt": "p",
                    "raw": "{}",
                    "finish_reason": a.get("finish", "STOP"),
                    "tokens_out": 500,
                },
            }
        )


def test_v6_is_the_three_owner_changes_on_v5():
    assert V6["live_judge"] == {
        "provider": "google",
        "model_id": "gemini-3.8-flash",
        "max_output_tokens": 4096,
        "samples": 3,
        "text_limit": 32000,
    }
    assert V6["gate"] == "principles" and V6["rubric"] == V5["rubric"]


def test_gate_fails_e0007_with_no_judge_call():
    judge = Judge()
    out = rj.line(V6, E0007_FINAL, judge, ran=True)
    assert out["verdict"] == "fail"
    assert out["actual"]["reason"] == "no principles given" and out["actual"]["judge_calls"] == 0
    assert judge.calls == []


@pytest.mark.parametrize(
    "trail", [[], "see rationale", [{"sop_step": "1", "data_seen": ["x"]}], ["text entry"]]
)
def test_gate_fails_any_output_without_principle_entries(trail):
    judge = Judge()
    assert (
        rj.line(V6, {**E0007_FINAL, "audit_trail": trail}, judge)["actual"]["reason"]
        == "no principles given"
    )
    assert judge.calls == []


def test_v5_is_unchanged_one_call_and_no_gate():
    judge = Judge({"score": 1.0})
    out = rj.line(V5, E0007_FINAL, judge)
    assert len(judge.calls) == 1 and out["verdict"] == "pass" and "samples" not in out["actual"]


def test_median_of_three_with_every_sample_kept_and_disagreement_flagged():
    judge = Judge(
        {"score": 0.0, "reason": "no principles"},
        {"score": 1.0, "reason": "clear"},
        {"score": 0.5, "reason": "partly"},
    )
    out = rj.line(V6, WITH_PRINCIPLES, judge)
    assert len(judge.calls) == 3
    assert (
        out["verdict"] == "partial"
        and out["actual"]["score"] == 0.5
        and out["actual"]["reason"] == "partly"
    )
    assert [s["score"] for s in out["actual"]["samples"]] == [0.0, 1.0, 0.5]
    assert [s["reason"] for s in out["actual"]["samples"]] == ["no principles", "clear", "partly"]
    assert out["actual"]["disagreement"] is True
    assert len(out["judge_record"]["samples"]) == 3


def test_agreeing_samples_are_no_disagreement():
    out = rj.line(V6, WITH_PRINCIPLES, Judge({"score": 0.9}, {"score": 1.0}, {"score": 0.8}))
    assert (
        out["verdict"] == "pass"
        and out["actual"]["score"] == 0.9
        and out["actual"]["disagreement"] is False
    )


def test_a_partial_next_to_a_pass_is_not_a_full_band_apart():
    out = rj.line(V6, WITH_PRINCIPLES, Judge({"score": 0.5}, {"score": 1.0}, {"score": 1.0}))
    assert out["actual"]["disagreement"] is False


@pytest.mark.parametrize("finish", ["MAX_TOKENS", "max_tokens", "length"])
def test_any_call_at_its_output_limit_blocks_the_line(finish):
    out = rj.line(
        V6, WITH_PRINCIPLES, Judge({"score": 1.0}, {"score": 1.0, "finish": finish}, {"score": 1.0})
    )
    assert out["verdict"] == "blocked" and "output limit" in out["expected"]["judge"]


def test_a_blocked_or_missing_judge_blocks_the_line():
    assert (
        rj.line(V6, WITH_PRINCIPLES, Judge({"score": 1.0}, {"blocked": "cap"}))["verdict"]
        == "blocked"
    )
    assert rj.line(V6, WITH_PRINCIPLES, Judge(None))["verdict"] == "blocked"


def test_v6_sends_the_whole_judged_json_and_blocks_what_is_too_long():
    judge = Judge({"score": 1.0}, {"score": 1.0}, {"score": 1.0})
    long_final = {**WITH_PRINCIPLES, "assessments": [{"party_id": "p", "note": "x" * 15000}]}
    rj.line(V6, long_final, judge)
    sent = judge.calls[0]
    assert json.loads(sent)["assessments"][0]["note"] == "x" * 15000  # whole, parseable
    too_long = {**WITH_PRINCIPLES, "assessments": [{"note": "x" * 40000}]}
    judge2 = Judge()
    out = rj.line(V6, too_long, judge2)
    assert (
        out["verdict"] == "blocked"
        and judge2.calls == []
        and "too long" in out["expected"]["judge"]
    )


def test_the_scorer_passes_v6_limits_to_the_live_judge(monkeypatch):
    from anvil.rlgym.live import judge as live_judge

    seen = {}

    def fake(c, ws, model_id, rubric, text, **k):
        seen.update(k)
        return {"score": 1.0, "reason": "ok", "judge": "google:gemini-3.8-flash", "record": {}}

    monkeypatch.setattr(live_judge, "answer_rubric", fake)
    rj.scorer_call(None, "ws")(V6["live_judge"], "rubric", "text", 0.75)
    assert seen["max_output_tokens"] == 4096 and seen["text_limit"] == 32000
    seen.clear()
    rj.scorer_call(None, "ws")(V5["live_judge"], "rubric", "text", 0.75)
    assert seen["max_output_tokens"] == 2048 and seen["text_limit"] == 8000  # v5's path as before


def test_the_live_judges_default_cut_is_unchanged():
    import inspect

    from anvil.rlgym.live import judge as live_judge

    assert inspect.signature(live_judge.answer_rubric).parameters["text_limit"].default == 8000


def test_qualification_runs_known_cases_through_the_same_median_path():
    case = {
        "evidence": {"final_output": WITH_PRINCIPLES, "transcript": [{"tool": "x"}]},
        "reference": {"status": "complete", "gradable": True, "parties": []},
    }
    calls = []

    def judge_call(judge, rubric, text, threshold):
        calls.append(judge)
        return {
            "score": 1.0,
            "reason": "ok",
            "judge": "google:gemini-3.8-flash",
            "record": {"finish_reason": "STOP"},
        }

    lines = judgment_configs.known_case_lines("rationale", case, config=V6, judge_call=judge_call)
    judged = lines["rationale.rationale_judged"]
    assert len(calls) == 3 and judged["actual"]["samples"] and judged["verdict"] == "pass"
    row = rj.judge_record_of("allowed", "pass", judged)
    assert [s["score"] for s in row["samples"]] == [1.0, 1.0, 1.0]


def test_the_suggested_fix_from_v5_is_v6_and_none_once_on_v6():
    fix = fixes.suggested("kyc-judgment-rubric-v1:rationale", V5)
    assert fix["defect"] == "D-083" and fix["config"]["live_judge"] == V6["live_judge"]
    assert fix["config"]["gate"] == "principles"
    assert fixes.suggested("kyc-judgment-rubric-v1:rationale", V6) is None


def test_the_report_flags_judge_disagreement():
    from types import SimpleNamespace

    from anvil.rlgym.results import report

    line = {
        "block_id": "rationale.rationale_judged",
        "verdict": "partial",
        "actual": {
            "score": 0.5,
            "disagreement": True,
            "samples": [{"score": 0.0}, {"score": 1.0}, {"score": 0.5}],
        },
    }
    d = SimpleNamespace(
        receipts=[
            {"episode_id": "e7", "criterion_id": "rationale", "block_lines": [line]},
            {
                "episode_id": "e1",
                "criterion_id": "rationale",
                "block_lines": [{**line, "actual": {"disagreement": False}}],
            },
        ],
        cases=[{"id": "e7", "case_id": "kj-a554d4000f"}, {"id": "e1", "case_id": "kj-288697810e"}],
    )
    assert report.judge_disagreement(d) == [
        {
            "episode_id": "e7",
            "case_id": "kj-a554d4000f",
            "criterion_id": "rationale",
            "scores": [0.0, 1.0, 0.5],
        }
    ]


def test_admission_estimates_every_sample_and_the_whole_text():
    import inspect

    from anvil.rlgym.runs import service

    src = inspect.getsource(service)
    assert 'calls = int(j.get("samples") or 1)' in src and "* calls" in src
    assert 'int(j.get("text_limit") or 0) // 3 + 500' in src
