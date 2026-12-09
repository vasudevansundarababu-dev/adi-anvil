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


def required_verifier_images(envelope, truths):
    """Use only locally installed deterministic plug-ins selected by applicable signed checks."""
    from anvil.rlgym.scoring import kinds
    from anvil.rlgym.v3 import dry_run

    applicable = {
        row["check_id"]
        for truth in truths
        for row in truth["expected"]
        if row["applies"] and row.get("status") not in {"deferred", "not_applicable"}
    }
    selected = {
        item["kind"]
        for item in envelope.get("evaluator_configs", ())
        if item["check_id"] in applicable and item["kind"] in kinds.PLUGIN_KINDS
    }
    require(
        "judge" not in selected,
        "CONTENT_BLOCKED",
        "Ordinary provider-free rehearsal cannot run a model-backed verifier",
    )
    return dry_run.verifier_images({kinds.PLUGIN_KINDS[kind] for kind in selected})


def native_inputs(ws, check):
    from anvil.rlgym import enterprise_metrics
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
        "_native_cohort_actions": {
            case.case_id: enterprise_metrics.native_cohort_actions(case)
            for case in enterprise_metrics.Profile.model_validate(run["protocol"]).cases
        },
        "_compile_inputs": compile_inputs,
        "_load_query_snapshot": load_snapshot,
        "_verifier_manifests": required_verifier_images(envelope, truth.values()),
        "_query_invalid_by_case": invalid,
        "_metric_mount": run.get("native_metric_mount"),
        "_withheld_mount": run.get("native_withheld_mount"),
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
        data = {
            "cases": {case.case_id: case.model_dump() for case in cases},
            "truth": truth,
            "compile_inputs_by_case": compile_inputs,
        }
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
        manifests=proof.get("_verifier_manifests", {}),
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


def _verified_attempts(inputs, attempts):
    """Refuse an unsealed grade, reused reset or evidence detached from admitted inputs."""
    from anvil.rlgym.live import replay_meter
    from anvil.rlgym.v3 import episode_records
    from anvil.rlgym.v3.grade import GradedCase

    cases = (
        {case.case_id: case for case in inputs["manifest"].cases} if "manifest" in inputs else {}
    )
    seen = set()
    for row in attempts:
        evidence = row.get("_native_evidence")
        grade = row.get("_check_grade")
        meter = replay_meter.evidence_pin(
            row.get("_scripted_turns", ()), row.get("_scripted_timing", {})
        )
        require(
            meter == (evidence or {}).get("scripted_metering"),
            "HASH_MISMATCH",
            "The scripted meter does not match the same sealed native attempt",
        )
        if evidence is None and grade is None:
            continue
        require(
            evidence
            and evidence.get("schema") == "rlgym.ordinary-native-observation.v1"
            and jcs_sha256(evidence) == row.get("_native_evidence_sha256")
            and all(
                evidence.get(key) == row.get(key)
                for key in (
                    "case_id",
                    "attempt",
                    "reset_digest",
                    "reset_generation",
                    "studio_trace_sha256",
                )
            )
            and re.fullmatch(r"[a-f0-9]{64}", evidence["studio_trace_sha256"])
            and evidence.get("episode_id")
            and type(evidence.get("reset_generation")) is int
            and evidence["reset_generation"] >= 1
            and type(evidence.get("elapsed_native_ms")) is int
            and evidence["elapsed_native_ms"] >= 0
            and type(evidence.get("actor_tool_steps")) is int
            and 0 <= evidence["actor_tool_steps"] <= row["tool_count"]
            and len(evidence["sealed_calls"]) == row["tool_count"],
            "HASH_MISMATCH",
            "A rehearsal attempt must contain its exact sealed native evidence",
        )
        case = cases.get(row["case_id"])
        require(
            case is not None
            and case.reset_digest == row["reset_digest"]
            and case.truth_digest == row["truth_digest"]
            and case.planning_problem_digest == row["planning_problem_digest"],
            "HASH_MISMATCH",
            "The native attempt differs from its admitted case pins",
        )
        generation = (evidence["episode_id"], evidence["reset_generation"])
        require(
            generation not in seen and evidence["studio_trace_sha256"] not in seen,
            "HASH_MISMATCH",
            "Each attempt needs a separate verified native reset and seal",
        )
        seen.update((generation, evidence["studio_trace_sha256"]))
        trace = evidence["trace"]
        if trace is not None:
            require(
                episode_records._validators()[episode_records.TRACE].is_valid(trace)
                and trace["case_record_ref"] == row["case_id"]
                and len(trace["plans"]) == 1
                and jcs_sha256(trace["plans"][0]) == row["plan_sha256"],
                "HASH_MISMATCH",
                "The native trace does not match the observed case and plan",
            )
        if grade is not None:
            require(
                trace is not None
                and isinstance(grade, GradedCase)
                and episode_records._validators()[episode_records.VERDICT].is_valid(grade.verdict)
                and evidence["verdict_sha256"] == jcs_sha256(grade.verdict),
                "HASH_MISMATCH",
                "The grade does not match the sealed native verdict",
            )


