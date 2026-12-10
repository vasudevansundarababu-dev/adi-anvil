"""Project archive guards for the existing workspace API."""

from uuid import UUID

from anvil.rlgym.common import GymError

_PROJECT = "SELECT project_id FROM projects.projects WHERE workspace_id=%s AND project_id=%s"
_RUN = "SELECT project_id FROM runs.runs WHERE workspace_id=%s AND id=%s"
_SUITE = "SELECT project_id FROM suites.suite_versions WHERE workspace_id=%s AND id=%s"

_ENTITIES = {
    "projects": ("pid", _PROJECT, False),
    "runs": ("run_id", _RUN, False),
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
    "grader-drafts": (
        "draft_id",
        "SELECT project_id FROM catalog.grader_drafts WHERE workspace_id=%s AND id=%s",
        False,
    ),
    "grader-promotions": (
        "promotion_id",
        "SELECT project_id FROM catalog.grader_promotions WHERE workspace_id=%s AND id=%s",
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
        f"""SELECT 1 FROM projects.projects
            WHERE workspace_id=%s AND state='archived' AND project_id IN ({query})""",
        (ws, ws, identity),
    ).fetchone()
    if archived:
        raise GymError("ARCHIVED_SCHEMA", "This project is archived and read-only")


def require_writable_project(c, ws, pid):
    _require_writable(c, ws, _PROJECT, pid)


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
