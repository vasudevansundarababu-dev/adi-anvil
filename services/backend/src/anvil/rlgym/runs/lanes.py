"""E-017: one lane per model (owner, 29 Nov 2026: "We are moving to GCP for parallel runs").

A lane is one model (system and version) in one run, with its own environment instance. Lanes of a run share the
suite, the cases, the graders and the budget, and nothing else.

- prepare: an admitted run gets one waiting lane per model; nothing is started yet.
- start: while fewer than the workspace's maximum lanes are active, the oldest waiting lane gets its own instance.
  Serialized per workspace by an advisory lock, so two runner processes can't exceed the cap together.
- lease: one running episode per lane (was: per run). The lane row is locked FOR UPDATE SKIP LOCKED, so two workers
  never take the same lane, in one process or several; each lane runs its episodes in order.
- finish: a lane with nothing queued or running stops its instance and frees its slot.
A run admitted before E-017 has no lanes and keeps its single instance (the legacy path in worker.py).
"""

import uuid
from decimal import Decimal

DEFAULT_MAX_LANES = 4


def settings(c, ws):
    """{max_lanes, provider_rpm} for the workspace (defaults when no row)."""
    row = c.execute(
        "SELECT max_lanes, provider_rpm FROM runs.runner_settings WHERE workspace_id=%s", (ws,)
    ).fetchone()
    return {
        "max_lanes": int(row["max_lanes"]) if row else DEFAULT_MAX_LANES,
        "provider_rpm": dict(row["provider_rpm"] or {}) if row else {},
    }


def create(c, ws, run_id):
    """One waiting lane per (system, version) of the run's episodes. Idempotent."""
    for m in c.execute(
        "SELECT DISTINCT system_id, system_version FROM runs.episodes WHERE run_id=%s ORDER BY 1, 2",
        (run_id,),
    ).fetchall():
        c.execute(
            """INSERT INTO runs.run_lanes(id,workspace_id,run_id,system_id,system_version)
               VALUES(%s,%s,%s,%s,%s) ON CONFLICT (run_id, system_id, system_version) DO NOTHING""",
            (f"lane-{uuid.uuid4().hex[:10]}", ws, run_id, m["system_id"], m["system_version"]),
        )


def has_lanes(c, run_id):
    return bool(
        c.execute("SELECT 1 FROM runs.run_lanes WHERE run_id=%s LIMIT 1", (run_id,)).fetchone()
    )


def lock_lifecycle(c, ws):
    """Serialize lane starts and terminal cleanup across coordinators until the transaction ends."""
    c.execute("SELECT pg_advisory_xact_lock(hashtext('rlgym.lanes:' || %s))", (str(ws),))


def active_count(c, ws):
    return c.execute(
        "SELECT count(*) n FROM runs.run_lanes WHERE workspace_id=%s AND state='active'", (ws,)
    ).fetchone()["n"]


def next_waiting(c, ws, live_ok):
    """The oldest waiting lane of a running run (runs in admission order, lanes in model order)."""
    return c.execute(
        """SELECT l.*, r.execution_mode FROM runs.run_lanes l JOIN runs.runs r ON r.id=l.run_id
           WHERE l.workspace_id=%s AND l.state='waiting' AND r.state='running' AND r.cancel_requested_at IS NULL
             AND (r.execution_mode <> 'live' OR %s)
           ORDER BY r.created_at, r.id, l.system_id, l.system_version LIMIT 1 FOR UPDATE OF l SKIP LOCKED""",
        (ws, live_ok),
    ).fetchone()


def running_in(c, lane):
    """Whether the lane has a running episode, read by a new statement (so it sees every commit before it)."""
    return bool(
        c.execute(
            """SELECT 1 FROM runs.episodes WHERE run_id=%s AND system_id=%s AND system_version=%s AND state='running'
               LIMIT 1""",
            (lane["run_id"], lane["system_id"], lane["system_version"]),
        ).fetchone()
    )


def lease_lane(c, ws, live_ok):
    """A free lane with queued work: active, no running episode, not held by another worker (row lock). The lock is
    held until the caller's transaction ends, which is after its episode is marked running.

    The "no running episode" test in the locking query can be stale: under READ COMMITTED it reads the snapshot taken
    before another worker's lease committed, and that worker never updates the lane row, so nothing re-checks it. So
    once the lane is locked, a new statement checks again; a lane that turns out busy is passed over (still locked by
    this transaction, so it's excluded by id) and the next one is tried. Found by the concurrency test, 29 Nov."""
    passed = []
    while True:
        lane = c.execute(
            """SELECT l.* FROM runs.run_lanes l JOIN runs.runs r ON r.id=l.run_id
               WHERE l.workspace_id=%s AND l.state='active' AND r.state='running' AND r.cancel_requested_at IS NULL
                 AND (r.execution_mode <> 'live' OR %s) AND NOT (l.id = ANY(%s))
                 AND EXISTS (SELECT 1 FROM runs.episodes e WHERE e.run_id=l.run_id AND e.system_id=l.system_id
                               AND e.system_version=l.system_version AND e.state='queued')
                 AND NOT EXISTS (SELECT 1 FROM runs.episodes x WHERE x.run_id=l.run_id AND x.system_id=l.system_id
                               AND x.system_version=l.system_version AND x.state='running')
               ORDER BY r.created_at, r.id, l.system_id LIMIT 1 FOR UPDATE OF l SKIP LOCKED""",
            (ws, live_ok, passed),
        ).fetchone()
        if lane is None or not running_in(c, lane):
            return lane
        passed.append(lane["id"])


