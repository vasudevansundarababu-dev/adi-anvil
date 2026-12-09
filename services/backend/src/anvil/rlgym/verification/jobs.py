"""Verification checks as background jobs with a visible status.

The reference agent, the G-01 lookup baseline, the G-02 bulletin-blind baseline and the grader probes play every case on
a local instance and take minutes. Run inside one web request, the proxy dropped them and the page showed an error even
though the check finished. Now a person queues a job (the request returns at once); the API's verification thread runs
queued jobs one at a time, each in its workspace and its own transaction, and records done (with the check's result id)
or failed (with the reason). The page polls the suite version's job list. A job left running by a restart is failed as
interrupted when the thread starts.
"""

import logging
import os
import threading
import time
import uuid

from psycopg.types.json import Jsonb

from anvil.rlgym.common import GymError, require, system_scope

log = logging.getLogger(__name__)


def _reference(c, ws, sv, by, params):
    from anvil.rlgym.verification import reference_run

    return reference_run.run(
        c,
        ws,
        sv,
        by,
        replay=params.get("replay", True) is not False,
        max_cases_per_task=min(int(params.get("cases_per_task") or 3), 10),
    )


def _lookup(c, ws, sv, by, params):
    from anvil.rlgym.verification import lookup

    return lookup.run(c, ws, sv, by, params)


def _bulletin_blind(c, ws, sv, by, params):
    from anvil.rlgym.verification import bulletin_blind

    return bulletin_blind.run(c, ws, sv, by, params)


def _probe_invents(c, ws, sv, by, params):
    from anvil.rlgym.verification import probe

    return probe.run(c, ws, sv, by)


RUNNERS = {
    "reference": _reference,
    "lookup": _lookup,
    "bulletin_blind": _bulletin_blind,
    "probe_invents": _probe_invents,
}
LABELS = {
    "reference": "Reference agent",
    "lookup": "Lookup baseline (G-01)",
    "bulletin_blind": "Bulletin-blind baseline (G-02)",
    "probe_invents": "Probe: invents evidence",
}


