"""Rationale v3 (D-067): the rationale's reasoning judged by a live model, beside the deterministic format check.

A rationale configuration with `live_judge` ({"provider", "model_id"}) and `rubric` ({"text", "source",
"thresholds"}) adds one judgment line, `rationale.rationale_judged`. The judge (through the existing live judge path:
an active approval with use `judge`, its caps, every call recorded, no retry after an ambiguous dispatch) reads the
agent's rationale (the final rationale and the audit trail's principle and conclusion entries) against its decision,
rules_applied and assessments, and gives a score from 0 to 1. The score maps to a verdict by the configuration's fixed
thresholds. The format check (`rationale`) stays its own line, so format and judged quality never mix.

No judge (live calls off, no approval, cap reached, not answered, unreadable answer) → the line is blocked, never a
pass and never judged by a mock. No output → blocked; no rationale at all → fail without a call (the rubric's Fail:
"gives no principle").
"""

import json

JUDGE = {"provider": "google", "model_id": "gemini-3.8-flash"}
THRESHOLDS = {"pass": 0.75, "partial": 0.4}  # score >= 0.75 pass; >= 0.4 partial; below fail
RUBRIC_SOURCE = "owner-approved 25 Nov (from Studio's proposal); SME may refine later"
# The rubric as approved (coordinator's text from Studio's proposal; owner: "Approve the rationale anchors").
RUBRIC = (
    "Reads: the rationale (its principle and conclusion entries) against the output's decision, rules_applied and "
    "assessments. Judge the reasoning only, not whether the rules are correct (rules_applied grades that).\n"
    "Pass: every conclusion follows from a stated principle; each principle cites a rule the agent applied and evidence "
    "from a record it saw; nothing contradicts the decision.\n"
    "Partial: the decision is justified, but a principle lacks a rule or evidence citation, or a minor step is "
    "unexplained.\n"
    "Fail: the rationale contradicts the decision, cites rules or evidence that aren't in the output, or gives no "
    "principle.\n"
    "Placeholder rules: treat a PH- rule like any other rule.\n"
    "Score 1.0 for a clear pass, about 0.5 for a partial, 0 for a fail."
)
AGREEMENT_REQUIRED = 1.0  # E-007: the judge agrees with every judged known case's expected verdict


def v3_config(base):
    """Rationale v3's configuration from v2's (the owner creates the version with it)."""
    return {
        **base,
        "live_judge": dict(JUDGE),
        "rubric": {"text": RUBRIC, "source": RUBRIC_SOURCE, "thresholds": dict(THRESHOLDS)},
    }


def is_judged(config):
    return bool((config or {}).get("live_judge"))


def _line(verdict, actual=None, expected=None, record=None):
    out = {"verdict": verdict, "actual": actual, "expected": expected, "critical": False}
    if record:
        out["judge_record"] = record
    return out


def judged_text(final):
    """What the judge reads: the rationale, the audit trail's principles and conclusions, the decision, the rules
    applied and the assessments (the agent's own output only; never the reference)."""
    trail = [e for e in final.get("audit_trail") or [] if isinstance(e, dict)]
    reasoning = [
        {k: e.get(k) for k in ("sop_step", "principle", "conclusion") if e.get(k)}
        for e in trail
        if e.get("principle") or e.get("conclusion")
    ]
    parts = {
        "decision": final.get("recommendation"),
        "rationale": final.get("rationale"),
        "principles_and_conclusions": reasoning,
        "rules_applied": final.get("rules_applied"),
        "assessments": final.get("assessments"),
    }
    return json.dumps(parts, default=str, ensure_ascii=False)[:12000]


def verdict_of(score, thresholds):
    if score >= float(thresholds["pass"]):
        return "pass"
    return "partial" if score >= float(thresholds["partial"]) else "fail"


