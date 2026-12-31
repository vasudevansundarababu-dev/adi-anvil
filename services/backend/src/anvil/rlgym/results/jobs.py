"""Durable automatic summary and opt-in appendix jobs, isolated from the run workers."""

import logging
import os
from uuid import uuid4

from anvil.rlgym.common import Actor, GymError, all_workspaces, require, system_scope

log = logging.getLogger(__name__)
SCOPES = {"summary", "failed", "all"}


def enqueue(c, ws, run_id, requested_by, export_scope="summary", *, presentation_revision=None):
    require(export_scope in SCOPES, "VALIDATION_FAILED", "Unknown appendix scope")
    row = c.execute(
        """SELECT p.id FROM scoring.scoring_passes p JOIN runs.runs r ON r.id=p.run_id
           WHERE p.workspace_id=%s AND p.run_id=%s AND r.state IN ('completed','failed','cancelled')
               AND p.finished_at IS NOT NULL AND p.reason<>'draft' ORDER BY p.pass DESC LIMIT 1""",
        (ws, run_id),
    ).fetchone()
    if not row:
        return None
    params = (ws, run_id, row["id"], export_scope)
    if presentation_revision is not None:
        # Reuse the job slot while keeping its old PDF and report revision immutable.
        c.execute(
            """UPDATE results.report_jobs j SET state='queued', revision=NULL, error=NULL, finished_at=NULL
               FROM results.reports r
               WHERE j.workspace_id=%s AND j.run_id=%s AND j.pass_id=%s AND j.scope=%s
               AND j.state='done' AND r.run_id=j.run_id AND r.revision=j.revision
               AND r.view->>'presentation_revision' IS DISTINCT FROM %s""",
            (*params, presentation_revision),
        )
    c.execute(
        """INSERT INTO results.report_jobs(id,workspace_id,run_id,pass_id,scope,requested_by)
           VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (uuid4(), *params, requested_by),
    )
    return c.execute(
        """SELECT * FROM results.report_jobs WHERE workspace_id=%s AND run_id=%s AND pass_id=%s AND scope=%s
           AND state IN ('queued','running','done')""",
        params,
    ).fetchone()


def list_jobs(c, ws, run_id):
    return c.execute(
        """SELECT id, scope, state, revision, error, created_at FROM results.report_jobs
           WHERE workspace_id=%s AND run_id=%s ORDER BY created_at DESC LIMIT 30""",
        (ws, run_id),
    ).fetchall()


def cancel(c, ws, run_id, job_id):
    return c.execute(
        """UPDATE results.report_jobs SET state='cancelled', finished_at=now()
           WHERE workspace_id=%s AND run_id=%s AND id=%s AND scope<>'summary'
             AND state IN ('queued','running') RETURNING id,state""",
        (ws, run_id, job_id),
    ).fetchone()


def process(ws):
    from anvil.rlgym.results import service

    with system_scope(ws) as c:
        job = c.execute(
            """UPDATE results.report_jobs SET state='running'
               WHERE id=(SELECT j.id FROM results.report_jobs j
                         JOIN runs.runs r ON r.workspace_id=j.workspace_id AND r.id=j.run_id
                         JOIN projects.projects p ON p.workspace_id=r.workspace_id AND p.project_id=r.project_id
                         WHERE j.workspace_id=%s AND j.state='queued' AND p.state<>'archived'
                         ORDER BY j.created_at FOR UPDATE OF j SKIP LOCKED LIMIT 1) RETURNING *""",
            (ws,),
        ).fetchone()
    if not job:
        return
    job_id = job["id"]
    try:
        with system_scope(ws) as c:

            def check_active(lock=False):
                query = "SELECT state FROM results.report_jobs WHERE id=%s" + (
                    " FOR UPDATE" if lock else ""
                )
                row = c.execute(query, (job_id,)).fetchone()
                require(row and row["state"] == "running", "CONFLICT", "Report job was cancelled")

            result = service.render_pdf(
                c,
                ws,
                Actor(job["requested_by"], "service", "Report runner"),
                job["run_id"],
                job["scope"],
                pass_id=job["pass_id"],
                before_publish=lambda: check_active(lock=True),
                while_rendering=check_active,
            )
            c.execute(
                "UPDATE results.report_jobs SET state='done', revision=%s, finished_at=now() WHERE id=%s",
                (result["revision"], job_id),
            )
    except Exception as exc:
        message = exc.message if isinstance(exc, GymError) else "The report could not be generated."
        if isinstance(exc, GymError) and exc.message == "PDF rendering failed":
            if diagnostic := exc.details.get("stderr"):
                message += f". {diagnostic}"
        with system_scope(ws) as c:
            failed = c.execute(
                """UPDATE results.report_jobs SET state='failed', error=%s, finished_at=now()
                   WHERE id=%s AND state='running' RETURNING id""",
                (message, job_id),
            ).fetchone()
        if failed:
            log.exception("RL Gym report job %s failed", job_id)


_started = False


def _workspaces():
    # Finished runs no longer appear in the runner's work list.
    with system_scope() as c:
        return [row["id"] for row in all_workspaces(c)]


def tick():
    for ws in _workspaces():
        process(ws)


def start():
    global _started
    from anvil.rlgym.runs import worker

    report_only = os.environ.get("RLGYM_REPORT_JOBS_ONLY") == "1" and worker.runner_mode() == "off"
    if (
        _started
        or os.environ.get("RLGYM_V2") != "1"
        or (worker.runner_mode() != "on" and not report_only)
        or not worker.hold_coordinator_lock()
    ):
        return
    _started = True
    for ws in _workspaces():
        with system_scope(ws) as c:
            c.execute(
                "UPDATE results.report_jobs SET state='queued' WHERE workspace_id=%s AND state='running'",
                (ws,),
            )

    worker._forever("rlgym-report-jobs", tick, 2.0)
