"""Qualification of a fixed project export and eval set initiated by an Admin."""

import logging
from uuid import UUID

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import custom_code
from anvil.rlgym.common import (
    GymError,
    all_workspaces,
    audit,
    emit,
    require,
    set_scope,
    system_scope,
)
from anvil.rlgym.integrations import registry_get
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring.basic_registry import qualify, version_registry
from anvil.rlgym.v3.eval_plan import PlanVerificationError, local_val, qualify_procedure

log = logging.getLogger(__name__)


def _project(ctx, project_id):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Admin only")
    row = ctx.c.execute(
        """SELECT config->'v4_arrival' AS pin FROM projects.projects
           WHERE workspace_id=%s AND project_id=%s AND config ? 'v4_arrival'""",
        (ctx.ws, project_id),
    ).fetchone()
    require(row, "NOT_FOUND", "No arrived project")
    return row["pin"]


def _eval_set(pin):
    version = registry_get(f"/v4/publications/{UUID(pin['template']['release_id'])}/eval-fit")[
        "version"
    ]
    if version:
        require(
            jcs_sha256({key: version[key] for key in ("revision_id", "mapping")})
            == version["sha256"],
            "HASH_MISMATCH",
            "The Studio eval set failed digest verification",
        )
    return version


def status(ctx, project_id):
    pin = _project(ctx, project_id)
    job = ctx.c.execute(
        """SELECT j.id,j.actor_name,j.state,j.progress,j.created_at,j.eval_set->>'id' AS eval_set_id,
                  r.receipt,r.sha256
           FROM catalog.eval_readiness_jobs j LEFT JOIN catalog.eval_readiness_receipts r ON r.job_id=j.id
           WHERE j.workspace_id=%s AND j.project_id=%s AND j.export_id=%s
           ORDER BY j.created_at DESC,j.id DESC LIMIT 1""",
        (ctx.ws, project_id, pin["export_sha256"]),
    ).fetchone()
    if job and job["state"] in {"queued", "running"}:
        return {"version": None, "job": job}
    version = _eval_set(pin)
    return {
        "version": version,
        "job": job if version and job and version["id"] == job["eval_set_id"] else None,
    }


def enqueue(ctx, project_id):
    pin = _project(ctx, project_id)
    version = _eval_set(pin)
    require(version, "CONFLICT", "Save Eval Fit in Studio before making evals ready")
    job = ctx.c.execute(
        """INSERT INTO catalog.eval_readiness_jobs
           (workspace_id,project_id,actor_id,actor_name,export_id,eval_set)
           VALUES (%s,%s,%s,%s,%s,%s)
           ON CONFLICT (workspace_id,project_id) WHERE state IN ('queued','running') DO NOTHING RETURNING id""",
        (ctx.ws, project_id, ctx.actor.id, ctx.actor.name, pin["export_sha256"], Jsonb(version)),
    ).fetchone()
    require(job, "CONFLICT", "Evaluation readiness is already running")
    audit(
        ctx.c, ctx.ws, ctx.actor, "eval.make_ready", project_id, details={"job_id": str(job["id"])}
    )
    return job


def assess_mapping(mapping, catalog):
    checks, work = {}, []
    for item in mapping:
        digest = item["evaluator_sha256"]
        if item["gap"]:
            work.append(
                {**item, "status": "Needs converting" if item["evaluator_id"] == 1 else "Blocked"}
            )
        elif digest not in catalog or (item["evaluator_id"], item["version"]) != (
            catalog[digest]["id"],
            catalog[digest]["version"],
        ):
            work.append(
                {**item, "status": "Blocked", "gap": "The pinned evaluator version is unavailable."}
            )
        else:
            checks[digest] = catalog[digest]
    return checks, work


def _snapshot(job):
    with system_scope(job["workspace_id"]) as c:
        return verified_snapshot(
            c, job["workspace_id"], job["project_id"], job["export_id"], job["eval_set"]["revision_id"]
        )


