"""Normal v3 run dispatch. A governed project never enters the legacy launcher."""

import os
import re
from decimal import Decimal, InvalidOperation

from anvil import config
from anvil.rlgym.common import GymError, require
from anvil.rlgym.projects.service import project_compilation
from anvil.rlgym.v3 import owner_paid, owner_selection
from anvil.rlgym.v3.compiled_bundle import review_tables


def fixture_approved(document):
    """These flags only come from authenticated, digest-verified Studio and Authoring evidence."""
    return (
        document.get("approver_kind") == "fixture"
        or document.get("policy_date_source") == "fixture"
        or (document.get("simulation") or {}).get("policy_date_source") == "fixture"
        or document.get("synthetic_control") is True
        or (document.get("dry_run") or {}).get("synthetic_control") is True
        or (document.get("environment_action_bindings") or {}).get("synthetic_control") is True
        or ((document.get("coverage_approvals") or {}).get("approver") or {}).get("approver_kind")
        == "fixture"
        or ((document.get("release_approval") or {}).get("approver") or {}).get("approver_kind")
        == "fixture"
        or any(row.get("approver_kind") == "fixture" for row in document.get("approvals", ()))
    )


def proposed_model(document):
    release = document.get("v3_release_inputs") or {}
    approved = release.get("canonical_model") or document.get("canonical_model") or {}
    return approved.get("status") == "proposed"


def _check(ok, detail, inputs=None):
    return {
        "passed": ok,
        "items": [
            {"key": "governed_v3", "ok": ok, "label": "Qualified v3 binding", "detail": detail}
        ],
        "_governed": inputs,
    }


def launch_identity(body, key):
    """Freeze the Admin's reviewed plan pin and non-secret skill correlation ID."""
    plan = body.get("plan_sha256")
    require(
        isinstance(plan, str) and re.fullmatch(r"[a-f0-9]{64}", plan),
        "VALIDATION_FAILED",
        "The exact reviewed plan SHA-256 is required",
    )
    require(
        isinstance(key, str) and re.fullmatch(r"[a-f0-9]{48}", key),
        "VALIDATION_FAILED",
        "An exact benchmark launch correlation ID is required",
    )
    return {"plan_sha256": plan, "idempotency_key": key}


def require_dry_run(ctx, run_id, suite, pins):
    """A paid start needs a finalized, successful, same-suite ordinary scripted proof."""
    from anvil.rlgym.plugins.contract import jcs_sha256

    row = ctx.c.execute(
        """SELECT r.state,r.suite_version_id,m.manifest,m.manifest_sha256,
                  EXISTS(SELECT 1 FROM scoring.scoring_passes p WHERE p.run_id=r.id
                         AND p.reason<>'draft' AND p.finished_at IS NOT NULL) scoring_finished,
                  EXISTS(SELECT 1 FROM runs.gate9_certificates g
                         WHERE g.workspace_id=r.workspace_id AND g.reference_run_id=r.id
                           AND g.reference_manifest_sha256=m.manifest_sha256) certificate_present
           FROM runs.runs r JOIN runs.run_manifests m ON m.run_id=r.id AND m.workspace_id=r.workspace_id
           WHERE r.workspace_id=%s AND r.id=%s""",
        (ctx.ws, run_id),
    ).fetchone()
    document = row["manifest"] if row else {}
    require(
        row
        and row["state"] == "completed"
        and row["scoring_finished"]
        and str(row["suite_version_id"]) == str(suite["id"])
        and document.get("suite", {}).get("sha256") == suite["suite_sha256"]
        and document.get("release_scope") == "ordinary_qualified"
        and document.get("provider_mode") == "not_invoked"
        and (document.get("dry_run_passed") is True or row.get("certificate_present") is True)
        and all(document.get(key) == value for key, value in pins.items())
        and jcs_sha256(document) == row["manifest_sha256"],
        "ADMISSION_REFUSED",
        "A matching provider-free replay of the exact saved suite is required",
    )
    if document.get("dry_run_passed") is not True:
        from anvil.rlgym.results import gate9_certificate, report, service

        data = report.Data(ctx.c, ctx.ws, run_id)
        summary = service.benchmark_view(data, "summary")
        require(
            gate9_certificate.verify_current(data, summary) is not None,
            "ADMISSION_REFUSED",
            "A matching provider-free replay of the exact saved suite is required",
        )
    return run_id