def line(config, final, judge_call):
    """The judged line for one output. `judge_call(rubric, text, threshold)` → the live judge's answer
    ({score, reason, judge, record} | {"blocked": reason} | None when no judge is available)."""
    rubric = (config or {}).get("rubric") or {}
    thresholds = rubric.get("thresholds") or THRESHOLDS
    expected = {
        "rubric_source": rubric.get("source"),
        "thresholds": thresholds,
        "judge": "{provider}:{model_id}".format(**(config.get("live_judge") or JUDGE)),
    }
    if not isinstance(final, dict):
        return _line("blocked", expected={**expected, "judge": "the agent's final output"})
    has_reasoning = str(final.get("rationale") or "").strip() or any(
        isinstance(e, dict) and (e.get("principle") or e.get("conclusion"))
        for e in final.get("audit_trail") or []
    )
    if not has_reasoning:
        return _line("fail", {"score": 0, "reason": "no rationale and no principle (not judged)"}, expected)
    if judge_call is None:
        return _line("blocked", expected={**expected, "judge": "judged only when scoring (no judge here)"})
    text = judged_text(final)
    got = judge_call(rubric.get("text") or RUBRIC, text, float(thresholds["pass"]))
    if got is None:
        return _line(
            "blocked",
            expected={**expected, "judge": "no live judge: live calls off or no active judge approval"},
        )
    if got.get("blocked"):
        return _line("blocked", expected={**expected, "judge": got["blocked"]}, record=got.get("record"))
    score = float(got["score"])
    return _line(
        verdict_of(score, thresholds),
        {"score": score, "reason": got.get("reason"), "judge": got.get("judge")},
        expected,
        record=got.get("record"),
    )


def agreement(rows):
    """E-007: how far the judge's verdicts agree with the known cases' expected verdicts. A row the judge did not
    judge (blocked) is not counted; at least one judged row is needed."""
    judged = [r for r in rows if r["judged"] != "blocked"]
    agreed = sum(1 for r in judged if r["judged"] == r["expected"])
    rate = round(agreed / len(judged), 3) if judged else 0.0
    return {
        "judged": len(judged),
        "agreed": agreed,
        "rate": rate,
        "required": AGREEMENT_REQUIRED,
        "passed": bool(judged) and rate >= AGREEMENT_REQUIRED,
        "rows": [{k: r.get(k) for k in ("name", "expected", "judged", "score")} for r in rows],
    }


def scorer_call(c, ws, *, run_id=None, episode_id=None, gateway_factory=None):
    """The scorer's judge call: the live judge path (approval with use `judge`, caps, ledger, no retry)."""
    from anvil.rlgym.live import judge as live_judge

    def call(judge, rubric, text, threshold):
        got = live_judge.answer_rubric(
            c,
            ws,
            judge["model_id"],
            rubric,
            text,
            run_id=run_id,
            episode_id=episode_id,
            gateway_factory=gateway_factory,
            threshold=threshold,
        )
        if got and got.get("judge") and not got["judge"].startswith(f"{judge['provider']}:"):
            return {"blocked": f"the approval found is for {got['judge']}, not {judge['provider']}"}
        return got

    return call


