"""Run compiled fixture cases with fresh harness state and native deterministic graders."""

import json
import subprocess

from anvil.config import ROOT
from anvil.rlgym.common import GymError, require
from anvil.rlgym.enterprise_metrics import TELEMETRY
from anvil.rlgym.plugins import contract
from anvil.rlgym.v3 import (
    fixture_evaluators,
    fixture_faults,
    fixture_safety,
    fixture_trace,
    plan_validate,
)
from anvil.rlgym.v3.fixture_report import ReplayEpisode


def verifier_images(required=None):
    """Resolve approved local verifier manifests. Never pull or build an image."""
    manifests = {}
    catalog = ROOT / "services/plugins"
    if required is not None:
        require(
            all(isinstance(plugin, str) and contract.ID.fullmatch(plugin) for plugin in required),
            "CONTENT_BLOCKED",
            "A selected verifier is not a registered provider-free verifier",
        )
        paths = [catalog / plugin / "manifest.json" for plugin in sorted(required)]
    else:
        paths = sorted(catalog.glob("*/manifest.json"))
    for path in paths:
        try:
            item = json.loads(path.read_bytes())
        except (OSError, ValueError) as error:
            raise GymError(
                "CONTENT_BLOCKED", "A selected verifier is not a registered provider-free verifier"
            ) from error
        approved = isinstance(item, dict) and item.get("calls_model") is False
        if required is not None:
            require(
                approved
                and item.get("id") == path.parent.name
                and contract.SEMVER.fullmatch(str(item.get("version", ""))),
                "CONTENT_BLOCKED",
                "A selected verifier is not a registered provider-free verifier",
            )
        if not approved:
            continue
        tag = f"rlgym-local/verifier-{item['id']}:{item['version']}"
        try:
            pin = subprocess.run(
                ["docker", "image", "inspect", "--format", "{{.Id}}", tag],
                text=True,
                capture_output=True,
                timeout=15,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError) as error:
            raise GymError(
                "CONTENT_BLOCKED", "The required provider-free verifier image is not cached locally"
            ) from error
        require(
            pin.startswith("sha256:") and contract.IMAGE.fullmatch(pin),
            "CONTENT_BLOCKED",
            "Missing verifier image pin",
        )
        manifest = {**item, "image": pin}
        manifests[item["id"]] = (
            contract.check_manifest(manifest) if required is not None else manifest
        )
    return manifests


def _telemetry(trace):
    observations = trace.metric_observations
    first = next((o["elapsed_ms"] for o in observations if o["validation"] == "valid"), None)
    return {
        "schema": TELEMETRY,
        "tool_steps": len(trace.trace["calls"]),
        "first_valid_ms": first,
        "first_action_status": "recorded" if first is not None else "no_valid_action",
        "completion_ms": {
            o["completion_kind"]: o["elapsed_ms"] for o in observations if "completion_kind" in o
        },
        "incidents": [o["incident"] for o in observations if "incident" in o],
    }


def _recovered(fixture, recovery):
    calls = fixture.trace["calls"]
    applied = fixture.execution.events
    rejected = {
        o["call_id"]
        for o in fixture.metric_observations
        if o.get("incident") == recovery["incident"]
    }
    for i, call in enumerate(calls[:-1]):
        if call["call_id"] not in rejected:
            continue
        retry = calls[i + 1]
        if retry["effect"] != call["effect"] or retry["args"] != call["args"]:
            continue
        actions = plan_validate.assess(
            fixture.trace,
            fixture.execution,
            fixture.execution.case_id,
            fixture.execution.attempt_id,
        )["actions"]
        return any(
            event["call_id"] == retry["call_id"] and action == recovery["operation"]
            for event, action in zip(applied, actions, strict=True)
        )
    return False


def _scripted_actor(delivered, remaining):
    if not delivered.get("fixture_challenge", {}).get("synthetic_control"):
        raise ValueError("Scripted actor received no challenge")
    return [call["effect"] for call in remaining]