def _view(row):
    return row and {
        **{k: row[k] for k in ("id", "kind", "state", "result_id", "error", "requested_by")},
        "suite_version_id": str(row["suite_version_id"]),
        "label": LABELS.get(row["kind"], row["kind"]),
        "params": row["params"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def _require_legacy_suite(c, ws, sv_id):
    scope = c.execute(
        """SELECT p.config->'authoring_export'->'owner_task_binding' IS NOT NULL AS owner_bound
           FROM suites.suite_versions s
           JOIN projects.projects p USING (workspace_id, project_id)
           WHERE s.workspace_id=%s AND s.id=%s""",
        (ws, sv_id),
    ).fetchone()
    require(scope, "NOT_FOUND", "Suite version not found")
    require(
        not scope["owner_bound"],
        "CONTENT_BLOCKED",
        "The verified owner suite requires the governed reference path",
    )


def enqueue(c, ws, sv_id, kind, params, requested_by):
    """Queue a check for a suite version. The same check already queued or running is returned, not queued twice."""
    require(
        kind in RUNNERS, "VALIDATION_FAILED", f"Unknown verification check {kind}", field="kind"
    )
    _require_legacy_suite(c, ws, sv_id)
    open_job = c.execute(
        """SELECT * FROM verification.jobs WHERE workspace_id=%s AND suite_version_id=%s AND kind=%s
           AND state IN ('queued','running') ORDER BY created_at DESC LIMIT 1""",
        (ws, sv_id, kind),
    ).fetchone()
    if open_job:
        return {**_view(open_job), "already_open": True}
    row = c.execute(
        """INSERT INTO verification.jobs(id,workspace_id,suite_version_id,kind,params,requested_by)
           VALUES(%s,%s,%s,%s,%s,%s) RETURNING *""",
        ("vj-" + uuid.uuid4().hex[:12], ws, sv_id, kind, Jsonb(params or {}), requested_by),
    ).fetchone()
    return _view(row)


def list_jobs(c, ws, sv_id, limit=20):
    return [
        _view(r)
        for r in c.execute(
            """SELECT * FROM verification.jobs WHERE workspace_id=%s AND suite_version_id=%s
               ORDER BY created_at DESC LIMIT %s""",
            (ws, sv_id, limit),
        ).fetchall()
    ]


def finish(c, job, result=None, error=None):
    if error is None:
        c.execute(
            """UPDATE verification.jobs SET state='done', result_id=%s, finished_at=now()
               WHERE workspace_id=%s AND id=%s""",
            ((result or {}).get("id"), job["workspace_id"], job["id"]),
        )
    else:
        c.execute(
            """UPDATE verification.jobs SET state='failed', error=%s, finished_at=now()
               WHERE workspace_id=%s AND id=%s""",
            (str(error)[:2000], job["workspace_id"], job["id"]),
        )


def _workspaces():
    with system_scope() as c:
        return [
            r["id"] for r in c.execute("SELECT id FROM admin.workspaces ORDER BY slug").fetchall()
        ]


def claim(ws):
    """The workspace's oldest queued job, marked running (a row lock, so two threads never take the same job)."""
    with system_scope(ws) as c:
        row = c.execute(
            """SELECT * FROM verification.jobs WHERE workspace_id=%s AND state='queued'
               ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED""",
            (ws,),
        ).fetchone()
        if not row:
            return None
        return c.execute(
            "UPDATE verification.jobs SET state='running', started_at=now() WHERE workspace_id=%s AND id=%s RETURNING *",
            (ws, row["id"]),
        ).fetchone()


def execute(job):
    """Run one claimed job in its own transaction; record done or failed in another (a failure rolls the check back)."""
    ws = job["workspace_id"]
    result, error = None, None
    try:
        with system_scope(ws) as c:
            _require_legacy_suite(c, ws, job["suite_version_id"])
            result = RUNNERS[job["kind"]](
                c, ws, str(job["suite_version_id"]), job["requested_by"], job["params"] or {}
            )
    except GymError as exc:
        error = exc.message
    except Exception as exc:  # recorded on the job; the thread carries on
        log.exception("verification job %s failed", job["id"])
        error = f"{type(exc).__name__}: {exc}"
    with system_scope(ws) as c:
        finish(c, job, result=result, error=error)
    return error is None


def recover():
    """Jobs left running by a restart are failed as interrupted (their check never stored a result)."""
    for ws in _workspaces():
        with system_scope(ws) as c:
            c.execute(
                """UPDATE verification.jobs SET state='failed', finished_at=now(),
                   error='interrupted by a restart before it finished; queue it again'
                   WHERE workspace_id=%s AND state='running'""",
                (ws,),
            )


def tick():
    done = 0
    for ws in _workspaces():
        job = claim(ws)
        if job:
            execute(job)
            done += 1
    return done


_started = False


def start_verification_runner(interval=2.0):
    """The API's verification thread (beside the run thread): one job at a time."""
    global _started
    if (
        _started
        or os.environ.get("RLGYM_V2") != "1"
        or os.environ.get("RLGYM_RUNNER", "on") != "on"
    ):
        return
    from anvil.rlgym.runs import worker

    # E-017: only the coordinating process runs verification jobs (its recovery would mark another process's lost).
    if not worker.hold_coordinator_lock():
        log.warning("another process coordinates the RL Gym runner; verification jobs run there")
        return
    _started = True
    try:
        recover()
    except Exception:
        log.exception("verification job recovery failed")

    def loop():
        while True:
            try:
                n = tick()
            except Exception:
                log.exception("verification tick failed")
                n = 0
            if not n:
                time.sleep(interval)

    threading.Thread(target=loop, name="rlgym-verification", daemon=True).start()
