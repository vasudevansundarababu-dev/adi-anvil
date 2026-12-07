"""D-082: actions that make live calls run as background jobs with a visible status.

Re-score (a live judge per episode), draft re-score, an evaluator's fix version and known-case tests (qualification
calls the judge), a model's Test now and a key test can take from seconds to minutes. Run inside one web request, the
dev proxy cut a 70 s re-score and the page showed "JSON not valid" although the re-score had finished (26 Nov 2026).

Now a person queues the action (POST /actions returns the job at once) and the page follows GET /actions/{id}: queued,
running, then done (with the result and a link to it) or failed (with the server's own message and code). One open job
per action and subject: a second click or a reload gets the open job, never a second one (a partial unique index
enforces it too). The job runs as the person who asked, in their workspace, in its own transaction; their membership
is checked again when it runs. A job left running by a restart is failed as interrupted (its transaction rolled back,
so nothing it did was saved).
"""

import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from urllib.parse import quote

import psycopg
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from anvil.rlgym.common import Actor, Ctx, GymError, require, system_scope
from anvil.rlgym.v3.archive import require_writable_runs

log = logging.getLogger(__name__)


@dataclass
class JobCtx(Ctx):
    job_id: str | None = None


def _rescore(ctx, run_id, params):
    from anvil.rlgym.runs import service

    require_writable_runs(ctx.c, ctx.ws, run_id)
    return service.rescore(ctx, run_id, params)


def _draft_rescore(ctx, run_id, params):
    from anvil.rlgym.scoring import workbench

    require_writable_runs(ctx.c, ctx.ws, run_id)
    return workbench.rescore_with_drafts(ctx, run_id, params.get("draft_ids") or [])


def _evaluator_fix(ctx, cid, params):
    from anvil.rlgym.catalog import evaluators

    return evaluators.create_fix_version(ctx.c, ctx.ws, ctx.actor, cid, params)


def _evaluator_test(ctx, cid, params):
    from anvil.rlgym.catalog import evaluators

    require(params.get("version"), "VALIDATION_FAILED", "version is required", field="version")
    return evaluators.run_known_case_tests(
        ctx.c,
        ctx.ws,
        ctx.actor,
        cid,
        params["version"],
        blocks=params.get("blocks"),
        expected_values_from=params.get("expected_values_from"),
    )


def _system_probe(ctx, subject, params):
    from anvil.rlgym.systems import service

    sid, _, v = subject.rpartition("@")
    require(
        sid and v.isdigit(),
        "VALIDATION_FAILED",
        "subject must be system_id@version",
        field="subject",
    )
    return service.probe_system(ctx, sid, int(v))


def _key_test(ctx, key_id, params):
    from anvil.rlgym.systems import service

    return service.test_key(ctx, key_id)


KINDS = {
    "rescore": {"run": _rescore, "label": "Re-score"},
    "draft_rescore": {"run": _draft_rescore, "label": "Draft re-score"},
    "evaluator_fix": {"run": _evaluator_fix, "label": "New evaluator version"},
    "evaluator_test": {"run": _evaluator_test, "label": "Known-case tests"},
    "system_probe": {"run": _system_probe, "label": "Test now"},
    "key_test": {"run": _key_test, "label": "Key test"},
}


def href(kind, subject, result):
    """Where the result lives in the RL Gym."""
    result = result or {}
    if kind == "rescore":
        return f"/gym/runs/{subject}/report"
    if kind == "draft_rescore":
        return f"/gym/runs/{subject}"
    if kind in ("evaluator_fix", "evaluator_test"):
        v = result.get("version", (result.get("configuration") or {}).get("version"))
        return f"/gym/admin/evaluators/{quote(subject, safe='')}" + (
            f"/{v}" if v is not None else ""
        )
    if kind == "system_probe":
        return "/gym/admin/models"
    if kind == "key_test":
        return "/gym/admin/keys"
    return None


def _summary(c, kind, subject, result, params=None):
    """What the job keeps: the action's answer, plus the pass a re-score made (the run view is large)."""
    if kind == "rescore":
        from anvil.rlgym.scoring import service as scoring

        p = scoring.latest_pass(c, subject) or {}
        return {"run_id": subject, "pass": p.get("pass"), "pass_id": p.get("id")}
    if kind == "evaluator_test" and isinstance(result, dict):
        return {**result, "version": (params or {}).get("version")}
    return result