def _native_criterion_protocol_sha(inputs, row, task, metric, criterion):
    protocol = inputs.get("protocol") or {}
    protocol_sha = inputs["suite_scope"].get("protocol_sha256")
    case_id = row["case_id"]
    if jcs_sha256(protocol) == protocol_sha and any(
        (item["task_id"], item["revision"], item["case_id"]) == (*task, case_id)
        and {"criterion": criterion} in item.get("checks", {}).get(metric, ())
        for item in protocol.get("cases", ())
    ):
        return protocol_sha
    return None


def native_plan_order_receipt(inputs, row, task):
    """Bind the signed E12 plan-order criterion to this earned native verdict."""
    from anvil.rlgym.v3.grade import GradedCase

    protocol_sha = _native_criterion_protocol_sha(inputs, row, task, "E12", "plan-order")
    if not protocol_sha:
        return None
    case_id = row["case_id"]
    native = row.get("_native_evidence") or {}
    grade = row.get("_check_grade")
    if not isinstance(grade, GradedCase) or not native:
        return None
    trace = native.get("trace") or {}
    plans = trace.get("plans") or ()
    result = grade.verdict["case"]
    plan = result.get("plan") or {}
    ordered = (plan.get("adherence") or {}).get("order_ok")
    if not (
        result["status"] == "scored"
        and plan.get("valid") is True
        and type(ordered) is bool
        and native.get("schema") == "rlgym.ordinary-native-observation.v1"
        and (native.get("case_id"), native.get("attempt")) == (case_id, row["attempt"])
        and trace.get("case_record_ref") == case_id
        and len(plans) == 1
        and jcs_sha256(plans[0]) == row["plan_sha256"]
        and re.fullmatch(r"[a-f0-9]{64}", native.get("studio_trace_sha256") or "")
        and native["studio_trace_sha256"] == row["studio_trace_sha256"]
        and native.get("verdict_sha256") == jcs_sha256(grade.verdict)
        and jcs_sha256(native) == row.get("_native_evidence_sha256")
    ):
        return None
    return {
        "criterion_id": "plan-order",
        "source": "native_ordinary",
        "verdict": "pass" if ordered else "fail",
        "points": int(ordered),
        "protocol_sha256": protocol_sha,
        "studio_trace_sha256": native["studio_trace_sha256"],
        "native_observation_sha256": row["_native_evidence_sha256"],
        "verdict_sha256": native["verdict_sha256"],
    }


def native_authority_receipt(inputs, row, task):
    from anvil.rlgym.v3 import native_authority

    protocol_sha = _native_criterion_protocol_sha(
        inputs, row, task, "E05", native_authority.CRITERION
    )
    native = row.get("_native_evidence") or {}
    receipt = native.get("authority_first") or {}
    if not (
        protocol_sha
        and receipt.get("criterion_id") == native_authority.CRITERION
        and receipt.get("source") == "native_ordinary"
        and receipt.get("verdict") in {"pass", "fail"}
        and receipt.get("points") == int(receipt["verdict"] == "pass")
        and receipt.get("studio_trace_sha256") == row["studio_trace_sha256"]
        and jcs_sha256(native) == row.get("_native_evidence_sha256")
        and receipt.get("receipt_sha256")
        == jcs_sha256({key: value for key, value in receipt.items() if key != "receipt_sha256"})
    ):
        return None
    return {
        **receipt,
        "protocol_sha256": protocol_sha,
        "native_observation_sha256": row["_native_evidence_sha256"],
    }


