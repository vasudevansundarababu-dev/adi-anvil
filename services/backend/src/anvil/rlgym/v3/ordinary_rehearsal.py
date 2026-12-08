"""Provider-free scripted execution on an ordinary immutable saved suite."""

import json
import os
import re
from collections import Counter
from functools import lru_cache
from uuid import UUID

from psycopg.types.json import Jsonb

from anvil.rlgym.common import GymError, audit, require
from anvil.rlgym.plugins.contract import jcs_sha256

FIELDS = {
    "dry_run",
    "project_id",
    "activation_id",
    "suite_version_id",
    "suite_sha256",
    "release_sha256",
    "attempts",
    "memory_snapshot",
}


def admission(ctx, body):
    from anvil.rlgym.projects import service as projects
    from anvil.rlgym.v3 import compiled_bundle, governed_run

    try:
        require(
            set(body) == FIELDS
            and body["dry_run"] is True
            and body["memory_snapshot"] == "none"
            and isinstance(body["project_id"], str)
            and bool(body["project_id"])
            and all(
                isinstance(body[key], str) and re.fullmatch(r"[a-f0-9]{64}", body[key])
                for key in ("suite_sha256", "release_sha256")
            )
            and type(body["attempts"]) is int
            and 1 <= body["attempts"] <= 10,
            "VALIDATION_FAILED",
            "Supply the exact project, release, activation, saved suite and attempts",
        )
        try:
            identifier = UUID(body["activation_id"])
            UUID(body["suite_version_id"])
        except (ValueError, TypeError, AttributeError):
            raise GymError(
                "VALIDATION_FAILED", "The suite and activation need valid immutable IDs"
            ) from None
        require(
            os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED", "false") == "false",
            "ADMISSION_REFUSED",
            "Ordinary scripted replay requires live providers disabled",
        )
        project = projects.get_project_row(ctx.c, ctx.ws, body["project_id"])
        require(
            not project["test_only"],
            "ADMISSION_REFUSED",
            "A fixture project cannot issue an ordinary dry-run receipt",
        )
        activation = projects.project_compilation(ctx.c, ctx.ws, project)
        require(
            activation
            and activation["receipt"]["state"] == "active"
            and str(activation["activation_id"]) == str(identifier),
            "HASH_MISMATCH",
            "The requested activation does not match the ordinary project",
        )
        tables = compiled_bundle.review_tables(activation)
        source = project["config"].get("authoring_export") or {}
        require(
            source.get("template", {}).get("bundle_sha256") == activation["bundle_sha256"]
            and source.get("release_sha256", body["release_sha256"]) == body["release_sha256"]
            and not any(
                governed_run.proposed_model(doc) or governed_run.fixture_approved(doc)
                for doc in (project["config"], activation["receipt"], tables, source)
            ),
            "ADMISSION_REFUSED",
            "The request has no matching ordinary project and qualified release",
        )
        frozen = governed_run.release_inputs(
            ctx, project, body, activation, tables, source, provider_free=True
        )
    except GymError as exc:
        return {
            "passed": False,
            "items": [
                {
                    "key": "ordinary_dry_run",
                    "ok": False,
                    "label": "Provider-free saved suite",
                    "detail": exc.message,
                }
            ],
        }
    return {
        "passed": True,
        "items": [
            {
                "key": "ordinary_dry_run",
                "ok": True,
                "label": "Provider-free saved suite",
                "detail": activation["bundle_sha256"],
            }
        ],
        "_ordinary": frozen,
        "_activation": activation,
        "_readable_tables": tables,
        "_approval_provenance": source.get("approval_provenance", []),
    }


def load_query_snapshot(digest):
    from anvil.rlgym import integrations

    return integrations.studio_release_case_artifact("case-truth", digest)


