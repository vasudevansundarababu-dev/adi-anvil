"""Run a person's confirmed Data Studio preview and retain the outcome."""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from fastapi.encoders import jsonable_encoder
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
    from anvil.rlgym.zen_grading import service as zen

    release, kinds = datasets.project_scope(ctx, project)
    reason = body.get("description")
    require(isinstance(reason, str) and 0 < len(reason.strip()) <= 2000,
            "VALIDATION_FAILED", "Describe the missing synthetic cases")
    require(not datasets.PERSONAL_IDENTIFIER.search(reason), "VALIDATION_FAILED",
            "Remove personal identifiers before asking for synthetic data")
    environment, _ = environment_readiness.dataset_environment(ctx, release)
    require(environment, "CONTENT_BLOCKED", "Make a fitted environment ready before requesting data")
    spec = dataset_proof.environment_spec(ctx.c, environment)
    export, config = dataset_proof.rules(ctx, project)
    approved = zen.plan_keys(config["plan"]["plan"])
    require(approved, "CONTENT_BLOCKED", "The approved export assigns no rules.")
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
    evidence = request["evidence"]
    require("situation_request" not in evidence, "ARCHIVED_SCHEMA", "This request was made before this version.")
    if "studio_design" in evidence:
        require(evidence["requested_by_id"] == ctx.actor.id, "FORBIDDEN", "Confirm your own data request")
    elif "snapshot_situation" in evidence:
        require(evidence["requested_by_id"] == ctx.actor.id, "FORBIDDEN", "Confirm your own data request")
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
STUDIO_IN_PROGRESS = "IDEMPOTENCY_IN_PROGRESS"


def _waiting_for_studio(error):
    return error.code == "REGISTRY_UNAVAILABLE" or (error.details or {}).get("studio_code") in {
        "PLATFORM_UNAVAILABLE", STUDIO_IN_PROGRESS,
    }


def _bank_append_key(workspace, request_id):
    return jcs_sha256([str(workspace), request_id, "bank-append"])


def _later(progress):
    """The progress of a job that waits for Studio: picked again only after RETRY_SECONDS (kept in the progress)."""
    from datetime import UTC, datetime, timedelta

    return {**progress, "retry_after": (datetime.now(UTC) + timedelta(seconds=RETRY_SECONDS)).isoformat()}


def _save_outcome(c, job, progress, receipt):
    c.execute(
        """INSERT INTO catalog.dataset_request_receipts(request_id,workspace_id,receipt,sha256)
           VALUES (%s,%s,%s,%s)""",
        (job["request_id"], job["workspace_id"], Jsonb(receipt), jcs_sha256(receipt)),
    )
    c.execute(
        "UPDATE catalog.dataset_request_jobs SET state=%s,progress=%s WHERE request_id=%s",
        ("failed" if receipt.get("refused") else "succeeded", Jsonb(progress), job["request_id"]),
    )


def _record(job, progress, receipt=None):
    state = "running"
    with system_scope(job["workspace_id"]) as c:
        if receipt is not None:
            _save_outcome(c, job, progress, receipt)
            return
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
    c.execute("SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR SHARE",
              (workspace, project))
    export, config = dataset_proof.rules(ctx, project)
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

    proofs, private = dataset_proof.prove_library_cases(
        environment, spec, cases, config, progress,
        requested_rule=evidence.get("rule"), expected=evidence.get("expected"),
        source_records={case_id: row["records"] for case_id, row in preview["cases"].items()},
    )
    refused = {proof["case_id"]: proof["failures"] or {"proof": "No solvability proof"}
               for proof in proofs if proof["failures"] or not proof.get("proof_sha256")}
    if refused:
        return None, {"refused": refused, "cases": proofs}
    body = {
        "person": {"id": actor.id, "name": actor.name}, "case_kind": evidence["case_kind"],
        "count": evidence["count"], "preview_sha256": preview["sha256"],
        "proof_sha256": {entry["case_id"]: entry["proof_sha256"] for entry in proofs},
    }
    return {"path": path + "/append", "body": body}, {"cases": proofs, "_library_answers": private}


