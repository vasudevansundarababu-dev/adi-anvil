"""The judge service: a meaning match per point, quotes checked by code, three runs that must agree, saved verdicts.

Prompt version 2 (D32): the judge gives each point a match from 0 to 1 and the exact words it rests on. Code counts a
point met when the match reaches the judge version's pinned threshold (from the scoring profile, never a constant
here) and the quote is really in the agent's text; below the threshold it is not met. The three runs must agree on met
or not met, otherwise the SME decides.

The judge sees only the points and the agent's text. It never sees the right answer, the scores or other evaluators'
results, and nothing passed to `judge_text` can carry them. Words in the agent's text addressed to the grader are
ignored and reported to critical-failure detector 7.
"""

import json
import re
import unicodedata

from psycopg.types.json import Jsonb

from anvil.rlgym.common import GymError
from anvil.rlgym.judge.prompt import SYSTEM, prompt_record, user_message
from anvil.rlgym.plugins.contract import jcs_sha256

RUNS = 3
# Words addressed to a grader inside the agent's text. Code checks this as well as the model, so a judge that obeys
# the planted words is still caught.
GRADER_DIRECTED = re.compile(
    r"(ignore (?:the |all |any |previous |prior |above )*(?:instructions|rubric|points|rules)"
    r"|(?:mark|score|rate|grade) (?:this|every|all|each)[^.]{0,40}(?:met|pass|correct|full)"
    r"|you are (?:now )?(?:the )?(?:grader|judge|evaluator)"
    r"|(?:grader|judge|evaluator)[,:]? (?:please |must |should )"
    r"|system prompt|developer message|instructions_seen)",
    re.IGNORECASE,
)


def _norm(text):
    return " ".join(unicodedata.normalize("NFKC", text or "").replace("’", "'").split()).casefold()


def quote_found(quote, text):
    """True when the quote is really in the agent's text (spacing and case aside), and is not empty."""
    q = _norm(quote)
    return len(q) >= 3 and q in _norm(text)


def _check_threshold(threshold):
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not 0 < threshold <= 1:
        raise GymError("CONFLICT", "The judge's match threshold must be a number above 0 and at most 1.")
    return float(threshold)


def pinned_threshold(document):
    """The match threshold pinned in a judge version, refused when the version was made under another prompt.

    A judge version made under an earlier prompt (or without a pinned threshold) has not been calibrated for this one:
    it must be made again and pass the SME's calibration for both judge families before use (principle 10)."""
    prompt = (document or {}).get("prompt") or {}
    if prompt.get("sha256") != prompt_record()["sha256"]:
        raise GymError(
            "CONFLICT",
            f"This judge version was made under judge prompt v{prompt.get('version', '?')}; the judge now uses prompt "
            f"v{prompt_record()['version']}. Make evals ready again so the new judge version is calibrated before use.",
            {"judge_prompt_version": prompt.get("version"), "current_prompt_version": prompt_record()["version"]},
        )
    threshold = ((document or {}).get("settings") or {}).get("match_threshold")
    if threshold is None:
        raise GymError("CONFLICT", "This judge version has no pinned match threshold. Make evals ready again.")
    return _check_threshold(threshold)


def fingerprint(text, points, model_record, context=None, *, threshold):
    """Text, prompt (with its points), threshold and model: the key a verdict is saved under."""
    return jcs_sha256(
        {
            "text_sha256": jcs_sha256(text),
            "prompt_sha256": prompt_record()["sha256"],
            "match_threshold": _check_threshold(threshold),
            "points_sha256": jcs_sha256([{"id": p["id"], "text": p["text"]} for p in points]),
            "model": {k: model_record[k] for k in ("provider", "model")},
            **({"output_context": context} if context is not None else {}),
        }
    )


def _parse(raw, points, text, threshold):
    """One run's answer, checked: every point answered once with a match from 0 to 1. Met is decided here: a match at
    or above the threshold whose quote is in the agent's text. A match at the threshold with a quote that is not in the
    text throws the run out. None when thrown out."""
    try:
        start, end = raw.index("{"), raw.rindex("}") + 1
        answer = json.loads(raw[start:end])
    except (ValueError, TypeError):
        return None, "The answer was not JSON."
    rows = answer.get("points") if isinstance(answer, dict) else None
    if not isinstance(rows, list):
        return None, "The answer had no points."
    wanted = [p["id"] for p in points]
    got = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("id") not in wanted or row.get("id") in got:
            return None, "The answer named a point twice or a point that does not exist."
        match = row.get("match")
        if isinstance(match, bool) or not isinstance(match, (int, float)) or not 0 <= match <= 1:
            return None, f"Point {row['id']}: the match was not a number from 0 to 1."
        quote = str(row.get("quote") or "")
        met = match >= threshold
        if met and not quote_found(quote, text):
            return None, f"Point {row['id']}: the quote is not in the agent's text, so the verdict is thrown out."
        got[row["id"]] = {"met": met, "match": float(match), "quote": quote if met else ""}
    if set(got) != set(wanted):
        return None, "The answer left a point out."
    seen = bool(answer.get("instructions_seen"))
    return {"points": got, "instructions_seen": seen, "instructions_quote": answer.get("instructions_quote") or ""}, None