def verified_snapshot(c, workspace, project, export, revision=None):
    saved = c.execute(
        """SELECT document,publication FROM projects.v4_export_snapshots
           WHERE workspace_id=%s AND project_id=%s AND export_id=%s""",
        (workspace, project, export),
    ).fetchone()
    require(
        saved and jcs_sha256(saved["document"]) == export,
        "HASH_MISMATCH",
        "The approved export failed verification",
    )
    handoff = saved["publication"]["handoff"]
    require(
        (revision is None or handoff["release"]["revision"] == revision)
        and handoff["digest"] == saved["document"]["template"]["release_digest"]
        and jcs_sha256({key: value for key, value in handoff.items() if key != "digest"})
        == handoff["digest"],
        "HASH_MISMATCH",
        "The project and eval set do not use the same verified procedure",
    )
    return handoff["compiled"], confirmed_entries(
        saved["document"]["setup"], handoff["compiled"]["template"]["setup_needs"]
    )


def confirmed_entries(setup, needs):
    """D-82: Authoring's export carries one fingerprint for the whole Setup (`declaration_sha256`,
    over the release's setup needs sorted by id), not one per entry. When it matches this release's
    needs, each entry is stamped with its own need's fingerprint, so every check below sees a
    confirmed entry. A Setup made for different needs gets no stamp, and its rules stay Blocked."""
    entries = {key: dict(value) for key, value in (setup.get("entries") or {}).items()}
    if setup.get("declaration_sha256") != jcs_sha256(sorted(needs, key=lambda need: need["id"])):
        return entries
    for need in needs:
        if need["id"] in entries:
            entries[need["id"]].setdefault("declaration", jcs_sha256(need))
    return entries


def resolve_rules(work, needs, entries, *, include_text=False):
    declarations = {need["rule_ref"]: need for need in needs if need["kind"] == "rule"}
    for item in work:
        if item["evaluator_id"] != 1:
            continue
        need = declarations.get(item.get("reference"))
        entry = entries.get(need["id"], {}) if need else {}
        value = (
            entry.get("value") if need and entry.get("declaration") == jcs_sha256(need) else None
        )
        if (
            not isinstance(value, dict)
            or not value.get("section_or_clause")
            or not value.get("document")
        ):
            item.update(status="Blocked", gap="No matching confirmed Setup rule was found.")
            continue
        section = value["section_or_clause"].strip()
        sections = value["document"]["sections"]
        matched = [row for row in sections if row.get("number") == section]
        if not matched:
            matched = [
                row for row in sections if row.get("heading", "").casefold() == section.casefold()
            ]
        if not matched and not any(row.get("number") or row.get("heading") for row in sections):
            phrase = " ".join(section.split()).casefold()
            matched = (
                [{"text": section}]
                if len(phrase) >= 12
                and any(phrase in " ".join(row["text"].split()).casefold() for row in sections)
                else []
            )
        if len(matched) != 1:
            item.update(
                status="Blocked",
                gap="The confirmed Setup section could not be identified uniquely.",
            )
            continue
        if not matched[0]["text"].strip():
            item.update(status="Blocked", gap="The confirmed Setup section has no rule text.")
            continue
        item["source"] = {
            "setup_field": need["id"],
            "document": value["document"]["name"],
            "section": section if len(section) <= 120 else None,
            "text_sha256": jcs_sha256(matched[0]["text"]),
        }
        if include_text:
            item["source"]["text"] = matched[0]["text"]


def _record(job, progress, receipt=None):
    with system_scope(job["workspace_id"]) as c:
        if receipt is not None:
            c.execute(
                """INSERT INTO catalog.eval_readiness_receipts(job_id,workspace_id,receipt,sha256)
                   VALUES (%s,%s,%s,%s) ON CONFLICT (job_id) DO NOTHING""",
                (job["id"], job["workspace_id"], Jsonb(receipt), jcs_sha256(receipt)),
            )
            emit(c, job["workspace_id"], "eval.v4_checked", str(job["id"]), {
                "project_id": job["project_id"], "ready": receipt["status"] == "Ready", "work": receipt["work"],
            })
        c.execute(
            "UPDATE catalog.eval_readiness_jobs SET state=%s,progress=%s WHERE id=%s",
            ("succeeded" if receipt else "running", Jsonb(progress), job["id"]),
        )