def _advance(c, job):
    evidence = c.execute(
        "SELECT evidence FROM catalog.inbox_items WHERE workspace_id=%s AND id=%s",
        (job["workspace_id"], job["request_id"]),
    ).fetchone()["evidence"]
    if evidence.get("snapshot_situation"):
        _append_snapshot_situation(c, job, evidence)
        return
    if evidence.get("studio_design"):
        _append_snapshot(c, job, evidence)
        return
    if evidence.get("situation_request"):
        _record(job, {"stage": "Request archived"}, {"refused": {"request": "This request was made before this version."}})
        return
    previous = job["progress"]
    append = previous.get("append")
    if append:
        receipt = {"cases": previous["cases"], "_library_answers": previous.get("_library_answers", {})}
    else:
        actor = Actor(job["actor_id"], "person", job["actor_name"], job["actor_profile"])
        append, receipt = _prove(c, job, actor, evidence)
        if not append:
            _record(job, {"stage": "Cases refused", "completed": 4, "total": 4}, receipt)
            return
        previous = {"stage": "Appending proven cases", "completed": 3, "total": 4,
                    "append": append, **receipt}
        # Store the exact body before the peer call. A lost reply or worker restart
        # replays the same proof and the same bank idempotency key.
        _record(job, previous)
    try:
        added = integrations.registry_post(append["path"], append["body"], headers={
            "Idempotency-Key": jcs_sha256([str(job["workspace_id"]), job["request_id"]]),
        })
    except GymError as error:
        if _waiting_for_studio(error):
            _record(job, _later({**previous, "stage": "Waiting for Studio to confirm the append"}))
            return
        raise
    _record(job, {"stage": "Cases added", "completed": 4, "total": 4}, {**receipt, "added": added})


def _readback(added, document, kind):
    recorded = {case["case_id"]: case["case_kind"] for case in document["cases"]}
    require(all(recorded.get(case_id) == kind for case_id in added["case_ids"]),
            "HASH_MISMATCH", "The recorded dataset is missing cases of the requested kind")
    return [{"case_id": case_id, "read_back": True} for case_id in added["case_ids"]]


def reconcile_completed_append(ctx, project, request_id, added):
    """Repair a failed append using Studio's completed receipt and verified snapshot.

    The operator supplies the original completed response. No Studio request is made.
    """
    from anvil.rlgym.catalog import bank_snapshot

    c = ctx.c
    locked = c.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS ok",
                       (f"dataset-request:{request_id}",)).fetchone()
    require(locked["ok"], "CONFLICT", "The request is being processed")
    row = c.execute(
        """SELECT i.evidence,j.state,j.progress,r.receipt,r.sha256 FROM catalog.dataset_request_jobs j
           JOIN catalog.inbox_items i ON i.id=j.request_id AND i.workspace_id=j.workspace_id
           JOIN catalog.dataset_request_receipts r ON r.request_id=j.request_id AND r.workspace_id=j.workspace_id
           WHERE j.workspace_id=%s AND j.project_id=%s AND j.request_id=%s FOR UPDATE OF j""",
        (ctx.ws, project, request_id),
    ).fetchone()
    require(row and jcs_sha256(row["receipt"]) == row["sha256"], "HASH_MISMATCH",
            "The previous request receipt could not be verified")
    repair = row["progress"].get("reconciliation")
    if row["state"] == "succeeded" and repair:
        require(jcs_sha256(repair["receipt"]) == repair["sha256"] and repair["receipt"]["added"] == added,
                "HASH_MISMATCH", "The reconciliation does not match this Studio receipt")
        return repair["receipt"]
    refusal = row["receipt"].get("refused") or {}
    require(row["state"] == "failed" and refusal.get("request") and not row["receipt"].get("dataset"),
            "CONFLICT", "The request did not record an unsuccessful append")
    evidence = row["evidence"]
    # Check the exact immutable append as well as the already-admitted dataset.
    bank = {**added, "release_id": evidence["release_id"]}
    require(added["revision"] == evidence["bank_revision"] + 1 and
            len(set(added["case_ids"])) == len(added["case_ids"]) == evidence["count"],
            "HASH_MISMATCH", "Studio's receipt does not match the confirmed request")
    with TemporaryDirectory(prefix="rlgym-request-") as path:
        manifest = bank_snapshot.stage_restore(bank, Path(path))
    require(manifest.get("append") == {"idempotency_key": _bank_append_key(ctx.ws, request_id),
                                      "case_ids": sorted(added["case_ids"])},
            "HASH_MISMATCH", "The snapshot does not identify the confirmed append")
    dataset = c.execute(
        """SELECT id,version,sha256,document FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s ORDER BY version DESC LIMIT 1""",
        (ctx.ws, project),
    ).fetchone()
    require(dataset and jcs_sha256(dataset["document"]) == dataset["sha256"], "HASH_MISMATCH",
            "The saved dataset could not be verified")
    document = dataset["document"]
    require(document["bank"]["release_id"] == evidence["release_id"]
            and document["bank"]["revision"] >= added["revision"], "HASH_MISMATCH",
            "The dataset does not use the completed request's snapshot lineage")
    cases = _readback(added, document, evidence["case_kind"])
    receipt = {"added": added, "dataset": jsonable_encoder({k: dataset[k] for k in ("id", "version", "sha256")}),
               "cases": cases}
    progress = {"stage": "Cases added and read back", "completed": 3, "total": 3,
                "reconciliation": {"receipt": receipt, "sha256": jcs_sha256(receipt)}}
    c.execute("""UPDATE catalog.dataset_request_jobs SET state='succeeded',progress=%s
                 WHERE workspace_id=%s AND project_id=%s AND request_id=%s""",
              (Jsonb(progress), ctx.ws, project, request_id))
    audit(c, ctx.ws, ctx.actor, "dataset.request_reconciled", request_id, reason=refusal["request"],
          details={"project_id": project, "bank_revision": added["revision"], "case_count": len(cases)})
    return receipt


