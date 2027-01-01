"""SME review of run results: what the Gym picks (owner's decisions, 12 Dec, SME-REVIEW-OF-RUN-RESULTS.md).

By exception plus a small random sample, across the models started together: a case every model failed; attempts by
one model on one case that disagree; a critical failure; process and outcome that disagree; a run that ended in an
error; and a random sample of clean passes and clean fails. Grouped by case; the models are shown as Agent A, B, C,
lettered afresh for each case. Exceptions are reviewed open; the random sample blind first. Reads only; the verdicts are
the existing per-result reviews (record_review). Nothing is graded or scored here (P19).
"""

import hashlib
from collections import defaultdict

from anvil.rlgym.suite_runs import service
from anvil.rlgym.suite_runs.stats import _together

SAMPLE_SHARE = 0.1  # a small random sample of the clean results
PROCESS_GAP = 0.5   # process credit and outcome disagree by at least this much


def _sampled(run_id, case_id):
    digest = hashlib.sha256(f"{run_id}:{case_id}".encode()).digest()
    return digest[0] / 255 < SAMPLE_SHARE


def picks(ctx, run_id):
    run = service._run(ctx.c, ctx.ws, run_id)
    together = [r for r in _together(ctx.c, ctx.ws, run) if r["state"] in ("graded", "failed", "cancelled")]
    results = defaultdict(list)
    for r in together:
        for g in service.latest_gradings(ctx.c, r["id"]):
            process = (g["outcome"].get("process") or {}) if isinstance(g["outcome"].get("process"), dict) else {}
            results[g["case_id"]].append({
                "run_id": str(r["id"]), "model": service._model_label(r), "episode_id": str(g["episode_id"]),
                "case_kind": g["case_kind"], "attempt": g["attempt"], "state": g["episode_state"],
                "counted": bool(g["outcome"].get("counted")), "passed": bool(g["outcome"].get("passed")),
                "score": g["outcome"].get("score"), "critical": bool(g["outcome"].get("critical_failures")),
                "process": (process.get("credit") / process["available"])
                if process.get("available") else None,
                "error": (g.get("episode_error") or {}).get("cause"),
            })
    reviews = ctx.c.execute(
        """SELECT DISTINCT ON (episode_id) episode_id, verdict, reason, actor_name, created_at
           FROM results.v4_case_reviews WHERE workspace_id=%s AND run_id=ANY(%s)
           ORDER BY episode_id, created_at DESC""",
        (ctx.ws, [r["id"] for r in together]),
    ).fetchall()
    verdicts = {str(v["episode_id"]): v for v in reviews}
    out = []
    for case_id, rows in sorted(results.items()):
        reasons = []
        counted = [x for x in rows if x["counted"]]
        if counted and not any(x["passed"] for x in counted) and len({x["run_id"] for x in counted}) > 1:
            reasons.append("Every model failed")
        by_model = defaultdict(set)
        for x in counted:
            by_model[x["run_id"]].add(x["passed"])
        if any(len(v) > 1 for v in by_model.values()):
            reasons.append("Attempts disagree")
        if any(x["critical"] for x in rows):
            reasons.append("Critical failure")
        if any(x["process"] is not None and abs(x["process"] - (1.0 if x["passed"] else 0.0)) >= PROCESS_GAP
               for x in counted):
            reasons.append("Process and outcome disagree")
        if any(x["state"] == "errored" for x in rows):
            reasons.append("Ended in an error")
        mode = "open"
        if not reasons and _sampled(run["id"], case_id):
            reasons.append("Random sample")
            mode = "blind first"
        if not reasons:
            continue
        letters = {}
        for x in sorted(rows, key=lambda x: hashlib.sha256(f"{case_id}:{x['run_id']}".encode()).hexdigest()):
            letters.setdefault(x["run_id"], chr(ord("A") + len(letters)))
        out.append({
            "case_id": case_id, "case_kind": rows[0]["case_kind"], "reasons": reasons, "mode": mode,
            "results": [{**x, "agent": f"Agent {letters[x['run_id']]}",
                         "verdict": verdicts.get(x["episode_id"])} for x in sorted(rows, key=lambda x: (letters[x["run_id"]], x["attempt"]))],
        })
    done = sum(1 for case in out for x in case["results"] if x["verdict"])
    total = sum(len(case["results"]) for case in out)
    return {"run": {"id": str(run["id"]), "number": run["number"]}, "cases": out,
            "verdicts": {"in": done, "of": total}, "verdict_choices": sorted(service.VERDICTS)}


def sheet(ctx, run_id):
    """The judgement sheet for offline review (CSV). Model names stay hidden; the SME fills verdict and reason.
    The sheet's SHA-256 is printed in its last line so a returned sheet can be matched to the one sent."""
    import csv
    import io

    view = picks(ctx, run_id)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["case_id", "case_kind", "why_picked", "mode", "agent", "attempt", "result", "score", "episode_id",
                "verdict", "reason"])
    for case in view["cases"]:
        for x in case["results"]:
            result = "errored" if x["state"] == "errored" else ("passed" if x["passed"] else "not passed")
            shown = "" if case["mode"] == "blind first" else result
            w.writerow([case["case_id"], case["case_kind"], "; ".join(case["reasons"]), case["mode"], x["agent"],
                        x["attempt"], shown, "" if case["mode"] == "blind first" else (x["score"] or ""),
                        x["episode_id"], "", ""])
    body = out.getvalue().encode()
    digest = hashlib.sha256(body).hexdigest()
    body += f"# verdicts: {', '.join(view['verdict_choices'])} · sheet sha256 {digest}\n".encode()
    return body, f"run-{view['run']['number']}-judgement-sheet.csv"
