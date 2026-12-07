"""Forward-only disclosure-safe efficiency reporting over recorded calls and sealed timings."""

from collections import defaultdict
from decimal import Decimal
from statistics import median, quantiles

SCHEMA = "rlgym.run-efficiency.v1"
TOKEN_FIELDS = ("input", "output", "cache_read", "cache_write")
ZERO = Decimal(0)


def enabled(manifest):
    return manifest.get("efficiency_schema") == SCHEMA


def usage(calls, *, applicable=True, empty_known=False):
    totals = {}
    for key in TOKEN_FIELDS:
        known = [v for c in calls if (v := (c["report_usage"] or {}).get(key)) is not None]
        subtotal = sum(known)
        observed = len(known)
        complete = applicable and (bool(calls) or empty_known) and observed == len(calls)
        totals[key] = {
            "value": subtotal if complete else None,
            "known_subtotal": subtotal if observed or complete else None,
            "known_calls": observed,
            "calls": len(calls),
        }
    return totals


def _cost(calls):
    return sum((row["cost_usd"] for row in calls), ZERO)


def percent(numerator, denominator):
    return round(float(numerator / denominator) * 100, 2) if denominator else None


def _is_overhead(call):
    return (
        call["status"] in {"error", "ambiguous"}
        or bool((call["report_usage"] or {}).get("retry"))
        or call.get("attempt_outcome") in {"errored", "timed_out", "lease_lost", "cancelled"}
    )


def _overhead(calls, live):
    affected = [call for call in calls if _is_overhead(call)]
    total = usage(calls, applicable=live)
    overhead = usage(affected, applicable=live, empty_known=bool(calls))
    cost = _cost(affected)
    return {
        "calls": len(affected),
        "cost_usd": cost,
        "cost_share_pct": percent(cost, _cost(calls)),
        "tokens": overhead,
        "token_share_pct": {
            key: percent(overhead[key]["value"], total[key]["value"])
            if overhead[key]["value"] is not None and total[key]["value"] is not None
            else None
            for key in TOKEN_FIELDS
        },
        "unattributed_calls": sum(
            call["status"] == "ok" and call.get("attempt_outcome") is None for call in calls
        ),
    }


def _episode(row, calls, live, *, rescored=False):
    from anvil.rlgym.results.benchmark import outcome

    timings = row["timings"] or {}
    measured = timings.get("efficiency") or {}
    verdict = outcome(row, (row["id"],) if row["refused"] else (), rescored)
    return {
        "episode_id": row["id"],
        "case_id": row["case_id"],
        "kind": row["kind"],
        "system_id": row["system_id"],
        "model_version": row["system_version"],
        "mock": not live,
        "scored": verdict in {"passed", "failed", "refused"},
        "outcome": verdict,
        "tokens": usage(calls, applicable=live),
        "model_turns": sum(c["status"] == "ok" for c in calls)
        if calls or (row["sealed"] and not live)
        else None,
        "tool_calls": measured.get("tool_calls"),
        "tool_errors": measured.get("tool_errors"),
        "wall_ms": timings.get("wall_ms"),
        "model_turn_ms": measured.get("model_turn_ms"),
        "tool_ms": measured.get("tool_ms"),
        "cost_usd": _cost(calls),
        "estimated_cost_usd": _cost([c for c in calls if c["status"] == "ambiguous"]),
        "overhead": _overhead(calls, live),
    }


def distribution(values, eligible):
    if not values:
        return {"median": None, "p90": None, "n": 0, "eligible": eligible}
    return {
        "median": median(values),
        "p90": round(quantiles(values, n=10, method="inclusive")[-1], 2)
        if len(values) > 1
        else values[0],
        "n": len(values),
        "eligible": eligible,
    }


def _distribution(episodes):
    fields = {
        key: [e[key] for e in episodes if e[key] is not None]
        for key in ("model_turns", "tool_calls")
    }
    fields.update(
        {
            key: [
                e["tokens"][key]["value"] for e in episodes if e["tokens"][key]["value"] is not None
            ]
            for key in ("input", "output")
        }
    )
    return {key: distribution(values, len(episodes)) for key, values in fields.items()}


