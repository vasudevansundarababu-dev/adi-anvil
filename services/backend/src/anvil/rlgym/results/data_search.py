"""E-032 (owner, 3 Dec 2026): how the agent searched the bank's data, reported and not graded ("searched sensibly":
measured until there is a baseline to set a threshold from). Per episode and per model: queries (data.query), list
screens, data dictionary reads (data.schema), other reads, errors by code, replies truncated at the query's row cap,
screens with another page, replies cut at the agent's observation limit, and rows read.

From the sealed trajectories (scoring/kinds.py calls_of), read-only: a drill-down of the run report, so it applies to
past runs and never changes a stored report revision, a score or a pass.
"""

import collections

from anvil.rlgym.scoring import kinds

COUNTS = ("queries", "screens", "schema", "reads", "actions", "errors", "truncated", "has_more", "cut", "rows_read")
KIND_COUNT = {"query": "queries", "screen": "screens", "schema": "schema", "read": "reads", "action": "actions"}


def episode_search(bundle):
    """One episode's calls, counted. rows_read: the rows (records) the successful list, screen, query and read calls
    returned (before any cut at the agent's observation limit); the data dictionary's tables aren't rows."""
    calls = kinds.evidence_of(bundle)["calls"]
    out = dict.fromkeys(COUNTS, 0)
    codes = collections.Counter()
    for c in calls:
        out[KIND_COUNT[c["kind"]]] += 1
        if c["error"] is not None:
            codes[c["error"]] += 1
        out["truncated"] += c["truncated"]
        out["has_more"] += c["has_more"]
        out["cut"] += c["cut"]
        if c["read"] and c["error"] is None and c["kind"] != "schema":
            out["rows_read"] += c["row_count"] or 0
    out["errors"] = sum(codes.values())
    return {"calls": len(calls), **out, "error_codes": dict(sorted(codes.items()))}


def summarize(rows):
    """Per model: episodes, calls per episode, and each count's total."""
    by = collections.defaultdict(list)
    for r in rows:
        by[r["system_id"]].append(r)
    out = {}
    for sid, rs in by.items():
        codes = collections.Counter()
        for r in rs:
            codes.update(r["error_codes"])
        out[sid] = {
            "episodes": len(rs),
            "calls_per_episode": round(sum(r["calls"] for r in rs) / len(rs), 1),
            **{k: sum(r[k] for r in rs) for k in COUNTS},
            "rows_read_per_episode": round(sum(r["rows_read"] for r in rs) / len(rs), 1),
            "error_codes": dict(sorted(codes.items())),
        }
    return out


def data_search(d):
    """The drill-down for a run report: per model, the counts over its case episodes, and each episode's."""
    rows, episodes = [], []
    for e in d.cases:
        bundle = d.bundle(e)
        if not bundle:
            continue
        m = episode_search(bundle)
        rows.append({"system_id": e["system_id"], **m})
        episodes.append({"episode_id": e["id"], "model": d.name(e["system_id"]), "case_id": e["case_id"], **m})
    return {
        "note": (
            "How the agent searched the data (E-032), from the sealed trajectories: measured and reported, not graded. "
            "Queries are data.query calls; screens are list screens; truncated replies hit the query's row cap; "
            "has_more replies had another page; cut replies were longer than the agent was shown; rows read are the "
            "rows the successful reads returned."
        ),
        "models": [{"system_id": sid, "name": d.name(sid), **vals} for sid, vals in summarize(rows).items()],
        "episodes": episodes,
        "measured": len(rows),
        "not_measured": len(d.cases) - len(rows),
    }