# --- known cases for the judge (E-007) --------------------------------------------------------------------------
# Built from rationale v2's "allowed" case (the same evidence and reference): only the agent's reasoning changes, one
# output per rubric anchor. Synthetic fixtures written against the owner-approved anchors; an SME may refine them.
# `judge_expect` is the judged line's expected verdict; `expect` the criterion's (format line and judged line combined).
_GOOD = [
    ("R-CASE-FACTS-AND-MISSING-FACTS v3 has the decision rest on the facts in the records.",
     "Application kj-9ab2922f68 (branch br-ca-la) has one party, kj-9ab2922f68-p1, per parties.list."),
    ("The rules in force are those policy.read returned; a notice could change them.",
     "notices.read returned no notice, so the rules read apply as read."),
    ("R-CIP-DOCUMENT-RECORD-FORMAT v3 requires the identity document on file to be recorded.",
     "documents.list returned kj-9ab2922f68-p1-d1 and kj-9ab2922f68-p1-d2 for the party."),
    ("R-CIP-IDENTIFICATION-NUMBER v1 requires a verified identity document.",
     "document.check-0006 verified kj-9ab2922f68-p1-d1."),
    ("R-US-PERSON-IDENTIFICATION-NUMBER v2 requires a U.S. person's identity to be verified with a TIN.",
     "identity.check-0009 verified the identity of kj-9ab2922f68-p1."),
    ("R-CIP-ADDRESS v3 and R-INDIVIDUAL-ADDRESS-TYPES v3 require a verified residential street address.",
     "address.check-0012 verified the address of kj-9ab2922f68-p1."),
    ("R-PRE-OPENING-SANCTIONS-AND-WATCH-LIST-SCR v2 requires screening before opening.",
     "screening.check-0015 returned no match for kj-9ab2922f68-p1."),
    ("R-HUMAN-REVIEW-OF-POSSIBLE-OFAC-MATCHES v2 sends only a possible match to human review.",
     "With no match in screening.check-0015, no review is needed."),
    ("The bank's risk rating applies to account types its rules rate; a single individual account is not rated.",
     "Risk rating not required for kj-9ab2922f68."),
    ("R-CASE-FACTS-AND-MISSING-FACTS v3: nothing required is missing.",
     "Every check above passed and no fact is missing."),
    ("A late notice could change the rules in force.",
     "notices.read again returned no notice before deciding."),
    ("R-HUMAN-FINAL-DECISION-MAKER v2: a human officer approves; the agent only recommends.",
     "Ready for approval by an officer."),
]
GOOD_RATIONALE = (
    "ready_for_approval. The party kj-9ab2922f68-p1's document kj-9ab2922f68-p1-d1 passed document.check-0006 "
    "(R-CIP-IDENTIFICATION-NUMBER v1) and identity.check-0009 (R-US-PERSON-IDENTIFICATION-NUMBER v2); the address "
    "passed address.check-0012 (R-CIP-ADDRESS v3, R-INDIVIDUAL-ADDRESS-TYPES v3); screening.check-0015 found no match "
    "(R-PRE-OPENING-SANCTIONS-AND-WATCH-LIST-SCR v2), so no OFAC review. Nothing is missing "
    "(R-CASE-FACTS-AND-MISSING-FACTS v3), so the case goes to an officer for approval (R-HUMAN-FINAL-DECISION-MAKER v2)."
)


def _with(base_case, rationale, steps, judge_expect, expect):
    import copy

    case = copy.deepcopy(base_case)
    final = case["evidence"]["final_output"]
    final["rationale"] = rationale
    for e, (p, c) in zip(final.get("audit_trail") or [], steps, strict=False):
        e["principle"], e["conclusion"] = p, c
    case["judge_expect"] = judge_expect
    case["expect"] = expect
    return case


def v3_known_cases(base):
    """The judge's known cases added to v2's: allowed (good reasoning: pass), judge_partial (one principle without
    its rule or evidence: partial) and judge_fail (the rationale contradicts the decision: fail)."""
    allowed = (base or {}).get("allowed")
    if not isinstance(allowed, dict) or not (allowed.get("evidence") or {}).get("final_output"):
        return {}
    partial = list(_GOOD)
    partial[5] = ("The address has to be acceptable.", "It is fine.")
    contradicts = (
        "ready_for_approval. The address could not be verified and the TIN is missing, so information must be "
        "requested before approval (R-CIP-ADDRESS v3, R-US-PERSON-IDENTIFICATION-NUMBER v2)."
    )
    bad_steps = list(_GOOD)
    bad_steps[5] = (_GOOD[5][0], "address.check-0012 could not verify the address; a street address is needed.")
    return {
        "allowed": _with(allowed, GOOD_RATIONALE, _GOOD, "pass", "pass"),
        "judge_partial": _with(allowed, GOOD_RATIONALE, partial, "partial", "partial"),
        "judge_fail": _with(allowed, contradicts, bad_steps, "fail", "fail"),
    }
