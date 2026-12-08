"""Issue a provider-free diagnostic pair from an immutable ordinary reference."""

import os

from anvil.rlgym.common import require
from anvil.rlgym.results import report, service
from anvil.rlgym.v3 import (
    fault_pair,
    fault_pricing,
    fault_receipts,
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


def issue(ctx, reference_run_id, target):
    """Use the server-owned E13 control. No caller can supply a case, score or diagnostic marker."""
    from anvil.rlgym.scoring import service as scoring

    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Only a scoped Admin can issue a diagnostic")
    require(
        isinstance(target, str) and target == "E13",
        "CONTENT_BLOCKED",
        "Only the native scripted-price diagnostic has a qualified server control",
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
            readonly, _, _ = fault_pair._read_native(reference, scope)
            priced = fault_pricing.read(reference, readonly, service.benchmark_view(reference))
            require(
                priced and priced.successes,
                "CONTENT_BLOCKED",
                "The reference lacks measured scripted prices and verified successes",
            )
            selected = next(row for row in readonly if row["outcome"] == "passed")
            case_id, attempt = selected["case_id"], selected["attempt"]
            check = _admit_reference(ctx, reference)
            proof = ordinary_rehearsal.native_inputs(ctx.ws, check)
            marker = {
                "reference_run_id": reference_run_id,
                "reference_manifest_sha256": reference.manifest_sha256,
                "metric": target,
                "case_id": case_id,
                "attempt": attempt,
            }
            runs = {}
            for side in ("baseline", "perturbed"):
                native = mechanical_replay.exercise(
                    proof if side == "baseline" else {**proof, "_price_control": (case_id, attempt)}
                )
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