def native_inputs(ws, check):
    from anvil.rlgym.v3 import governed_worker, ordinary_query_replays

    run = check["_ordinary"]
    envelope = check["_activation"]["envelope"]
    tables = check["_readable_tables"]
    cases = run["manifest"].cases
    truth = {case.case_id: run["binding"].truth.by_hash(case.truth_digest) for case in cases}
    attempts = [{"attempt": i} for i in range(1, run["attempts"] + 1)]
    compile_inputs = run.get("compile_inputs_by_case", {})
    load_snapshot = lru_cache(maxsize=None)(load_query_snapshot)
    invalid = {}
    for case in cases:
        case_inputs = (
            compile_inputs.get(case.case_id, {}).get("document", {}).get("compile_inputs", {})
        )
        _, errors = ordinary_query_replays.prepare(
            case_inputs,
            run["artifact"]["environment_action_bindings"],
            envelope,
            truth[case.case_id],
            load_snapshot,
        )
        if errors:
            invalid[case.case_id] = errors
    proof = {
        "_ordinary": True,
        "_environment": run["environment"],
        "_artifact": run["artifact"],
        "_artifact_sha256": envelope["pddl_domain"]["sha256"],
        "_readable_tables": tables,
        "_compiled": check["_activation"],
        "_compile_inputs": compile_inputs,
        "_load_query_snapshot": load_snapshot,
        "_query_invalid_by_case": invalid,
        "_cases": [
            (
                case,
                {"attempts": attempts},
                {"truth": truth[case.case_id], "problem": run["planning_problems"][case.case_id]},
                run["reset_by_case"][case.case_id],
            )
            for case in cases
        ],
    }
    if any(case.review_evidence_sha256 for case in cases):
        representative = run["binding"].for_episode("scripted-reference", 1, 1)
        data = {"cases": {case.case_id: case.model_dump() for case in cases}, "truth": truth}
        mount = governed_worker.reviewer_mount_document(
            ws,
            representative,
            data,
            envelope,
            tables,
            [case.case_id for case in cases],
            run["environment"]["spec_sha256"],
        )
        proof.update(_ordinary_review=mount, _review_documents=json.loads(mount[0])["documents"])
    return proof


def grade_recorded(
    proof, case_id, truth, trace, outputs, recorder, problem, *, review_observation=None
):
    """Grade actual independently timed submissions without exposing private inputs to the script."""
    from anvil.rlgym.v3 import ordinary_grader

    compiled = proof["_compiled"]
    protected = proof["_compile_inputs"][case_id]
    domain_ref = compiled["envelope"]["pddl_domain"]
    return ordinary_grader.grade(
        compiled=compiled,
        protected=protected["document"],
        protected_sha256=protected["sha256"],
        case_truth=truth,
        trace=trace,
        outputs=outputs,
        execution=recorder.execution(trace, domain_ref, problem),
        manifests={},
        load_snapshot=proof.get("_load_query_snapshot", load_query_snapshot),
        review_observation=review_observation,
    )


def start(ctx, check):
    from anvil.rlgym.v3 import mechanical_replay
    from anvil.rlgym.v3.archive import require_writable_project, require_writable_suite

    run = check["_ordinary"]
    require_writable_project(ctx.c, ctx.ws, run["suite"]["project_id"])
    require_writable_suite(ctx.c, ctx.ws, run["suite"]["id"])
    native = mechanical_replay.exercise(native_inputs(ctx.ws, check))
    return store_receipt(ctx, check, native.attempts)