def next_episode(c, lane):
    """The lane's next queued episode, in the order a serial run would take them."""
    return c.execute(
        """SELECT * FROM runs.episodes WHERE run_id=%s AND system_id=%s AND system_version=%s AND state='queued'
           ORDER BY queued_at, id LIMIT 1 FOR UPDATE SKIP LOCKED""",
        (lane["run_id"], lane["system_id"], lane["system_version"]),
    ).fetchone()


def instance_for(c, episode):
    """The episode's lane instance, or None (a run without lanes: the caller uses the run's instance)."""
    return c.execute(
        """SELECT i.* FROM runs.run_lanes l JOIN runs.instances i ON i.id=l.instance_id
           WHERE l.run_id=%s AND l.system_id=%s AND l.system_version=%s AND i.stopped_at IS NULL""",
        (episode["run_id"], episode["system_id"], episode["system_version"]),
    ).fetchone()


def stop_for_authentication(c, ws, episode, status):
    """End only this model/version lane's remaining queue, keeping its current attempt."""
    scope = (ws, episode["run_id"], episode["system_id"], episode["system_version"])
    reason = f"Provider rejected authentication (HTTP {status}). Remaining episodes were not run."
    lane = c.execute(
        """UPDATE runs.run_lanes SET note=%s
           WHERE workspace_id=%s AND run_id=%s AND system_id=%s AND system_version=%s
             AND state='active' RETURNING id""",
        (reason, *scope),
    ).fetchone()
    if lane:
        c.execute(
            """UPDATE runs.episodes SET state='errored', last_error=%s
               WHERE workspace_id=%s AND run_id=%s AND system_id=%s AND system_version=%s
                 AND state='queued'""",
            (f"not run: {reason}", *scope),
        )


def finished(c, ws):
    """Active lanes with nothing left to run (or whose run is over or cancelled with nothing running)."""
    return c.execute(
        """SELECT l.* FROM runs.run_lanes l JOIN runs.runs r ON r.id=l.run_id
           WHERE l.workspace_id=%s AND l.state IN ('active','waiting')
             AND NOT EXISTS (SELECT 1 FROM runs.episodes x WHERE x.run_id=l.run_id AND x.system_id=l.system_id
                               AND x.system_version=l.system_version AND x.state='running')
             AND (r.state IN ('completed','failed','cancelled') OR r.cancel_requested_at IS NOT NULL
                  OR NOT EXISTS (SELECT 1 FROM runs.episodes e WHERE e.run_id=l.run_id AND e.system_id=l.system_id
                                   AND e.system_version=l.system_version AND e.state='queued'))
           FOR UPDATE OF l SKIP LOCKED""",
        (ws,),
    ).fetchall()


def progress(c, run_id):
    """Per lane, for the run page: model, state, episodes by state, spend so far, the episode running now."""
    out = []
    for lane in c.execute(
        "SELECT * FROM runs.run_lanes WHERE run_id=%s ORDER BY system_id, system_version", (run_id,)
    ).fetchall():
        counts = {
            r["state"]: r["n"]
            for r in c.execute(
                """SELECT state, count(*) n FROM runs.episodes WHERE run_id=%s AND system_id=%s AND system_version=%s
                   GROUP BY state""",
                (run_id, lane["system_id"], lane["system_version"]),
            ).fetchall()
        }
        running = c.execute(
            """SELECT id, case_id FROM runs.episodes WHERE run_id=%s AND system_id=%s AND system_version=%s
               AND state='running' LIMIT 1""",
            (run_id, lane["system_id"], lane["system_version"]),
        ).fetchone()
        spend = c.execute(
            """SELECT coalesce(sum(s.cost_usd),0) s FROM runs.sealed_evidence s JOIN runs.episodes e ON e.id=s.episode_id
               WHERE e.run_id=%s AND e.system_id=%s AND e.system_version=%s""",
            (run_id, lane["system_id"], lane["system_version"]),
        ).fetchone()["s"]
        total = sum(counts.values())
        out.append(
            {
                "lane_id": lane["id"],
                "system_id": lane["system_id"],
                "system_version": lane["system_version"],
                "state": lane["state"],
                "note": lane["note"],
                "total": total,
                "done": sum(
                    counts.get(k, 0) for k in ("scored", "errored", "timed_out", "cancelled")
                ),
                "running": counts.get("running", 0),
                "scoring": counts.get("scoring", 0),
                "queued": counts.get("queued", 0),
                "errored": counts.get("errored", 0) + counts.get("timed_out", 0),
                "spend_usd": str(Decimal(str(spend))),
                "current_episode": running and {"id": running["id"], "case_id": running["case_id"]},
                "started_at": lane["started_at"],
                "finished_at": lane["finished_at"],
            }
        )
    return out
