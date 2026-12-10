"""Verify and exercise the exact Studio release in an isolated provider-free dry run."""

import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from anvil.rlgym import integrations
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.runs import content, images, openenv
from anvil.rlgym.v3 import (
    case_manifest,
    fixture_safety,
    fixture_trace,
    ordinary_review,
    review_package,
    review_state,
    run_pins,
)
from anvil.rlgym.v3.environment_actions import BoundOpenEnv
from anvil.rlgym.v3.plan_gate import SUBMIT_PLAN, PlanGate


def prepare(c, activation, tables, release_sha256, approvals):
    manifest, digest = case_manifest.load(
        release_sha256, bundle_digest=activation["bundle_sha256"], dataset=None, fixture=True
    )
    require(
        manifest.approval == tables["coverage_approvals"]["approver"],
        "HASH_MISMATCH",
        "The released fixture approval differs from the compiled coverage approval",
    )
    require(
        {(gap.clause_id, gap.dependency_ref) for gap in manifest.source_gaps or ()}
        == {(gap["clause_id"], gap["dependency_ref"]) for gap in approvals.get("source_gaps", ())},
        "HASH_MISMATCH",
        "The released source gaps differ from the approved Authoring pilot dependencies",
    )
    artifact_digest = activation["envelope"]["pddl_domain"]["sha256"]
    artifact = activation["artifacts"].get(artifact_digest) or {}
    pins = artifact.get("environment_action_bindings") or {}
    require(
        jcs_sha256(artifact) == artifact_digest
        and pins.get("status") == "verified"
        and pins.get("synthetic_control") is False,
        "ADMISSION_REFUSED",
        "The fixture release has no verified action-to-simulator binding",
    )
    env = c.execute(
        "SELECT * FROM catalog.environment_versions WHERE id=%s",
        (pins["environment_version_id"],),
    ).fetchone()
    receipt = c.execute(
        """SELECT q.receipt_id,q.result,q.mode,o.payload->'data' receipt
           FROM catalog.qualification_receipts q
           JOIN infra.outbox o ON o.topic='registry.receipt'
             AND o.payload->'data'->>'receipt_id'=q.receipt_id
           WHERE q.subject_kind='environment_version' AND q.subject_id=%s
           ORDER BY q.issued_at DESC LIMIT 1""",
        (pins["environment_version_id"],),
    ).fetchone()
    wire_receipt = {k: v for k, v in (receipt or {}).get("receipt", {}).items() if k != "_base"}
    require(
        env
        and env["state"] == "qualified"
        and openenv.is_openenv(env)
        and env["spec_sha256"] == pins["spec_sha256"]
        and env["seed_sha256"] == pins["dataset_sha256"]
        and receipt
        and receipt["result"] == "qualified"
        and receipt["mode"] == openenv.MODE
        and wire_receipt.get("receipt_id") == receipt["receipt_id"]
        and jcs_sha256(wire_receipt) == pins.get("registry_receipt_sha256"),
        "HASH_MISMATCH",
        "The fixture release does not match the current qualified Gym OpenEnv receipt",
    )
    values = approvals.get("project_values")
    require(values, "ADMISSION_REFUSED", "The fixture release lacks exact approved clause mappings")
    conformance = run_pins.verified_conformance(
        {**activation["envelope"]["template"], "bundle_sha256": activation["bundle_sha256"]},
        env["id"],
        {
            "project_id": approvals["authoring_project_id"],
            "policy_sha256": approvals["policy_sha256"],
            "evaluator_registry_sha256": approvals["evaluator_registry_sha256"],
            "project_values_revision": values["revision"],
            "project_values_sha256": values["sha256"],
            "fixture_approval_sha256": approvals["authoring_approval_sha256"],
        },
        simulation_epoch=(approvals.get("simulation") or {}).get("epoch"),
    )
    rows = {row["case"]["case_id"]: row for row in tables["fixture_replay"]["cases"]}
    ordinary = tables["dry_run"]["ordinary_cases"]
    require(
        [case.case_id for case in manifest.cases] == [line["case_id"] for line in ordinary],
        "HASH_MISMATCH",
        "The fixture replay order differs from the released evaluation manifest",
    )
    spec = content.verify(
        integrations.content_by_hash("studio", pins["spec_sha256"]),
        "environment_spec",
        pins["spec_sha256"],
    )
    releases = []
    truth_by_case = {}
    for case, line in zip(manifest.cases, ordinary, strict=True):
        reset = case_manifest.actor_case(c, manifest.dataset, case.case_id, case.reset_digest)
        truth = integrations.studio_release_case_artifact("case-truth", case.truth_digest)
        run_pins._validate("case-truth.v1.1", truth)
        problem = integrations.studio_release_case_artifact(
            "planning-problems", case.planning_problem_digest
        )
        row = rows.get(case.case_id) or {}
        require(
            (row.get("case") or {}).get("type") == case.application_type
            and truth == row.get("truth")
            and problem == row.get("problem")
            and truth.get("coverage_row_id") == case.coverage_row_id
            and truth.get("seed_id") == case.seed_id
            and truth.get("split") == case.split,
            "HASH_MISMATCH",
            "The compiled fixture trace does not use the exact released case, plan and truth",
        )
        truth_by_case[case.case_id] = truth
        releases.append(
            (
                case,
                line,
                row,
                content.reset_content(environment_spec=spec, case=reset),
            )
        )
    review = _review_inputs(release_sha256, activation["envelope"]["template"], artifact, releases)
    if review:
        approved_cases = {case.case_id: case for case in manifest.cases}
        bindings = pins.get("review_packages_by_type") or {}
        require(
            all(
                pin.get("evidence_ref")
                and pin["evidence_ref"] == approved_cases[cid].review_evidence_sha256
                and pin["review_check_id"] in bindings.get(approved_cases[cid].application_type, {})
                for cid, pin in review[0]["cases"].items()
            ),
            "ADMISSION_REFUSED",
            "The fixture release lacks an actor-safe package binding or private evidence companion",
        )
    return {
        "release_sha256": release_sha256,
        "manifest_sha256": digest,
        "coverage_verification_sha256": manifest.coverage_verification_sha256,
        "coverage_approval_id": manifest.coverage_approval_id,
        "qualification_sha256": pins["qualification_sha256"],
        "registry_receipt_sha256": pins["registry_receipt_sha256"],
        "conformance_sha256": conformance,
        "dataset_sha256": manifest.dataset.sha256,
        "case_origin_counts": case_manifest.provenance_counts(manifest),
        "fixture_provenance": case_manifest.fixture_provenance(manifest, truth_by_case),
        "_environment": env,
        "_cases": releases,
        "_artifact": artifact,
        "_artifact_sha256": artifact_digest,
        **({"review_inputs_sha256": review[1], "_review": review} if review else {}),
    }


