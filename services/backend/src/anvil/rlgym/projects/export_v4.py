"""Verify a published V4 procedure and record the exact approved Authoring export."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import Field, ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.catalog import registry
from anvil.rlgym.common import GymError, audit, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects import export_v3

SCHEMA = "adi.forge.project-export.v4"
Version = Annotated[int, Field(ge=1, strict=True)]


class Template(export_v3.Document):
    template_id: UUID
    key: str
    version: Version
    release_id: UUID
    release_digest: export_v3.Digest


class Publication(export_v3.Document):
    receipt_sha256: export_v3.Digest


class Confirmation(export_v3.Document):
    by: Annotated[str, Field(min_length=1)]
    at: datetime
    template_version: Version


class Setup(export_v3.Document):
    revision: Annotated[int, Field(ge=0, strict=True)]
    declaration_sha256: export_v3.Digest
    confirmed: Confirmation
    entries_sha256: export_v3.Digest
    entries: dict


class Approval(export_v3.Document):
    review_id: UUID
    by: UUID
    at: datetime


class Task(export_v3.Document):
    task_id: UUID
    submission_version: Version
    submission_sha256: export_v3.Digest
    submission: dict
    approval: Approval


class Package(export_v3.Document):
    schema_version: Literal["adi.forge.project-export.v4"]
    project_id: UUID
    project_name: Annotated[str, Field(min_length=1)]
    template: Template
    publication: Publication
    setup: Setup
    tasks: Annotated[list[Task], Field(min_length=1)]
    workspace: str


def verify(ctx, project_id, command, document, *, delivery=False):
    try:
        package = Package.model_validate(document)
    except ValidationError:
        raise GymError(
            "VALIDATION_FAILED", "The V4 export does not match the Authoring wire format"
        ) from None
    require(
        package.project_id == command.authoring_project_id
        and project_id == f"prj_{package.project_id.hex}"
        and package.workspace == ctx.workspace["slug"],
        "HASH_MISMATCH",
        "The V4 export belongs to a different project or workspace",
    )
    require(
        package.setup.confirmed.at.utcoffset() is not None
        and package.setup.confirmed.template_version == package.template.version
        and package.setup.entries_sha256 == jcs_sha256(document["setup"]["entries"]),
        "HASH_MISMATCH",
        "The confirmed Project Setup does not match the V4 export",
    )
    require(
        len({task.task_id for task in package.tasks}) == len(package.tasks),
        "VALIDATION_FAILED",
        "The V4 export repeats a task ID",
    )
    template = {"key": package.template.key, "version": package.template.version}
    for raw, task in zip(document["tasks"], package.tasks, strict=True):
        require(
            task.approval.at.utcoffset() is not None
            and task.submission.get("kind") == "studio_v4_task"
            and jcs_sha256(task.submission.get("template")) == jcs_sha256(template)
            and task.submission_sha256 == jcs_sha256(raw["submission"]),
            "HASH_MISMATCH",
            "An approved submission does not match the published procedure or its digest",
        )
    publication = (
        registry.mirrored_record(ctx.c, str(package.template.release_id), publication=True)
        if ctx.c
        else None
    )
    if publication is None:
        publication = (
            integrations.studio_v4_publication(package.template.release_id, check_link=True)
            if delivery
            else integrations.studio_v4_publication(package.template.release_id)
        )
    try:
        handoff, receipt = publication["handoff"], publication["receipt"]
        released = {
            "id": str(package.template.release_id),
            "digest": package.template.release_digest,
        }
        compiled_template = handoff["compiled"]["template"]
        compiled_identity = {key: compiled_template["template"][key] for key in template}
        matches = (
            handoff["schema_version"] == "adi.utility.release-handoff.v1"
            and receipt["schema_version"] == "adi.utility.publish-receipt.v1"
            and handoff["release"]["id"] == released["id"]
            and handoff["digest"] == released["digest"]
            and jcs_sha256({k: v for k, v in handoff.items() if k != "digest"})
            == released["digest"]
            and jcs_sha256(receipt) == package.publication.receipt_sha256
            and receipt["release"] == released
            and receipt["authoring"]["template_version_id"] == str(package.template.template_id)
            and jcs_sha256(handoff["template"])
            == jcs_sha256(compiled_identity)
            == jcs_sha256(template)
        )
    except (KeyError, TypeError):
        matches = False
    require(
        matches,
        "HASH_MISMATCH",
        "Studio's verified V4 publication does not match the Authoring export",
    )
    return package, publication


def pull(ctx, project_id, command, document, *, delivery=False):
    package, publication = verify(ctx, project_id, command, document, delivery=delivery)
    c, ws = ctx.c, ctx.ws
    template = package.template
    previous = c.execute(
        "SELECT * FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
        (ws, project_id),
    ).fetchone()
    prior_pin = previous["config"].get("v4_arrival") if previous else None
    if previous:
        require(
            prior_pin
            and prior_pin["template"]["key"] == template.key
            and (
                previous["template_version"] < template.version
                or prior_pin["template"] == document["template"]
            ),
            "CONFLICT",
            "Rebind requires the current V4 project and the same procedure lineage",
        )
        require(
            prior_pin["setup_revision"] < package.setup.revision
            or prior_pin["setup_sha256"] == jcs_sha256(document["setup"]),
            "CONFLICT",
            "Project Setup cannot change at the same revision or roll back",
        )
        require(
            {task["task_id"] for task in prior_pin["tasks"]}.issubset(
                str(task.task_id) for task in package.tasks
            ),
            "CONFLICT",
            "A new V4 export must include every previously imported task",
        )
    pin = {
        "export_sha256": command.export_sha256,
        "template": document["template"],
        "publication": document["publication"],
        "setup_revision": package.setup.revision,
        "setup_sha256": jcs_sha256(document["setup"]),
        "confirmed": document["setup"]["confirmed"],
        "tasks": [
            {"task_id": str(task.task_id), "revision": task.submission_version}
            for task in package.tasks
        ],
    }
    c.execute(
        """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
                 forge_template_id,forge_version,mode,config,state,state_reason)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'single_agent',%s,'blocked',%s)
           ON CONFLICT (workspace_id,project_id) DO UPDATE SET
             name=EXCLUDED.name,template_version=EXCLUDED.template_version,spec_sha256=EXCLUDED.spec_sha256,
             forge_template_id=EXCLUDED.forge_template_id,forge_version=EXCLUDED.forge_version,
             config=projects.projects.config || EXCLUDED.config,state=EXCLUDED.state,state_reason=EXCLUDED.state_reason""",
        (
            ws,
            project_id,
            package.project_name,
            template.key,
            template.version,
            template.release_digest,
            str(template.template_id),
            template.version,
            Jsonb({"v4_arrival": pin}),
            "Approved export received. Suite checks are pending.",
        ),
    )
    changes = []
    for raw, task in zip(document["tasks"], package.tasks, strict=True):
        changes.append(
            export_v3._store_task(
                ctx,
                project_id,
                command.export_sha256,
                {
                    "task_id": str(task.task_id),
                    "revision": task.submission_version,
                    "package_sha256": jcs_sha256(
                        {"project_id": document["project_id"], "task": raw}
                    ),
                    "case_selector": {},
                    "actor": {"title": str(task.task_id)},
                    "private": {},
                },
            )
        )
    result = export_v3._store_receipt(
        ctx,
        project_id,
        command.export_sha256,
        changes,
        "project.v4_export_received" if delivery else "project.v4_export_pulled",
        push_bytes=True,
    )
    c.execute(
        """INSERT INTO projects.v4_export_snapshots(workspace_id,project_id,export_id,document,publication)
           VALUES (%s,%s,%s,%s,%s)""",
        (ws, project_id, command.export_sha256, Jsonb(document), Jsonb(publication)),
    )
    from anvil.rlgym.common import emit
    from anvil.rlgym.zen_grading import service as zen_grading

    # Grading takes the export's rule library, Setup brief and SME data requests; it never refuses the arrival.
    zen_grading.on_arrival(ctx, project_id, command.export_sha256, document)
    emit(c, ws, "project.v4_arrived", command.export_sha256, {"project_id": project_id})
    return result


def approved_submission(c, ws, actor, pid, row):
    if actor.kind != "person" or actor.profile not in ("admin", "rl_engineer"):
        return None
    saved = c.execute(
        """SELECT document FROM projects.v4_export_snapshots
           WHERE workspace_id=%s AND project_id=%s AND export_id=%s""",
        (ws, pid, row["export_id"]),
    ).fetchone()
    require(
        saved is not None and jcs_sha256(saved["document"]) == row["export_id"],
        "HASH_MISMATCH",
        "The V4 snapshot no longer matches its export",
    )
    for task in saved["document"]["tasks"]:
        if task["task_id"] == row["task_id"] and task["submission_version"] == row["revision"]:
            require(
                jcs_sha256({"project_id": saved["document"]["project_id"], "task": task})
                == row["package_sha256"],
                "HASH_MISMATCH",
                "The V4 task no longer matches its import",
            )
            audit(c, ws, actor, "task.private_viewed", f"{pid}:{row['task_id']}@{row['revision']}")
            return task
    raise GymError("HASH_MISMATCH", "The V4 snapshot has no matching approved submission")
