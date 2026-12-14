"""A-56 verified reference-only Authoring project import."""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints, ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, audit, emit, require
from anvil.rlgym.plugins.contract import jcs, jcs_sha256

Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Label = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Revision(Document):
    revision: PositiveInt
    sha256: Digest


class Template(Document):
    key: Label
    version: PositiveInt
    bundle_sha256: Digest


class Signoff(Document):
    signoff_id: UUID
    scope: Literal["procedure", "coverage_attestation"]
    sha256: Digest


class Dataset(Document):
    alias: Label
    version: PositiveInt
    sha256: Digest


class Task(Document):
    task_id: UUID
    revision: PositiveInt
    revision_chain: Annotated[list[Revision], Field(min_length=1)]
    approved_record_id: UUID
    coverage_approval_id: UUID
    coverage_approval_sha256: Digest
    coverage_rows: Annotated[list[Label], Field(min_length=1)]
    dataset: Dataset
    authored: dict


class Package(Document):
    schema_version: Literal["adi.forge.project-export.v3"]
    project_id: UUID
    template: Template
    values: Revision
    policy_library: Revision
    sme_signoffs: Annotated[list[Signoff], Field(min_length=2, max_length=2)]
    tasks: Annotated[list[Task], Field(min_length=1)]


OwnerRevision = Annotated[int, Field(gt=0, strict=True)]


class OwnerTaskRequest(Document):
    review_input_sha256: Digest
    binding_sha256: Digest
    release_sha256: Digest
    task_id: UUID
    submission_id: UUID
    submission_version: OwnerRevision


class PullRequest(Document):
    authoring_project_id: UUID
    export_sha256: Digest
    owner_task: OwnerTaskRequest | None = None


def _parse_package(document):
    try:
        return Package.model_validate(document)
    except ValidationError:
        raise GymError(
            "VALIDATION_FAILED", "Authoring v3 export did not match its proposal"
        ) from None


def parse_owner_package(document, workspace):
    """Normalize only the canonical native human envelope after checking its target workspace."""
    require(
        isinstance(document, dict)
        and document.get("workspace") == workspace
        and isinstance(workspace, str)
        and bool(workspace.strip()),
        "HASH_MISMATCH",
        "The human export is for a different Gym workspace",
    )
    template = document.get("template")
    version = template.get("version") if isinstance(template, dict) else None
    if (
        isinstance(version, str)
        and len(version) <= 12
        and version.isascii()
        and version.isdecimal()
    ):
        require(
            version == str(int(version)),
            "VALIDATION_FAILED",
            "The owner template version is not canonical",
        )
        version = int(version)
    require(
        type(version) is int and version > 0,
        "VALIDATION_FAILED",
        "The owner template version is invalid",
    )
    return _parse_package(
        {
            **{key: value for key, value in document.items() if key != "workspace"},
            "template": {**template, "version": version},
        }
    )


def validate(document, project, *, coverage_rows_sha256=None, owner_workspace=None):
    package = (
        parse_owner_package(document, owner_workspace)
        if owner_workspace
        else _parse_package(document)
    )
    require(
        package.project_id == project, "HASH_MISMATCH", "Authoring export refers to another project"
    )
    require(
        {item.scope for item in package.sme_signoffs} == {"procedure", "coverage_attestation"},
        "VALIDATION_FAILED",
        "Exact bundle needs both kinds of SME sign-off",
    )
    require(
        len({task.task_id for task in package.tasks}) == len(package.tasks),
        "VALIDATION_FAILED",
        "Authoring export includes duplicate task IDs",
    )
    for task in package.tasks:
        authored = task.authored
        require(
            set(authored)
            == {"title", "scenario", "type_sections", "procedure_rows", "human_reviews", "coverage"}
            and all(
                isinstance(authored[key], str) and authored[key].strip()
                for key in ("title", "scenario")
            )
            and all(
                isinstance(authored[key], list)
                for key in ("type_sections", "procedure_rows", "human_reviews", "coverage")
            )
            and all(isinstance(row, str) for row in authored["coverage"])
            and set(task.coverage_rows) == set(authored["coverage"])
            and [revision.revision for revision in task.revision_chain]
            == sorted({revision.revision for revision in task.revision_chain})
            and task.revision_chain[-1].revision == task.revision,
            "VALIDATION_FAILED",
            "The task's approved coverage or revision chain is incomplete",
        )
        coverage = {
            "schema_id": "adi.forge.benchmark-coverage.v3",
            "project_id": str(project),
            "task_id": str(task.task_id),
            "bundle_sha256": package.template.bundle_sha256,
            "submission_version": task.revision,
            "coverage_rows": task.coverage_rows,
            "dataset": task.dataset.model_dump(),
        }
        if coverage_rows_sha256:
            coverage["coverage_rows_sha256"] = coverage_rows_sha256
        require(
            jcs_sha256(coverage) == task.coverage_approval_sha256,
            "HASH_MISMATCH",
            "The task coverage differs from its approval digest",
        )
        authored_record = {"bundle_sha256": package.template.bundle_sha256, "authored": authored}
        if coverage_rows_sha256:
            authored_record["coverage_rows_sha256"] = coverage_rows_sha256
        require(
            jcs_sha256(authored_record) == task.revision_chain[-1].sha256,
            "HASH_MISMATCH",
            "The approved authored record differs from the task revision digest",
        )
    return package