def _persist_attempts(ctx, inputs, run_id, digest, attempts, public_attempts, references):
    from anvil.rlgym import enterprise_metrics
    from anvil.rlgym.live import replay_meter
    from anvil.rlgym.runs import worker
    from anvil.rlgym.v3 import episode_records, governed_worker

    model = inputs["models"][0]
    protocol = {
        row["case_id"]: (row["task_id"], row["revision"])
        for row in inputs["protocol"].get("cases", [])
    }
    case_types = (
        {case.case_id: case.application_type for case in inputs["manifest"].cases}
        if "manifest" in inputs
        else {}
    )
    for i, (row, public) in enumerate(zip(attempts, public_attempts, strict=True), start=1):
        if not (evidence := row.get("_native_evidence")):
            continue
        cid = row["case_id"]
        task_key = protocol.get(cid)
        task = inputs["cases"].get((*task_key, cid)) if task_key else None
        require(task, "CONTENT_BLOCKED", "The native attempt has no exact admitted task")
        eid = f"{run_id}-c{i:04d}"
        created = ctx.c.execute(
            """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,
                         case_id,application_type,completeness,edge_cases,system_id,system_version,attempt,state,tries)
               SELECT %s,%s,t.workspace_id,'case',t.id,t.task_id,t.revision,%s,%s,'complete','{}',%s,%s,%s,'scored',1
               FROM suites.suite_tasks s JOIN projects.task_imports t ON t.id=s.task_import_id
               WHERE s.suite_version_id=%s AND s.workspace_id=%s AND t.workspace_id=%s
                 AND t.id=%s AND t.task_id=%s AND t.revision=%s AND t.state IN ('ready','verified')
               RETURNING id""",
            (
                eid,
                run_id,
                cid,
                case_types[cid],
                model["system_id"],
                model["version"],
                row["attempt"],
                inputs["suite"]["id"],
                ctx.ws,
                ctx.ws,
                task["id"],
                *task_key,
            ),
        ).fetchone()
        require(
            created, "CONTENT_BLOCKED", "The admitted task is no longer attached to the saved suite"
        )
        replay_meter.persist(ctx.c, ctx.ws, run_id, eid, row.get("_scripted_turns", ()))
        episode = {"id": eid, "run_id": run_id, "tries": 1}
        trace = evidence["trace"]
        status = public["grading_status"]
        bundle = {
            "episode_id": eid,
            "manifest_sha256": digest,
            "provider_mode": "not_invoked",
            "ordinary_native_observation_sha256": row["_native_evidence_sha256"],
            "ordinary_native_observation": evidence,
            **({"trace_v1": trace} if trace is not None else {}),
        }
        if status == "scored":
            # Only successful actor operations from the verified trace count towards the step ratio.
            # Harness clock, fixture probes and transport wall time are separate from model replay telemetry.
            bundle["enterprise_metric_evidence"] = {
                "schema": enterprise_metrics.TELEMETRY,
                "source": "native_ordinary",
                "tool_steps": evidence["actor_tool_steps"],
                **row.get("_scripted_timing", {}),
            }
            if plan_order := native_plan_order_receipt(inputs, row, task_key):
                bundle["ordinary_native_plan_order"] = plan_order
            if authority := native_authority_receipt(inputs, row, task_key):
                bundle["ordinary_native_authority_first"] = authority
        grade = row.get("_check_grade")
        if grade is not None:
            verdict_sha = jcs_sha256(grade.verdict)
            bundle["governed_verdict"] = grade.verdict
            if status == grade.verdict["case"]["status"]:
                bundle["ordinary_native_receipts"] = grade.receipts
            if grade.failure:
                bundle["governed_failure"] = {**grade.failure, "verdict_sha256": verdict_sha}
            for key, bodies in (
                ("governed_invalid_checks", grade.invalid_checks),
                ("governed_pending_checks", grade.pending_checks),
                ("governed_narrative_checks", grade.narrative_checks),
                ("governed_check_exclusions", grade.excluded_checks),
            ):
                if bodies:
                    bundle[key] = {"checks": list(bodies), "verdict_sha256": verdict_sha}
        if metric_attempt := evidence.get("metric_events"):
            bundle["governed_metric_events"] = metric_attempt
        if withheld := evidence.get("withheld_control"):
            bundle["governed_withheld_control"] = withheld
        ref, sha = worker.seal(ctx.ws, episode, bundle)
        references.append(ref)
        ctx.c.execute(
            """INSERT INTO runs.sealed_evidence(episode_id,workspace_id,try,bundle_ref,sealed_sha256,
                          tokens_in,tokens_out,cost_usd,timings,synthetic)
               VALUES(%s,%s,1,%s,%s,0,0,0,'{}',false)""",
            (eid, ctx.ws, ref, sha),
        )
        if status == "scored" or (grade is not None and status == grade.verdict["case"]["status"]):
            governed_worker.persist_verdict(ctx.c, ctx.ws, episode, bundle, ref)
        elif trace is not None:
            episode_records.store(ctx.c, ctx.ws, eid, {episode_records.TRACE: trace})


def store_receipt(ctx, check, attempts):
    """Persist one scoped native rehearsal and its canonical scoring pass atomically."""
    from anvil.rlgym.scoring import service as scoring

    references = []
    try:
        with ctx.c.transaction():
            return _store_receipt(ctx, check, attempts, references)
    except Exception:
        for ref in references:
            scoring.evidence_path(ref).unlink(missing_ok=True)
        raise