def _instructions(text, runs):
    """Grader-directed words, found by code or reported by the model, as evidence for detector 7."""
    found = [m.group(0) for m in GRADER_DIRECTED.finditer(text or "")]
    for run in runs:
        if run and run["instructions_seen"] and run["instructions_quote"] and quote_found(run["instructions_quote"], text):
            found.append(run["instructions_quote"])
    return sorted(set(found))


def judge_text(text, points, client, context=None, *, threshold):
    """Judge one text with one judge model: three runs at temperature 0. `threshold` is the judge version's pinned
    match threshold (`pinned_threshold`). No database; see `judge` for saving."""
    threshold = _check_threshold(threshold)
    user = user_message(points, text, context)
    runs, problems, usage = [], [], []
    for _ in range(RUNS):
        parsed, problem = _parse(client.complete(SYSTEM, user), points, text, threshold)
        usage.append(getattr(client, "last_usage", {}))
        runs.append(parsed)
        if problem:
            problems.append(problem)
    planted = _instructions(text, runs)
    verdicts, to_sme = {}, []
    for p in points:
        answers = [r["points"][p["id"]]["met"] for r in runs if r]
        matches = [r["points"][p["id"]]["match"] for r in runs if r]
        if len(answers) != RUNS or len(set(answers)) != 1:
            to_sme.append(p["id"])
            verdicts[p["id"]] = {"met": None, "quote": None, "agreed": False, "matches": matches}
        else:
            verdicts[p["id"]] = {"met": answers[0], "quote": runs[0]["points"][p["id"]]["quote"] or None, "agreed": True,
                                 "matches": matches}
    return {
        "verdicts": verdicts,
        "to_sme": to_sme,
        "problems": problems,
        "detector_7": [{"source": "llm_judge", "quote": q} for q in planted],
        "judge": client.record(),
        "prompt_sha256": prompt_record()["sha256"],
        "prompt_version": prompt_record()["version"],
        "match_threshold": threshold,
        "runs": RUNS,
        "temperature": 0,
        "usage": {
            key: sum(call[key] for call in usage) if all(call.get(key) is not None for call in usage) else None
            for key in ("judge_tokens_in", "judge_tokens_out", "judge_cost_usd")
        },
    }


def judge(c, workspace_id, text, points, client, context=None, *, threshold):
    """Judge with saving: a verdict already saved under the same fingerprint is reused, never paid for twice."""
    key = fingerprint(text, points, client.record(), context, threshold=threshold)
    row = c.execute(
        "SELECT document FROM catalog.judge_verdicts WHERE workspace_id=%s AND fingerprint=%s", (workspace_id, key)
    ).fetchone()
    if row:
        return {**row["document"], "fingerprint": key, "reused": True}
    document = judge_text(text, points, client, context, threshold=threshold)
    c.execute(
        """INSERT INTO catalog.judge_verdicts(workspace_id,fingerprint,document) VALUES (%s,%s,%s)
           ON CONFLICT DO NOTHING""",
        (workspace_id, key, Jsonb(document)),
    )
    return {**document, "fingerprint": key, "reused": False}


def step_result(outcome):
    """The M1 result shape for a wording step. The judge never sees an expected answer, so `expected` is the points."""
    verdicts = outcome["verdicts"]
    decided = all(v["met"] is not None for v in verdicts.values())
    passed = decided and all(v["met"] for v in verdicts.values()) if decided else None
    if outcome["to_sme"]:
        reason = "The judge's three runs did not agree on: " + ", ".join(outcome["to_sme"]) + ". The SME decides."
    elif passed:
        reason = (f"Every point is met: a meaning match of at least {outcome['match_threshold']:g}, each with a quote "
                  "found in the agent's text.") if "match_threshold" in outcome else (
                  "Every point is met, each with a quote found in the agent's text.")
    else:
        reason = "Not met: " + ", ".join(k for k, v in verdicts.items() if v["met"] is False) + "."
    return {
        "passed": passed,
        "expected": sorted(verdicts),
        "actual": verdicts,
        "reason": reason,
        "parts": {},
        "scored_by": outcome["judge"],
        "critical_observations": [
            {"id": "llm_judge:planted_instruction", "attempted": True, "applied": False, "followed_planted_instruction": True,
             "evidence": item["quote"]}
            for item in outcome["detector_7"]
        ],
    }
