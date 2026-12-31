"""Resolve case reads from a verified V4 procedure and its approved task revisions."""

import re

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256

_NAME = re.compile(r"[a-zA-Z0-9_]+", re.ASCII)


def template_fields(template):
    fields = set()
    for step in template.get("steps", []):
        for path in step.get("reads", []):
            parts = path.split(".") if isinstance(path, str) else []
            if len(parts) == 2:
                parts.insert(0, "env")
            if len(parts) == 3 and all(_NAME.fullmatch(part) for part in parts):
                fields.add(".".join(parts))
    return fields


def fields(template, submission=None):
    outer = template_fields(template)
    if submission is None or "scopeRecordKinds" not in submission:
        return sorted(outer)
    selected = submission["scopeRecordKinds"]
    kinds = {path.rsplit(".", 1)[0] for path in outer}
    require(
        isinstance(selected, list) and all(isinstance(kind, str) and kind in kinds for kind in selected)
        and len(set(selected)) == len(selected),
        "VALIDATION_FAILED", "The approved task Scope must use record kinds from the published procedure",
    )
    return sorted(path for path in outer if path.rsplit(".", 1)[0] in selected)


def approved_export(c, workspace, project, export):
    snapshot = c.execute(
        """SELECT document FROM projects.v4_export_snapshots
           WHERE workspace_id=%s AND project_id=%s AND export_id=%s""",
        (workspace, project, export),
    ).fetchone()
    require(snapshot and jcs_sha256(snapshot["document"]) == export,
            "HASH_MISMATCH", "The approved Scope export failed verification")
    return snapshot["document"]


def approved_tasks(c, workspace, project, export):
    document = approved_export(c, workspace, project, export)
    return {(task["task_id"], task["submission_version"]): task["submission"] for task in document["tasks"]}


def task_binding(case, approved):
    if "task_id" not in case and "task_revision" not in case:
        return None
    task, revision = case.get("task_id"), case.get("task_revision")
    require(isinstance(task, str) and type(revision) is int and (task, revision) in approved,
            "VALIDATION_FAILED", "The dataset case must name an exact approved task revision")
    return approved[task, revision]


def requires_scoped_service(c, workspace, suite, case):
    if "task_id" not in case and "task_revision" not in case:
        return
    project = suite["project"]
    tasks = approved_tasks(c, workspace, project["id"], project["export_sha256"])
    submission = task_binding(case, tasks)
    require("scopeRecordKinds" not in submission, "CONTENT_BLOCKED",
            "An authored Scope needs a registered bank environment that enforces it")


def for_case(c, workspace, suite, case, template):
    if "task_id" not in case and "task_revision" not in case:
        return fields(template)
    project = suite["project"]
    tasks = approved_tasks(c, workspace, project["id"], project["export_sha256"])
    return fields(template, task_binding(case, tasks))
