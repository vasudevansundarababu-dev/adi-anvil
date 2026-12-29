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
    from anvil.rlgym.zen_grading import readiness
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
    if readiness.applies(ctx.c, ctx.ws, project):
        state = zen._state(ctx.c, ctx.ws, project)
        require(state and "plan" in state["approvals"], "CONFLICT", "Approve the project's eval plan.")
        export = datasets.project_pin(ctx, project)["export_sha256"]
        approved = zen.plan_keys(state["plan"]["plan"])
    else:
        export, approved, _, _ = dataset_proof.rules(ctx, project, spec=spec, environment=environment)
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
    evidence = request["evidence"]
    if "studio_design" in evidence:
        require(evidence["requested_by_id"] == ctx.actor.id, "FORBIDDEN", "Confirm your own data request")
        refusal = evidence["decision_preview"]["reason"]
        require(not refusal, "CONFLICT", refusal or "The request exceeds the constant-answer limit")
    elif "snapshot_situation" in evidence:
        require(evidence["requested_by_id"] == ctx.actor.id, "FORBIDDEN", "Confirm your own data request")
    elif "situation_request" in evidence:
        datasets.require_legacy_situation_bank(ctx, project)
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
    export, approved, gaps, scopes = dataset_proof.rules(ctx, project, spec=spec, environment=environment)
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
    datasets.require_legacy_situation_bank(ctx, project)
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
    if evidence.get("snapshot_situation"):
        _append_snapshot_situation(c, job, evidence)
        return
    if evidence.get("studio_design"):
        _append_snapshot(c, job, evidence)
        return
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


def _append_snapshot(c, job, evidence):
    from fastapi.encoders import jsonable_encoder

    from anvil.rlgym.catalog import bank_snapshot, eval_readiness, request_versions
    from anvil.rlgym.suites import dataset_safety
    from anvil.rlgym.zen_grading import answers, whole_case
    from anvil.rlgym.zen_grading import service as grading

    actor = Actor(job["actor_id"], "person", job["actor_name"], job["actor_profile"])
    ctx = Ctx(c, {"id": job["workspace_id"]}, actor)
    project = job["project_id"]
    release, kinds = datasets.project_scope(ctx, project)
    require(actor.id == evidence["requested_by_id"] and not evidence["decision_preview"]["blocked"],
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
    require(str(state["plan"]["id"]) == evidence["plan_id"] and str(state["fact_map"]["id"]) == evidence["fact_map_id"]
            and grading.constant_answer_limit()[1] == evidence["decision_preview"]["limit"],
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
                headers={"Idempotency-Key": jcs_sha256([str(ctx.ws), job["request_id"], "bank-append"])}, timeout=180,
            )
        except GymError as error:
            if error.code != "REGISTRY_UNAVAILABLE" and (error.details or {}).get("studio_code") != "PLATFORM_UNAVAILABLE":
                raise
            _record(job, _later({"stage": "Waiting for Studio to confirm the append", "completed": 0, "total": 3}))
            return
        _record(job, {"stage": "Checking the recorded cases", "added": added, "completed": 1, "total": 3})
    receipt = {"added": added, "cases": []}
    def progress(update):
        _record(job, {"stage": update["stage"], "added": added, "completed": 1, "total": 3})

    try:
        document = request_versions.dataset_document(ctx, project, evidence, added)
        with c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"dataset:{ctx.ws}:{project}",))
            dataset_safety.lock(ctx, project)
            c.execute("SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
                      (ctx.ws, project))
            if evidence.get("library_request"):
                row = request_versions.save_dataset(ctx, project, document)
                receipt.update(dataset=jsonable_encoder(row), cases=[
                    {"case_id": case_id, "answers": {}, "failures": {}} for case_id in added["case_ids"]
                ])
                _save_outcome(c, job, {"stage": "Dataset saved. Make it ready to create a suite.",
                                      "completed": 3, "total": 3}, receipt)
                return
            next_version = c.execute(
                """SELECT coalesce(max(version),0)+1 AS version FROM catalog.dataset_versions
                   WHERE workspace_id=%s AND project_id=%s""", (ctx.ws, project),
            ).fetchone()["version"]
            data = {"version": next_version, "document": document, "sha256": jcs_sha256(document)}
            version, check, bank_cases = eval_readiness.check_confirmed_request(ctx, project, data, progress)
            proof = check.get("dataset_readiness") or check.get("case_checks") or {}
            new_ids = set(added["case_ids"])
            proven = [row for row in (proof.get("receipt") or {}).get("cases", []) if row["case_id"] in new_ids]
            receipt["cases"] = [
                {"case_id": row["case_id"], "proof_sha256": row.get("proof_sha256"),
                 "answers": {}, "failures": row.get("failures") or {}}
                for row in proven
            ]
            reason = next((item["gap"] for item in check.get("work", []) if item.get("gap")), check["reason"])
            require(check["status"] == "Ready", "CONFLICT", reason)
            require({row["case_id"] for row in receipt["cases"]} == new_ids
                    and all(row.get("proof_sha256") and not row.get("failures") for row in receipt["cases"]),
                    "CONFLICT", "Some of the added cases have no solvability proof.")
            labels = bank_snapshot.verify(document["bank"], grading=True)
            answer_batch = (
                whole_case.read(ctx, project, document) if datasets.snapshot_pin(document["bank"])
                else answers.CaseBatch(bank_cases)
            )
            checked = grading.check_case_mix(ctx, project, answer_batch, grading.zen_runner(), labels_document=labels)
            constant = checked[1]["constant_answer"]
            require(not constant["blocked"], "CONFLICT", constant["reason"] or "The resulting mix exceeds the limit")
            receipt.update(request_versions.write(ctx, project, document, (version, check), checked,
                                                   evidence["suite_version_id"], answer_batch=answer_batch))
            _save_outcome(c, job, {"stage": "Suite version saved", "completed": 3, "total": 3}, receipt)
    except GymError as error:
        _record(job, {"stage": "Suite version refused", "completed": 3, "total": 3},
                {**receipt, "refused": {"request": error.message}})


def _append_snapshot_situation(c, job, evidence):
    from fastapi.encoders import jsonable_encoder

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
        require(bank.get("model_ref") == "synthetic-bank@1" and bank.get("release_id") == release
                and datasets.snapshot_pin(bank), "CONFLICT", "The project no longer uses the confirmed snapshot bank.")
        _record(job, {"stage": "Studio is making the cases", "completed": 0, "total": 2})
        try:
            added = integrations.registry_post(
                f"/v4/publications/{release}/bank-data-requests",
                {**design, "request_id": evidence["preview_id"], "case_kind": evidence["case_kind"],
                 "person": {"id": actor.id, "name": actor.name, "role": actor.profile}},
                headers={"Idempotency-Key": jcs_sha256([str(ctx.ws), job["request_id"], "bank-append"])}, timeout=180,
            )
        except GymError as error:
            if error.code != "REGISTRY_UNAVAILABLE" and (error.details or {}).get("studio_code") != "PLATFORM_UNAVAILABLE":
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
                      {"added": added, "dataset": jsonable_encoder(row), "cases": []})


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