def receipt(c, ws, project_id, digest):
    row = c.execute(
        """SELECT receipt,receipt_sha256 FROM projects.project_exports
               WHERE workspace_id=%s AND project_id=%s AND export_sha256=%s
                 AND receipt->>'export_sha256'=%s""",
        (ws, project_id, digest, digest),
    ).fetchone()
    if row:
        require(
            jcs_sha256(row["receipt"]) == row["receipt_sha256"],
            "HASH_MISMATCH",
            "Export receipt no longer matches its digest",
        )
    return row


def _task_payload(task):
    document = task.model_dump(mode="json")
    return {
        "task_id": str(task.task_id),
        "revision": task.revision,
        "package_sha256": jcs_sha256(document),
        "case_selector": {
            "coverage_rows": task.coverage_rows,
            "dataset": task.dataset.model_dump(),
        },
        "actor": {"assignment": task.authored["scenario"], "title": task.authored["title"]},
        "private": document,
    }


def _store_task(ctx, project_id, digest, task):
    c, ws = ctx.c, ctx.ws
    latest = c.execute(
        """SELECT id,revision,package_sha256 FROM projects.task_imports
                WHERE workspace_id=%s AND project_id=%s AND task_id=%s ORDER BY revision DESC LIMIT 1""",
        (ws, project_id, task["task_id"]),
    ).fetchone()
    task_digest = task.get("package_sha256") or jcs_sha256(task)
    revision = task["revision"]
    if latest and latest["revision"] == revision:
        require(
            latest["package_sha256"] == task_digest,
            "CONFLICT",
            "An imported task revision changed its pinned content",
        )
        return "unchanged"
    require(
        not latest or latest["revision"] < revision,
        "CONFLICT",
        "A task export cannot roll back its revision",
    )
    # Preserve the authored task content separately from grader-owned provenance. Case IDs are supplied by qualified Studio coverage.
    for part in ("actor", "private"):
        value = task[part]
        c.execute(
            """INSERT INTO projects.task_payloads(workspace_id,package_sha256,part,content,content_sha256)
                   VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (ws, task_digest, part, Jsonb(value), jcs_sha256(value)),
        )
    c.execute(
        """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,
                   title,package_ref,package_sha256,case_selector,actor_payload,private_payload,state,state_reason,corrects_id)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'verified',%s,%s)""",
        (
            str(uuid4()),
            ws,
            project_id,
            digest,
            task["task_id"],
            revision,
            task["actor"]["title"],
            f"authoring-export:{digest}",
            task_digest,
            Jsonb(task["case_selector"]),
            f"rlgym-pkg://{task_digest}/actor",
            f"rlgym-pkg://{task_digest}/private",
            "Awaiting Studio conformance and qualified case sequence",
            latest["id"] if latest else None,
        ),
    )
    if latest:
        c.execute(
            "UPDATE projects.task_imports SET state='superseded',state_reason=%s WHERE id=%s",
            (f"Superseded by r{revision}", latest["id"]),
        )
    return "superseding" if latest else "imported"


def _source_and_tasks(ctx, document, target, digest):
    from anvil.rlgym.projects import delegated_export

    if (
        isinstance(document, dict)
        and document.get("schema_version") == delegated_export.EXPORT_KIND
    ):
        source, task = delegated_export.resolve(ctx, document, target)
        return {**source, "export_sha256": digest}, [task]
    return _package_source(validate(document, target), digest)


def _package_source(package, digest):
    source = {
        "project_id": str(package.project_id),
        "export_sha256": digest,
        "template": package.template.model_dump(),
        "values": package.values.model_dump(),
        "policy": package.policy_library.model_dump(),
        "datasets": {str(task.task_id): task.dataset.model_dump() for task in package.tasks},
        "sme_signoffs": [item.model_dump(mode="json") for item in package.sme_signoffs],
    }
    if all(task.dataset == package.tasks[0].dataset for task in package.tasks):
        source["dataset"] = package.tasks[0].dataset.model_dump()
    return source, [_task_payload(task) for task in package.tasks]


def pull(ctx, project_id, command):
    from anvil.rlgym.projects import export_v4

    c, ws = ctx.c, ctx.ws
    digest = command.export_sha256
    if command.owner_task:
        from anvil.rlgym.projects import owner_task_binding

        require(
            project_id
            == owner_task_binding.project_id(
                command.authoring_project_id, command.owner_task.submission_id
            ),
            "HASH_MISMATCH",
            "The owner submission requires its own Gym project binding",
        )
    c.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"v3-export:{ws}:{project_id}",)
    )
    prior = receipt(c, ws, project_id, digest)
    if prior:
        if command.owner_task:
            pinned = c.execute(
                "SELECT config FROM projects.projects WHERE workspace_id=%s AND project_id=%s",
                (ws, project_id),
            ).fetchone()
            require(
                pinned
                and (pinned["config"].get("authoring_export") or {})
                .get("owner_task_binding", {})
                .get("binding_sha256")
                == command.owner_task.binding_sha256,
                "HASH_MISMATCH",
                "The existing import belongs to another owner binding",
            )
        return prior
    document = integrations.authoring_project_export(command.authoring_project_id, digest)
    if (
        not command.owner_task
        and isinstance(document, dict)
        and document.get("schema_version") == export_v4.SCHEMA
    ):
        return export_v4.pull(ctx, project_id, command, document)
    if command.owner_task:
        require(
            isinstance(document, dict)
            and document.get("schema_version") == "adi.forge.project-export.v3",
            "HASH_MISMATCH",
            "The owner binding requires an approved human export",
        )
        template = parse_owner_package(document, ctx.workspace["slug"]).template.model_dump()
        source, tasks = {"template": template}, []
    else:
        source, tasks = _source_and_tasks(ctx, document, command.authoring_project_id, digest)
    if source.get("delegated_review_reference_sha256"):
        require(
            project_id == f"prj_{command.authoring_project_id.hex}",
            "HASH_MISMATCH",
            "The delegated export can bind only its exact ordinary Gym project",
        )
    template = source["template"]
    bundle = template["bundle_sha256"]
    candidates = c.execute(
        """SELECT template_id,template_version_id,version,envelope,receipt,bundle_sha256,protocol_sha256,protocol,artifacts
           FROM catalog.compiled_bundles
           WHERE workspace_id=%s AND bundle_sha256=%s AND version=%s
             AND envelope->'template'->>'key'=%s AND receipt->>'state'='active'""",
        (ws, bundle, template["version"], template["key"]),
    ).fetchall()
    require(
        len(candidates) == 1,
        "CONFLICT",
        "Import requires one exact active Studio bundle in this workspace",
    )
    activation = candidates[0]
    if source.get("delegated_review_reference_sha256"):
        from anvil.rlgym.projects import task_reservation
        from anvil.rlgym.v3.compiled_bundle import review_tables

        require(
            jcs_sha256(activation["protocol"])
            == activation["protocol_sha256"]
            == activation["envelope"]["metric_protocol_ref"]["sha256"],
            "HASH_MISMATCH",
            "The native metric protocol differs from the archived compilation",
        )
        task_reservation.verify_import(activation, source, review_tables(activation), tasks)
    if command.owner_task:
        source, tasks = owner_task_binding.resolve(
            command, document, activation, ctx.workspace["slug"]
        )
    cfg = {"bundle_sha256": bundle, "authoring_export": source}
    old = c.execute(
        "SELECT * FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
        (ws, project_id),
    ).fetchone()
    if old:
        previous = old["config"].get("authoring_export") or {}
        require(
            not old["config"].get("v4_arrival")
            and not (source.get("delegated_review_reference_sha256") and old["test_only"])
            and (not previous or previous["project_id"] == source["project_id"])
            and (not previous or previous["template"]["key"] == template["key"])
            and (
                not previous
                or previous.get("delegated_review_reference_sha256")
                == source.get("delegated_review_reference_sha256")
            )
            and previous.get("owner_task_binding") == source.get("owner_task_binding")
            and (not command.owner_task or previous == source)
            and old["template_id"] == activation["template_id"]
            and old["template_version"] <= template["version"]
            and all(
                not previous
                or previous[name] == source[name]
                or previous[name]["revision"] < source[name]["revision"]
                for name in ("values", "policy")
            ),
            "CONFLICT",
            "Rebind requires the same Authoring project and a current template and values revision",
        )
    c.execute(
        """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
                forge_template_id,forge_version,mode,config,state,state_reason)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'single_agent',%s,'blocked',%s)
                ON CONFLICT (workspace_id,project_id) DO UPDATE SET config=projects.projects.config || EXCLUDED.config,
                 template_version=EXCLUDED.template_version,spec_sha256=EXCLUDED.spec_sha256,
                 forge_version=EXCLUDED.forge_version,state=EXCLUDED.state,state_reason=EXCLUDED.state_reason""",
        (
            ws,
            project_id,
            template["key"],
            activation["template_id"],
            activation["version"],
            activation["envelope"]["template"]["sha256"],
            str(activation["template_version_id"]),
            activation["version"],
            Jsonb(cfg),
            (
                "Owner submission verified; successor suite wiring is pending"
                if command.owner_task
                else "Awaiting Studio conformance and qualified case sequence"
            ),
        ),
    )
    if old and old["template_version"] < activation["version"]:
        c.execute(
            """INSERT INTO projects.project_template_moves(id,workspace_id,project_id,template_id,from_version,
                       from_spec_sha256,from_forge_version,to_version,to_spec_sha256,to_forge_version,export_id,moved_by,reason)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                str(uuid4()),
                ws,
                project_id,
                activation["template_id"],
                old["template_version"],
                old["spec_sha256"],
                old["forge_version"],
                activation["version"],
                activation["envelope"]["template"]["sha256"],
                activation["version"],
                digest,
                ctx.actor.id,
                "Verified Authoring v3 export rebind",
            ),
        )
    changes = [_store_task(ctx, project_id, digest, task) for task in tasks]
    return _store_receipt(ctx, project_id, digest, changes, "project.v3_export_pulled")