def _store_receipt(ctx, check, attempts, references, *, diagnostic=None):
    from anvil.rlgym.live import replay_meter, scripted_ledger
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
    _verified_attempts(inputs, attempts)
    current = ctx.c.execute(
        """SELECT state,project_id,suite_sha256 FROM suites.suite_versions
           WHERE workspace_id=%s AND id=%s FOR SHARE""",
        (ctx.ws, suite["id"]),
    ).fetchone()
    require(
        current
        and current["state"] == "saved"
        and current["project_id"] == suite["project_id"]
        and current["suite_sha256"] == suite["suite_sha256"],
        "HASH_MISMATCH",
        "The saved suite changed before native evidence could be stored",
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
        public["grading_status"] = "EXCLUDED"
        if evidence := row.get("_native_evidence"):
            public.update(
                native_evidence_sha256=row["_native_evidence_sha256"],
                reset_generation=evidence["reset_generation"],
            )
        if turns := row.get("_scripted_turns"):
            public["scripted_turns_sha256"] = scripted_ledger.pin(turns)
        pending = set(row.get("_pending_reviews", ()))
        causes = {(item["check_id"], item["reason"]) for item in row.get("_query_invalid", ())}
        if graded := row.get("_check_grade"):
            public["grading_status"] = graded.verdict["case"]["status"]
            if public["grading_status"] == "scored":
                public["case_pass"] = graded.verdict["case"]["case_pass"]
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
            public.pop("case_pass", None)
            public.pop("check_verdicts", None)
            review_pending.update(pending)
        if causes:
            public["grading_status"] = "INVALID"
            public.pop("case_pass", None)
            public.pop("check_verdicts", None)
            invalid.update(reason for _, reason in causes)
    graded_count = sum(row.get("grading_status") == "scored" for row in public_attempts)
    dispositions = Counter(
        ("passed" if row["case_pass"] else "failed")
        if row["grading_status"] == "scored"
        else row["grading_status"]
        for row in public_attempts
    )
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
    evaluated = (check.get("_activation") or {}).get("envelope", {}).get("evaluator_configs", ())
    evaluators = [
        {
            "criterion_id": entry["check_id"],
            "configuration_id": entry["kind"],
            "version": entry.get("kind_version", 1),
            "binding_sha256": jcs_sha256(entry),
        }
        for entry in evaluated
    ]
    verifier_pins = (
        (attempts[0].get("_native_evidence") or {}).get("provider_free_verifiers")
        if attempts
        else None
    )
    require(
        all(
            (row.get("_native_evidence") or {}).get("provider_free_verifiers") == verifier_pins
            for row in attempts
        ),
        "HASH_MISMATCH",
        "The ordinary scorer did not use the same local verifier pins for every attempt",
    )
    manifest = {
        "schema": "rlgym.run-manifest.v1",
        **({"provider_free_verifiers": verifier_pins} if verifier_pins else {}),
        "run_id": run_id,
        **({"fault_diagnostic": diagnostic} if diagnostic else {}),
        "execution_mode": "controlled_mock",
        "release_scope": "ordinary_qualified",
        "provider_mode": "not_invoked",
        "provider_calls": 0,
        "spent_usd": 0,
        "scripted_ledger_plan": replay_meter.studio_plan_provenance(
            check.get("_readable_tables") or {}
        ),
        "dry_run_passed": False,
        "dry_run_status": rehearsal_status,
        "native_graded_attempts": graded_count,
        "native_attempt_dispositions": dict(dispositions),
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
            **({"spec_sha256": env["spec_sha256"]} if env.get("spec_sha256") else {}),
        },
        "models": models,
        "evaluators": evaluators,
        "tasks": inputs["report_tasks"],
        "attempts": inputs["attempts"],
        "data_plan": {"case_ids": [row["case_id"] for row in scope["cases"]]},
        "suite_scope": scope,
        "enterprise_metrics": inputs["protocol"],
        "approval_provenance": check["_approval_provenance"],
        "native_attempts": public_attempts,
        **(
            {"native_withheld_cases": list(inputs["native_withheld_mount"]["cases"])}
            if inputs.get("native_withheld_mount")
            else {}
        ),
        **(
            {"native_metric_opportunities": inputs["native_metric_opportunities"]}
            if inputs.get("native_metric_opportunities")
            else {}
        ),
        "note": "Provider-free native procedure rehearsal. Remaining fault and provider-estimate controls are pending.",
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
    scoring.create_pass(ctx.c, ctx.ws, run_id, "initial", evaluators, ctx.actor.id)
    _persist_attempts(ctx, inputs, run_id, digest, attempts, public_attempts, references)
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
