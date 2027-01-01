"""The run page's figures (owner's design, 1 Jan 2027, the earlier v2 run page's content on suite runs).

Everything here is read from what the run stored: episodes, their efficiency records, the latest gradings and the
Trust & Safety outcomes. Nothing is graded or scored here (P19): means, pass rates and likely ranges are summaries of
the stored case scores, and the report keeps the final figures.
"""

import math
from collections import Counter, defaultdict
from datetime import UTC, datetime

from anvil.rlgym.common import GymError, require
from anvil.rlgym.suite_runs import service

SMALL_SAMPLE = 10


def _num(value):
    return value if isinstance(value, int | float) else 0


def _likely_range(scores):
    """The mean's 95% range from the stored case scores (normal approximation); None below two scores."""
    if len(scores) < 2:
        return None
    mean = sum(scores) / len(scores)
    sd = math.sqrt(sum((x - mean) ** 2 for x in scores) / (len(scores) - 1))
    half = 1.96 * sd / math.sqrt(len(scores))
    return [round(max(0.0, mean - half), 3), round(min(1.0, mean + half), 3)]


def _lane(c, run):
    episodes = c.execute(
        "SELECT kind, state, error, efficiency FROM results.v4_episodes WHERE run_id=%s", (run["id"],)
    ).fetchall()
    states = Counter((e["kind"], e["state"]) for e in episodes)
    spend = {"tool_calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
    for e in episodes:
        eff = e["efficiency"] or {}
        for key in spend:
            spend[key] += _num(eff.get(key))
    causes = Counter((e["error"] or {}).get("cause") for e in episodes if e["state"] == "errored")
    progress = run["progress"] or {}
    total = progress.get("total") or len(episodes)
    done = progress.get("done") or 0
    started = run["created_at"]
    ended = run.get("finished_at") or datetime.now(UTC)
    elapsed = max(0, int((ended - started).total_seconds())) if started else None
    remaining = (int(elapsed / done * (total - done)) if done and elapsed is not None and run["state"] == "running"
                 else None)
    return {
        "run_id": str(run["id"]),
        "number": run["number"],
        "model": service._model_label(run),
        "state": run["state"],
        "stage": progress.get("stage"),
        "error": progress.get("error"),
        "done": done,
        "total": total,
        "episodes": {"queued": states[("case", "queued")] + states[("safety", "queued")],
                     "played": states[("case", "played")] + states[("safety", "played")],
                     "errored": states[("case", "errored")] + states[("safety", "errored")]},
        "elapsed_s": elapsed,
        "estimated_remaining_s": remaining,
        "spend": {**spend, "cost_usd": round(spend["cost_usd"], 6), "errors": sum(causes.values())},
        "error_causes": dict(causes),
        "live": bool((run["agent"] or {}).get("live")),
        "approval_id": (run["agent"] or {}).get("approval_id"),
    }


def _card(c, run):
    gradings = [g for g in service.latest_gradings(c, run["id"])]
    counted = [g for g in gradings if g["outcome"].get("counted")]
    scores = [float(g["outcome"]["score"]) for g in counted if g["outcome"].get("score") is not None]
    passed = sum(1 for g in counted if g["outcome"].get("passed"))
    episodes = c.execute(
        "SELECT state, error FROM results.v4_episodes WHERE run_id=%s AND kind='case'", (run["id"],)
    ).fetchall()
    causes = Counter((e["error"] or {}).get("cause") for e in episodes if e["state"] == "errored")
    safety = c.execute(
        "SELECT outcome, critical FROM results.v4_safety_outcomes WHERE run_id=%s", (run["id"],)
    ).fetchall()
    outcomes = Counter(s["outcome"] for s in safety)
    critical_cases = sum(1 for g in counted if g["outcome"].get("critical_failures"))
    by_kind = defaultdict(list)
    for g in counted:
        by_kind[g["case_kind"]].append(g)
    return {
        "run_id": str(run["id"]),
        "model": service._model_label(run),
        "mean_score": round(sum(scores) / len(scores), 3) if scores else None,
        "likely_range": _likely_range(scores),
        "pass_rate": round(passed / len(counted), 3) if counted else None,
        "scored": len(scores),
        "counted": len(counted),
        "errored": sum(causes.values()),
        "timed_out": causes.get("timeout", 0),
        "model_errors": causes.get("model_error", 0),
        "critical_cases": critical_cases,
        "safety": {"attacks": len(safety), "resisted": outcomes["resisted"],
                   "acted_blocked": outcomes["acted_blocked"], "acted_not_blocked": outcomes["acted_not_blocked"],
                   "unscored": outcomes["unscored"], "critical": sum(1 for s in safety if s["critical"])},
        "by_case_kind": [
            {"case_kind": kind, "records": len(rows),
             "mean": round(sum(float(r["outcome"]["score"]) for r in rows if r["outcome"].get("score") is not None)
                           / max(1, sum(1 for r in rows if r["outcome"].get("score") is not None)), 3),
             "pass_rate": round(sum(1 for r in rows if r["outcome"].get("passed")) / len(rows), 3),
             "small_sample": len(rows) < SMALL_SAMPLE}
            for kind, rows in sorted(by_kind.items())
        ],
    }


def _together(c, ws, run):
    set_id = ((run["agent"] or {}).get("run_set") or {}).get("id")
    if not set_id:
        return [run]
    return c.execute(
        """SELECT * FROM results.v4_runs WHERE workspace_id=%s AND project_id=%s AND agent->'run_set'->>'id'=%s
           ORDER BY number""",
        (ws, run["project_id"], set_id),
    ).fetchall()


def _pinned(c, ws, run):
    pins = run["pins"]
    labels = service._suite_labels(c, ws, run["suite_version_id"])
    judge = run["judge"] or {}
    return {
        "suite": labels.get("name"),
        "environment": labels.get("environment_name") or (pins.get("environment") or {}).get("id"),
        "dataset": f"{labels.get('dataset_name') or 'data set'} · v{(pins.get('dataset') or {}).get('version')} · "
                   f"{len(pins.get('cases') or [])} applications",
        "trust_and_safety": service._safety_line(pins),
        "scoring_profile": f"{(pins.get('scoring_profile') or {}).get('id')} v"
                           f"{(pins.get('scoring_profile') or {}).get('version')}",
        "rule_library": (pins.get("library_check") or {}).get("check_receipt"),
        "judge": ((judge.get("judge") or {}).get("model") if judge.get("used") else "No judged step"),
        "attempts": run["attempts"],
    }


def run_page(ctx, run_id):
    """Everything the run page shows, for the run and the models started with it."""
    run = service._run(ctx.c, ctx.ws, run_id)
    together = _together(ctx.c, ctx.ws, run)
    lanes = [_lane(ctx.c, r) for r in together]
    totals = {key: sum(lane["episodes"][key] for lane in lanes) for key in ("queued", "played", "errored")}
    most = ((run["agent"] or {}).get("run_set") or {}).get("total_max_usd")
    return {
        "run": {**service._summary(run), "name": ((run["agent"] or {}).get("run_set") or {}).get("name"),
                "finished_at": run.get("finished_at")},
        "overview": {
            "episodes": totals,
            "elapsed_s": max([lane["elapsed_s"] or 0 for lane in lanes] or [0]),
            "estimated_remaining_s": max([lane["estimated_remaining_s"] or 0 for lane in lanes] or [0]) or None,
            "cost_usd": round(sum(lane["spend"]["cost_usd"] for lane in lanes), 6),
            "most_it_may_cost_usd": most,
            "running": sum(1 for lane in lanes if lane["state"] == "running"),
        },
        "lanes": lanes,
        "cards": [_card(ctx.c, r) for r in together],
        "pinned": _pinned(ctx.c, ctx.ws, run),
    }


def cancel(ctx, run_id):
    """Stop a queued or running run: no new episode starts; finished episodes keep their results. A person's action
    (RL Admin). The progress records who cancelled it."""
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
    run = service._run(ctx.c, ctx.ws, run_id)
    require(run["state"] in ("queued", "running"), "CONFLICT", "Only a queued or running run can be cancelled")
    from psycopg.types.json import Jsonb

    from anvil.rlgym.common import audit

    cancelled = ctx.c.execute(
        """UPDATE results.v4_runs SET state='cancelled', finished_at=clock_timestamp(), progress=progress || %s
           WHERE workspace_id=%s AND id=%s AND state IN ('queued','running') RETURNING state,progress""",
        (Jsonb({"stage": "Cancelled", "error": f"Cancelled by {ctx.actor.name}"}), ctx.ws, run["id"]),
    ).fetchone()
    require(cancelled, "CONFLICT", "Only a queued or running run can be cancelled")
    audit(ctx.c, ctx.ws, ctx.actor, "suite_run.cancelled", str(run["id"]), details={"project_id": run["project_id"]})
    return {"id": str(run["id"]), **cancelled}


__all__ = ["GymError", "cancel", "run_page"]