def view(row):
    if not row:
        return None
    out = {
        k: row.get(k)
        for k in (
            "id",
            "kind",
            "subject",
            "params",
            "state",
            "result",
            "error",
            "error_code",
            "requested_by",
        )
    }
    out.update(
        label=KINDS.get(row["kind"], {}).get("label", row["kind"]),
        href=href(row["kind"], row["subject"], row.get("result"))
        if row.get("state") == "done"
        else None,
        created_at=row.get("created_at"),
        started_at=row.get("started_at"),
        finished_at=row.get("finished_at"),
    )
    return out


def open_job(c, ws, kind, subject):
    return c.execute(
        """SELECT * FROM runs.action_jobs WHERE workspace_id=%s AND kind=%s AND subject=%s
           AND state IN ('queued','running') ORDER BY created_at DESC LIMIT 1""",
        (ws, kind, subject),
    ).fetchone()


def enqueue(c, ws, actor, kind, subject, params):
    """Queue an action for a person (not a viewer, not a service client). The same action on the same subject already
    queued or running is returned instead (already_open), never queued twice."""
    require(kind in KINDS, "VALIDATION_FAILED", f"Unknown action {kind}", field="kind")
    require(subject, "VALIDATION_FAILED", "subject is required", field="subject")
    if actor.kind != "person":
        raise GymError("FORBIDDEN", "This action must be taken by a person, not a service client")
    if actor.profile == "viewer":
        raise GymError("FORBIDDEN", "Viewers can't start actions")
    existing = open_job(c, ws, kind, str(subject))
    if existing:
        return {**view(existing), "already_open": True}
    try:
        c.execute("SAVEPOINT action_enqueue")
        row = c.execute(
            """INSERT INTO runs.action_jobs(id,workspace_id,kind,subject,params,requested_by)
               VALUES(%s,%s,%s,%s,%s,%s) RETURNING *""",
            ("aj-" + uuid.uuid4().hex[:12], ws, kind, str(subject), Jsonb(params or {}), actor.id),
        ).fetchone()
        c.execute("RELEASE SAVEPOINT action_enqueue")
    except psycopg.errors.UniqueViolation:
        # Two clicks at the same moment: the other one won; return its job.
        c.execute("ROLLBACK TO SAVEPOINT action_enqueue")
        return {**view(open_job(c, ws, kind, str(subject))), "already_open": True}
    return view(row)


def get_job(c, ws, job_id):
    row = c.execute(
        "SELECT * FROM runs.action_jobs WHERE workspace_id=%s AND id=%s", (ws, job_id)
    ).fetchone()
    require(row, "NOT_FOUND", "Action not found")
    return view(row)


def list_jobs(c, ws, subject=None, minutes=30, limit=20):
    """Open jobs, and jobs finished in the last `minutes` (a reload shows what's running and what just finished)."""
    return [
        view(r)
        for r in c.execute(
            """SELECT * FROM runs.action_jobs WHERE workspace_id=%s AND (%s::text IS NULL OR subject=%s)
               AND (state IN ('queued','running') OR finished_at > clock_timestamp() - make_interval(mins => %s))
               ORDER BY created_at DESC LIMIT %s""",
            (ws, subject, subject, minutes, limit),
        ).fetchall()
    ]


def finish(c, job, result=None, error=None, code=None):
    if error is None:
        c.execute(
            """UPDATE runs.action_jobs SET state='done', result=%s, finished_at=clock_timestamp()
               WHERE workspace_id=%s AND id=%s""",
            (Jsonb(jsonable_encoder(result)), job["workspace_id"], job["id"]),
        )
    else:
        c.execute(
            """UPDATE runs.action_jobs SET state='failed', error=%s, error_code=%s, finished_at=clock_timestamp()
               WHERE workspace_id=%s AND id=%s""",
            (str(error)[:2000], code, job["workspace_id"], job["id"]),
        )


def _workspace(c, ws):
    row = c.execute(
        "SELECT id, slug, name, tier FROM admin.workspaces WHERE id=%s", (ws,)
    ).fetchone()
    require(row, "NOT_FOUND", "Workspace not found")
    return row


