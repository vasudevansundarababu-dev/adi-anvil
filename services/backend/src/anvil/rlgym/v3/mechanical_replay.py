"""Verify and exercise the exact Studio release in an isolated provider-free dry run."""

import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from anvil.rlgym import integrations
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.runs import content, images, openenv
from anvil.rlgym.v3 import case_manifest, fixture_trace, run_pins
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
            if actions[step]["effect_class"] == "HUMAN_REVIEW"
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
    documents = {
        pin[key] for pin in expected.values() for key in ("case_truth_ref", "template_ref")
    }
    payload, digest = integrations.studio_fixture_review(release)
    require(
        set(payload) == {"schema_version", "cases", "documents"}
        and payload["schema_version"] == "adi.fixture-review-inputs.v1"
        and payload["cases"] == expected
        and isinstance(payload["documents"], dict)
        and payload["documents"].keys() == documents
        and all(jcs_sha256(body) == sha for sha, body in payload["documents"].items()),
        "HASH_MISMATCH",
        "The protected Studio reviewer inputs differ from the released case and template pins",
    )
    return payload, digest


def exercise(proof):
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
        container, _ = openenv.start_instance(
            f"g3rm-{uuid4().hex[:16]}", env, image, True, **options
        )
        try:
            return [
                _exercise_case(container, recipe, proof, case, attempt, row, reset)
                for case, line, row, reset in proof["_cases"]
                for attempt in line["attempts"]
            ]
        finally:
            images.stop_instance(container)


def _matches_observation(action, result, expected_facts):
    if result["effect"] == "READ":
        return all(
            field in expected_facts
            and jcs_sha256(fact["value"]) == jcs_sha256(expected_facts[field])
            for field, fact in result["facts"].items()
        )
    if action.get("target_type") == "route":
        return (result["facts"].get("case.route") or {}).get("value") == action["target"]
    return True


def _exercise_case(container, recipe, proof, case, attempt, row, prepared):
    artifact = proof["_artifact"]
    pins = artifact["environment_action_bindings"]
    session = openenv.OpenEnvSession(container, recipe, time.monotonic() + 90)
    try:
        simulated = BoundOpenEnv(
            session,
            artifact=artifact,
            artifact_sha256=proof["_artifact_sha256"],
            pins=pins,
            case_type=case.application_type,
            synthetic=False,
        )
        recorded = simulated.reset(case.case_id, prepared, case_sha256=case.reset_digest)
        truth = row["truth"]
        domain = artifact["domains"][case.application_type]
        steps = truth["valid_plan"]["steps"]
        checks = [item["check_id"] for item in truth["expected"] if item["applies"]]
        deferred = [cid for cid in checks if f"check:{cid}" not in steps]
        physical = pins["by_type"][case.application_type]
        effects = {name: {"effect": item["effect_class"]} for name, item in physical.items()}
        gate = PlanGate(effects, domain, row["problem"])
        plan = fixture_trace._plan(steps, domain, checks, deferred, truth["decision"])
        require(
            gate.intercept(SUBMIT_PLAN, plan)["ok"],
            "CONTENT_BLOCKED",
            "The released simulator procedure did not pass the native plan gate",
        )
        dispatched, harness_clock = [], []
        for step in steps:
            if step in pins["virtual_action_ids"][case.application_type]:
                if domain["actions"][step]["effect_class"] == "HUMAN_REVIEW":
                    review = proof.get("_review")
                    require(
                        review and case.case_id in review[0]["cases"],
                        "CONTENT_BLOCKED",
                        "The virtual review has no verified private fixture source",
                    )
                    delay = 5 + int(case.truth_digest[:4], 16) % 11
                    waited = session.request(
                        {"op": "call", "tool": "clock.wait", "args": {"minutes": delay}}
                    )
                    require(
                        waited.get("ok")
                        and waited.get("studio_trace_identity")
                        == {key: recorded[key] for key in ("episode_id", "reset_generation")},
                        "CONTENT_BLOCKED",
                        "The trusted clock advance did not apply to the exact reviewer reset",
                    )
                    dispatched.append("clock.wait")
                    harness_clock.append(
                        {
                            "origin": "fixture_clock",
                            "minutes": delay,
                            "sequence": waited.get("sequence"),
                        }
                    )
                continue
            require(
                gate.intercept(step, {}) is None,
                "CONTENT_BLOCKED",
                "A planned simulator act was refused by the native plan gate",
            )
            result = simulated.step(step)
            require(
                result["observed"].get("ok")
                and not result["observed"].get("environment_error")
                and _matches_observation(domain["actions"][step], result, row["case"]["facts"]),
                "CONTENT_BLOCKED",
                "The qualified simulator rejected an operation or returned a divergent fact",
                action=step,
            )
            dispatched.append(result["operation_id"])
        state = simulated.seal()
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
        clock_events = [call for call in sealed_calls if call.get("operation_id") == "clock.wait"]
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
        reviews = [
            row
            for row in (state.get("collections") or {}).get("case_review", [])
            if row.get("case_id") == case.case_id
        ]
        needs_review = any(
            domain["actions"][step]["effect_class"] in {"HUMAN_REVIEW", "SET_REVIEW_STATUS"}
            for step in steps
        )
        if needs_review:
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
