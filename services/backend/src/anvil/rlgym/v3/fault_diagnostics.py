"""Issue a provider-free diagnostic pair from an immutable ordinary reference."""

import os
from collections import defaultdict

from anvil.rlgym.common import require
from anvil.rlgym.results import report, service
from anvil.rlgym.v3 import (
    fault_pair,
    fault_pricing,
    fault_receipts,
    final_submission,
    mechanical_replay,
    ordinary_rehearsal,
)


def _admit_reference(ctx, reference):
    from anvil.rlgym.projects import service as projects
    from anvil.rlgym.v3.archive import require_writable_project, require_writable_suite

    manifest = reference.manifest
    project_id = manifest["project"]["id"]
    require_writable_project(ctx.c, ctx.ws, project_id)
    require_writable_suite(ctx.c, ctx.ws, manifest["suite"]["id"])
    project = projects.get_project_row(ctx.c, ctx.ws, project_id)
    activation = projects.project_compilation(ctx.c, ctx.ws, project)
    require(activation, "CONTENT_BLOCKED", "The reference has no current exact compilation")
    check = ordinary_rehearsal.admission(
        ctx,
        {
            "dry_run": True,
            "project_id": project_id,
            "activation_id": str(activation["activation_id"]),
            "suite_version_id": manifest["suite"]["id"],
            "suite_sha256": manifest["suite"]["sha256"],
            "release_sha256": manifest["release_sha256"],
            "attempts": manifest["attempts"],
            "memory_snapshot": "none",
        },
    )
    require(
        check["passed"], "ADMISSION_REFUSED", "The exact saved reference no longer admits replay"
    )
    run = check["_ordinary"]
    require(
        manifest["suite_scope"] == run["suite_scope"]
        and manifest["models"] == run["models"]
        and manifest["environment"]["registry_image_digest"] == run["environment"]["image_digest"],
        "HASH_MISMATCH",
        "The current native replay scope differs from the frozen reference",
    )
    return check


def _existing(ctx, reference, target):
    stored = ctx.c.execute(
        """SELECT receipt,receipt_sha256,metric_id FROM runs.paired_fault_receipts
           WHERE workspace_id=%s AND reference_run_id=%s AND metric_id=%s""",
        (ctx.ws, reference.run["id"], target),
    ).fetchone()
    if stored:
        fault_receipts._paired_readback(
            None, [stored], reference.run["id"], reference.manifest_sha256
        )
        return stored["receipt_sha256"]
    return None


def _outcome_control(target, reference, rows, native):
    """Select an observed reference pass with a moved outcome at the target's attempt."""
    manifest = reference.manifest
    required = manifest["attempts"]
    original = {
        row["case_id"] for row in manifest["suite_scope"]["cases"] if row["variant"] == "original"
    }
    independent = {
        row["case_id"]
        for row in manifest["enterprise_metrics"]["cases"]
        if not row.get("recoveries") and (target != "E10" or row.get("depth"))
    }
    groups = defaultdict(list)
    for row in rows:
        groups[fault_pair._assignment(row)[:3]].append(row)
    for identity, group in groups.items():
        if identity[2] not in original & independent:
            continue
        if target == "E02" and (
            len(group) != required or any(row["outcome"] != "passed" for row in group)
        ):
            continue
        attempt = required if target == "E02" else 1
        selected = next(
            (row for row in group if row["attempt"] == attempt and row["outcome"] == "passed"),
            None,
        )
        if selected is None:
            continue
        observed = native[(*identity, attempt)]["trace"]["final"]
        if observed["routes"] != [observed["decision"]]:
            continue
        # Only an actually observed alternative route from this same task revision is eligible.
        alternates = [
            other["trace"]["final"]["decision"]
            for assignment, other in native.items()
            if assignment[:2] == identity[:2]
            and assignment[2] != identity[2]
            and other["case"]["case_pass"]
            and other["trace"]["final"]["routes"] == [other["trace"]["final"]["decision"]]
            and other["trace"]["final"]["decision"] != observed["decision"]
        ]
        if alternates:
            return final_submission.Control(
                identity[2], attempt, observed["decision"], alternates[0]
            )
    require(
        False,
        "CONTENT_BLOCKED",
        "The verified reference has no sensitive outcome and alternate route",
    )