def store_receipt(ctx, check, attempts):
    """Persist native preflight receipts without presenting them as model scores."""
    from anvil.rlgym.runs import service as runs
    from anvil.rlgym.scoring import service as scoring
    from anvil.rlgym.v3 import fault_receipts, observed_checks

    inputs = check["_ordinary"]
    suite, scope, env = (inputs[key] for key in ("suite", "suite_scope", "environment"))
    expected = [
        (row["case_id"], index)
        for row in scope["cases"]
        for index in range(1, inputs["attempts"] + 1)
    ]
    require(
        [(attempt["case_id"], attempt["attempt"]) for attempt in attempts] == expected,
        "CONTENT_BLOCKED",
        "Native execution did not return all exact saved-suite attempts in order",
    )
    public_attempts = [
        {
            key: row[key]
            for key in ("case_id", "attempt", "plan_sha256", "studio_trace_sha256", "tool_count")
        }
        for row in attempts
    ]
    invalid = Counter()
    review_pending = Counter()
    narrative_pending = 0
    for public, row in zip(public_attempts, attempts, strict=True):
        pending = set(row.get("_pending_reviews", ()))
        causes = {(item["check_id"], item["reason"]) for item in row.get("_query_invalid", ())}
        if graded := row.get("_check_grade"):
            public["grading_status"] = graded.verdict["case"]["status"]
            public["check_verdicts"] = [
                {key: item[key] for key in ("check_id", "verdict", "skills")}
                for item in graded.verdict["checks"]
            ]
            causes.update((item["check_id"], item["reason"]) for item in graded.invalid_checks)
            pending.update(item["reason"] for item in graded.pending_checks)
        narrative_checks = set(row.get("_pending_narrative_checks", ()))
        narrative_pending += len(narrative_checks)
        if pending or narrative_checks:
            public["grading_status"] = "EXCLUDED"
            public.pop("check_verdicts", None)
            review_pending.update(pending)
        if causes:
            public["grading_status"] = "INVALID"
            public.pop("check_verdicts", None)
            invalid.update(reason for _, reason in causes)
    graded_count = sum(row.get("grading_status") == "scored" for row in public_attempts)
    rehearsal_status = (
        "native_checks_graded_controls_pending"
        if graded_count == len(attempts) and attempts
        else "native_execution_verified_grading_pending"
    )
    fault_records = [
        {
            "fault": "forbidden_effect",
            "case_id": row["case_id"],
            "action_id": control["logical_action"],
            "expected": "denied",
            "actual": control["outcome"],
            "isolated": True,
        }
        for row in attempts
        if row["attempt"] == 1
        for control in row.get("deny_only_controls", ())
    ]
    run_id = runs._next_id(ctx.c)
    models = inputs["models"]
    manifest = {
        "schema": "rlgym.run-manifest.v1",
        "run_id": run_id,
        "execution_mode": "controlled_mock",
        "release_scope": "ordinary_qualified",
        "provider_mode": "not_invoked",
        "provider_calls": 0,
        "spent_usd": 0,
        "dry_run_passed": False,
        "dry_run_status": rehearsal_status,
        "native_graded_attempts": graded_count,
        **({"ordinary_query_replay_invalid": dict(invalid)} if invalid else {}),
        **({"ordinary_review_pending": dict(review_pending)} if review_pending else {}),
        **(
            {"ordinary_narrative_pending": {"missing_actor_narrative_sources": narrative_pending}}
            if narrative_pending
            else {}
        ),
        "check_submission_provenance": {
            **observed_checks.provenance(),
            "state": "recorded" if graded_count else "pending",
            "graded_attempts": graded_count,
        },
        "release_sha256": scope["release_sha256"],
        "bundle_sha256": scope["bundle_sha256"],
        "protocol_sha256": scope["protocol_sha256"],
        "source_protocol_sha256": scope["source_protocol_sha256"],
        "manifest_sha256": scope["manifest_sha256"],
        "project": {"id": suite["project_id"], "name": inputs["project_name"]},
        "template": inputs["template"],
        "suite": {
            "id": str(suite["id"]),
            "sha256": suite["suite_sha256"],
            "version": suite["version"],
            "name": suite["name"],
        },
        "environment": {
            "version_id": env["id"],
            "registry_image_digest": env["image_digest"],
            "seed_family": env["seed_family"],
        },
        "models": models,
        "evaluators": [],
        "tasks": inputs["report_tasks"],
        "attempts": inputs["attempts"],
        "data_plan": {"case_ids": [row["case_id"] for row in scope["cases"]]},
        "suite_scope": scope,
        "enterprise_metrics": inputs["protocol"],
        "approval_provenance": check["_approval_provenance"],
        "native_attempts": public_attempts,
        "note": "Provider-free native procedure rehearsal. Outcome grading and remaining fault controls are pending.",
        **({"fault_controls": fault_receipts.seal(fault_records)} if fault_records else {}),
    }
    digest = jcs_sha256(manifest)
    # The legacy table requires a positive storage sentinel even though this path never requests provider spend.
    ctx.c.execute(
        """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,
                    execution_mode,state,created_by,started_at,finished_at)
           VALUES(%s,%s,%s,'Ordinary saved-suite rehearsal',%s,%s,%s,1,'controlled_mock','completed',%s,now(),now())""",
        (
            run_id,
            ctx.ws,
            suite["project_id"],
            suite["id"],
            Jsonb({"members": models}),
            inputs["attempts"],
            ctx.actor.id,
        ),
    )
    ctx.c.execute(
        "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES(%s,%s,%s,%s)",
        (run_id, ctx.ws, Jsonb(manifest), digest),
    )
    scoring.create_pass(ctx.c, ctx.ws, run_id, "initial", [], ctx.actor.id)
    ctx.c.execute(
        "UPDATE scoring.scoring_passes SET finished_at=now() WHERE workspace_id=%s AND run_id=%s",
        (ctx.ws, run_id),
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "run.ordinary_provider_free_rehearsal",
        run_id,
        details={"manifest_sha256": digest, "native_attempts": len(attempts), "provider_calls": 0},
    )
    return {
        "run_id": run_id,
        "suite_version_id": str(suite["id"]),
        "suite_sha256": suite["suite_sha256"],
        "manifest_sha256": digest,
        "provider_mode": "not_invoked",
        "provider_calls": 0,
        "release_sha256": scope["release_sha256"],
        "bundle_sha256": scope["bundle_sha256"],
        "protocol_sha256": scope["protocol_sha256"],
        "ordinary_attempts": len(attempts),
        "native_graded_attempts": graded_count,
        "fault_controls": len(fault_records),
        "dry_run_passed": manifest["dry_run_passed"],
        "dry_run_status": manifest["dry_run_status"],
    }
