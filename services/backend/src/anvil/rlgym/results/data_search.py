"""E-032 (owner, 3 Dec 2026): how the agent searched the bank's data, reported and not graded ("searched sensibly":
measured until there is a baseline to set a threshold from). Per episode and per model: queries (data.query), list
screens, data dictionary reads (data.schema), other reads, clock calls (clock.wait and clock.now: calls like any other,
Studio v6 §3), errors by code, replies truncated at the query's row cap, screens with another page, replies cut at the
agent's observation limit, unfiltered searches, and rows read.

One build (coordinator, 3 Dec 2026: "report query count, rows returned vs needed, truncated results, and unfiltered or
whole-table queries"):
- unfiltered: a query with no WHERE that reads a table, or a screen called with no filter (the whole table);
- rows needed: the case key's decisive records (its evidence_ids, in the phase the answer came in), how many of them the
  agent was shown, and the rows read per decisive record. Counts only: no id or key value is shown.

Query breadth (owner, 3 Dec 2026: "If it gets all the data then its agent fault"; coordinator: reported, not graded, no
threshold, a null is unknown and never inferred), from Studio's call log `rows_matched` (the rows a call's SQL or
filters matched in all, past a query's row cap and across a screen's pages; the agent never sees it):
- rows matched: what the successful reads matched, each read once (its operation, SQL and filters, never its page:
  every page of a screen reports the same total); with the reads whose rows matched is unknown counted beside it;
- broad queries: the successful queries that matched more rows than they returned (cut at the row cap), with the
  queries whose breadth is unknown counted beside them;
- rows matched per decisive record, over episodes whose reads all say what they matched (an episode that read
  nothing matched 0).

From the sealed trajectories (scoring/kinds.py calls_of) and the case keys, read-only: a drill-down of the run report,
so it applies to past runs and never changes a stored report revision, a score or a pass.
"""

import collections
import json

from anvil.rlgym.scoring import kinds

COUNTS = (
    "queries",
    "screens",
    "schema",
    "reads",
    "actions",
    "clock",
    "errors",
    "truncated",
    "has_more",
    "cut",
    "unfiltered",
    "rows_read",
)
KIND_COUNT = {
    "query": "queries",
    "screen": "screens",
    "schema": "schema",
    "read": "reads",
    "action": "actions",
    "clock": "clock",
}


def unfiltered(c):
    """A whole-table search: a successful query that reads a table and has no WHERE, or a list screen with no filter
    (its arguments other than paging, sorting and purpose)."""
    if c["error"] is not None:
        return False
    if c["kind"] == "query":
        return bool(c["tables"]) and not any(
            k == "word" and t.lower() == "where" for k, t in kinds.sql_tokens(c["sql"])
        )
    return c["kind"] == "screen" and not c["filters"]


def decisive_of(key, ev):
    """The case key's decisive records in the phase the answer came in (kinds.key_at_answer); None when the key names
    none it can read (no key, a Studio reference without evidence_ids, unreadable phases)."""
    if not isinstance(key, dict):
        return None
    at, _, why = kinds.key_at_answer(key, ev)
    ids = (at or {}).get("evidence_ids") if not why else None
    if not (isinstance(ids, list) and all(isinstance(x, str) and x for x in ids)):
        return None
    return set(ids)


def _read_key(c):
    """One read, for breadth: its operation, SQL and filters, never its page (every page of a screen reports the rows its
    filters match in all; paging through them doesn't widen the search)."""
    return c["tool"], c["sql"], json.dumps(c["filters"], sort_keys=True, default=str)


def breadth(calls):
    """How broad the successful reads were (never inferred: a read whose call log gives no rows_matched is unknown).
    rows_matched: the rows they matched, each read once (0 when nothing was read; None when no read says);
    rows_matched_unknown: the reads that don't say. broad: the queries that matched more rows than they returned (None
    when queries were made and the breadth of none is known); breadth_known and broad_unknown: the queries whose
    breadth is known, and isn't."""
    matched, broad, known, unknown = {}, 0, 0, 0
    for c in calls:
        if not (c["read"] and c["error"] is None and c["kind"] not in ("schema", "clock")):
            continue
        k, n = _read_key(c), c["rows_matched"]
        had = matched.get(k)
        matched[k] = n if had is None else had if n is None else max(had, n)
        if c["kind"] == "query":
            if n is None or c["row_count"] is None:
                unknown += 1
            else:
                known += 1
                broad += n > c["row_count"]
    values = [v for v in matched.values() if v is not None]
    return {
        "rows_matched": sum(values) if values or not matched else None,
        "rows_matched_unknown": len(matched) - len(values),
        "broad": broad if known or not unknown else None,
        "breadth_known": known,
        "broad_unknown": unknown,
    }