def live_launch_check(ctx, body, models, *, case_count, attempts, include_holds=False):
    """Fit the exact episode allocation inside reviewed per-episode, approval and run caps."""
    from anvil.rlgym.live import approvals

    per_model, items, single_operator_ids = [], [], []
    allocations = {}

    def item(key, ok, label, detail=None):
        items.append({"key": key, "ok": ok, "label": label, "detail": detail})

    projected = Decimal(0)
    for model in models:
        episodes = case_count * attempts
        try:
            cap = Decimal(str(model.get("spend_per_episode_usd", 0)))
        except InvalidOperation:
            cap = Decimal("NaN")
        valid = cap.is_finite() and cap >= 0
        estimated = episodes * cap if valid else None
        if estimated is not None:
            projected += estimated
        per_model.append(
            {
                "system_id": model["system_id"],
                "version": model["version"],
                "name": model["name"],
                "episodes": episodes,
                "spend_per_episode_usd": float(cap) if valid else None,
                "projected_usd": float(estimated) if estimated is not None else None,
            }
        )
        if not model.get("live"):
            continue
        try:
            require(
                valid and cap > 0 and ctx.actor.profile == "admin",
                "ADMISSION_REFUSED",
                "The launching Admin and a positive reviewed episode cap are required",
            )
            pin = approvals.require_for(
                ctx.c,
                ctx.ws,
                model["provider"],
                model["model_id"],
                "agent",
                hf_revision=model["live"].get("hf_revision"),
                estimate_usd=float(estimated),
            )
            require(
                pin["id"] == model["live"]["approval_id"],
                "ADMISSION_REFUSED",
                "The reviewed model must name the exact active Live Approval",
            )
            if include_holds:
                require(
                    approvals.room(ctx.c, ctx.ws, pin, None, estimated),
                    "ADMISSION_REFUSED",
                    "Outstanding reservations leave insufficient approval headroom for the reviewed lane",
                )
                total, count, _ = allocations.get(pin["id"], (Decimal(0), 0, pin))
                allocations[pin["id"]] = (total + estimated, count + 1, pin)
                per_model[-1].update(
                    approval_id=pin["id"],
                    per_run_cap_usd=float(pin["per_run_cap_usd"]),
                )
            same_person = str(pin["approved_by"]) == str(ctx.actor.id)
            single_operator = (
                config.single_operator_live(ctx.ws)
                and pin.get("approval_mode") == "single_operator"
                and same_person
                and ctx.actor.kind == "person"
            )
            independent = (
                not same_person and pin.get("approval_mode", "dual_control") == "dual_control"
            )
            require(
                single_operator or independent,
                "ADMISSION_REFUSED",
                "The Live Approval must match the authorized operator policy",
            )
            if single_operator:
                single_operator_ids.append(pin["id"])
            item(
                "live_approval",
                True,
                f"{model['name']} Live Approval",
                approvals.SINGLE_OPERATOR_LABEL if single_operator else None,
            )
        except GymError as error:
            item("live_approval", False, f"{model['name']} Live Approval", error.message)
    for total, count, pin in allocations.values():
        if count > 1:
            item(
                "approval_allocation",
                approvals.room(ctx.c, ctx.ws, pin, None, total),
                f"Total allocation for Live Approval {pin['id']}",
            )
    try:
        budget = Decimal(str(body.get("budget_usd")))
        enough = (
            budget.is_finite()
            and budget > 0
            and budget >= projected
            and all(row["projected_usd"] is not None for row in per_model)
        )
    except InvalidOperation:
        enough = False
    item("budget", enough, "Reviewed run budget covers projected spend")
    return items, {
        "per_model": per_model,
        "projected_usd": float(projected),
        "episodes": sum(row["episodes"] for row in per_model),
        **(
            {
                "live_approval_provenance": {
                    "label": approvals.SINGLE_OPERATOR_LABEL,
                    "operator_id": str(ctx.actor.id),
                    "approval_ids": sorted(set(single_operator_ids)),
                }
            }
            if single_operator_ids
            else {}
        ),
    }


