"""Verify a published V4 procedure and record the exact approved Authoring export."""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import ConfigDict, Field, ValidationError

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
    # Null for a project on the new Setup: it is confirmed in setup_brief.confirmed instead (see verify).
    confirmed: Confirmation | None = None
    entries_sha256: export_v3.Digest
    entries: dict


# --- the parts of the agreed adi.forge.project-export.v4 read by library grading (all optional) -------------------

class BriefConfirmation(export_v3.Document):
    by: Annotated[str, Field(min_length=1)]
    at: datetime


class SetupBrief(export_v3.Document):
    """The new Setup: step meanings, finding values, named values, calendar (content), confirmed by the PM or Admin."""

    revision: Annotated[int, Field(ge=0, strict=True)]
    confirmed: BriefConfirmation | None = None
    content_sha256: export_v3.Digest
    content: dict
    addresses_send_backs: list[Annotated[str, Field(min_length=1)]] = []


class ExportCatalog(export_v3.Document):
    """The fact catalog the library is written over (agreed with Authoring, 20 Dec 2026): its pin, the whole catalog
    document and its canonical SHA-256. Checked when the export is read (zen_grading.service.export_catalog)."""

    name: Annotated[str, Field(min_length=1)]
    sha256: export_v3.Digest
    document: dict | None = None
    facts: dict | None = None  # the same document under the name first proposed


class ExportFactMap(export_v3.Document):
    """The project's fact map, as Authoring holds it, and its canonical SHA-256 (agreed with Authoring, 20 Dec 2026)."""

    sha256: export_v3.Digest
    map: dict


class RuleLibrary(export_v3.Document):
    source_project_id: Annotated[str, Field(min_length=1)]
    revision: Annotated[int, Field(ge=1, strict=True)]
    export_id: Annotated[str, Field(min_length=1)]
    sha256: export_v3.Digest
    library: dict
    catalog: ExportCatalog | None = None
    fact_map: ExportFactMap | None = None


class Exporter(export_v3.Document):
    """The person who pressed Export in Authoring (agreed with Authoring, 20 Dec 2026). The RL Gym reads the export on
    arrival under them, with their Authoring role as sent."""

    id: Annotated[str, Field(min_length=1)]
    name: str
    role: Annotated[str, Field(min_length=1)] | None = None


class DateRange(export_v3.Document):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    starts: date = Field(alias="from")
    to: date


class SituationFact(export_v3.Document):
    fact: Annotated[str, Field(min_length=1)]
    value: Annotated[str | bool | int | float | DateRange, Field(union_mode="left_to_right")]


class DataRequest(export_v3.Document):
    """An SME's coverage situation (adi.forge.coverage-situation.v1): structured only, no free text."""

    schema_version: Literal["adi.forge.coverage-situation.v1"]
    task_id: UUID
    situation: Annotated[int, Field(ge=1, strict=True)]
    facts: Annotated[list[SituationFact], Field(min_length=1)]
    cases: Annotated[int, Field(ge=1, strict=True)]


class StepRule(export_v3.Document):
    rule_id: Annotated[str, Field(min_length=1)]
    version: Annotated[int, Field(ge=1, strict=True)]
    applies_to: Any = None
    rationale: Any = None
    exception: Any = None


class Step(export_v3.Document):
    """An SME task's step (key: the step's 1-based position in the template) and the library rules it associates."""

    key: Annotated[str, Field(min_length=1)]
    name: Annotated[str, Field(min_length=1)]
    rules: list[StepRule] = []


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
    steps: list[Step] | None = None