def _actor(c, ws, user_id):
    """The person who asked, as they are now: still an active member, with their current profile."""
    member = c.execute("SELECT * FROM admin.membership(%s,%s)", (ws, user_id)).fetchone()
    if not member or member.get("status") != "active":
        raise GymError(
            "FORBIDDEN", "The person who started this action is no longer an active member"
        )
    user = (
        c.execute(
            "SELECT name FROM admin.users WHERE workspace_id=%s AND id=%s", (ws, user_id)
        ).fetchone()
        or {}
    )
    return Actor(
        str(user_id),
        "person",
        user.get("name") or str(user_id),
        member["profile"],
        member["binding_approver"],
    )


def execute(job):
    """Run one claimed job in its own transaction (a failure rolls the action back); record done or failed in another."""
    ws = job["workspace_id"]
    result, error, code = None, None, None
    try:
        with system_scope(ws) as c:
            actor = _actor(c, ws, job["requested_by"])
            ctx = JobCtx(c, _workspace(c, ws), actor, job_id=job["id"])
            out = KINDS[job["kind"]]["run"](ctx, job["subject"], job["params"] or {})
            result = _summary(
                c, job["kind"], job["subject"], jsonable_encoder(out), job["params"] or {}
            )
            result = {**(result or {}), "href": href(job["kind"], job["subject"], result)}
    except GymError as exc:
        error, code = exc.message, exc.code
    except Exception as exc:  # recorded on the job; the thread carries on
        log.exception("action job %s failed", job["id"])
        error, code = f"{type(exc).__name__}: {exc}", "INTERNAL"
    with system_scope(ws) as c:
        finish(c, job, result=result, error=error, code=code)
    return error is None


def _workspaces():
    with system_scope() as c:
        return [
            r["id"] for r in c.execute("SELECT id FROM admin.workspaces ORDER BY slug").fetchall()
        ]


def claim(ws):
    with system_scope(ws) as c:
        row = c.execute(
            """SELECT * FROM runs.action_jobs WHERE workspace_id=%s AND state='queued'
               ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED""",
            (ws,),
        ).fetchone()
        if not row:
            return None
        return c.execute(
            """UPDATE runs.action_jobs SET state='running', started_at=clock_timestamp()
               WHERE workspace_id=%s AND id=%s RETURNING *""",
            (ws, row["id"]),
        ).fetchone()


def recover():
    """Jobs left running by a restart are failed as interrupted: their transaction rolled back."""
    for ws in _workspaces():
        with system_scope(ws) as c:
            c.execute(
                """UPDATE runs.action_jobs SET state='failed', finished_at=clock_timestamp(), error_code='INTERRUPTED',
                   error='Interrupted by a restart before it finished; nothing it did was saved. Start it again.'
                   WHERE workspace_id=%s AND state='running'""",
                (ws,),
            )


_slots = threading.BoundedSemaphore(4)
_started = False


def tick():
    """Start every queued job there's a slot for, each on its own thread (a long re-score doesn't hold a key test)."""
    started = 0
    for ws in _workspaces():
        while _slots.acquire(blocking=False):
            job = claim(ws)
            if not job:
                _slots.release()
                break

            def run(j=job):
                try:
                    execute(j)
                finally:
                    _slots.release()

            threading.Thread(target=run, name=f"rlgym-action-{job['id']}", daemon=True).start()
            started += 1
    return started


def start_action_runner(interval=1.0):
    global _started
    if (
        _started
        or os.environ.get("RLGYM_V2") != "1"
        or os.environ.get("RLGYM_RUNNER", "on") != "on"
    ):
        return
    from anvil.rlgym.runs import worker

    # E-017: only the coordinating process runs the job loop (its recovery would mark another process's jobs lost).
    if not worker.hold_coordinator_lock():
        log.warning("another process coordinates the RL Gym runner; action jobs run there")
        return
    _started = True
    try:
        recover()
    except Exception:
        log.exception("action job recovery failed")

    def loop():
        while True:
            try:
                n = tick()
            except Exception:
                log.exception("action tick failed")
                n = 0
            if not n:
                time.sleep(interval)

    threading.Thread(target=loop, name="rlgym-actions", daemon=True).start()