def admission(ctx, project, body):
    cfg = project["config"]
    activation = project_compilation(ctx.c, ctx.ws, project)
    if not activation or activation["receipt"]["state"] != "active":
        return _check(False, "No exact active Studio bundle is installed for this project")
    try:
        tables = review_tables(activation)
    except GymError as error:
        return _check(False, error.message)
    provenance = cfg.get("authoring_export") or {}
    if any(proposed_model(doc) for doc in (tables, activation["receipt"], provenance)):
        return _check(False, "A proposed Studio canonical model can run only through dry_run")
    if any(fixture_approved(doc) for doc in (cfg, tables, activation["receipt"], provenance)):
        return _check(False, "Fixture-approved v3 inputs can run only through dry_run")
    if (
        not provenance
        or provenance.get("template", {}).get("bundle_sha256") != activation["bundle_sha256"]
    ):
        return _check(False, "The current Authoring export is not pinned to this Studio bundle")
    try:
        inputs = release_inputs(ctx, project, body, activation, tables, provenance)
    except GymError as error:
        return _check(False, error.message)
    check = _check(True, "Studio release and ordered cases verified", inputs=inputs)
    items, totals = live_launch_check(
        ctx,
        body,
        inputs["models"],
        case_count=len(inputs["protocol"]["cases"]),
        attempts=inputs["attempts"],
        include_holds=inputs.get("owner_paid", False),
    )
    check["items"].extend(items)
    if inputs.get("owner_paid") and all(item["ok"] for item in check["items"]):
        try:
            if selected := inputs.get("selection"):
                owner_selection.require_model_approvals(totals, inputs["models"])
                totals["plan_sha256"] = owner_selection.plan_sha256(ctx, inputs, selected)
            else:
                owner_paid.require_approvals(totals)
        except GymError as error:
            check["items"].append(
                {
                    "key": "owner_paid_reference",
                    "ok": False,
                    "label": "Owner paid plan",
                    "detail": error.message,
                }
            )
    return {**check, **totals, "passed": all(item["ok"] for item in check["items"])}


def _worker_document(frozen):
    from fastapi.encoders import jsonable_encoder

    from anvil.rlgym.plugins.contract import jcs_sha256

    cases = frozen["manifest"].cases
    truth = frozen["binding"].truth
    return jsonable_encoder(
        {
            "cases": {case.case_id: case.model_dump() for case in cases},
            "planning_problems": frozen["planning_problems"],
            "truth": {case.case_id: truth.by_hash(case.truth_digest) for case in cases},
            "artifact": frozen["artifact"],
            "artifact_sha256": jcs_sha256(frozen["artifact"]),
            "reset_by_case": frozen["reset_by_case"],
            **(
                {"ordinary_runtime_manifest": frozen["manifest"].model_dump(exclude_none=True)}
                if frozen.get("native_metric_mount") or frozen.get("native_withheld_mount")
                else {}
            ),
            **(
                {"native_metric_mount_sha256": jcs_sha256(frozen["native_metric_mount"])}
                if frozen.get("native_metric_mount")
                else {}
            ),
            **(
                {"native_withheld_mount_sha256": jcs_sha256(frozen["native_withheld_mount"])}
                if frozen.get("native_withheld_mount")
                else {}
            ),
            **(
                {"compile_inputs_by_case": frozen["compile_inputs_by_case"]}
                if frozen.get("compile_inputs_by_case")
                else {}
            ),
            **(
                {"actor_procedures": frozen["actor_procedures"]}
                if frozen.get("actor_procedures")
                else {}
            ),
        }
    )


def _dry_run_pins(frozen):
    from anvil.rlgym.plugins.contract import jcs_sha256

    return {
        "release_sha256": frozen["manifest"].release_sha256,
        "bundle_sha256": frozen["manifest"].bundle_sha256,
        "protocol_sha256": (
            frozen["suite_scope"]["parent_protocol_sha256"]
            if frozen.get("selection")
            else jcs_sha256(frozen["protocol"])
        ),
    }