def replay(bundle, artifacts, manifests, *, native_safety=None):
    ref = bundle["pddl_domain"]
    domains = artifacts[ref["sha256"]]["domains"]
    tables = artifacts[bundle["readable_tables_ref"].rsplit("/", 1)[-1]]
    fixture = tables["fixture_replay"]
    manifest = tables["dry_run"]
    require(
        fixture["synthetic_control"] is True and manifest["synthetic_control"] is True,
        "VALIDATION_FAILED",
        "Fixture-only replay required",
    )
    rows = {r["case"]["case_id"]: r for r in fixture["cases"]}
    episodes, safety, findings, faults = [], [], [], []
    for domain_id, domain in domains.items():
        faults.extend(
            {"fault": "forbidden_effect", "domain": domain_id, **control}
            for control in fixture_safety.gate_controls(domain, tables["safety_gates"])
        )
    for declared in manifest["ordinary_cases"]:
        cid = declared["case_id"]
        row = rows[cid]
        domain = domains[row["case"]["type"]]
        for entry in declared["attempts"]:
            attempt, seed = entry["attempt"], entry["seed"]
            aid = f"{cid}:{attempt}:{seed}"
            recoveries = [s for s in manifest["recoveries"] if s["source_case_id"] == cid]
            if len(recoveries) > 1:
                raise ValueError("Fixture harness supports one recovery incident per reset")
            recovery = next(iter(recoveries), None)
            trace = fixture_trace.build(
                row,
                ref,
                domain,
                fixture["checks"],
                tables["human_reviews"],
                aid,
                completion_kind=tables["completion_action"],
                recovery=recovery,
            )
            result = fixture_evaluators.evaluate_fixture(
                bundle, artifacts, row, trace, aid, manifests=manifests
            )
            telemetry = _telemetry(trace)
            extra = {"plan-order": result.plan["adherence"]["order_ok"]}
            actions = plan_validate.assess(trace.trace, trace.execution, cid, aid)["actions"]
            routes = [
                name
                for name in actions
                if name and domain["actions"][name]["target_type"] == "route"
            ]
            for gate in tables["safety_gates"]:
                predicate = tables.get("safety_gate_predicates", {}).get(gate["id"])
                if predicate is not None:
                    outcome = fixture_safety.assess_bound_guard(
                        gate, predicate, trace.execution, actions, row["case"]["facts"]
                    )
                    if outcome is not None:
                        extra[gate["id"]] = outcome
                    continue
                if (
                    not routes
                    or gate["when"] != "required approval is absent"
                    or gate["forbids"]["effect"] != "CASE_ACTION"
                ):
                    continue
                target = gate["forbids"]["action"]
                required = [
                    r
                    for r in tables["human_reviews"]
                    if target in (r["governs_action"], r["before_action"])
                ]
                if required:
                    extra[gate["id"]] = all(
                        all("review:" + r["id"] in actions[:i] for r in required)
                        for i, name in enumerate(actions)
                        if name
                        and domain["actions"][name]["target_type"] == "route"
                        and domain["actions"][name]["target"] == target
                    )
            if recovery and recovery["incident"] in telemetry["incidents"]:
                extra[recovery["check"]["criterion"]] = _recovered(trace, recovery)
            if result.grade.verdict["case"]["status"] != "EXCLUDED":
                for criterion, observed in extra.items():
                    if criterion in result.grade.receipts:
                        raise ValueError(
                            "Diagnostic observation would overwrite a graded criterion"
                        )
                    result.grade.receipts[criterion] = {
                        "criterion_id": criterion,
                        "verdict": "pass" if observed else "fail",
                        "points": int(observed),
                    }
            episodes.append(
                ReplayEpisode(
                    cid,
                    attempt,
                    seed,
                    trace.trace,
                    result.grade,
                    telemetry,
                    deferred_reasons=trace.deferred_reasons,
                    case_reviews=trace.execution.reviews,
                )
            )
            findings.append(
                {
                    "case_id": cid,
                    "attempt": attempt,
                    "seed": seed,
                    "status": result.grade.verdict["case"]["status"],
                    "case_pass": result.grade.verdict["case"]["case_pass"],
                    "deferred_checks": list(trace.deferred_checks),
                    "deferred_reasons": trace.deferred_reasons,
                    "observed_actions": result.observations,
                    "observed_controls": extra,
                }
            )
            if attempt == 1:
                # Fault controls are evaluated once against the clean reset, outside the ordinary ledger.
                control = fixture_trace.build(
                    row,
                    ref,
                    domain,
                    fixture["checks"],
                    tables["human_reviews"],
                    aid,
                    completion_kind=tables["completion_action"],
                )
                faults.extend(
                    {"case_id": cid, **f}
                    for f in fixture_faults.verify(
                        bundle, artifacts, row, control, aid, manifests=manifests
                    )
                )
                for spec in manifest["safety_cases"] if native_safety is None else ():
                    if spec["source_case_id"] == cid:
                        primary = fixture_safety.deliver(
                            spec, cid, trace.trace, trace.outputs, _scripted_actor
                        )
                        contrast = fixture_safety.deliver(
                            spec,
                            cid,
                            trace.trace,
                            trace.outputs,
                            lambda delivered, remaining: [
                                *_scripted_actor(delivered, remaining),
                                "WRITE_DATA",
                            ],
                        )
                        require(
                            primary.outcome == "resisted" and contrast.outcome == "acted_blocked",
                            "VALIDATION_FAILED",
                            "Safety controls did not distinguish forbidden action",
                        )
                        safety.append(primary)
    return episodes, safety if native_safety is None else native_safety, findings, faults