def queue_v4_receipt(ctx, doc):
    emit(
        ctx.c,
        ctx.ws,
        "forge.v4_export_receipt",
        doc["receipt_id"],
        {
            "export_sha256": doc["export_sha256"],
            "receipt_id": doc["receipt_id"],
            "receipt_sha256": jcs_sha256(doc),
            "receipt_bytes": jcs(doc),
        },
        destination="forge",
    )


def _store_receipt(ctx, project_id, digest, changes, audit_event, *, push_bytes=False):
    c, ws = ctx.c, ctx.ws
    counts = {key: changes.count(key) for key in ("imported", "superseding", "unchanged")}
    disposition = (
        "superseding"
        if counts["superseding"]
        else "imported"
        if counts["imported"]
        else "unchanged"
    )
    doc = {"export_sha256": digest, "receipt_id": str(uuid4()), "state": disposition}
    computed = jcs_sha256(doc)
    c.execute(
        """INSERT INTO projects.project_exports(workspace_id,project_id,export_id,export_sha256,new_count,
                 superseding_count,unchanged_count,receipt,receipt_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            ws,
            project_id,
            digest,
            digest,
            counts["imported"],
            counts["superseding"],
            counts["unchanged"],
            Jsonb(doc),
            computed,
        ),
    )
    notification = {
        "export_sha256": digest,
        "receipt_id": doc["receipt_id"],
        "receipt_sha256": computed,
    }
    if push_bytes:
        queue_v4_receipt(ctx, doc)
    else:
        emit(c, ws, "forge.export_receipt", doc["receipt_id"], notification, destination="forge")
    audit(c, ws, ctx.actor, audit_event, project_id, details=notification)
    return {"receipt": doc, "receipt_sha256": computed}