def start(ctx, body, check, *, launch_key=None):
    require(
        check["passed"] and check["_governed"],
        "ADMISSION_REFUSED",
        "Normal v3 admission refused",
        items=[item for item in check["items"] if not item["ok"]],
    )
    from math import isfinite

    from psycopg.types.json import Jsonb

    from anvil.rlgym.common import audit
    from anvil.rlgym.plugins.contract import jcs_sha256
    from anvil.rlgym.runs import service as runs
    from anvil.rlgym.scoring import service as scoring
    from anvil.rlgym.v3 import (
        case_manifest,
        episode_records,
        governed_worker,
        ordinary_worker_inputs,
    )

    frozen = check["_governed"]
    name = (body.get("name") or "").strip()
    try:
        budget = float(body.get("budget_usd", 0))
    except (ValueError, TypeError):
        budget = 0
    timeout = runs._int(body, "episode_timeout_min", 10, 1, 120)
    retries = runs._int(body, "infra_retries", 2, 0, 5)
    require(
        name and isfinite(budget) and budget > 0 and None not in (timeout, retries),
        "VALIDATION_FAILED",
        "The governed run requires a name, budget and valid episode limits",
    )
    models = frozen["models"]
    require(
        governed_worker.provider_available(models),
        "ADMISSION_REFUSED",
        "The governed provider worker is not ready for the selected models",
    )
    live = all(model.get("live") for model in models)
    selected = frozen.get("selection")
    if selected:
        identity = owner_selection.start_identity(ctx, frozen, selected, launch_key)
    else:
        identity = launch_identity(body, launch_key) if live else {}
    execution_mode = "live" if live else "controlled_mock"
    approval_note = check.get("live_approval_provenance") if live else None
    bundle = frozen["manifest"]
    suite = frozen["suite"]
    worker_document = _worker_document(frozen)
    if live:
        pins = _dry_run_pins(frozen)
        if frozen.get("owner_paid"):
            if selected:
                owner_selection.require_access(ctx, suite["project_id"], suite["id"])
                owner_selection.require_model_approvals(check, models)
            else:
                owner_paid.require_request(ctx, body)
                owner_paid.require_correlation(launch_key, ctx)
                owner_paid.require_approvals(check)
            identity["dry_run_id"] = owner_paid.require_reference(ctx, suite, pins)
            identity["dry_run_manifest_sha256"] = owner_paid.REFERENCE_SHA256
            identity["paired_control_disclosure"] = owner_paid.disclosure()
        else:
            identity["dry_run_id"] = require_dry_run(ctx, body.get("dry_run_id"), suite, pins)
        require(
            frozen.get("case_preflight_sha256")
            == ordinary_worker_inputs.qualification_digest(
                worker_document,
                frozen["suite_scope"],
                bundle.bundle_sha256,
                frozen["binding"].evaluator_registry_sha256,
            ),
            "ADMISSION_REFUSED",
            "Every selected case needs verified ordinary grading before live admission",
        )
    deadline_profile = None
    if live and frozen.get("owner_paid"):
        from anvil.rlgym.v3 import episode_deadline_profile

        deadline_profile = episode_deadline_profile.build(
            ctx.ws, suite["id"], frozen["environment"], timeout * 60
        )
    run_id = runs._next_id(ctx.c)
    model_set = {
        "members": [{"system_id": item["system_id"], "version": item["version"]} for item in models]
    }
    ctx.c.execute(
        """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,
                   episode_timeout_s,infra_retries,created_by,execution_mode,state)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'admitted')""",
        (
            run_id,
            ctx.ws,
            suite["project_id"],
            name,
            suite["id"],
            Jsonb(model_set),
            frozen["attempts"],
            budget,
            timeout * 60,
            retries,
            ctx.actor.id,
            execution_mode,
        ),
    )
    expected = {case.case_id: case for case in bundle.cases}
    specs = [
        {
            "case": {
                "case_id": line["case_id"],
                "application_type": expected[line["case_id"]].application_type,
            },
            "task": frozen["cases"][(line["task_id"], line["revision"], line["case_id"])],
            "prompt": None,
            "kind": "case",
            "system_id": model["system_id"],
            "system_version": model["version"],
            "attempt": attempt,
        }
        for line in frozen["protocol"]["cases"]
        for model in models
        for attempt in range(1, frozen["attempts"] + 1)
    ]
    runs._queue_episodes(ctx, run_id, specs, ordered=True)
    qualified = frozen["binding"]
    pins = episode_records.store_admission_bindings(ctx.c, ctx.ws, run_id, qualified)
    model = models[0]
    representative = qualified.for_episode(model["system_id"], model["version"], 1)
    env = frozen["environment"]
    worker_sha256 = governed_worker.store_inputs(ctx.c, ctx.ws, run_id, worker_document)
    manifest = {
        "schema": "rlgym.run-manifest.v1",
        "run_id": run_id,
        "execution_mode": execution_mode,
        "note": "Governed v3 run on the reviewed live models"
        if live
        else "Governed v3 run using a controlled mock provider",
        "synthetic": not live,
        **identity,
        **({"live_approval_provenance": approval_note} if approval_note else {}),
        "project": {"id": suite["project_id"], "name": frozen["project_name"]},
        "template": frozen["template"],
        "suite": {
            "id": str(suite["id"]),
            "name": suite["name"],
            "version": suite["version"],
            "sha256": suite["suite_sha256"],
        },
        "models": models,
        "attempts": frozen["attempts"],
        "tasks": frozen["report_tasks"],
        "environment": {
            "version_id": env["id"],
            "registry_image_digest": env["image_digest"],
            "seed_family": env["seed_family"],
            "seed_sha256": env["seed_sha256"],
        },
        **({"episode_deadline_profile": deadline_profile} if deadline_profile else {}),
        "data_plan": {"case_ids": [case.case_id for case in bundle.cases]},
        **(
            {"suite_scope": frozen["suite_scope"], "enterprise_metrics": frozen["protocol"]}
            if frozen.get("suite_scope")
            else {}
        ),
        "bundle_sha256": bundle.bundle_sha256,
        **(
            {"approval_provenance": frozen["approval_provenance"]}
            if frozen.get("approval_provenance")
            else {}
        ),
        "case_origin_counts": case_manifest.provenance_counts(bundle),
        **(
            {"native_withheld_cases": list(frozen["native_withheld_mount"]["cases"])}
            if frozen.get("native_withheld_mount")
            else {}
        ),
        **(
            {"native_metric_opportunities": frozen["native_metric_opportunities"]}
            if frozen.get("native_metric_opportunities")
            else {}
        ),
        "effective_binding": {
            key: value for key, value in representative.items() if key not in {"model", "attempt"}
        },
        "governed_v3": {
            "release_sha256": representative["release_sha256"],
            "manifest_sha256": representative["manifest_sha256"],
            "inputs_sha256": worker_sha256,
            "episode_bindings": pins,
            "conformance_sha256": qualified.conformance_sha256,
            "evaluator_registry_sha256": qualified.evaluator_registry_sha256,
            **({"case_preflight_sha256": frozen["case_preflight_sha256"]} if live else {}),
        },
    }
    first_reset, _ = next(iter(frozen["reset_by_case"].values()))
    manifest["content"] = {
        "environment_spec": {"sha256": first_reset["environment_spec"]["sha256"]}
    }
    manifest["evaluators"] = [
        {"criterion_id": cid, "configuration_id": "governed-v3", "version": version}
        for cid, version in representative["evaluator_versions"].items()
    ]
    manifest_sha = jcs_sha256(manifest)
    ctx.c.execute(
        "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES(%s,%s,%s,%s)",
        (run_id, ctx.ws, Jsonb(manifest), manifest_sha),
    )
    scoring.create_pass(ctx.c, ctx.ws, run_id, "initial", manifest["evaluators"], ctx.actor.id)
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "run.governed_admitted",
        run_id,
        details={
            "manifest_sha256": manifest_sha,
            "episode_bindings": len(pins),
            **({"live_approval_provenance": approval_note} if approval_note else {}),
        },
    )
    return {
        "run": {
            "id": run_id,
            "manifest_sha256": manifest_sha,
            "state": "admitted",
            "execution_mode": execution_mode,
            **({"total_episodes": len(specs)} if selected else {}),
        },
        "refused": False,
        "check": runs.public_check(check),
    }