def issue(ctx, reference_run_id, target):
    """Use server-owned controls without a caller-supplied case, score or marker."""
    from anvil.rlgym.scoring import service as scoring

    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Only a scoped Admin can issue a diagnostic")
    require(
        isinstance(target, str) and target in fault_pair.SUPPORTED,
        "CONTENT_BLOCKED",
        "This metric does not have a qualified server control",
    )
    require(
        os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED", "false") == "false",
        "ADMISSION_REFUSED",
        "Native diagnostics require live providers disabled",
    )
    references = []
    try:
        with ctx.c.transaction():
            ctx.c.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"ordinary-diagnostic:{ctx.ws}:{reference_run_id}:{target}",),
            )
            reference = report.Data(ctx.c, ctx.ws, reference_run_id)
            scope = fault_pair._scope(reference)
            require(
                "fault_diagnostic" not in reference.manifest,
                "CONTENT_BLOCKED",
                "A diagnostic result cannot be used as a reference",
            )
            if existing := _existing(ctx, reference, target):
                return {"metric": target, "receipt_sha256": existing}
            readonly, records, _ = fault_pair._read_native(reference, scope)
            priced = fault_pricing.read(reference, readonly, service.benchmark_view(reference))
            require(
                priced and priced.successes,
                "CONTENT_BLOCKED",
                "The reference lacks measured scripted prices and verified successes",
            )
            control = value = None
            if target in fault_pair.CHECK_TARGETS:
                value = fault_pair.check_control(reference, records, target)
                case_id, attempt = value.case_id, value.attempt
            elif target in fault_pair.OUTCOME_TARGETS:
                control = _outcome_control(target, reference, readonly, records)
                case_id, attempt = control.case_id, control.attempt
            else:
                candidates = readonly
                if target == "E14":
                    metric_pins = reference.manifest.get("native_metric_opportunities") or {}
                    lengths = {
                        (case["task_id"], case["revision"], case["case_id"])
                        for case in reference.manifest["enterprise_metrics"]["cases"]
                        if case.get("reference_steps")
                    }
                    originals = {
                        case["case_id"]
                        for case in scope["suite_scope"]["cases"]
                        if case["variant"] == "original" and case["case_id"] not in metric_pins
                    }
                    candidates = [
                        row
                        for row in readonly
                        if row["case_id"] in originals
                        and fault_pair._assignment(row)[:3] in lengths
                        and any(
                            call["effect"] == "READ"
                            for call in records[fault_pair._assignment(row)]["trace"]["calls"]
                        )
                    ]
                selected = next((row for row in candidates if row["outcome"] == "passed"), None)
                require(
                    selected,
                    "CONTENT_BLOCKED",
                    "No passing native case supports the selected fault",
                )
                case_id, attempt = selected["case_id"], selected["attempt"]
            check = _admit_reference(ctx, reference)
            proof = {
                **ordinary_rehearsal.native_inputs(ctx.ws, check),
                "_diagnostic_identity_projection": True,
            }
            if control is not None:
                proof = {**proof, "_outcome_control": control}
            if value is not None:
                proof = {**proof, "_value_control": value}
            marker = {
                "reference_run_id": reference_run_id,
                "reference_manifest_sha256": reference.manifest_sha256,
                "metric": target,
                "case_id": case_id,
                "attempt": attempt,
            }
            runs = {}
            for side in ("baseline", "perturbed"):
                if side == "baseline":
                    inputs = proof
                elif control is not None:
                    inputs = {**proof, "_outcome_perturbed": True}
                elif value is not None:
                    inputs = {**proof, "_value_perturbed": True}
                elif target == "E14":
                    inputs = {**proof, "_step_control": (case_id, attempt)}
                else:
                    inputs = {**proof, "_price_control": (case_id, attempt)}
                native = mechanical_replay.exercise(inputs)
                saved = ordinary_rehearsal._store_receipt(
                    ctx, check, native.attempts, references, diagnostic={**marker, "side": side}
                )
                runs[f"{side}_run_id"] = saved["run_id"]
            result = fault_receipts.persist_paired(
                ctx.c,
                ctx.ws,
                reference_run_id,
                [
                    {
                        **runs,
                        "target": target,
                        "case_id": case_id,
                        "attempt": attempt,
                    }
                ],
            )
            return {"metric": target, "receipt_sha256": result[target]}
    except Exception:
        for ref in references:
            scoring.evidence_path(ref).unlink(missing_ok=True)
        raise