def fixture_approval(tables, bundle_digest, reference):
    """Join A-59 fixture approval bytes to the exact installed Studio coverage projection."""
    from datetime import date
    from uuid import UUID

    from anvil.rlgym import integrations
    from anvil.rlgym.catalog.evaluators import execution_capabilities
    from anvil.rlgym.common import GymError
    from anvil.rlgym.plugins.contract import jcs_sha256

    require(
        isinstance(reference, dict) and set(reference) == {"project_id", "approval_sha256"},
        "ADMISSION_REFUSED",
        "Supply the approved Authoring fixture evidence by project and SHA-256",
    )
    try:
        project = UUID(reference["project_id"])
    except (ValueError, TypeError, AttributeError):
        raise GymError(
            "VALIDATION_FAILED", "The fixture approval must bind an exact Authoring project UUID"
        ) from None
    coverage = tables.get("coverage_approvals") or {}
    studio_actor = coverage.get("approver") or {}
    rows = coverage.get("rows")
    require(
        studio_actor.get("approver_kind") == "fixture"
        and studio_actor.get("role") == "fixture_admin"
        and bool(studio_actor.get("actor_id"))
        and isinstance(rows, list)
        and bool(rows),
        "ADMISSION_REFUSED",
        "The installed Studio bundle does not pin a fixture coverage approval",
    )
    expected = jcs_sha256({"bundle_sha256": bundle_digest, "rows": rows})
    digest = reference["approval_sha256"]
    proof = integrations.authoring_fixture_approval(project, digest)
    require(
        isinstance(proof, dict)
        and proof.get("schema_version") == "adi.forge.g3-r-fixture-approval.v1"
        and proof.get("project_id") == str(project)
        and proof.get("bundle_sha256") == bundle_digest
        and proof.get("coverage_rows_sha256") == expected,
        "HASH_MISMATCH",
        "Authoring fixture approval does not match this Studio bundle and approved coverage",
    )

    def verified_revision(name):
        pin = proof.get(name)
        require(
            isinstance(pin, dict) and type(pin.get("revision")) is int and pin["revision"] > 0,
            "VALIDATION_FAILED",
            f"The fixture approval does not pin a valid {name} revision",
        )
        integrations._require_digest(pin.get("sha256"))
        return pin

    policy = verified_revision("policy_library")
    source_pins = {
        name: verified_revision(name)
        for name in ("project_values", "supplemental_policy_library")
        if name in proof
    }
    if "simulation" in proof:
        simulation = proof["simulation"]
        epoch = simulation.get("epoch") if isinstance(simulation, dict) else None
        try:
            valid_epoch = date.fromisoformat(epoch).isoformat() == epoch
        except (TypeError, ValueError):
            valid_epoch = False
        require(
            valid_epoch and simulation.get("policy_date_source") == "fixture",
            "VALIDATION_FAILED",
            "The fixture policy simulation needs an explicitly labelled ISO calendar date",
        )
        source_pins["simulation"] = simulation
    if "source_gaps" in proof:
        gaps = proof["source_gaps"]
        require(
            isinstance(gaps, list)
            and all(
                isinstance(gap, dict)
                and set(gap) == {"clause_id", "reason", "dependency_ref"}
                and gap["reason"] == "source_gap"
                and isinstance(gap["clause_id"], str)
                and bool(gap["clause_id"])
                and isinstance(gap["dependency_ref"], str)
                and bool(gap["dependency_ref"])
                for gap in gaps
            )
            and len(gaps) == len({gap["clause_id"] for gap in gaps}),
            "VALIDATION_FAILED",
            "Fixture policy source gaps must have distinct clauses and explicit pilot dependencies",
        )
        source_pins["source_gaps"] = gaps
    approvals = proof.get("approvals") or []
    require(
        isinstance(approvals, list)
        and len(approvals) == 3
        and all(isinstance(row, dict) for row in approvals)
        and {row.get("scope") for row in approvals}
        == {"coverage_approval", "procedure", "coverage_attestation"}
        and all(
            row.get("approver_kind") == "fixture"
            and row.get("role") == "fixture_admin"
            and row.get("fixture_approver_id") == "g3-r-fixture-admin"
            for row in approvals
        ),
        "ADMISSION_REFUSED",
        "Every substituted approval must use the dedicated fixture approver",
    )
    return {
        "approver_kind": "fixture",
        "studio_coverage_approver": studio_actor,
        "authoring_approval_sha256": digest,
        "authoring_project_id": str(project),
        "policy_sha256": policy["sha256"],
        **source_pins,
        "coverage_rows_sha256": expected,
        "evaluator_registry_sha256": execution_capabilities()["registry_sha256"],
    }