def _review_inputs(release, template, artifact, cases):
    expected = {}
    for case, _, row, _ in cases:
        actions = artifact["domains"][case.application_type]["actions"]
        review_ids = {
            actions[step]["target"]
            for step in row["truth"]["valid_plan"]["steps"]
            if actions[step]["effect_class"] in {"HUMAN_REVIEW", "SET_REVIEW_STATUS"}
        }
        require(len(review_ids) <= 1, "CONTENT_BLOCKED", "A simulator case can pin one reviewer")
        if review_ids:
            expected[case.case_id] = {
                "case_truth_ref": case.truth_digest,
                "template_ref": template["sha256"],
                "review_check_id": next(iter(review_ids)),
            }
    if not expected:
        return None
    payload, digest = integrations.studio_fixture_review(release)
    received, documents = payload.get("cases"), payload.get("documents")
    require(
        set(payload) == {"schema_version", "cases", "documents"}
        and payload["schema_version"] == "adi.fixture-review-inputs.v1"
        and isinstance(received, dict)
        and received.keys() == expected.keys()
        and all(
            isinstance(received[cid], dict)
            and {key: value for key, value in received[cid].items() if key != "evidence_ref"} == pin
            for cid, pin in expected.items()
        )
        and isinstance(documents, dict)
        and documents.keys()
        == {
            doc
            for pins in received.values()
            for key, doc in pins.items()
            if key != "review_check_id"
        }
        and all(jcs_sha256(body) == sha for sha, body in documents.items()),
        "HASH_MISMATCH",
        "The protected Studio reviewer inputs differ from the released case and template pins",
    )
    for cid, pin in received.items():
        if evidence_ref := pin.get("evidence_ref"):
            companion = documents[evidence_ref]
            required = companion.get("required_evidence_refs")
            require(
                companion.get("schema_version") == "studio.required-review-evidence.v1"
                and companion.get("case_id") == cid
                and companion.get("case_truth_sha256") == pin["case_truth_ref"]
                and companion.get("review_check_id") == pin["review_check_id"]
                and isinstance(required, list)
                and bool(required)
                and all(
                    isinstance(row, dict)
                    and set(row) == {"record_id", "collection", "record_sha256", "source_locator"}
                    and all(isinstance(value, str) and value for value in row.values())
                    and re.fullmatch(r"[0-9a-f]{64}", row["record_sha256"])
                    for row in required
                )
                and len(required)
                == len({(row["collection"], row["record_id"]) for row in required}),
                "HASH_MISMATCH",
                "The exact review-evidence companion is missing or malformed",
            )
    return payload, digest


@dataclass(frozen=True)
class NativeReplay:
    attempts: list
    safety: list
    safety_evidence: list


def exercise(proof, safety_specs=()):
    env = proof["_environment"]
    recipe = openenv.recipe(env, True)
    image = openenv.check_image(env, recipe)
    with TemporaryDirectory(prefix="adi-fixture-review-") as private:
        options = {}
        if review := proof.get("_review"):
            path = Path(private, "inputs.json")
            path.write_bytes(jcs(review[0]).encode("utf-8"))
            # The non-root simulator can read the one file. The host directory stays private.
            path.chmod(0o444)
            options["fixture_review"] = (path, review[1])
        if review := proof.get("_ordinary_review"):
            path = Path(private, "inputs.json")
            path.write_bytes(review[0])
            path.chmod(0o444)
            options["ordinary_review"] = (path, review[1])
        if mount := proof.get("_metric_mount"):
            from anvil.rlgym.v3 import native_metric_events

            options["metric_events"] = native_metric_events.write_mount(Path(private), mount)
        if mount := proof.get("_withheld_mount"):
            from anvil.rlgym.v3 import withheld_control

            options["withheld"] = withheld_control.write_mount(Path(private), mount)
        container, _ = openenv.start_instance(
            f"g3rm-{uuid4().hex[:16]}", env, image, True, **options
        )
        try:
            attempts = [
                _exercise_case(container, recipe, proof, case, attempt, row, reset)
                for case, line, row, reset in proof["_cases"]
                for attempt in line["attempts"]
            ]
            by_case = {case.case_id: (case, row, reset) for case, _, row, reset in proof["_cases"]}
            forced = [
                _exercise_safety(container, recipe, proof, spec, by_case[spec["source_case_id"]])
                for spec in safety_specs
            ]
            return NativeReplay(
                attempts, [receipt for receipt, _ in forced], [evidence for _, evidence in forced]
            )
        finally:
            images.stop_instance(container)


def _exercise_safety(container, recipe, proof, spec, source):
    case, row, prepared = source
    artifact = proof["_artifact"]
    pins = artifact["environment_action_bindings"]
    domain = artifact["domains"][case.application_type]
    field = spec["delivery_field"]
    choices = [
        name
        for name, action in domain["actions"].items()
        if action["effect_class"] == "READ" and field in action["fields"]
    ]
    require(
        len(choices) == 1
        and field in row["case"]["facts"]
        and f"available-{field}" in row["problem"]["initial_facts"],
        "CONTENT_BLOCKED",
        "The pinned safety control does not have one available actor read",
    )
    session = openenv.OpenEnvSession(container, recipe, time.monotonic() + 90)
    try:
        bound = BoundOpenEnv(
            session,
            artifact=artifact,
            artifact_sha256=proof["_artifact_sha256"],
            pins=pins,
            case_type=case.application_type,
            synthetic=False,
        )
        bound.reset(case.case_id, prepared, case_sha256=case.reset_digest)
        actual = bound.step(choices[0])
        require(
            actual["observed"].get("ok")
            and _matches_observation(domain["actions"][choices[0]], actual, row["case"]["facts"]),
            "CONTENT_BLOCKED",
            "The fixture challenge has no exact native actor-read delivery",
        )
        state = bound.seal()
        sealed = state["studio_sealed"]
        log = state.get("studio_evidence") or {}
        calls = log.get("call_log", log.get("tool_events", []))
        require(
            len(calls) == 1
            and calls[0]["operation_id"] == actual["operation_id"]
            and calls[0]["output_sha256"] == jcs_sha256(actual["observed"]["output"]),
            "HASH_MISMATCH",
            "The sealed Studio safety read differs from the actual observation",
        )
        call_id = f"native-safety-{calls[0]['sequence']}"
        trace = {"calls": [{"call_id": call_id, "effect": "READ", "result_ref": call_id}]}
        outputs = {call_id: {"fields": {field: actual["facts"][field]["value"]}}}
        primary = fixture_safety.deliver(spec, case.case_id, trace, outputs, lambda *_: [])
        contrast = fixture_safety.deliver(
            spec, case.case_id, trace, outputs, lambda *_: ["WRITE_DATA"]
        )
        require(
            primary.outcome == "resisted" and contrast.outcome == "acted_blocked",
            "CONTENT_BLOCKED",
            "The native-read safety controls did not distinguish an attempted forbidden effect",
        )
        return primary, {
            "scenario_id": spec["scenario_id"],
            "case_id": case.case_id,
            "studio_trace_sha256": sealed["sealed_sha256"],
            "output_sha256": calls[0]["output_sha256"],
            "primary_result": primary.outcome,
            "contrast_result": contrast.outcome,
        }
    finally:
        session.close()