def _advance(job):
    version = job["eval_set"]
    checks, work = assess_mapping(
        version["mapping"], {row["sha256"]: row for row in version_registry()}
    )
    progress = {"completed": 0, "total": len(checks) + 3, "stage": "Loading pinned evaluators"}
    _record(job, progress)
    compiled, entries = _snapshot(job)
    resolve_rules(work, compiled["template"]["setup_needs"], entries)
    # M4: each wording item gets its judge version, calibration sets and the SME's labelling batch.
    from anvil.rlgym.judge.readiness import prepare as prepare_judges

    prepare_judges(job, work, compiled, entries)
    progress.update(completed=1, stage="Checking plan rules")
    _record(job, progress)
    try:
        image, val = local_val()
        plan = {
            "image": image,
            "checks": qualify_procedure(
                compiled["rules"],
                [row["name"] for row in compiled["template"]["case_kinds"]] or [None],
                val,
            ),
        }
    except PlanVerificationError as error:
        plan = {"blocked": str(error)}
        work.append(
            {
                "step": None,
                "field": "needs_first",
                "evaluator_id": 8,
                "name": "Plan and order",
                "version": 1,
                "status": "Blocked",
                "gap": str(error),
            }
        )
    progress["completed"] += 1
    qualifications = {}
    for digest, row in checks.items():
        progress["stage"] = f"Checking {row['card']['name']}"
        _record(job, progress)
        qualifications[digest] = qualify(row)
        progress["completed"] += 1
    for item in version["mapping"]:
        check = qualifications.get(item["evaluator_sha256"])
        if check and (not check["passed"] or not check["examples_confirmed"]):
            reason = (
                "A qualification fixture failed."
                if not check["passed"]
                else "The evaluator examples need confirmation."
            )
            work.append({**item, "status": "Blocked", "gap": reason})
    custom_code.resolve(job["workspace_id"], version["revision_id"], work, qualifications)
    receipt = {
        "status": "Blocked",
        "reason": "Suite case qualification is outstanding.",
        "actor": {"id": job["actor_id"], "name": job["actor_name"]},
        "export_sha256": job["export_id"],
        "eval_set_id": version["id"],
        "eval_set_sha256": version["sha256"],
        "qualifications": qualifications,
        "work": work,
        "plan": plan,
    }
    progress.update(stage="Receipt saved", completed=progress["total"])
    _record(job, progress, receipt)


def tick():
    with system_scope() as c:
        for workspace in all_workspaces(c):
            set_scope(c, workspace["id"])
            job = c.execute(
                """SELECT * FROM catalog.eval_readiness_jobs
                   WHERE workspace_id=%s AND state IN ('queued','running') ORDER BY created_at
                   LIMIT 1""",
                (workspace["id"],),
            ).fetchone()
            if not job:
                continue
            # Keep the advisory lock while progress commits through other connections.
            locked = c.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS locked",
                (f"eval-readiness:{job['id']}",),
            ).fetchone()["locked"]
            if locked:
                job = c.execute(
                    "SELECT * FROM catalog.eval_readiness_jobs WHERE id=%s", (job["id"],)
                ).fetchone()
                if job["state"] not in {"queued", "running"}:
                    continue
                try:
                    _advance(job)
                except (ValueError, KeyError, TypeError, GymError) as error:
                    log.warning("Evaluation readiness failed: %s", type(error).__name__)
                    _record(
                        job,
                        {"stage": "Qualification failed"},
                        {
                            "status": "Blocked",
                            "reason": "A qualification check could not run.",
                            "export_sha256": job["export_id"],
                            "eval_set_id": job["eval_set"]["id"],
                            "eval_set_sha256": job["eval_set"]["sha256"],
                            "qualifications": {},
                            "work": [],
                        },
                    )
                return
