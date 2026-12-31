"""Project archive guards for the existing workspace API."""

from uuid import UUID

from psycopg.errors import ForeignKeyViolation

from anvil.rlgym.common import GymError, audit, require
from anvil.rlgym.v3 import pin_release

_PROJECT = "SELECT project_id FROM projects.projects WHERE workspace_id=%s AND project_id=%s"
_RUN = "SELECT project_id FROM runs.runs WHERE workspace_id=%s AND id=%s"
_SUITE = "SELECT project_id FROM suites.suite_versions WHERE workspace_id=%s AND id=%s"

_ENTITIES = {
    "projects": ("pid", _PROJECT, False),
    "runs": ("run_id", _RUN, False),
    "suite-runs": ("run_id", "SELECT project_id FROM results.v4_runs WHERE workspace_id=%s AND id=%s", True),
    "suite-run-reviews": (
        "review_id", "SELECT project_id FROM results.v4_case_reviews WHERE workspace_id=%s AND id=%s", True,
    ),
    "suite-versions": ("sv", _SUITE, True),
    "task-imports": (
        "tid",
        "SELECT project_id FROM projects.task_imports WHERE workspace_id=%s AND id=%s",
        True,
    ),
    "episodes": (
        "episode_id",
        """SELECT r.project_id FROM runs.episodes e JOIN runs.runs r
           ON r.id=e.run_id AND r.workspace_id=e.workspace_id WHERE e.workspace_id=%s AND e.id=%s""",
        False,
    ),
    "rule-overrides": (
        "oid",
        "SELECT project_id FROM projects.rule_overrides WHERE workspace_id=%s AND short_id=%s",
        False,
    ),
    "sme-review-batches": (
        "batch_id",
        "SELECT project_id FROM results.sme_review_batches WHERE workspace_id=%s AND id=%s",
        False,
    ),
    "sme-review-items": (
        "item_id",
        """SELECT b.project_id FROM results.sme_review_items i JOIN results.sme_review_batches b
           ON b.id=i.batch_id AND b.workspace_id=i.workspace_id WHERE i.workspace_id=%s AND i.id=%s""",
        False,
    ),
}


def _require_writable(c, ws, query, identity, uuid_key=False):
    if not isinstance(identity, str) or not identity:
        return
    if uuid_key:
        try:
            identity = UUID(identity)
        except ValueError:
            return  # The existing handler still validates malformed identifiers.
    # query is selected only from the static SQL above. Both sides of the lookup are workspace-scoped.
    archived = c.execute(
        f"""WITH locked AS MATERIALIZED (
                SELECT state FROM projects.projects
                WHERE workspace_id=%s AND project_id IN ({query}) FOR NO KEY UPDATE
            )
            SELECT 1 FROM locked WHERE state='archived'""",
        (ws, ws, identity),
    ).fetchone()
    if archived:
        raise GymError("ARCHIVED_SCHEMA", "This project is archived and read-only")


def require_writable_project(c, ws, pid):
    _require_writable(c, ws, _PROJECT, pid)


def lock_project_export(c, ws, pid):
    c.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"v3-export:{ws}:{pid}",),
    )


def require_exportable_project(c, ws, pid):
    lock_project_export(c, ws, pid)
    require_writable_project(c, ws, pid)
    deleted = c.execute(
        """SELECT 1 FROM admin.audit_events
           WHERE workspace_id=%s AND subject=%s AND action='project.deleted'""",
        (ws, pid),
    ).fetchone()
    require(not deleted, "ARCHIVED_SCHEMA", "This project was permanently deleted")


def require_writable_runs(c, ws, *run_ids):
    for run_id in run_ids:
        _require_writable(c, ws, _RUN, run_id)


def require_writable_suite(c, ws, suite_id):
    _require_writable(c, ws, _SUITE, suite_id, uuid_key=True)


def check_path(ctx, request):
    if request.method in {"GET", "HEAD", "OPTIONS", "TRACE"}:
        return
    collection = request.url.path.split("/", 5)[-1].split("/", 1)[0]
    entity = _ENTITIES.get(collection)
    if entity:
        key, query, uuid_key = entity
        _require_writable(ctx.c, ctx.ws, query, request.path_params.get(key), uuid_key)