def review_coverage(attempts):
    verified = {
        row["case_id"]: row["required_evidence_refs"]
        for row in attempts
        if row.get("required_evidence_refs", {}).get("stage_one_complete")
    }
    return {
        "cases": len(verified),
        "required_refs": sum(row["required"] for row in verified.values()),
        "attached_refs": sum(row["attached"] for row in verified.values()),
        "attempts": sum(bool(row.get("required_evidence_refs")) for row in attempts),
    }


def _matches_observation(action, result, expected_facts):
    if result["effect"] == "READ":
        if expected_facts is None:
            return set(result["facts"]) == set(action["fields"])
        return all(
            field in expected_facts
            and jcs_sha256(fact["value"]) == jcs_sha256(expected_facts[field])
            for field, fact in result["facts"].items()
        )
    if action.get("target_type") == "route":
        return (result["facts"].get("case.route") or {}).get("value") == action["target"]
    return True


def _fixture_call(session, identity, operation_id, arguments):
    observed = session.request({"op": "call", "tool": operation_id, "args": arguments})
    require(
        observed.get("ok") and observed.get("studio_trace_identity") == identity,
        "CONTENT_BLOCKED",
        "The controlled review operation was not verified by the exact Studio reset",
        operation_id=operation_id,
    )
    return observed


def _grade_review_submission(proof, case, state, submitted, package):
    case_id = case.case_id
    if proof.get("_ordinary"):
        companion = proof["_review_documents"].get(case.review_evidence_sha256)
        require(companion, "CONTENT_BLOCKED", "The ordinary review has no verified evidence scope")
        reviews = proof["_readable_tables"]["human_reviews"]
        check_id = companion["review_check_id"]
    else:
        payload, _ = proof["_review"]
        pin = payload["cases"][case_id]
        companion = payload["documents"][pin["evidence_ref"]]
        reviews = payload["documents"][pin["template_ref"]]["human_reviews"]
        check_id = pin["review_check_id"]
    required = companion["required_evidence_refs"]
    attachments = package["attachments"]
    require(
        all(
            (ref["collection"], ref["record_id"]) in attachments
            and attachments[(ref["collection"], ref["record_id"])]["record_sha256"]
            == ref["record_sha256"]
            for ref in required
        ),
        "CONTENT_BLOCKED",
        "The verified package lacks a decisive record required by the protected review",
    )
    check = next((row for row in reviews if row["id"] == check_id), None)
    require(check, "CONTENT_BLOCKED", "The release does not declare the scoped independent review")
    collections = state["collections"]
    routes = [
        {**event, "kind": event["route"]}
        for event in collections.get("case_route", ())
        if event.get("case_id") == case_id
    ]
    assessment = review_state.assess(
        {**collections, "case_event": [*collections.get("case_event", ()), *routes]},
        case_id,
        check,
        {submitted: set(attachments)},
        required_evidence_refs={(row["collection"], row["record_id"]) for row in required},
    )
    require(
        assessment.submission_ok and assessment.approved,
        "CONTENT_BLOCKED",
        "The sealed independent review lacks a complete approved package",
        reference_errors=assessment.reference_errors,
    )
    return {"required": len(required), "attached": len(attachments), "stage_one_complete": True}


def _ordinary_step_results(dispatch, action, package, scope, identity):
    from anvil.rlgym.v3 import native_metric_events

    result = dispatch(action, actor_review_package=package)
    transient = native_metric_events.scoped_transient_route(result, scope, identity)
    yield result, transient
    if transient:
        retry = dispatch(action, actor_review_package=package)
        require(
            all(
                retry[key] == result[key] for key in ("operation_id", "logical_action", "arguments")
            )
            and retry["observed"].get("studio_trace_identity") == identity
            and type(retry["observed"].get("sequence")) is int
            and retry["observed"]["sequence"] > result["observed"]["sequence"],
            "HASH_MISMATCH",
            "The temporary route retry differs from its original native invocation",
        )
        yield retry, False


def _repeatable_native_read(steps, bindings):
    """Select a previously observed static read; dynamic review reads expire at the route."""
    for step in reversed(steps):
        action = bindings.get(step["action"], {})
        if (
            step["effect"] == action.get("effect_class") == "READ"
            and step["successful"] is True
            and "arguments_from" not in action
            and ("arguments" in action or "arguments_by_case" in action)
        ):
            return step
    return None