def _case_cost(episodes, calls):
    ordinary = [e for e in episodes if e["kind"] == "case"]
    case_ids = {e["episode_id"] for e in ordinary}
    cost = _cost([c for c in calls if c["episode_id"] in case_ids])
    scored = sum(e["scored"] for e in ordinary)
    passed = sum(e["outcome"] == "passed" for e in ordinary)
    return {
        "assigned_cases": len(ordinary),
        "scored_cases": scored,
        "passed_cases": passed,
        "case_cost_usd": cost,
        "cost_per_scored_case": cost / scored if scored else None,
        "cost_per_passed_case": cost / passed if passed else None,
    }


def _model(episodes, calls, model):
    live = bool(model.get("live"))
    ordinary = [e for e in episodes if e["kind"] == "case"]
    cohorts = {
        "all": ordinary,
        **{
            outcome: [e for e in ordinary if e["outcome"] == outcome]
            for outcome in ("passed", "failed")
        },
    }
    totals = usage(calls, applicable=live)
    i, o = totals["input"]["value"], totals["output"]["value"]
    return {
        "system_id": model["system_id"],
        "name": model["name"],
        "version": model["version"],
        "mock": not live,
        **_case_cost(episodes, calls),
        "refused_cases": sum(e["outcome"] == "refused" for e in ordinary),
        "runtime_errors": sum(e["outcome"] == "runtime_error" for e in ordinary),
        "cost_usd": _cost(calls),
        "tokens": totals,
        "output_share_pct": percent(o, i + o) if i is not None and o is not None else None,
        "overhead": _overhead(calls, live),
        "distributions": {key: _distribution(episodes) for key, episodes in cohorts.items()},
    }


def project(c, ws, run_id, manifest, pass_row, *, episode_id=None, summary=False):
    if not enabled(manifest):
        return None
    pass_id = (pass_row or {}).get("id")
    rows = c.execute(
        """SELECT e.id,e.case_id,e.kind,e.system_id,e.system_version,e.state,b.timings,
                  b.episode_id IS NOT NULL AS sealed,s.score,s.passed,s.blocked_reasons,
                  f.episode_id IS NOT NULL AS refused
           FROM runs.episodes e LEFT JOIN runs.sealed_evidence b ON b.episode_id=e.id
           LEFT JOIN scoring.episode_scores s ON s.episode_id=e.id AND s.pass_id=%s
           LEFT JOIN scoring.refused_episodes f ON f.episode_id=e.id AND f.pass_id=%s
           WHERE e.workspace_id=%s AND e.run_id=%s AND (%s::text IS NULL OR e.id=%s)
           ORDER BY e.id""",
        (pass_id, pass_id, ws, run_id, episode_id, episode_id),
    ).fetchall()
    calls = c.execute(
        """SELECT l.episode_id,l.use,l.status,l.report_usage,l.cost_usd,a.outcome AS attempt_outcome
           FROM systems.live_calls l LEFT JOIN runs.episode_attempts a
             ON a.workspace_id=l.workspace_id AND a.episode_id=l.episode_id AND a.try=l.episode_try
           WHERE l.workspace_id=%s AND l.run_id=%s AND (%s::text IS NULL OR l.episode_id=%s)
           ORDER BY l.id""",
        (ws, run_id, episode_id, episode_id),
    ).fetchall()
    assigned = {e["id"]: e["system_id"] for e in rows}
    models = {m["system_id"]: m for m in manifest["models"]}
    by_episode, by_model, agent, other, unattributed = (
        defaultdict(list),
        defaultdict(list),
        [],
        [],
        [],
    )
    for call in calls:
        if call["use"] != "agent":
            other.append(call)
            continue
        agent.append(call)
        eid = call["episode_id"]
        if eid in assigned:
            by_episode[eid].append(call)
            by_model[assigned[eid]].append(call)
        else:
            unattributed.append(call)
    episodes = [
        _episode(
            row,
            by_episode[row["id"]],
            bool(models[row["system_id"]].get("live")),
            rescored=(pass_row or {}).get("reason") == "rescore",
        )
        for row in rows
    ]
    if episode_id:
        return episodes[0] if episodes else None
    return {
        "schema": SCHEMA,
        "recorded_run_cost_usd": _cost(calls),
        "agent_cost_usd": _cost(agent),
        "other_cost_usd": _cost(other),
        "unattributed_agent_cost_usd": _cost(unattributed),
        "estimated_cost_usd": _cost([c for c in calls if c["status"] == "ambiguous"]),
        "ordinary_case_cost": _case_cost(episodes, agent),
        "models": [
            _model([e for e in episodes if e["system_id"] == sid], by_model[sid], model)
            for sid, model in models.items()
        ],
        **({} if summary else {"episodes": episodes}),
    }