def archive_project(c, ws, actor, pid):
    actor.require_person()
    require(actor.profile == "admin", "FORBIDDEN", "Only an Admin can archive a project")
    project = c.execute(
        """SELECT name, state FROM projects.projects
           WHERE workspace_id=%s AND project_id=%s FOR UPDATE""",
        (ws, pid),
    ).fetchone()
    require(project, "NOT_FOUND", "Project not found")
    if project["state"] == "archived":
        return {"project_id": pid, "state": "archived"}
    work = c.execute(
        """SELECT EXISTS (
               SELECT 1 FROM runs.runs WHERE workspace_id=%(ws)s AND project_id=%(pid)s
                 AND state IN ('admitted','running')
               UNION ALL
               SELECT 1 FROM results.v4_runs WHERE workspace_id=%(ws)s AND project_id=%(pid)s
                 AND state IN ('queued','running')
               UNION ALL
               SELECT 1 FROM results.report_jobs j JOIN runs.runs r
                 ON r.id=j.run_id AND r.workspace_id=j.workspace_id
                 WHERE r.workspace_id=%(ws)s AND r.project_id=%(pid)s AND j.state IN ('queued','running')
               UNION ALL
               SELECT 1 FROM runs.action_jobs j JOIN runs.runs r
                 ON r.id=j.subject AND r.workspace_id=j.workspace_id
                 WHERE r.workspace_id=%(ws)s AND r.project_id=%(pid)s
                   AND j.kind IN ('rescore','draft_rescore') AND j.state IN ('queued','running')
               UNION ALL
               SELECT 1 FROM verification.jobs j JOIN suites.suite_versions s ON s.id=j.suite_version_id
                 WHERE s.workspace_id=%(ws)s AND s.project_id=%(pid)s AND j.workspace_id=s.workspace_id
                   AND j.state IN ('queued','running')
               UNION ALL
               SELECT 1 FROM catalog.dataset_request_jobs WHERE workspace_id=%(ws)s AND project_id=%(pid)s
                 AND state IN ('queued','running')
               UNION ALL
               SELECT 1 FROM catalog.environment_readiness_jobs WHERE workspace_id=%(ws)s AND project_id=%(pid)s
                 AND state IN ('queued','running')
               UNION ALL
               SELECT 1 FROM catalog.eval_readiness_jobs WHERE workspace_id=%(ws)s AND project_id=%(pid)s
                 AND state IN ('queued','running')
               UNION ALL
               SELECT 1 FROM catalog.rule_studio_jobs WHERE workspace_id=%(ws)s AND project_id=%(pid)s
                 AND state IN ('queued','running')
               UNION ALL
               SELECT 1 FROM catalog.custom_evaluator_jobs j JOIN catalog.custom_evaluators e
                 ON e.id=j.evaluator_id AND e.workspace_id=j.workspace_id
                 WHERE e.workspace_id=%(ws)s AND e.project_id=%(pid)s AND j.state IN ('queued','running')
           ) AS pending""",
        {"ws": ws, "pid": pid},
    ).fetchone()
    require(
        not work["pending"],
        "CONFLICT",
        "Finish the project's queued or running work before archiving",
    )
    # Suites inherit the project lifecycle. Saved suite versions keep their immutable pins.
    c.execute(
        """UPDATE projects.projects SET state='archived', state_reason='Archived by an Admin'
           WHERE workspace_id=%s AND project_id=%s""",
        (ws, pid),
    )
    audit(c, ws, actor, "project.archived", pid, details={"name": project["name"]})
    return {"project_id": pid, "state": "archived"}


def delete_project(c, ws, actor, pid):
    actor.require_person()
    require(actor.profile == "admin", "FORBIDDEN", "Only an Admin can delete a project")
    lock_project_export(c, ws, pid)
    snapshot = pin_release.snapshot(c, ws, pid)
    try:
        result = c.execute(
            "SELECT projects.delete_archived_project(%s, %s) AS outcome",
            (pid, UUID(actor.id)),
        ).fetchone()["outcome"]
    except ForeignKeyViolation:
        raise GymError(
            "CONFLICT", "A kept record still uses this project or one of its records"
        ) from None
    require(result != "missing", "NOT_FOUND", "Project not found")
    require(result != "active", "CONFLICT", "Archive this project before deleting it")
    require(
        result != "in_use",
        "CONFLICT",
        "A kept record still uses this project or one of its records",
    )
    if snapshot:
        pin_release.enqueue(c, ws, snapshot["notice"])
    return {"project_id": pid, "deleted": True}