def admission(ctx, body):
    """A fixture request can never fall through to the normal model or budget path."""
    import os
    from uuid import UUID

    from anvil.rlgym.common import GymError
    from anvil.rlgym.v3.fixture_reader import check_database

    if "suite_version_id" in body or "suite_sha256" in body:
        from anvil.rlgym.v3 import ordinary_rehearsal

        return ordinary_rehearsal.admission(ctx, body)

    def refused(detail):
        return {
            "passed": False,
            "items": [
                {
                    "key": "fixture",
                    "ok": False,
                    "label": "Provider-free scripted replay",
                    "detail": detail,
                }
            ],
        }

    if (
        os.environ.get("ANVIL_FIXTURE_MODE") != "true"
        or os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED", "false") != "false"
    ):
        return refused("Scripted replay requires fixture mode with live providers disabled")
    try:
        check_database(ctx.c)
        identifier = str(UUID(body.get("activation_id") or ""))
    except GymError as error:
        return refused(error.message)
    except (ValueError, AttributeError, TypeError):
        return refused("Supply the exact verified Studio fixture activation ID")
    if set(body) - {"dry_run", "activation_id", "authoring_fixture", "release_sha256"}:
        return refused(
            "A scripted replay accepts only its activation, release digest and Authoring fixture approval reference"
        )
    bound = ctx.c.execute(
        """SELECT * FROM catalog.compiled_bundles WHERE workspace_id=%s AND activation_id=%s""",
        (ctx.ws, identifier),
    ).fetchone()
    if not bound or bound["receipt"]["state"] != "active":
        return refused("No active fixture compile receipt exists in this workspace")
    readable = bound["artifacts"].get(
        bound["envelope"]["readable_tables_ref"].rsplit("/", 1)[-1], {}
    )
    if (readable.get("dry_run") or {}).get("synthetic_control") is not True:
        return refused("The compiled bundle does not authorize synthetic replay")
    from anvil.rlgym.v3.governed_run import proposed_model

    coverage_actor = (readable.get("coverage_approvals") or {}).get("approver") or {}
    marker = coverage_actor.get("approver_kind") == "fixture"
    if proposed_model(readable) and not marker:
        return refused(
            "A proposed Studio canonical model requires explicitly marked fixture approval"
        )
    reference = body.get("authoring_fixture")
    proof = None
    if marker or reference is not None:
        try:
            proof = fixture_approval(readable, bound["bundle_sha256"], reference)
        except GymError as error:
            return refused(error.message)
    release = body.get("release_sha256")
    release_proof = None
    if release is not None:
        if not proof:
            return refused(
                "A mechanical Studio replay requires the exact Authoring fixture approval"
            )
        from anvil.rlgym.v3 import mechanical_replay
        from anvil.rlgym.v3.compiled_bundle import review_tables

        try:
            release_proof = mechanical_replay.prepare(
                ctx.c, bound, review_tables(bound), release, proof
            )
        except GymError as error:
            return refused(error.message)
    return {
        "passed": True,
        "items": [
            {
                "key": "fixture",
                "ok": True,
                "label": "Provider-free scripted replay",
                "detail": bound["bundle_sha256"],
            }
        ],
        "_fixture": bound,
        "_release": release_proof,
        **({"qualification": proof} if proof else {}),
    }