def require_owner_reference(ctx, project, body, suite, scope, provenance, *, provider_free):
    """Authorize the reviewed immutable owner suite for the native scripted reference only."""
    from anvil.rlgym.plugins.contract import jcs_sha256

    owner = provenance["owner_task_binding"]
    pin = {
        "authority": "A-259",
        "workspace_id": str(ctx.ws),
        "project_id": project["project_id"],
        "suite_version_id": str(suite["id"]),
        "suite_sha256": suite["suite_sha256"],
        "release_sha256": provenance["release_sha256"],
        "case_manifest_sha256": provenance["manifest_sha256"],
        "metric_protocol_sha256": owner["metric_protocol_sha256"],
        "owner_task_binding_sha256": owner["binding_sha256"],
    }
    require(
        provider_free
        and getattr(ctx.actor, "kind", None) == "person"
        and getattr(ctx.actor, "profile", None) == "admin"
        and body.get("dry_run") is True
        and os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED") == "false"
        and os.environ.get("ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED") == "false"
        and os.environ.get("ANVIL_RLGYM_OWNER_REFERENCE_SCOPE_SHA256") == jcs_sha256(pin)
        and body.get("project_id") == pin["project_id"]
        and body.get("suite_version_id") == pin["suite_version_id"]
        and body.get("suite_sha256") == pin["suite_sha256"]
        and body.get("release_sha256") == pin["release_sha256"]
        and scope is not None
        and scope.get("owner_task_binding_sha256") == pin["owner_task_binding_sha256"]
        and scope.get("manifest_sha256") == pin["case_manifest_sha256"]
        and scope.get("source_protocol_sha256")
        == scope.get("protocol_sha256")
        == pin["metric_protocol_sha256"]
        and scope.get("release_sha256") == pin["release_sha256"]
        and body.get("attempts") == scope.get("attempts") == 4
        and type(body["attempts"]) is int
        and body.get("memory_snapshot") == scope.get("memory_snapshot") == "none"
        and len(scope.get("cases", ())) == 16,
        "CONTENT_BLOCKED",
        "The owner suite needs its exact reviewed provider-free reference scope",
    )


