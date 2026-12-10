"""Seal a verified Gate 9 report without changing the reference run."""

from psycopg.types.json import Jsonb

from anvil.rlgym.common import audit, require
from anvil.rlgym.live import scripted_ledger
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import gate9, report

SCHEMA = "adi.rlgym.gate9-certificate.v1"


def build(data, view, progress):
    require(
        progress is not None and set(progress["blockers"]) <= {"approved_pass_missing"},
        "CONTENT_BLOCKED",
        "Gate 9 evidence is incomplete",
    )
    suite = data.manifest["suite"]
    return {
        "schema_id": SCHEMA,
        "workspace_id": str(data.ws),
        "run_id": str(data.run["id"]),
        "suite_id": str(suite["id"]),
        "suite_sha256": suite["sha256"],
        "release_sha256": data.manifest["release_sha256"],
        "reference_manifest_sha256": data.manifest_sha256,
        "benchmark_view_sha256": report.view_sha(view),
        "paired_fault_receipt_sha256": progress["faults"]["receipt_sha256"],
        "attempts": progress["attempts"],
        "metric_sources": {
            code: scripted_ledger.SOURCE if code in {"E13", "E15", "E16"} else "native_ordinary"
            for code in progress["metrics"]["verified"]
        },
        **(
            {"timing_declarations": progress["timing_declarations"]}
            if "timing_declarations" in progress
            else {}
        ),
        **(
            {
                "paired_control_policy": progress["faults"]["policy"],
                "required_pair_sha256s": progress["faults"]["required_pair_sha256s"],
            }
            if "policy" in progress["faults"]
            else {}
        ),
        "dry_run_passed": True,
    }


def verify(receipt, digest, data, view, progress):
    require(
        digest == jcs_sha256(receipt) and receipt == build(data, view, progress),
        "HASH_MISMATCH",
        "The Gate 9 certificate does not match its sealed report and measured evidence",
    )
    return receipt


def lookup(data):
    return data.c.execute(
        """SELECT receipt,receipt_sha256 FROM runs.gate9_certificates
           WHERE workspace_id=%s AND reference_run_id=%s AND reference_manifest_sha256=%s""",
        (data.ws, data.run["id"], data.manifest_sha256),
    ).fetchone()


def verify_current(data, summary, progress=None):
    saved = lookup(data)
    if saved is None:
        return None
    if progress is None:
        progress = gate9.project(data, summary)
    proof = verify(saved["receipt"], saved["receipt_sha256"], data, summary, progress)
    return {**proof, "receipt_sha256": saved["receipt_sha256"]}


def issue(ctx, run_id):
    from anvil.rlgym.results import service
    from anvil.rlgym.v3.archive import require_writable_runs

    require(
        ctx.actor.kind == "person" and ctx.actor.profile == "admin",
        "FORBIDDEN",
        "Only an Admin can certify an ordinary provider-free rehearsal",
    )
    require_writable_runs(ctx.c, ctx.ws, run_id)
    data = report.Data(ctx.c, ctx.ws, run_id)
    view = service.benchmark_view(data, "summary")
    progress = gate9.project(data, view)
    receipt = build(data, view, progress)
    digest = jcs_sha256(receipt)
    inserted = ctx.c.execute(
        """INSERT INTO runs.gate9_certificates
               (workspace_id,reference_run_id,reference_manifest_sha256,receipt_sha256,receipt)
           VALUES (%s,%s,%s,%s,%s)
           ON CONFLICT (workspace_id,reference_run_id) DO NOTHING
           RETURNING receipt_sha256""",
        (ctx.ws, run_id, data.manifest_sha256, digest, Jsonb(receipt)),
    ).fetchone()
    if inserted:
        audit(
            ctx.c,
            ctx.ws,
            ctx.actor,
            "run.ordinary_gate9_certified",
            run_id,
            details={"receipt_sha256": digest, "reference_manifest_sha256": data.manifest_sha256},
        )
    saved = lookup(data)
    require(saved, "CONFLICT", "The exact reference already has a different Gate 9 certificate")
    verified = verify(saved["receipt"], saved["receipt_sha256"], data, view, progress)
    return {**verified, "receipt_sha256": saved["receipt_sha256"]}
