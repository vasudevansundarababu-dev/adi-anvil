"""Run a person's confirmed Data Studio preview and retain the outcome."""

from uuid import UUID

from psycopg.types.json import Jsonb

from anvil.rlgym import integrations
from anvil.rlgym.catalog import dataset_proof, datasets, environment_readiness, rule_studio
from anvil.rlgym.common import (
    Actor,
    Ctx,
    GymError,
    all_workspaces,
    audit,
    require,
    set_scope,
    system_scope,
)
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs.content import dataset_reset


def refine(ctx, project, body, key):
    release, kinds = datasets.project_scope(ctx, project)
    reason = body.get("description")
    require(isinstance(reason, str) and 0 < len(reason.strip()) <= 2000,
            "VALIDATION_FAILED", "Describe the missing synthetic cases")
    require(not datasets.PERSONAL_IDENTIFIER.search(reason), "VALIDATION_FAILED",
            "Remove personal identifiers before asking for synthetic data")
    environment, _ = environment_readiness.dataset_environment(ctx, release)
    require(environment, "CONTENT_BLOCKED", "Make a fitted environment ready before requesting data")
    spec = dataset_proof.environment_spec(ctx.c, environment)
    export, approved, _, _ = dataset_proof.rules(ctx, project, spec=spec)
    require(approved, "CONTENT_BLOCKED", "Waits for rule approval")
    return rule_studio._authoring_post(
        "data-request-refinements",
        {
            "workspace": ctx.workspace["slug"], "export_sha256": export, "description": reason.strip(),
            "case_kinds": kinds, "rule_refs": sorted(approved), "limit": datasets.request_limit(),
            "records": [entry["name"] for entry in spec["schema"]["collections"]],
            "tools": [entry["operation_id"] for entry in spec["operations"]],
        },
        jcs_sha256([str(ctx.ws), ctx.actor.id, project, "refine", key]), 70,
    )


def enqueue(ctx, project, request_id):
    datasets.project_scope(ctx, project)
    request = ctx.c.execute(
        """SELECT evidence FROM catalog.inbox_items
           WHERE workspace_id=%s AND project_id=%s AND id=%s AND kind='more_data'""",
        (ctx.ws, project, request_id),
    ).fetchone()
    require(request and request["evidence"].get("export_sha256"), "NOT_FOUND",
            "Create a Data Studio preview before making cases")
    job = ctx.c.execute(
        """INSERT INTO catalog.dataset_request_jobs
           (request_id,workspace_id,project_id,actor_id,actor_name,actor_profile)
           VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING request_id""",
        (request_id, ctx.ws, project, ctx.actor.id, ctx.actor.name, ctx.actor.profile),
    ).fetchone()
    require(job, "CONFLICT", "This preview has already been confirmed")
    audit(ctx.c, ctx.ws, ctx.actor, "dataset.make_cases", request_id, details={"project_id": project})
    return job


RETRY_SECONDS = 30  # a job waiting for Studio waits this long, so other jobs go on meanwhile


def _later(progress):
    """The progress of a job that waits for Studio: picked again only after RETRY_SECONDS (kept in the progress)."""
    from datetime import UTC, datetime, timedelta

    return {**progress, "retry_after": (datetime.now(UTC) + timedelta(seconds=RETRY_SECONDS)).isoformat()}


def _record(job, progress, receipt=None):
    state = "running"
    with system_scope(job["workspace_id"]) as c:
        if receipt is not None:
            c.execute(
                """INSERT INTO catalog.dataset_request_receipts(request_id,workspace_id,receipt,sha256)
                   VALUES (%s,%s,%s,%s)""",
                (job["request_id"], job["workspace_id"], Jsonb(receipt), jcs_sha256(receipt)),
            )
            state = "failed" if receipt.get("refused") else "succeeded"
        c.execute(
            "UPDATE catalog.dataset_request_jobs SET state=%s,progress=%s WHERE request_id=%s",
            (state, Jsonb(progress), job["request_id"]),
        )


def _prove(c, job, actor, evidence):
    project, workspace = job["project_id"], job["workspace_id"]
    ctx = Ctx(c, {"id": workspace}, actor)
    release, kinds = datasets.project_scope(ctx, project)
    require(release == evidence["release_id"] and evidence["case_kind"] in kinds,
            "CONFLICT", "The request no longer matches the released procedure")
    require(evidence["count"] <= datasets.request_limit(), "VALIDATION_FAILED",
            "The request exceeds the current case limit")
    environment, _ = environment_readiness.dataset_environment(ctx, release)
    require(environment and environment["id"] == evidence["environment_id"]
            and environment["image_digest"] == evidence["environment_digest"], "CONFLICT",
            "The qualified environment changed. Preview again.")
    spec = dataset_proof.environment_spec(c, environment)
    export, approved, gaps, scopes = dataset_proof.rules(ctx, project, spec=spec)
    require(export == evidence["export_sha256"], "CONFLICT", "The approved export changed. Preview again.")
    path = f"/v4/publications/{UUID(release)}/case-previews/{UUID(evidence['preview_id'])}"
    _record(job, {"stage": "Making rows", "completed": 0, "total": 4})
    preview = integrations.registry_get(path, params={
        "case_kind": evidence["case_kind"], "count": evidence["count"],
    })
    require(preview["sha256"] == evidence["preview_sha256"] == jcs_sha256(preview["records"])
            and jcs_sha256(preview["cases"]) == preview["cases_sha256"]
            and len(preview["cases"]) == evidence["count"],
            "HASH_MISMATCH", "The checked bank batch differs from the confirmed preview")
    _record(job, {"stage": "Checking rows against the bank", "completed": 1, "total": 4})
    cases = [
        (identity, evidence["case_kind"],
         *dataset_reset(environment, spec, payload, identity, 1, preview["revision"]))
        for identity, payload in preview["cases"].items()
    ]

    def progress(stage, count):
        _record(job, {"stage": f"{stage} ({count}/{len(cases)})",
                      "completed": 3 if stage.startswith("Proving") else 2, "total": 4})

    proofs = dataset_proof.prove_cases(environment, spec, cases, approved, gaps, scopes, progress, ctx=ctx)
    ref, expected = evidence["rule"], evidence["expected"]
    refused = {}
    for proof in proofs:
        failure = proof["failures"]
        if ref and proof["answers"].get(ref, {}).get("answer") != expected:
            failure = {**failure, ref: "The rule answer differs from the requested outcome"}
        if failure or not proof.get("proof_sha256"):
            refused[proof["case_id"]] = failure or {"proof": "No scripted proof"}
    if refused:
        return None, {"refused": refused, "cases": proofs}
    body = {
        "person": {"id": actor.id, "name": actor.name}, "case_kind": evidence["case_kind"],
        "count": evidence["count"], "preview_sha256": preview["sha256"],
        "proof_sha256": {entry["case_id"]: entry["proof_sha256"] for entry in proofs},
    }
    return {"path": path + "/append", "body": body}, {"cases": proofs}


