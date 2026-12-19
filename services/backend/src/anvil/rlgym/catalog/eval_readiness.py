"""Qualification of a fixed project export and eval set initiated by an Admin."""

import logging
from uuid import UUID

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import custom_code, standard_evaluators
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
from anvil.rlgym.catalog import setup_clause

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


def status(ctx, project_id, dataset_id=None):
    pin = _project(ctx, project_id)
    job = ctx.c.execute(
        """SELECT j.id,j.actor_name,j.state,j.progress,j.created_at,j.eval_set->>'id' AS eval_set_id,
                  r.receipt,r.sha256,j.dataset_version_id
           FROM catalog.eval_readiness_jobs j LEFT JOIN catalog.eval_readiness_receipts r ON r.job_id=j.id
           WHERE j.workspace_id=%s AND j.project_id=%s AND j.export_id=%s
             AND (%s::uuid IS NULL OR j.dataset_version_id=%s)
           ORDER BY j.created_at DESC,j.id DESC LIMIT 1""",
        (ctx.ws, project_id, pin["export_sha256"], dataset_id, dataset_id),
    ).fetchone()
    if job and job["state"] in {"queued", "running"}:
        return {"version": None, "job": job}
    version = _eval_set(pin)
    if version and job and version["id"] == job["eval_set_id"]:
        receipt = job.get("receipt") or {}
        if receipt.get("mapping") and job["sha256"] == jcs_sha256(receipt):
            version = {**version, "mapping": receipt["mapping"]}
    return {
        "version": version,
        "job": job if version and job and version["id"] == job["eval_set_id"] else None,
    }