def episode_search(bundle, key=None):
    """One episode's calls, counted. rows_read: the rows (records) the successful list, screen, query and read calls
    returned (before any cut at the agent's observation limit); the data dictionary's tables aren't rows. With the case
    key: decisive (how many records it needs) and decisive_shown (how many of them a read showed the agent)."""
    ev = kinds.evidence_of(bundle)
    calls = ev["calls"]
    out = dict.fromkeys(COUNTS, 0)
    codes = collections.Counter()
    shown = set()
    for c in calls:
        out[KIND_COUNT[c["kind"]]] += 1
        if c["error"] is not None:
            codes[c["error"]] += 1
        out["truncated"] += c["truncated"]
        out["has_more"] += c["has_more"]
        out["cut"] += c["cut"]
        out["unfiltered"] += unfiltered(c)
        if c["read"] and c["error"] is None and c["kind"] not in ("schema", "clock"):
            out["rows_read"] += c["row_count"] or 0
            shown |= c["shown_ids"]
    out["errors"] = sum(codes.values())
    decisive = decisive_of(key, ev)
    needed = (
        {"decisive": None, "decisive_shown": None}
        if decisive is None
        else {"decisive": len(decisive), "decisive_shown": len(decisive & shown)}
    )
    wide = breadth(calls)
    wide["rows_matched_per_decisive"] = (
        round(wide["rows_matched"] / len(decisive), 1)
        if decisive and wide["rows_matched"] is not None and not wide["rows_matched_unknown"]
        else None
    )
    return {
        "calls": len(calls),
        **out,
        **needed,
        **wide,
        "error_codes": dict(sorted(codes.items())),
    }


def summarize(rows):
    """Per model: episodes, calls per episode, each count's total, and rows read per decisive record (over the
    episodes whose key names them)."""
    by = collections.defaultdict(list)
    for r in rows:
        by[r["system_id"]].append(r)
    out = {}
    for sid, rs in by.items():
        codes = collections.Counter()
        for r in rs:
            codes.update(r["error_codes"])
        known = [r for r in rs if r.get("decisive") is not None]
        decisive = sum(r["decisive"] for r in known)
        said = [r for r in rs if r.get("rows_matched") is not None]
        whole = [
            r
            for r in known
            if r.get("rows_matched") is not None and not r.get("rows_matched_unknown")
        ]
        whole_decisive = sum(r["decisive"] for r in whole)
        breadth_known = sum(r.get("breadth_known") or 0 for r in rs)
        broad_unknown = sum(r.get("broad_unknown") or 0 for r in rs)
        out[sid] = {
            "episodes": len(rs),
            "calls_per_episode": round(sum(r["calls"] for r in rs) / len(rs), 1),
            **{k: sum(r[k] for r in rs) for k in COUNTS},
            "rows_read_per_episode": round(sum(r["rows_read"] for r in rs) / len(rs), 1),
            "decisive": decisive if known else None,
            "decisive_shown": sum(r["decisive_shown"] for r in known) if known else None,
            "rows_read_per_decisive": round(sum(r["rows_read"] for r in known) / decisive, 1)
            if decisive
            else None,
            "rows_matched": sum(r["rows_matched"] for r in said) if said else None,
            "rows_matched_unknown": sum(r.get("rows_matched_unknown") or 0 for r in rs),
            "rows_matched_per_decisive": (
                round(sum(r["rows_matched"] for r in whole) / whole_decisive, 1)
                if whole_decisive
                else None
            ),
            "broad": (
                sum(r["broad"] for r in rs if r.get("broad") is not None)
                if breadth_known or not broad_unknown
                else None
            ),
            "breadth_known": breadth_known,
            "broad_unknown": broad_unknown,
            "error_codes": dict(sorted(codes.items())),
        }
    return out


def data_search(d, keys=None):
    """The drill-down for a run report: per model, the counts over its case episodes, and each episode's. `keys`
    {episode id: case key} (tests); else each episode's key is read (counts only leave this function)."""
    rows, episodes = [], []
    for e in d.cases:
        bundle = d.bundle(e)
        if not bundle:
            continue
        m = episode_search(bundle, _key(d, e) if keys is None else keys.get(e["id"]))
        rows.append({"system_id": e["system_id"], **m})
        episodes.append(
            {"episode_id": e["id"], "model": d.name(e["system_id"]), "case_id": e["case_id"], **m}
        )
    return {
        "note": (
            "How the agent searched the data (E-032), from the sealed trajectories: measured and reported, not graded. "
            "Queries are data.query calls; screens are list screens; clock calls wait for or read the simulated clock; "
            "truncated replies hit the query's row cap; has_more replies had another page; cut replies were longer "
            "than the agent was shown; unfiltered searches read a whole table (a query without WHERE, a screen without "
            "a filter); rows read are the rows the successful reads returned; decisive records are the ones the case "
            "key needs, and shown counts those a read showed the agent. Rows matched (query breadth, from the "
            "environment's call log, never shown to the agent) are the rows the reads' SQL or filters matched in all, "
            "each read once; broad queries matched more rows than they returned; rows matched per decisive record count "
            "the episodes whose reads all say. Unknown means the call log doesn't say (older environments, or a count "
            "the engine's time limit cut); it is never estimated."
        ),
        "models": [
            {"system_id": sid, "name": d.name(sid), **vals} for sid, vals in summarize(rows).items()
        ],
        "episodes": episodes,
        "measured": len(rows),
        "not_measured": len(d.cases) - len(rows),
    }


def _key(d, episode):
    from anvil.rlgym.projects import task_keys

    ref = task_keys.reference_row(d.c, d.ws, d.manifest, episode)
    return ref["reference"] if ref and isinstance(ref["reference"], dict) else None