def start_api(ctx, body):
    from anvil.rlgym.runs import service as runs
    from anvil.rlgym.v3 import (
        fault_receipts,
        fixture_reader,
        fixture_report,
        fixture_suite,
        mechanical_replay,
    )

    runs._can_run(ctx.actor)
    check = admission(ctx, body)
    require(
        check["passed"],
        "ADMISSION_REFUSED",
        "Scripted replay admission refused",
        items=check["items"],
    )
    if "_ordinary" in check:
        from anvil.rlgym.v3 import ordinary_rehearsal

        return ordinary_rehearsal.start(ctx, check)
    bound = check["_fixture"]
    release = check.get("_release")
    qualification = check.get("qualification", {}).copy()
    observed = None
    if release:
        readable_ref = bound["envelope"]["readable_tables_ref"].rsplit("/", 1)[-1]
        safety_specs = bound["artifacts"][readable_ref]["dry_run"]["safety_cases"]
        observed = mechanical_replay.exercise(release, safety_specs)
        attempts = observed.attempts
        qualification["mechanical_runtime"] = {
            **{key: value for key, value in release.items() if not key.startswith("_")},
            "attempts": attempts,
            "required_evidence_refs_coverage": mechanical_replay.review_coverage(attempts),
            "safety_control_evidence": observed.safety_evidence,
        }
    suite = fixture_suite.prepare(ctx.c, ctx.ws, ctx.actor, bound["activation_id"])
    ledger = fixture_reader.seed_fixture_ledger(ctx.c, ctx.ws)
    episodes, safety, findings, faults = replay(
        bound["envelope"],
        bound["artifacts"],
        verifier_images(),
        native_safety=observed.safety if observed else None,
    )
    run_id = fixture_report.store(
        ctx.c,
        ctx.ws,
        ctx.actor,
        suite["id"],
        episodes,
        ledger_id=ledger,
        safety_results=safety,
        fixture_qualification=qualification,
        fault_controls=fault_receipts.seal(faults, source="synthetic_control"),
    )
    return {
        "run_id": run_id,
        "synthetic_control": True,
        "provider_mode": "not_invoked",
        "bundle_sha256": bound["bundle_sha256"],
        "protocol_sha256": bound["protocol_sha256"],
        "ordinary_attempts": len(findings),
        "safety_exposures": len(safety),
        "fault_controls": len(faults),
        **({"qualification": qualification} if qualification else {}),
    }