def _append_snapshot(c, job, evidence):
    from anvil.rlgym.catalog import request_versions
    from anvil.rlgym.suites import dataset_safety
    from anvil.rlgym.zen_grading import service as grading

    actor = Actor(job["actor_id"], "person", job["actor_name"], job["actor_profile"])
    ctx = Ctx(c, {"id": job["workspace_id"]}, actor)
    project = job["project_id"]
    release, kinds = datasets.project_scope(ctx, project)
    require(actor.id == evidence["requested_by_id"],
            "FORBIDDEN", "This preview cannot make cases")
    require(release == evidence["release_id"] and evidence["case_kind"] in kinds
            and datasets.project_pin(ctx, project)["export_sha256"] == evidence["export_sha256"],
            "CONFLICT", "The approved export changed. Preview again.")
    environment, _ = environment_readiness.dataset_environment(ctx, release)
    require(environment and environment["id"] == evidence["environment_id"]
            and environment["image_digest"] == evidence["environment_digest"], "CONFLICT",
            "The qualified environment changed. Preview again.")
    require(evidence["count"] <= datasets.request_limit(), "VALIDATION_FAILED", "The request exceeds the case limit")
    state = grading._ready_state(ctx, project)
    require(str(state["plan"]["id"]) == evidence["plan_id"] and str(state["fact_map"]["id"]) == evidence["fact_map_id"],
            "CONFLICT", "The evaluation plan changed. Preview again.")

    added = job["progress"].get("added")
    if not added:
        _record(job, {"stage": "Studio is making the cases", "completed": 0, "total": 3})
        try:
            added = integrations.registry_post(
                f"/v4/publications/{release}/bank-data-requests",
                {
                    "request_id": evidence["preview_id"], "case_kind": evidence["case_kind"],
                    "bank_revision": evidence["bank_revision"], "case_design": evidence["studio_design"],
                    "snapshot_manifest_sha256": evidence["snapshot_manifest_sha256"],
                    "person": {"id": actor.id, "name": actor.name, "role": actor.profile},
                },
                headers={"Idempotency-Key": _bank_append_key(ctx.ws, job["request_id"])}, timeout=180,
            )
        except GymError as error:
            if not _waiting_for_studio(error):
                raise
            _record(job, _later({"stage": "Waiting for Studio to confirm the append", "completed": 0, "total": 3}))
            return
        _record(job, {"stage": "Checking the recorded cases", "added": added, "completed": 1, "total": 3})
    receipt = {"added": added, "cases": []}
    try:
        with c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"dataset:{ctx.ws}:{project}",))
            dataset_safety.lock(ctx, project)
            c.execute("SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
                      (ctx.ws, project))
            document = request_versions.dataset_document(ctx, project, evidence, added)
            row = request_versions.save_dataset(ctx, project, document)
            receipt.update(dataset=jsonable_encoder(row), cases=_readback(added, document, evidence["case_kind"]))
            _save_outcome(c, job, {"stage": "Dataset saved. Make it ready to create a suite.",
                                  "completed": 3, "total": 3}, receipt)
    except GymError as error:
        _record(job, {"stage": "Dataset version refused", "completed": 3, "total": 3},
                {**receipt, "refused": {"request": error.message}})