class Package(export_v3.Document):
    schema_version: Literal["adi.forge.project-export.v4"]
    project_id: UUID
    project_name: Annotated[str, Field(min_length=1)]
    template: Template
    publication: Publication
    setup: Setup
    tasks: Annotated[list[Task], Field(min_length=1)]
    workspace: str
    setup_brief: SetupBrief | None = None
    rule_library: RuleLibrary | None = None
    data_requests: list[DataRequest] | None = None
    exported_by: Exporter | None = None
    exported_at: datetime | None = None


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
    # Setup is confirmed either the older way (setup.confirmed, naming the template version) or on the new Setup
    # (setup_brief.confirmed, whose content's own hash must match). The check runs on whichever applies.
    brief = package.setup_brief
    confirmed = package.setup.confirmed or (brief.confirmed if brief else None)
    require(confirmed is not None, "VALIDATION_FAILED", "The V4 export's Project Setup is not confirmed")
    require(
        confirmed.at.utcoffset() is not None
        and package.setup.entries_sha256 == jcs_sha256(document["setup"]["entries"])
        and (
            package.setup.confirmed.template_version == package.template.version
            if package.setup.confirmed
            else brief.content_sha256 == jcs_sha256(document["setup_brief"]["content"])
        ),
        "HASH_MISMATCH",
        "The confirmed Project Setup does not match the V4 export",
    )
    require(
        package.rule_library is None or package.rule_library.sha256 == jcs_sha256(document["rule_library"]["library"]),
        "HASH_MISMATCH",
        "The V4 export's rule library does not match its digest",
    )
    task_ids = {task.task_id for task in package.tasks}
    require(
        all(item.task_id in task_ids for item in package.data_requests or []),
        "VALIDATION_FAILED",
        "A data request names a task that is not in the V4 export",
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
    from anvil.rlgym.catalog import case_scope

    for task in package.tasks:
        case_scope.fields(compiled_template, task.submission)
    return package, publication


def _task_package_sha256(ctx, project_id, document, raw):
    project = document["project_id"]
    digest = jcs_sha256({"project_id": project, "task": raw})
    authoring = raw["submission"].get("authoring")
    if document.get("data_requests") or not isinstance(authoring, dict) or "situations" in authoring:
        return digest

    # A-590 removes coverage from the wire format. If the same approval was already imported, compare
    # against its original snapshot and keep its pinned digest only for the exact coverage-only projection.
    prior = ctx.c.execute(
        """SELECT i.package_sha256, s.document
             FROM projects.task_imports i
             JOIN projects.v4_export_snapshots s USING (workspace_id, project_id, export_id)
            WHERE i.workspace_id=%s AND i.project_id=%s AND i.task_id=%s AND i.revision=%s
              AND i.package_sha256<>%s""",
        (ctx.ws, project_id, raw["task_id"], raw["submission_version"], digest),
    ).fetchone()
    if prior is None:
        return digest
    for saved in prior["document"]["tasks"]:
        if (saved["task_id"], saved["submission_version"]) != (raw["task_id"], raw["submission_version"]):
            continue
        if jcs_sha256({"project_id": project, "task": saved}) != prior["package_sha256"]:
            return digest
        saved_authoring = saved["submission"].get("authoring")
        if not isinstance(saved_authoring, dict) or not isinstance(saved_authoring.get("situations"), list):
            return digest
        projected_authoring = dict(saved_authoring)
        del projected_authoring["situations"]
        projected_submission = {**saved["submission"], "authoring": projected_authoring}
        projected = {**saved, "submission": projected_submission, "submission_sha256": jcs_sha256(projected_submission)}
        if jcs_sha256({"project_id": project, "task": projected}) == digest:
            return prior["package_sha256"]
    return digest


def pull(ctx, project_id, command, document, *, delivery=False):
    package, publication = verify(ctx, project_id, command, document, delivery=delivery)
    c, ws = ctx.c, ctx.ws
    template = package.template
    previous = c.execute(
        "SELECT * FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
        (ws, project_id),
    ).fetchone()
    prior_pin = previous["config"].get("v4_arrival") if previous else None
    # The Setup that confirmed this export: the older setup, or the new Setup's brief (verify checked one is there).
    if package.setup.confirmed is not None:
        setup_revision, setup_sha256 = package.setup.revision, jcs_sha256(document["setup"])
        confirmed = document["setup"]["confirmed"]
    else:
        setup_revision, setup_sha256 = package.setup_brief.revision, jcs_sha256(document["setup_brief"])
        confirmed = document["setup_brief"]["confirmed"]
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
            prior_pin["setup_revision"] < setup_revision
            or prior_pin["setup_sha256"] == setup_sha256,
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
        "setup_revision": setup_revision,
        "setup_sha256": setup_sha256,
        "confirmed": confirmed,
        "tasks": [
            {"task_id": str(task.task_id), "revision": task.submission_version}
            for task in package.tasks
        ],
    }
    # Existing projects keep their first-open state when a later export updates the project.
    c.execute(
        """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
                 forge_template_id,forge_version,mode,config,state,state_reason)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'single_agent',%s,'blocked',%s)
           ON CONFLICT (workspace_id,project_id) DO UPDATE SET
             name=EXCLUDED.name,template_version=EXCLUDED.template_version,spec_sha256=EXCLUDED.spec_sha256,
             forge_template_id=EXCLUDED.forge_template_id,forge_version=EXCLUDED.forge_version,
             config=projects.projects.config || (EXCLUDED.config - 'v4_first_opened_at')""",
        (
            ws,
            project_id,
            package.project_name,
            template.key,
            template.version,
            template.release_digest,
            str(template.template_id),
            template.version,
            Jsonb({"v4_arrival": pin, "v4_first_opened_at": None}),
            "Make the rules ready for a run.",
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
                    "package_sha256": _task_package_sha256(ctx, project_id, document, raw),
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
    from anvil.rlgym.projects import service

    if not delivery:  # The arrival worker refreshes after it installs the incoming library.
        service.refresh_state(c, ws, project_id)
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