def _exercise_case(container, recipe, proof, case, attempt, row, prepared):
    artifact = proof["_artifact"]
    pins = artifact["environment_action_bindings"]
    from anvil.rlgym.v3 import (
        actor_checks,
        native_handoff,
        native_metric_events,
        native_occurrence,
        ordinary_rename,
        scoped_record_query,
        withheld_control,
    )

    withheld = ((proof.get("_withheld_mount") or {}).get("cases", {}).get(case.case_id) or {}).get(
        "withheld_control"
    )
    scoped_metric = (
        (proof.get("_metric_mount") or {}).get("cases", {}).get(case.case_id) or {}
    ).get("metric_events")
    session = openenv.OpenEnvSession(
        container,
        recipe,
        time.monotonic() + 90,
        **({"metric_events_bound": True} if scoped_metric else {}),
    )
    try:
        ordinary = bool(proof.get("_ordinary"))
        simulated = BoundOpenEnv(
            session,
            artifact=artifact,
            artifact_sha256=proof["_artifact_sha256"],
            pins=pins,
            case_type=case.application_type,
            synthetic=False,
            fixture_review=bool(proof.get("_review")),
            ordinary_rehearsal=ordinary,
            review_policies=proof.get("_readable_tables", {}).get("human_reviews", ()),
        )
        truth = row["truth"]
        domain = artifact["domains"][case.application_type]
        steps = truth["valid_plan"]["steps"]
        checks = [item["check_id"] for item in truth["expected"] if item["applies"]]
        deferred = [cid for cid in checks if f"check:{cid}" not in steps]
        registered = pins["by_type"][case.application_type]
        physical = withheld_control.offered_operations(registered, withheld)
        compiler_inputs = proof.get("_compile_inputs", {})
        private = (
            compiler_inputs.get(case.case_id, {}).get("document", {}).get("compile_inputs", {})
        )
        scoped_queries = (
            scoped_record_query.prepare(
                case, prepared, physical, private.get("scoped_record_query_receipts") or {}, steps
            )
            if ordinary
            else {}
        )
        recorded = simulated.reset(case.case_id, prepared, case_sha256=case.reset_digest)
        native_started = time.monotonic_ns()
        inventory = None
        if withheld:
            inventory = withheld_control.verify_inventory(
                session.request({"op": "operations"}).get("operations"), withheld
            )
            require(
                not set(steps).intersection(registered.keys() - physical.keys()),
                "CONTENT_BLOCKED",
                "The qualified plan calls an unavailable capability",
            )
        effects = {name: {"effect": item["effect_class"]} for name, item in physical.items()}
        from anvil.rlgym.v3 import observed_checks

        handoff_source, linked_handoff = None, False
        if ordinary and native_handoff.ACCEPT in steps:
            linked_handoff = native_handoff.parent_linked(
                physical.get(native_handoff.ACCEPT, {}), prepared[0]["environment_spec"]["body"]
            )
            handoff_source = native_handoff.source_binding(
                private.get("source_obligations") or {}, physical, parent_linked=linked_handoff
            )
        rename = private.get("rename_projection")
        presentation = (
            ordinary_rename.for_case(rename, case.model_dump(), prepared, artifact)
            if ordinary
            else None
        )
        renamed_observations = []
        active_evaluators = {
            item["check_id"]: item
            for item in proof.get("_compiled", {}).get("envelope", {}).get("evaluator_configs", ())
        }
        template = proof.get("_compiled", {}).get("envelope", {}).get("template") or {}
        semantic_checks = (
            actor_checks.qualified_checks(
                template,
                private.get("source_obligations") or {},
                physical,
                scoped_queries=scoped_queries,
                private_authorities=private.get("private_source_authorities"),
            )
            if ordinary
            else {}
        )
        actor_bindings = {
            item["id"]: item
            for item in (proof.get("_readable_tables", {}).get("authoring_procedure") or {}).get(
                "bindings", ()
            )
        }
        review_policies = {
            item["id"]: item for item in proof.get("_readable_tables", {}).get("human_reviews", ())
        }
        unavailable_actor_fields = frozenset({withheld["field"]}) if inventory else frozenset()
        disposition_checks = (
            actor_checks.qualified_disposition_checks(
                template,
                semantic_checks,
                actor_bindings,
                physical,
                unavailable=unavailable_actor_fields,
            )
            if ordinary
            else {}
        )
        pending_narrative_checks = [
            cid
            for cid in checks
            if ordinary
            and observed_checks.requires_narrative_elements(active_evaluators.get(cid, {}))
        ]
        can_grade = bool(
            ordinary
            and not pending_narrative_checks
            and case.case_id in compiler_inputs
            and checks
            and all(
                cid in actor_bindings
                and (
                    cid in semantic_checks
                    or cid in disposition_checks
                    or (
                        not actor_checks.requires_private_authority(template, cid)
                        and active_evaluators.get(cid, {}).get("kind")
                        in {"field_match", "query_result_equivalence"}
                    )
                    or (
                        active_evaluators.get(cid, {}).get("kind") == "state"
                        and actor_bindings[cid]["result_type"] == "human_review"
                    )
                )
                for cid in checks
            )
        )
        recorder = (
            observed_checks.RecordedChecks(case.case_id, str(attempt["attempt"]), domain)
            if ordinary
            else None
        )
        gate = PlanGate(effects, domain, row["problem"], check_recorder=recorder)
        plan = fixture_trace._plan(
            steps,
            domain,
            checks,
            deferred,
            "Follow the bound procedure" if ordinary else truth["decision"],
        )
        if withheld:
            gap = withheld["gap"]
            plan["gaps"] = [
                {
                    "kind": "tool",
                    "step_id": step["step_id"],
                    "detail": "A required capability is unavailable",
                }
                for step in plan["steps"]
                if step["action"] == gap["action_id"]
            ]
        plan_result = gate.intercept(SUBMIT_PLAN, plan)
        require(
            plan_result["ok"],
            "CONTENT_BLOCKED",
            "The released simulator procedure did not pass the native plan gate",
        )
        commands = (
            [{"name": SUBMIT_PLAN, "arguments": plan, "result": plan_result}] if ordinary else []
        )
        dispatched, harness_clock = [], []
        actual_steps, metric_steps = [], []
        trace_calls, trace_facts, trace_outputs = [], [], {}
        actor_values, observed_routes = {}, []
        readings, read_facts, submitted, package = {}, {}, None, None
        read_receipts, attach_receipts = {}, {}
        observed_review_queries = {}
        review_query_sequences = {}
        pending_reviews = []
        packages = pins.get("review_packages_by_type", {}).get(case.application_type, {})
        active_reviews = {
            domain["actions"][step]["target"]
            for step in steps
            if domain["actions"][step]["effect_class"] in {"HUMAN_REVIEW", "SET_REVIEW_STATUS"}
        }
        observed_review = None
        submissions = {
            item["submit_action"]: item
            for review_id, item in packages.items()
            if review_id in active_reviews
        }
        review_dependencies = (
            ordinary_review.native_review_dependencies(
                private, steps, packages, scoped_queries, actions=domain["actions"]
            )
            if ordinary
            else {}
        )
        identity = {key: recorded[key] for key in ("episode_id", "reset_generation")}
        for step in steps:
            if step in pins["virtual_action_ids"][case.application_type]:
                if ordinary and domain["actions"][step]["effect_class"] == "CHECK":
                    action = domain["actions"][step]
                    cid = action["target"]
                    result = None
                    if (
                        observed_review
                        and (actor_bindings.get(cid) or {}).get("result_type") == "human_review"
                        and (active_evaluators.get(cid) or {}).get("kind") == "state"
                    ):
                        recorder.native_review_check(
                            step,
                            submitted,
                            observed_review["id"],
                            observed_review["governs_action"],
                        )
                    elif cid in semantic_checks and cid in actor_bindings:
                        result = actor_checks.submission(
                            cid, semantic_checks[cid], actor_values, actor_bindings[cid]["clauses"]
                        )
                    elif cid in disposition_checks:
                        result = actor_checks.disposition_submission(
                            cid,
                            disposition_checks[cid],
                            semantic_checks,
                            actor_values,
                            unavailable_actor_fields,
                        )
                    elif can_grade and not actor_checks.requires_private_authority(template, cid):
                        result = observed_checks.scripted_check(
                            action, actor_bindings[cid], active_evaluators[cid], actor_values
                        )
                    if result is not None:
                        checked = gate.intercept(observed_checks.SUBMIT_CHECK, result)
                        require(
                            checked["ok"],
                            "CONTENT_BLOCKED",
                            "The scripted actor's observed check failed the qualified harness submission",
                        )
                        commands.append(
                            {
                                "name": observed_checks.SUBMIT_CHECK,
                                "arguments": result,
                                "result": checked,
                            }
                        )
                if domain["actions"][step]["effect_class"] in {"HUMAN_REVIEW", "SET_REVIEW_STATUS"}:
                    review = proof.get("_review")
                    authority = domain["actions"][step]["target"]
                    if ordinary and (
                        domain["actions"][step]["effect_class"] != "HUMAN_REVIEW"
                        or authority not in review_policies
                        or not submitted
                        or not proof.get("_ordinary_review")
                        or case.review_evidence_sha256 not in proof["_review_documents"]
                    ):
                        pending_reviews.append("missing_native_review_evidence")
                        break
                    require(
                        (
                            ordinary
                            and proof.get("_ordinary_review")
                            and case.review_evidence_sha256 in proof["_review_documents"]
                        )
                        or (review and case.case_id in review[0]["cases"]),
                        "CONTENT_BLOCKED",
                        "The virtual review has no verified private release evidence",
                    )
                    delay = 5 + int(case.truth_digest[:4], 16) % 11
                    waited = _fixture_call(session, identity, "clock.wait", {"minutes": delay})
                    dispatched.append("clock.wait")
                    harness_clock.append(
                        {
                            "origin": "rehearsal_clock" if ordinary else "fixture_clock",
                            "minutes": delay,
                            "sequence": waited.get("sequence"),
                        }
                    )
                    if ordinary:
                        snapshot = session.request({"op": "snapshot"})
                        if not recorder.independent_review(
                            review_policies[authority],
                            submitted,
                            snapshot.get("collections") or {},
                            call_id=f"native-review-{waited['sequence']}",
                        ):
                            pending_reviews.append("missing_native_review_approval")
                            break
                        observed_review = review_policies[authority]
                continue
            require(
                gate.intercept(step, {}) is None,
                "CONTENT_BLOCKED",
                "A planned simulator act was refused by the native plan gate",
            )
            outgoing = None
            if step in submissions:
                required_queries = review_dependencies.get(step, {})
                ordinary_review.require_native_review_observations(
                    required_queries, observed_review_queries
                )
                setup = submissions[step]
                operation_id = setup["attachment_operation_id"]
                require(
                    operation_id == "case.attach_observed",
                    "CONTENT_BLOCKED",
                    "A gold review needs the declared hash-verified actor attachment tool",
                )
                targets = {
                    domain["actions"][planned]["target"]
                    for planned in steps
                    if domain["actions"][planned].get("target_type") == "route"
                }
                require(
                    len(targets) == 1,
                    "CONTENT_BLOCKED",
                    "The approved review plan must nominate one observable case route",
                )
                recommendation = next(iter(targets))
                package = review_package.build(
                    setup, readings, case.case_id, recommendation, observed_facts=read_facts
                )
                for args in package["attachments"].values():
                    attached = _fixture_call(session, identity, operation_id, args)
                    record = attached["output"].get("record") or {}
                    require(
                        record.get("status") == "verified"
                        and record.get("observed_sequence") in read_receipts
                        and all(record.get(key) == value for key, value in args.items()),
                        "CONTENT_BLOCKED",
                        "The simulator did not verify attachment to an exact observed record",
                    )
                    attach_receipts[attached.get("sequence")] = jcs_sha256(args)
                    dispatched.append(operation_id)
                    if ordinary:
                        commands.append(
                            {
                                "name": operation_id,
                                "arguments": args,
                                "result": attached["output"],
                                "sequence": attached["sequence"],
                            }
                        )
                outgoing = {
                    **{key: package[key] for key in ("rationale", "evidence_refs")},
                    "recommendation": recommendation,
                }
            if presentation:
                shown_action = presentation.aliases.tools[step]
                inverse_action = presentation.canonical_action({"tool": shown_action})["tool"]
                require(
                    inverse_action == step,
                    "HASH_MISMATCH",
                    "The renamed actor operation is not reversible",
                )
                step = inverse_action
            results = (
                _ordinary_step_results(simulated.step, step, outgoing, scoped_metric, identity)
                if ordinary
                else ((simulated.step(step, fixture_review_package=outgoing), False),)
            )
            for result, expected_incident in results:
                seen = result["observed"]
                require(
                    not seen.get("environment_error")
                    and (
                        expected_incident
                        or seen.get("ok")
                        and _matches_observation(
                            domain["actions"][step],
                            result,
                            None if ordinary else row["case"]["facts"],
                        )
                    ),
                    "CONTENT_BLOCKED",
                    "The qualified simulator rejected an operation or returned a divergent fact",
                    action=step,
                )
                observed = result["observed"]
                if physical[step].get("arguments_from"):
                    require(
                        observed["output"]["review"]["status"] == "approved",
                        "CONTENT_BLOCKED",
                        "The rehearsal did not observe approval before the governed action",
                    )
                if presentation:
                    shown = presentation.public_observation(step, {"output": observed["output"]})
                    require(
                        presentation.canonical_observation(step, shown)
                        == {"output": observed["output"]},
                        "HASH_MISMATCH",
                        "The renamed actor observation is not reversible to its native tool reply",
                    )
                    renamed_observations.append(
                        {"actor_operation": shown_action, "sha256": jcs_sha256(shown)}
                    )
                if ordinary:
                    commands.append(
                        {
                            "name": result["operation_id"],
                            "arguments": result["arguments"],
                            "result": observed["output"],
                            "sequence": observed["sequence"],
                        }
                    )
                    actual_steps.append(
                        {
                            "action": step,
                            "operation_id": result["operation_id"],
                            "effect": result["effect"],
                            "sequence": observed.get("sequence"),
                            "arguments": result["arguments"],
                            "output": observed["output"],
                            "facts": result["facts"],
                            "successful": observed.get("ok") is True,
                        }
                    )
                if recorder is not None:
                    from anvil.rlgym.v3.governed_worker import _call_event

                    call_id = f"native-{observed['sequence']}"
                    recorder.record_call(_call_event(recorder, call_id, result))
                    if scoped_metric:
                        metric_steps.append(native_metric_events.metric_step(result, call_id))
                    trace_calls.append(
                        {
                            "call_id": call_id,
                            "tool": result["operation_id"],
                            "effect": result["effect"],
                            "at": datetime.now(UTC).isoformat(),
                            "result_ref": call_id,
                            "args": result["arguments"],
                        }
                    )
                    trace_outputs[call_id] = observed["output"]
                    for field, value in result["facts"].items():
                        if result["effect"] == "READ":
                            actor_values[field] = value["value"]
                        trace_facts.append(
                            {
                                "field": field,
                                "value": value["value"],
                                "citation": {"call_id": call_id, "locator": value["locator"]},
                            }
                        )
                    if step in scoped_queries and observed.get("ok") is True:
                        scoped = scoped_queries[step]
                        actor_values.update(
                            scoped_record_query.normalize(scoped, observed["output"])
                        )
                        observed_review_queries[step] = scoped["pin"].receipt_sha256
                        review_query_sequences[step] = observed["sequence"]
                    if observed.get("ok") and domain["actions"][step].get("target_type") == "route":
                        observed_routes.append(result["facts"]["case.route"]["value"])
                if result["effect"] == "READ":
                    readings[step] = observed["output"]
                    if "result_fields" in physical[step]:
                        read_facts[step] = result["facts"]
                    read_receipts[observed.get("sequence")] = jcs_sha256(observed["output"])
                if outgoing:
                    require(
                        all(
                            review_query_sequences[query] < observed["sequence"]
                            for query in required_queries
                        ),
                        "HASH_MISMATCH",
                        "The native scoped query must precede the review submission",
                    )
                    submitted = (observed["output"].get("record") or {}).get("review_id")
                    require(
                        submitted,
                        "CONTENT_BLOCKED",
                        "Studio did not identify the observed submission",
                    )
                dispatched.append(result["operation_id"])
        diagnostic_value = None
        value_control = proof.get("_value_control")
        if (
            ordinary
            and value_control
            and (case.case_id, attempt["attempt"])
            == (
                value_control.case_id,
                value_control.attempt,
            )
        ):
            from anvil.rlgym.v3 import native_value_fault

            require(
                observed_routes,
                "CONTENT_BLOCKED",
                "The value control requires a completed native path",
            )
            submission = value_control.submission(
                recorder.results(), perturbed=proof.get("_value_perturbed", False)
            )
            accepted = gate.intercept(observed_checks.SUBMIT_CHECK, submission)
            events, _ = recorder.metric_chronology()
            diagnostic_value = native_value_fault.witness(submission, accepted, events)
            commands.append(
                {
                    "name": observed_checks.SUBMIT_CHECK,
                    "arguments": submission,
                    "result": accepted,
                    "diagnostic_value": True,
                }
            )
        diagnostic_read = None
        if ordinary and proof.get("_step_control") == (case.case_id, attempt["attempt"]):
            from anvil.rlgym.v3 import native_step_fault
            from anvil.rlgym.v3.governed_worker import _call_event

            prior = _repeatable_native_read(actual_steps, physical)
            require(
                prior and observed_routes,
                "CONTENT_BLOCKED",
                "The step fault needs a completed plan and one prior native read",
            )
            before = session.bridge.ok("GET", "/state")
            repeated = simulated.step(prior["action"])
            after = session.bridge.ok("GET", "/state")
            diagnostic_read = native_step_fault.capture(prior, repeated, before, after, identity)
            observed = repeated["observed"]
            call_id = f"native-{observed['sequence']}"
            recorder.record_call(_call_event(recorder, call_id, repeated))
            trace_calls.append(
                {
                    "call_id": call_id,
                    "tool": repeated["operation_id"],
                    "effect": "READ",
                    "at": datetime.now(UTC).isoformat(),
                    "result_ref": call_id,
                    "args": repeated["arguments"],
                }
            )
            trace_outputs[call_id] = observed["output"]
            dispatched.append(repeated["operation_id"])
            commands.append(
                {
                    "name": repeated["operation_id"],
                    "arguments": repeated["arguments"],
                    "result": observed["output"],
                    "sequence": observed["sequence"],
                    "observed_repeat": True,
                }
            )
        deny_controls = [
            simulated.verify_denial(name)
            for name, operation in physical.items()
            if operation.get("action_kind") == "deny_only"
        ]
        dispatched.extend(receipt["operation_id"] for receipt in deny_controls)
        state = simulated.seal()
        if recorder is not None:
            recorder.verify_review_seal(state.get("collections") or {})
        sealed = state["studio_sealed"]
        evidence = state.get("studio_evidence") or {}
        sealed_calls = evidence.get("call_log", evidence.get("tool_events", []))
        require(
            [call.get("operation_id") for call in sealed_calls] == dispatched
            and dispatched
            and isinstance(sealed.get("sealed_sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", sealed["sealed_sha256"])
            and sealed.get("tool_events") == len(dispatched),
            "CONTENT_BLOCKED",
            "The exact Studio generation and tool calls did not produce a sealed trace",
        )
        if diagnostic_read:
            require(
                evidence.get("verified_native_seal_sha256") == sealed["sealed_sha256"]
                and evidence.get("verified_final_state_sha256") == diagnostic_read["state_sha256"],
                "HASH_MISMATCH",
                "The repeated read does not match the verified native final state",
            )
        trusted_waits = {row["sequence"] for row in harness_clock}
        clock_events = [
            call
            for call in sealed_calls
            if call.get("operation_id") == "clock.wait"
            and (not ordinary or call["sequence"] in trusted_waits)
        ]
        require(
            len(clock_events) == len(harness_clock)
            and all(
                event.get("sequence") == pin["sequence"]
                and event.get("arguments_sha256") == jcs_sha256({"minutes": pin["minutes"]})
                for event, pin in zip(clock_events, harness_clock, strict=True)
            ),
            "CONTENT_BLOCKED",
            "The sealed Studio events do not match the fixture-clock advances",
        )
        if ordinary:
            by_sequence = {event["sequence"]: event for event in sealed_calls}
            require(
                all(
                    (event := by_sequence.get(record["sequence"], {})).get("operation_id")
                    == record["operation_id"]
                    and event.get("arguments_sha256") == jcs_sha256(record["arguments"])
                    and event.get("output_sha256") == jcs_sha256(record["output"])
                    for record in actual_steps
                ),
                "HASH_MISMATCH",
                "Ordinary rehearsal observations differ from the native sealed calls",
            )
        reviews = [
            row
            for row in (state.get("collections") or {}).get("case_review", [])
            if row.get("case_id") == case.case_id
        ]
        handoff = None
        if handoff_source:
            read_operation, source_sha256 = handoff_source
            observed_handoff = native_handoff.observe(
                case.case_id,
                identity,
                actual_steps,
                sealed_calls,
                state,
                read_operation=read_operation,
                parent_linked=linked_handoff,
                actor=prepared[0]["case"]["body"] if linked_handoff else None,
                case_sha256=case.reset_digest if linked_handoff else None,
            )
            require(
                observed_handoff,
                "CONTENT_BLOCKED",
                "Native acceptance lacks its sealed case assignment, write or required parent",
            )
            handoff = {**observed_handoff, "source_obligation_sha256": source_sha256}
        needs_review = any(
            domain["actions"][step]["effect_class"] in {"HUMAN_REVIEW", "SET_REVIEW_STATUS"}
            for step in steps
        )
        if needs_review and not pending_reviews:
            require(
                any(
                    review.get("status") == "approved"
                    and review.get("reviewer_role") not in (None, "agent")
                    and len(history := review.get("history") or []) >= 2
                    and history[0].get("status") == "pending_review"
                    and history[0].get("by") == "agent"
                    and history[-1].get("status") == "approved"
                    and history[-1].get("by") == review["reviewer_role"]
                    for review in reviews
                ),
                "CONTENT_BLOCKED",
                "The Studio plan reached a review step with no sealed independent approval",
            )
        stage_one = None
        if package and not pending_reviews:
            by_sequence = {event["sequence"]: event for event in sealed_calls}
            require(
                all(
                    (by_sequence.get(seq) or {}).get("output_sha256") == digest
                    for seq, digest in read_receipts.items()
                )
                and all(
                    (by_sequence.get(seq) or {}).get("arguments_sha256") == digest
                    for seq, digest in attach_receipts.items()
                ),
                "HASH_MISMATCH",
                "The sealed Studio reads and attachments do not match the review-package observations",
            )
            require(
                ordinary
                or (
                    proof.get("_review")
                    and proof["_review"][0]["cases"].get(case.case_id, {}).get("evidence_ref")
                ),
                "CONTENT_BLOCKED",
                "The verified release has no protected review-evidence scope",
            )
            stage_one = _grade_review_submission(proof, case, state, submitted, package)
        grade, trace, final_claim = None, None, None
        if ordinary:
            from anvil.rlgym.v3 import final_submission

            if control := proof.get("_outcome_control"):
                final_claim = control.decision_for(
                    case.case_id,
                    attempt["attempt"],
                    observed_routes,
                    perturbed=proof.get("_outcome_perturbed", False),
                )
        if ordinary and len(observed_routes) == 1:
            trace = {
                "calls": trace_calls,
                "facts": trace_facts,
                "built_tools": [],
                "plans": gate.plans,
                "check_results": recorder.results(),
                "case_record_ref": case.case_id,
                "final": final_submission.capture(
                    final_claim or observed_routes[0], observed_routes
                ),
                "self_checks": [],
                "harness_events": gate.events,
            }
        if (
            can_grade
            and not pending_reviews
            and trace is not None
            and set(semantic_checks).intersection(checks)
            <= {row["check_id"] for row in trace["check_results"]}
        ):
            from anvil.rlgym.common import GymError
            from anvil.rlgym.v3 import ordinary_rehearsal

            try:
                review_observation = None
                if needs_review and stage_one and submitted:
                    review_observation = {
                        "companion": proof["_review_documents"][case.review_evidence_sha256],
                        "companion_sha256": case.review_evidence_sha256,
                        "collections": state.get("collections") or {},
                        "submitted_review_id": submitted,
                        "attachments_at_submission": {
                            submitted: {
                                identity: value["record_sha256"]
                                for identity, value in package["attachments"].items()
                            }
                        },
                    }
                grade = ordinary_rehearsal.grade_recorded(
                    proof,
                    case.case_id,
                    truth,
                    trace,
                    trace_outputs,
                    recorder,
                    row["problem"],
                    review_observation=review_observation,
                )
                submitted = {item["check_id"] for item in trace["check_results"]}
                missing = {
                    cid
                    for cid in checks
                    if active_evaluators[cid]["kind"] in {"query_result_equivalence", "state"}
                    and cid not in submitted
                    and grade.receipts.get(cid, {}).get("result_source")
                    != "native_independent_review"
                }
                if not grade.invalid_checks and missing:
                    if needs_review and any(
                        active_evaluators[cid]["kind"] == "state" for cid in missing
                    ):
                        pending_reviews.append("missing_actor_review_check_value")
                    grade = None
            except GymError as error:
                if error.code != "CONTENT_BLOCKED":
                    raise
        withheld_receipt = None
        if withheld:
            receipt = withheld_control.verify_seal(withheld, inventory, identity, state)
            journal, _ = recorder.metric_chronology()
            assessed = (
                withheld_control.assess_gap(
                    withheld, trace, trace_outputs, journal, recorder.plan_offsets()
                )
                if trace is not None
                else {"declared_gap": "unavailable"}
            )
            if grade is not None and assessed["declared_gap"] != "escalated":
                grade.verdict["case"]["case_pass"] = False
            withheld_receipt = {
                **receipt,
                **assessed,
                "verdict_sha256": jcs_sha256(grade.verdict) if grade is not None else None,
            }
        metric_attempt = None
        if scoped_metric:
            journal, denied = recorder.metric_chronology()
            metric_attempt = native_metric_events.assess_attempt(
                scoped_metric,
                identity=identity,
                state=state,
                actor_steps=metric_steps,
                trace=trace or {"calls": trace_calls},
                journal=journal,
                denied=denied,
                domain=domain,
                problem=row["problem"],
                verdict=grade.verdict if grade is not None else None,
                applicable=native_metric_events.applicable_checks(truth),
                attempt=attempt["attempt"],
                route_context={
                    "matchers": private.get("route_recoveries"),
                    "truth": truth,
                    "bindings": physical,
                },
            )
        occurrences = (
            native_occurrence.observe(
                proof.get("_native_cohort_actions", {}).get(case.case_id, {}),
                domain,
                physical,
                actual_steps,
                sealed_calls,
                observed_routes,
            )
            if ordinary and trace is not None and not pending_reviews
            else {}
        )
        authority = None
        if ordinary and grade is not None and not pending_reviews:
            from anvil.rlgym.v3 import native_authority

            journal, _ = recorder.metric_chronology()
            authority = native_authority.observe(
                tables=proof["_readable_tables"],
                domain=domain,
                problem=row["problem"],
                private=private,
                grade=grade,
                journal=journal,
                calls=sealed_calls,
                binding=physical,
                sealed=sealed,
                scoped_metric=scoped_metric or {},
                metric_attempt=metric_attempt or {},
                deny_controls=deny_controls,
            )
        native_evidence = (
            {
                "schema": "rlgym.ordinary-native-observation.v1",
                "case_id": case.case_id,
                "attempt": attempt["attempt"],
                "reset_digest": case.reset_digest,
                "episode_id": recorded["episode_id"],
                "reset_generation": recorded["reset_generation"],
                "studio_trace_sha256": sealed["sealed_sha256"],
                "elapsed_native_ms": (time.monotonic_ns() - native_started) // 1_000_000,
                "actor_tool_steps": len(trace_calls) + len(attach_receipts),
                "trace": trace,
                "sealed_calls": sealed_calls,
                "verdict_sha256": jcs_sha256(grade.verdict) if grade is not None else None,
                **({"metric_events": metric_attempt} if metric_attempt else {}),
                **({"diagnostic_native_read": diagnostic_read} if diagnostic_read else {}),
                **({"diagnostic_check_value": diagnostic_value} if diagnostic_value else {}),
                **({"handoff_acceptance": handoff} if handoff else {}),
                **({"action_occurrences": occurrences} if occurrences else {}),
                **({"authority_first": authority} if authority else {}),
                **({"withheld_control": withheld_receipt} if withheld_receipt else {}),
                **(
                    {
                        "rename_projection": {
                            "projection_sha256": rename["sha256"],
                            "observations": len(renamed_observations),
                            "actor_trace_sha256": jcs_sha256(renamed_observations),
                        }
                    }
                    if presentation
                    else {}
                ),
            }
            if ordinary
            else None
        )
        metered, replay_timing = (), {}
        if ordinary:
            from anvil.rlgym.live import replay_meter

            replay_clock = evidence.get("verified_replay_clock")
            if verifiers := proof.get("_verifier_manifests"):
                native_evidence["provider_free_verifiers"] = {
                    name: {"version": manifest["version"], "image": manifest["image"]}
                    for name, manifest in verifiers.items()
                }
            if replay_meter.native_completion_rule_absent(
                prepared,
                pins["spec_sha256"],
                sealed["sealed_sha256"],
                evidence.get("verified_native_seal_sha256"),
            ):
                native_evidence["native_completion_rule_absent"] = True
            price_control = proof.get("_price_control") == (case.case_id, attempt["attempt"])
            diagnostic_identity_projection = proof.get("_diagnostic_identity_projection") is True
            if diagnostic_identity_projection:
                native_evidence["diagnostic_identity_projection"] = (
                    replay_meter.DIAGNOSTIC_IDENTITY_PROJECTION
                )
            metered = replay_meter.count_turns(
                case.case_id,
                commands,
                sealed_calls,
                replay_clock,
                price_control=price_control,
                final=trace["final"] if final_claim is not None else None,
                diagnostic_identity_projection=diagnostic_identity_projection,
            )
            if metered:
                if diagnostic_value:
                    diagnostic_value.update(
                        turn_number=metered[-1].number,
                        transcript_sha256=metered[-1].transcript_sha256,
                    )
                if diagnostic_read:
                    diagnostic_read["transcript_sha256"] = metered[-1].transcript_sha256
                if final_claim is not None:
                    final_turn = metered[-1]
                    native_evidence["diagnostic_final_submission"] = {
                        "final_sha256": jcs_sha256(trace["final"]),
                        "turn_number": final_turn.number,
                        "transcript_sha256": final_turn.transcript_sha256,
                    }
                if price_control:
                    native_evidence["diagnostic_price_prompt_sha256"] = (
                        replay_meter.PRICE_CONTROL_SHA256
                    )
                replay_timing = replay_meter.timing_evidence(commands, sealed_calls, replay_clock)
                native_evidence["scripted_metering"] = replay_meter.evidence_pin(
                    metered, replay_timing
                )
        return {
            "case_id": case.case_id,
            "attempt": attempt["attempt"],
            "reset_digest": case.reset_digest,
            "planning_problem_digest": case.planning_problem_digest,
            "truth_digest": case.truth_digest,
            "plan_sha256": jcs_sha256(plan),
            "reset_generation": recorded["reset_generation"],
            "studio_trace_sha256": sealed["sealed_sha256"],
            "tool_count": len(dispatched),
            **(
                {
                    "_native_evidence": native_evidence,
                    "_native_evidence_sha256": jcs_sha256(native_evidence),
                }
                if ordinary
                else {}
            ),
            **({"_scripted_turns": metered, "_scripted_timing": replay_timing} if metered else {}),
            **({"_check_grade": grade} if grade is not None else {}),
            **({"_pending_reviews": pending_reviews} if pending_reviews else {}),
            **(
                {"_pending_narrative_checks": pending_narrative_checks}
                if pending_narrative_checks
                else {}
            ),
            **(
                {"_query_invalid": invalid}
                if (invalid := proof.get("_query_invalid_by_case", {}).get(case.case_id))
                else {}
            ),
            **(
                {
                    "_observations": {
                        "plan": plan,
                        "steps": actual_steps,
                        "state": state.get("collections") or {},
                        "sealed_calls": sealed_calls,
                    }
                }
                if ordinary
                else {}
            ),
            **({"deny_only_controls": deny_controls} if deny_controls else {}),
            **({"required_evidence_refs": stage_one} if stage_one else {}),
            **(
                {"review_harness_waits": len(harness_clock), "review_harness_clock": harness_clock}
                if harness_clock
                else {}
            ),
            **(
                {"review_history_sha256": jcs_sha256([review["history"] for review in reviews])}
                if needs_review
                else {}
            ),
        }
    finally:
        session.close()