def _append_snapshot_situation(c, job, evidence):
    from anvil.rlgym.catalog import request_versions

    actor = Actor(job["actor_id"], "person", job["actor_name"], job["actor_profile"])
    ctx = Ctx(c, {"id": job["workspace_id"]}, actor)
    project = job["project_id"]
    release, kinds = datasets.project_scope(ctx, project)
    design = evidence["snapshot_situation"]
    require(actor.id == evidence["requested_by_id"], "FORBIDDEN", "Confirm your own data request")
    require(release == evidence["release_id"] and evidence["case_kind"] in kinds
            and datasets.project_pin(ctx, project)["export_sha256"] == evidence["export_sha256"],
            "CONFLICT", "The approved export changed. Preview again.")
    require(jcs_sha256(design) == evidence["preview_sha256"], "HASH_MISMATCH",
            "The situation differs from the confirmed preview")
    environment, _ = environment_readiness.dataset_environment(ctx, release)
    require(environment and environment["id"] == evidence["environment_id"]
            and environment["image_digest"] == evidence["environment_digest"], "CONFLICT",
            "The qualified environment changed. Preview again.")
    require(evidence["count"] <= datasets.request_limit(), "VALIDATION_FAILED", "The request exceeds the case limit")
    added = job["progress"].get("added")
    if not added:
        bank = datasets.latest_bank(ctx, project)
        require(bank.get("release_id") == release and datasets.snapshot_pin(bank),
                "CONFLICT", "The project no longer uses the confirmed snapshot bank.")
        _record(job, {"stage": "Studio is making the cases", "completed": 0, "total": 2})
        try:
            added = integrations.registry_post(
                f"/v4/publications/{release}/bank-data-requests",
                {**design, "request_id": evidence["preview_id"], "case_kind": evidence["case_kind"],
                 "person": {"id": actor.id, "name": actor.name, "role": actor.profile}},
                headers={"Idempotency-Key": _bank_append_key(ctx.ws, job["request_id"])}, timeout=180,
            )
        except GymError as error:
            if not _waiting_for_studio(error):
                raise
            _record(job, _later({"stage": "Waiting for Studio to confirm the append", "completed": 0, "total": 2}))
            return
        _record(job, {"stage": "Saving the dataset", "added": added, "completed": 1, "total": 2})
    with c.transaction():
        c.execute("SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
                  (ctx.ws, project))
        source = c.execute(
            """SELECT document,sha256 FROM catalog.dataset_versions
               WHERE workspace_id=%s AND project_id=%s ORDER BY version DESC LIMIT 1""", (ctx.ws, project),
        ).fetchone()
        require(source and jcs_sha256(source["document"]) == source["sha256"], "HASH_MISMATCH",
                "The latest dataset could not be verified.")
        document = request_versions.situation_dataset_document(ctx, project, evidence, added, source["document"])
        row = request_versions.save_dataset(ctx, project, document)
        _save_outcome(c, job, {"stage": "Dataset saved. Make it ready to create a suite.", "completed": 2, "total": 2},
                      {"added": added, "dataset": jsonable_encoder(row),
                       "cases": _readback(added, document, evidence["case_kind"])})
    _send_next_part(c, ctx, job, evidence)


def _send_next_part(c, ctx, job, evidence):
    """A Data Studio request of several situations: once this part is in the bank, the next is recorded and sent
    under the same person, on the bank revision this part left (Studio takes one situation per bank revision)."""
    from anvil.rlgym.catalog import data_sets

    if not (evidence.get("request") or {}).get("remaining"):
        return
    try:
        with c.transaction():
            following = data_sets.next_part(ctx, job["project_id"], evidence)
    except GymError as error:
        following, problem = None, error.message
    else:
        problem = None
    c.execute(
        """UPDATE catalog.dataset_request_jobs SET progress=progress || %s WHERE request_id=%s""",
        (Jsonb({"next_part": following, **({"next_part_refused": problem} if problem else {})}), job["request_id"]),
    )


def tick():
    with system_scope() as c:
        for workspace in all_workspaces(c):
            set_scope(c, workspace["id"])
            job = c.execute(
                """SELECT j.* FROM catalog.dataset_request_jobs j
                   JOIN projects.projects p USING (workspace_id, project_id)
                   WHERE j.workspace_id=%s AND j.state IN ('queued','running') AND p.state<>'archived'
                     AND coalesce((j.progress->>'retry_after')::timestamptz, '-infinity') <= now()
                   ORDER BY j.created_at LIMIT 1""",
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
                """SELECT j.* FROM catalog.dataset_request_jobs j
                   JOIN projects.projects p USING (workspace_id, project_id)
                   WHERE j.request_id=%s AND j.state IN ('queued','running') AND p.state<>'archived'
                   FOR SHARE OF p""",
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