def _situation(c, job, evidence):
    """A situation request: the confirmed body goes to Studio's fact-driven generator, which appends the cases and
    reads each one back. A lost reply is retried with the same key, so Studio returns the same cases."""
    from anvil.rlgym.catalog import situation_cases

    project, workspace = job["project_id"], job["workspace_id"]
    actor = Actor(job["actor_id"], "person", job["actor_name"], job["actor_profile"])
    ctx = Ctx(c, {"id": workspace}, actor)
    release, kinds = datasets.project_scope(ctx, project)
    require(release == evidence["release_id"] and evidence["case_kind"] in kinds,
            "CONFLICT", "The request no longer matches the released procedure")
    require(datasets.project_pin(ctx, project)["export_sha256"] == evidence["export_sha256"], "CONFLICT",
            "The approved export changed. Preview again.")
    _record(job, {"stage": "Studio is making the cases", "completed": 1, "total": 2})
    try:
        added = situation_cases.append(release, evidence, actor,
                                       jcs_sha256([str(workspace), job["request_id"], "situation-cases"]))
    except GymError as error:
        if error.code == "REGISTRY_UNAVAILABLE" or (error.details or {}).get("studio_code") == "PLATFORM_UNAVAILABLE":
            _record(job, _later({"stage": "Waiting for Studio to confirm the cases", "completed": 1, "total": 2}))
            return
        _record(job, {"stage": "Cases refused", "completed": 2, "total": 2},
                {"refused": {"request": error.message}})
        return
    receipt = {"cases": added.get("cases") or [],
               "added": {"case_ids": added["case_ids"], "revision": added["revision"]}}
    _record(job, {"stage": "Cases added", "completed": 2, "total": 2}, receipt)


def _advance(c, job):
    evidence = c.execute(
        "SELECT evidence FROM catalog.inbox_items WHERE workspace_id=%s AND id=%s",
        (job["workspace_id"], job["request_id"]),
    ).fetchone()["evidence"]
    if evidence.get("situation_request"):
        _situation(c, job, evidence)
        return
    previous = job["progress"]
    append = previous.get("append")
    if append:
        receipt = {"cases": previous["cases"]}
    else:
        actor = Actor(job["actor_id"], "person", job["actor_name"], job["actor_profile"])
        append, receipt = _prove(c, job, actor, evidence)
        if not append:
            _record(job, {"stage": "Cases refused", "completed": 4, "total": 4}, receipt)
            return
        previous = {"stage": "Appending proven cases", "completed": 3, "total": 4,
                    "append": append, "cases": receipt["cases"]}
        # Store the exact body before the peer call. A lost reply or worker restart
        # replays the same proof and the same bank idempotency key.
        _record(job, previous)
    try:
        added = integrations.registry_post(append["path"], append["body"], headers={
            "Idempotency-Key": jcs_sha256([str(job["workspace_id"]), job["request_id"]]),
        })
    except GymError as error:
        if error.code == "REGISTRY_UNAVAILABLE" or (error.details or {}).get("studio_code") == "PLATFORM_UNAVAILABLE":
            _record(job, _later({**previous, "stage": "Waiting for Studio to confirm the append"}))
            return
        raise
    _record(job, {"stage": "Cases added", "completed": 4, "total": 4}, {**receipt, "added": added})


def tick():
    with system_scope() as c:
        for workspace in all_workspaces(c):
            set_scope(c, workspace["id"])
            job = c.execute(
                """SELECT * FROM catalog.dataset_request_jobs
                   WHERE workspace_id=%s AND state IN ('queued','running')
                     AND coalesce((progress->>'retry_after')::timestamptz, '-infinity') <= now()
                   ORDER BY created_at LIMIT 1""",
                (workspace["id"],),
            ).fetchone()
            if not job:
                continue
            # Progress uses another transaction so it is visible during tool replay.
            # A transaction advisory lock guards the job without locking its row.
            locked = c.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS ok",
                               (f"dataset-request:{job['request_id']}",)).fetchone()
            if not locked["ok"]:
                continue
            job = c.execute(
                """SELECT * FROM catalog.dataset_request_jobs WHERE request_id=%s
                   AND state IN ('queued','running')""",
                (job["request_id"],),
            ).fetchone()
            if not job:
                continue
            try:
                _advance(c, job)
            except (GymError, OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
                reason = error.message if isinstance(error, GymError) else "Case generation could not finish"
                _record(job, {"stage": "Cases refused", "completed": 4, "total": 4},
                        {"refused": {"request": reason}})
            return