def enqueue(ctx, project_id, dataset_id=None, *, latest=True):
    pin = _project(ctx, project_id)
    version = _eval_set(pin)
    require(version, "CONFLICT", "Save Eval Fit in Studio before making evals ready")
    selected = ctx.c.execute(
        """SELECT id FROM catalog.dataset_versions WHERE workspace_id=%s AND project_id=%s
           AND (%s::uuid IS NULL OR id=%s) ORDER BY version DESC LIMIT 1""",
        (ctx.ws, project_id, dataset_id, dataset_id),
    ).fetchone() if dataset_id or latest else None
    require(not dataset_id or selected, "NOT_FOUND", "This dataset version is unavailable")
    job = ctx.c.execute(
        """INSERT INTO catalog.eval_readiness_jobs
           (workspace_id,project_id,actor_id,actor_name,export_id,eval_set,dataset_version_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (workspace_id,project_id) WHERE state IN ('queued','running') DO NOTHING RETURNING id""",
        (ctx.ws, project_id, ctx.actor.id, ctx.actor.name, pin["export_sha256"], Jsonb(version),
         selected["id"] if selected else None),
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
        text = setup_clause.clause_text(value)
        if text is None:
            item.update(
                status="Blocked",
                gap="The confirmed Setup section could not be identified uniquely.",
            )
            continue
        if not text.strip():
            item.update(status="Blocked", gap="The confirmed Setup section has no rule text.")
            continue
        item["source"] = {
            "setup_field": need["id"],
            "document": value["document"]["name"],
            "section": section if len(section) <= 120 else None,
            "text_sha256": jcs_sha256(text),
        }
        if include_text:
            item["source"]["text"] = text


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


def _check_dataset(job, progress, work, judgment_refs, compiled=None, mapping=None):
    from anvil.rlgym.catalog import dataset_proof, environment_readiness
    from anvil.rlgym.common import Actor, Ctx

    selected = job.get("dataset_version_id")
    if not selected:
        return None, work
    project, workspace = job["project_id"], job["workspace_id"]
    with system_scope(workspace) as c:
        ctx = Ctx(c, {"id": workspace}, Actor(job["actor_id"], "person", job["actor_name"], "admin"))
        pin = _project(ctx, project)
        require(pin["export_sha256"] == job["export_id"], "CONFLICT", "The approved export changed")
        data = c.execute(
            """SELECT * FROM catalog.dataset_versions
               WHERE workspace_id=%s AND project_id=%s AND id=%s""",
            (workspace, project, selected),
        ).fetchone()
        require(data, "NOT_FOUND", "The pinned dataset was not found")
        release = pin["template"]["release_id"]
        require(data["document"]["bank"]["release_id"] == release, "HASH_MISMATCH",
                "The dataset does not use the approved release")
        environment, _ = environment_readiness.dataset_environment(ctx, release)
        if not environment:
            return None, work + [{"name": "Environment", "gap": "Make a fitted environment ready"}]

        def report(stage, count):
            _record(job, {**progress, "stage": f"{stage} ({count}/{len(data['document']['cases'])})"})

        proof, issues = dataset_proof.dataset(ctx, project, data, environment, report,
                                              judgment_refs=judgment_refs, compiled=compiled, mapping=mapping)
    checked = {item["reference"] for item in issues}
    checked.update(ref for case in proof["receipt"]["cases"] for ref in case["answers"])
    remaining = [
        row for row in work
        if row.get("evaluator_id") != 1 or row.get("reference") not in checked
    ]
    return proof, remaining + issues


def _advance(job):
    from anvil.rlgym.catalog import rule_studio
    from anvil.rlgym.judge import readiness as judge

    version = job["eval_set"]
    compiled, entries = _snapshot(job)
    with system_scope(job["workspace_id"]) as c:
        sources = rule_studio._source_rows(compiled["template"], entries)
        judgment = judge.approved_points(c, job["workspace_id"], job["project_id"], job["export_id"], sources)
        judgment_refs = {ref for points in judgment.values() for ref in judge.rule_refs(points)}
        fixed_refs = {
            row["reference"] for row in sources
            if row["reference"] in judgment_refs and row.get("source") and rule_studio.latest_approval(
                c, job["workspace_id"], row["source"]["text_sha256"], job["project_id"], job["export_id"],
                converted=True,
            )
        }
    mapping = judge.map_judgment(version["mapping"], judgment, fixed_refs) if judgment else version["mapping"]
    checks, work = assess_mapping(
        mapping, {row["sha256"]: row for row in version_registry()}
    )
    progress = {"completed": 0, "total": len(checks) + 3, "stage": "Loading pinned evaluators"}
    _record(job, progress)
    resolve_rules(work, compiled["template"]["setup_needs"], entries)
    # The bank library's judged rule parts go through the same SME calibration as the eval set's judge points.
    from anvil.rlgym.zen_grading import service as zen_grading

    with system_scope(job["workspace_id"]) as c:
        for item in zen_grading.judged_items(c, job["workspace_id"], job["project_id"]):
            same = next((w for w in work if w.get("evaluator_id") == judge.WORDING and w.get("step") == item["step"]
                         and w.get("judge_points")), None)
            if same:
                same["judge_points"] = same["judge_points"] + [p for p in item["judge_points"]
                                                               if p["id"] not in {q["id"] for q in same["judge_points"]}]
            else:
                work.append(item)
    judge.prepare(job, work, compiled, entries, check_only=bool(job.get("dataset_version_id")))
    if judgment:
        by_step = {row["step"]: row for row in work if row.get("judge_points")}
        mapping = [by_step[row["step"]] if row.get("judge_points") else row for row in mapping]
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
    with system_scope(job["workspace_id"]) as c:
        confirmations = standard_evaluators.confirmations(c, job["workspace_id"])
    for digest, row in checks.items():
        progress["stage"] = f"Checking {row['card']['name']}"
        _record(job, progress)
        qualifications[digest] = qualify(row, confirmations.get(digest))
        progress["completed"] += 1
    for item in mapping:
        check = qualifications.get(item["evaluator_sha256"])
        if check and (not check["passed"] or not check["examples_confirmed"]):
            reason = (
                "A qualification fixture failed."
                if not check["passed"]
                else "The evaluator examples need confirmation."
            )
            work.append({**item, "status": "Blocked", "gap": reason})
    custom_code.resolve(job["workspace_id"], version["revision_id"], work, qualifications)
    proof, work = _check_dataset(job, progress, work, judgment_refs - fixed_refs, compiled, mapping)
    dataset_ready = bool(proof and all(
        case.get("proof_sha256") for case in proof["receipt"]["cases"]
    ))
    # Deterministic grading from the bank's library: an unapproved sort, a failed rule table or a fact the rules
    # need with no source in the project's fact map blocks Make evals ready, with the reason.
    with system_scope(job["workspace_id"]) as c:  # judge calibration is in the work list already (prepare)
        work += zen_grading.blockers(c, job["workspace_id"], job["project_id"], with_judge=False) or []
    work = [row for row in work if row.get("status") != "Ready"]
    ready = dataset_ready and not work
    receipt = {
        "status": "Ready" if ready else "Blocked",
        "reason": ("Evaluators and dataset cases passed their checks." if ready
                   else "Resolve the outstanding evaluation and case checks."),
        "actor": {"id": job["actor_id"], "name": job["actor_name"]},
        "export_sha256": job["export_id"],
        "eval_set_id": version["id"],
        "eval_set_sha256": version["sha256"],
        **({"mapping": mapping} if judgment else {}),
        "qualifications": qualifications,
        "work": work,
        "plan": plan,
        "dataset_readiness": proof if dataset_ready else None,
        "case_checks": proof if not dataset_ready else None,
    }
    progress.update(stage="Receipt saved", completed=progress["total"])
    _record(job, progress, receipt)


def tick(*, dataset_only=False):
    with system_scope() as c:
        for workspace in all_workspaces(c):
            set_scope(c, workspace["id"])
            job = c.execute(
                """SELECT * FROM catalog.eval_readiness_jobs
                   WHERE workspace_id=%s AND state IN ('queued','running')
                     AND (NOT %s OR dataset_version_id IS NOT NULL)
                   ORDER BY created_at
                   LIMIT 1""",
                (workspace["id"], dataset_only),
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
                except (ValueError, KeyError, TypeError, GymError, OSError, RuntimeError) as error:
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