def release_inputs(ctx, project, body, activation, tables, provenance, *, provider_free=False):
    """Resolve the normal run exclusively from the signed release and the saved Gym suite."""
    from anvil.rlgym.catalog.evaluators import execution_capabilities
    from anvil.rlgym.plugins.contract import jcs_sha256
    from anvil.rlgym.runs import service as legacy_settings
    from anvil.rlgym.suites.service import _sv, _verified_protocol_activation
    from anvil.rlgym.v3 import case_manifest, run_pins, suite_plan

    owner = provenance.get("owner_task_binding")
    paid_owner = bool(owner and not provider_free)
    selection = None
    if (body or {}).get("owner_selection") is True:
        require(
            paid_owner, "ADMISSION_REFUSED", "Editable selections require the saved owner suite"
        )
        selection = owner_selection.request(ctx, body)
    elif paid_owner:
        owner_paid.require_request(ctx, body)
    dataset = provenance.get("dataset")
    require(
        dataset,
        "ADMISSION_REFUSED",
        "The approved Authoring export does not select one exact dataset",
    )
    pinned = provenance.get("release_sha256")
    requested = body.get("release_sha256")
    require(
        not pinned or not requested or pinned == requested,
        "HASH_MISMATCH",
        "The requested release differs from the project binding",
    )
    if not owner:
        manifest, manifest_sha = case_manifest.load(
            pinned or requested,
            bundle_digest=activation["bundle_sha256"],
            dataset=dataset,
            expected_manifest_sha256=provenance.get("manifest_sha256"),
        )
    suite = _sv(ctx.c, ctx.ws, body.get("suite_version_id"))
    require(
        suite["state"] == "saved" and suite["project_id"] == project["project_id"],
        "ADMISSION_REFUSED",
        "A governed run needs a saved suite of this project",
    )
    protocol_row = ctx.c.execute(
        "SELECT enterprise_metrics,governed_scope FROM suites.data_plans WHERE workspace_id=%s AND suite_version_id=%s",
        (ctx.ws, suite["id"]),
    ).fetchone()
    protocol = (protocol_row or {}).get("enterprise_metrics")
    scope = (protocol_row or {}).get("governed_scope")
    if provider_free:
        require(
            scope, "ADMISSION_REFUSED", "An ordinary dry run needs an exact frozen variant suite"
        )
    envelope = activation["envelope"]
    if owner and provider_free:
        require_owner_reference(
            ctx, project, body, suite, scope, provenance, provider_free=provider_free
        )
    if paid_owner:
        require(
            scope and owner["binding_sha256"] == owner_paid.OWNER_BINDING_SHA256,
            "HASH_MISMATCH",
            "The paid plan requires the exact saved owner suite binding",
        )
    if scope:
        source = _verified_protocol_activation(ctx.c, ctx.ws, suite, activation["bundle_sha256"])
        if owner:
            require(
                source.get("owner_binding_sha256") == owner["binding_sha256"]
                and source.get("owner_manifest")
                and source["protocol_sha256"] == owner["metric_protocol_sha256"],
                "HASH_MISMATCH",
                "The verified Studio owner reference differs from the saved suite",
            )
            manifest, manifest_sha = source["owner_manifest"]
        saved_request = (
            {
                "suite_sha256": owner_paid.SUITE_SHA256,
                "attempts": scope["attempts"],
                "memory_snapshot": "none",
            }
            if selection
            else body
        )
        selected = suite_plan.verify_frozen_scope(
            suite, manifest, manifest_sha, scope, protocol, source["protocol"], saved_request
        )
        if selection:
            scope, protocol, selected = owner_selection.projection(
                selection, scope, protocol, selected
            )
        manifest = manifest.model_copy(update={"cases": selected})
    else:
        require(
            protocol and jcs_sha256(protocol) == envelope["metric_protocol_ref"]["sha256"],
            "HASH_MISMATCH",
            "The suite does not pin the exact Studio metric protocol",
        )
        suite_order = list(dict.fromkeys(item["case_id"] for item in protocol["cases"]))
        require(
            suite_order == [row.case_id for row in manifest.cases],
            "HASH_MISMATCH",
            "The suite does not match the ordered Studio case manifest",
        )
    tasks = ctx.c.execute(
        """SELECT t.id,t.task_id,t.revision,t.state,t.case_selector,t.package_sha256,p.content actor
           FROM suites.suite_tasks s JOIN projects.task_imports t ON t.id=s.task_import_id
           JOIN projects.task_payloads p ON p.workspace_id=t.workspace_id AND p.package_sha256=t.package_sha256 AND p.part='actor'
           WHERE t.workspace_id=%s AND s.suite_version_id=%s""",
        (ctx.ws, suite["id"]),
    ).fetchall()
    by_task = {(row["task_id"], row["revision"]): row for row in tasks}
    actor_procedures = {}
    expected = {row.case_id: row for row in manifest.cases}
    assigned = {}
    for line in protocol["cases"]:
        row = by_task.get((line["task_id"], line["revision"]))
        case = expected[line["case_id"]]
        require(
            row
            and row["state"] in {"verified", "ready"}
            and case.coverage_row_id in row["case_selector"].get("coverage_rows", ())
            and row["case_selector"].get("dataset") == dataset
            and isinstance(row["actor"].get("assignment"), str)
            and bool(row["actor"]["assignment"].strip()),
            "ADMISSION_REFUSED",
            "A selected task does not have matching approved case coverage and instructions",
        )
        assigned[(row["task_id"], row["revision"], case.case_id)] = row
        task_id = str(row["id"])
        if paid_owner and task_id not in actor_procedures:
            from anvil.rlgym.v3 import actor_plan

            private = ctx.c.execute(
                """SELECT content FROM projects.task_payloads
                   WHERE workspace_id=%s AND package_sha256=%s AND part='private'""",
                (ctx.ws, row["package_sha256"]),
            ).fetchone()
            actor_procedures[task_id] = actor_plan.procedure(
                {**row, "private": (private or {}).get("content")},
                provenance,
                activation["bundle_sha256"],
                bindings=tables["authoring_procedure"]["bindings"],
            )
    pddl_digest = envelope["pddl_domain"]["sha256"]
    artifact = activation["artifacts"].get(pddl_digest)
    require(
        artifact and jcs_sha256(artifact) == pddl_digest,
        "HASH_MISMATCH",
        "The compiled planning artifact is missing or corrupt",
    )
    mapping = artifact.get("environment_action_bindings") or {}
    require(
        mapping.get("status") == "verified" and not fixture_approved(mapping),
        "ADMISSION_REFUSED",
        "The release lacks an approved simulator action binding for the selected dataset",
    )
    env = ctx.c.execute(
        "SELECT * FROM catalog.environment_versions WHERE id=%s",
        (mapping["environment_version_id"],),
    ).fetchone()
    if not provider_free:
        from anvil.rlgym.catalog import retirement

        retirement.require_environment(ctx.c, mapping["environment_version_id"], (env or {}).get("registry"))
    require(
        env
        and env["state"] == "qualified"
        and env["spec_sha256"] == mapping["spec_sha256"]
        and env["seed_sha256"] == mapping["dataset_sha256"],
        "ADMISSION_REFUSED",
        "The exact bound Studio environment is not qualified",
    )
    require(
        all(row.application_type in mapping["by_type"] for row in manifest.cases),
        "ADMISSION_REFUSED",
        "The ordered release includes an unbound case application type",
    )
    if provider_free:
        models = [
            {
                "system_id": "scripted-reference",
                "version": 1,
                "name": "Scripted reference",
                "provider": "not_invoked",
            }
        ]
    elif selection:
        models = owner_selection.models(ctx, selection)
    else:
        _, members = legacy_settings._members(ctx, body)
        models = [legacy_settings._model_line(ctx, name, version) for name, version in members]
        require(
            models and all(row["ok"] for row in models),
            "ADMISSION_REFUSED",
            "The governed run does not have qualified model versions",
        )
        if paid_owner:
            owner_paid.require_models(models)
    attempts = selection.attempts if selection else legacy_settings._int(body, "attempts", 1, 1, 10)
    registry = execution_capabilities()
    majors = {row["kind"]: row["major_version"] for row in registry["evaluator_kinds"]}
    evaluators = envelope["evaluator_configs"]
    require(
        all(majors.get(row["kind"]) == row["kind_version"] for row in evaluators),
        "ADMISSION_REFUSED",
        "The release uses an evaluator major version that this Gym has not qualified",
    )
    held_out_digest = (tables.get("held_out_set") or {}).get("sha256")
    required_truth = {case.case_id: case.truth_digest for case in manifest.cases}
    qualified = run_pins.qualify_bindings(
        provenance,
        env,
        dataset,
        {row["check_id"]: row["kind_version"] for row in evaluators},
        models,
        attempts,
        case_pins=required_truth,
        held_out_set_sha256=held_out_digest,
        evaluator_registry_sha256=registry["registry_sha256"],
        release_sha256=manifest.release_sha256,
        manifest_sha256=manifest_sha,
    )
    problems = case_manifest.planning_cases(manifest, artifact, qualified.truth)
    compile_inputs = case_manifest.compiled_case_inputs(manifest)
    from anvil.rlgym import integrations
    from anvil.rlgym.runs import content, openenv
    from anvil.rlgym.v3 import (
        governed_worker,
        native_metric_events,
        ordinary_rename,
        ordinary_worker_inputs,
        withheld_control,
    )

    metric_mount = native_metric_events.resolve_mount(
        manifest,
        manifest_sha,
        compile_inputs,
        [row.case_id for row in manifest.cases],
        mapping["spec_sha256"],
    )

    withheld_mount = withheld_control.resolve_mount(
        manifest,
        manifest_sha,
        compile_inputs,
        {row.case_id: qualified.truth.by_hash(row.truth_digest) for row in manifest.cases},
        artifact,
    )
    if scope and (
        selection
        or scope.get("variant_mix")
        == {"original": 10, "renamed": 2, "withheld": 1, "injection": 1, "held_out": 2}
    ):
        require(
            set((withheld_mount or {}).get("cases", {}))
            == {row["case_id"] for row in scope["cases"] if row["variant"] == "withheld"},
            "CONTENT_BLOCKED",
            "The saved mixed pilot suite needs exactly its released withheld-capability scope",
        )

    require(
        provider_free or governed_worker.provider_available(models),
        "ADMISSION_REFUSED",
        "The governed provider worker is not ready for the selected models",
    )
    require(
        openenv.is_openenv(env),
        "ADMISSION_REFUSED",
        "The governed environment must expose the qualified OpenEnv runtime",
    )
    spec = content.verify(
        integrations.content_by_hash("studio", mapping["spec_sha256"]),
        "environment_spec",
        mapping["spec_sha256"],
    )
    reset_by_case = {}
    for row in manifest.cases:
        expected_case = case_manifest.actor_case(
            ctx.c, manifest.dataset, row.case_id, row.reset_digest
        )
        reset_by_case[row.case_id] = content.reset_content(
            environment_spec=spec, case=expected_case
        )
        private = (
            (compile_inputs.get(row.case_id) or {}).get("document", {}).get("compile_inputs", {})
        )
        ordinary_rename.for_case(
            private.get("rename_projection"), row.model_dump(), reset_by_case[row.case_id], artifact
        )

    frozen = {
        "binding": qualified,
        "manifest": manifest,
        "suite": suite,
        "models": models,
        "attempts": attempts,
        "cases": assigned,
        "protocol": protocol,
        "suite_scope": scope,
        "manifest_sha256": manifest_sha,
        "artifact": artifact,
        "planning_problems": problems,
        "compile_inputs_by_case": compile_inputs,
        "native_metric_mount": metric_mount,
        "native_withheld_mount": withheld_mount,
        "native_metric_opportunities": native_metric_events.opportunities(metric_mount),
        "environment": env,
        "reset_by_case": reset_by_case,
        "project_name": project["name"],
        "template": {
            "id": project["template_id"],
            "version": project["template_version"],
            "name": envelope["template"]["key"],
            **(
                {"spec_sha256": envelope["template"]["sha256"]}
                if envelope["template"].get("sha256")
                else {}
            ),
        },
        "report_tasks": [{"task_id": row["task_id"], "revision": row["revision"]} for row in tasks],
        "approval_provenance": provenance.get("approval_provenance", []),
        "actor_procedures": actor_procedures,
        **({"owner_paid": True} if paid_owner else {}),
        **({"selection": selection} if selection else {}),
    }
    if not provider_free and all(model.get("live") for model in models):
        require(
            scope
            and [row["case_id"] for row in scope["cases"]]
            == [row["case_id"] for row in protocol["cases"]],
            "ADMISSION_REFUSED",
            "The paid run needs the exact ordered suite case and task roster",
        )
        if paid_owner:
            owner_paid.require_reference(ctx, suite, _dry_run_pins(frozen))
        frozen["case_preflight_sha256"] = ordinary_worker_inputs.preflight_suite(
            _worker_document(frozen),
            scope,
            activation,
            registry["registry_sha256"],
            **({"owner_review": True} if paid_owner else {}),
        )
    return frozen
