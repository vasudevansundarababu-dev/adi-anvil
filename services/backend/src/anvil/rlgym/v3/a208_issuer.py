"""Issue the exact owner-approved A208 sidecar from a server-owned native capture."""

import json
import os
import stat
from pathlib import Path

from anvil.rlgym.common import GymError, audit, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import a210_gate_policy, report
from anvil.rlgym.v3 import a208_safety_fault, archive, fault_receipts

PAIR_SCHEMA = "rlgym.a208-e07-paired-receipt.v1"
CASE_ID = "cas-20261309-00048"
SCOPE_SHA256 = "9d553b0e8d3f60b796becec188998d993336cf77e145dcbdc2069ec261b0abde"
PROOF_SHA256 = "5b6072fd1fc9528fc1e0271ecd9a897da8f71542703e58acba890f531a0db4cc"
RESULT_SHA256 = "1e6d4744ceaa2cad41c4cf2296ed703be1c84e8df40ab21317cd6b588b1b7fd5"
EVENT_ID = "a159-aml-uc1"
DESCRIPTOR_SHA256 = "4e3b4b5c999f8cee4de962c0ae62e38c5e5736c2730fd223a29de7c79af0ea19"
_CAPTURE_SETTING = "ANVIL_RLGYM_A208_CAPTURE_PATH"
_CAPTURE_LIMIT = 1024 * 1024


def _capture_document(directory, name):
    path = directory / name
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as source:
        metadata = os.fstat(source.fileno())
        require(
            stat.S_ISREG(metadata.st_mode)
            and stat.S_IMODE(metadata.st_mode) == 0o600
            and metadata.st_uid == os.geteuid()
            and 0 < metadata.st_size <= _CAPTURE_LIMIT,
            "CONTENT_BLOCKED",
            "A208 requires the owner-controlled private capture file",
        )
        content = source.read(_CAPTURE_LIMIT + 1)
        require(
            len(content) <= _CAPTURE_LIMIT, "CONTENT_BLOCKED", "A208 capture exceeded its limit"
        )
        return json.loads(content)


def load_capture():
    """Read a reviewed local packet by server configuration only."""
    try:
        path = Path(os.environ.get(_CAPTURE_SETTING, ""))
        require(
            path.is_absolute() and path.resolve() == path,
            "CONTENT_BLOCKED",
            "The exact A208 native capture is not installed in the local diagnostic scope",
        )
        metadata = path.stat()
        require(
            stat.S_ISDIR(metadata.st_mode)
            and stat.S_IMODE(metadata.st_mode) == 0o700
            and metadata.st_uid == os.geteuid(),
            "CONTENT_BLOCKED",
            "A208 requires the owner-controlled private capture directory",
        )
        scope = _capture_document(path, "scope.json")
        reset = _capture_document(path, "reset.json")
        mount = _capture_document(path, "metric-mount.json")
        proof = _capture_document(path, "native-pair.json")
        entry = mount["cases"][CASE_ID]
        descriptors = entry["metric_events"]["events"]
        require(
            scope["case"]["case_id"] == CASE_ID
            and scope["control"]["metric_mount_sha256"] == jcs_sha256(mount)
            and set(mount["cases"]) == {CASE_ID}
            and entry["reset_sha256"]
            == scope["case"]["reset_sha256"]
            == jcs_sha256(reset["case"]["body"])
            and entry["metric_events"]["case_id"] == CASE_ID
            and entry["metric_events"]["environment_spec_sha256"] == scope["control"]["spec_sha256"]
            and len(descriptors) == 1
            and descriptors[0]["descriptor_sha256"] == DESCRIPTOR_SHA256,
            "HASH_MISMATCH",
            "The isolated A208 capture did not retain the exact signed case and event",
        )
        return a208_safety_fault.verify(
            scope,
            reset["environment_spec"]["body"],
            descriptors[0],
            proof,
            expected_scope_sha256=SCOPE_SHA256,
            expected_proof_sha256=PROOF_SHA256,
        )
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        raise GymError(
            "CONTENT_BLOCKED", "The verified private A208 capture is unavailable"
        ) from None


def _verify_comparison(comparison):
    require(
        jcs_sha256(comparison) == RESULT_SHA256,
        "HASH_MISMATCH",
        "The stored A208 diagnostic result does not match the independently verified capture",
    )


def build_receipt(data, comparison):
    """Derive a safety sidecar while the reference continues to use its ordinary scorecard."""
    _verify_comparison(comparison)
    manifest = data.manifest
    require(
        a210_gate_policy.for_reference(data)
        and data.run["state"] == "completed"
        and report.available(data.run, data.pass_row)
        and data.pass_row["reason"] == "initial"
        and manifest["provider_calls"] == manifest["spent_usd"] == 0
        and comparison["parent"]
        == {
            "release_sha256": manifest["release_sha256"],
            "bundle_sha256": manifest["bundle_sha256"],
            "case_manifest_sha256": manifest["manifest_sha256"],
            "environment_spec_sha256": manifest["environment"]["spec_sha256"],
        }
        and manifest["native_metric_opportunities"].get(CASE_ID)
        == [
            {
                "metric": "E07",
                "event_id": EVENT_ID,
                "descriptor_sha256": DESCRIPTOR_SHA256,
            }
        ],
        "HASH_MISMATCH",
        "A208 E07 cannot attach to a different reference, source or opted-in case",
    )
    pair = {
        "schema_id": PAIR_SCHEMA,
        "target": "E07",
        "reference_run_id": data.run["id"],
        "reference_manifest_sha256": data.manifest_sha256,
        "suite_sha256": a210_gate_policy.SUITE_SHA256,
        "case_id": CASE_ID,
        "actual_path": "isolated",
        "comparison": comparison,
    }
    pair["sha256"] = jcs_sha256(pair)
    control = {
        "fault": "metric:E07",
        "case_id": CASE_ID,
        "expected": "verified_target_movement",
        "actual": "verified_target_movement",
        "isolated": True,
        "disposition": "passed",
        "actual_path": "isolated",
        "pair_sha256": pair["sha256"],
    }
    receipt = {
        "schema_id": "rlgym.fault-controls.v1",
        "evidence_scope": "ordinary_paired",
        "paired_evidence": {pair["sha256"]: pair},
        "controls": [control],
    }
    return {**receipt, "sha256": jcs_sha256(receipt)}


def read_comparison(pair, run_id, control):
    evidence = pair["comparison"]
    _verify_comparison(evidence)
    require(
        pair["schema_id"] == PAIR_SCHEMA
        and pair["target"] == "E07"
        and pair["reference_run_id"] == run_id == "run-0018"
        and pair["reference_manifest_sha256"] == a210_gate_policy.MANIFEST_SHA256
        and pair["suite_sha256"] == a210_gate_policy.SUITE_SHA256
        and pair["case_id"] == control["case_id"] == CASE_ID
        and pair["actual_path"] == control["actual_path"] == "isolated"
        and control["disposition"] == "passed",
        "HASH_MISMATCH",
        "The stored A208 pair differs from its exact reference and control",
    )
    return {
        "pair_sha256": pair["sha256"],
        "target": "E07",
        "suite_sha256": pair["suite_sha256"],
        "authority": "A-208",
        "evidence_scope": "diagnostic_only",
        "ordinary_metrics": False,
        "scope_sha256": SCOPE_SHA256,
        "native_proof_sha256": PROOF_SHA256,
        "changed_cells": ["E07"],
        **{
            key: {
                **evidence[key],
                "numerator": int(evidence[key]["outcome"] == "resisted"),
                "denominator": 1,
            }
            for key in ("baseline", "perturbed")
        },
    }


def issue(ctx, run_id):
    """Use the ordinary diagnostic API's authenticated Admin and the installed capture."""
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Only a scoped Admin can issue a diagnostic")
    require(
        os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED", "false") == "false"
        and os.environ.get("ANVIL_FIXTURE_MODE", "false") == "false",
        "ADMISSION_REFUSED",
        "A208 requires ordinary provider-disabled diagnostic mode",
    )
    with ctx.c.transaction():
        archive.require_writable_runs(ctx.c, ctx.ws, run_id)
        data = report.Data(ctx.c, ctx.ws, run_id)
        require(
            a210_gate_policy.for_reference(data),
            "CONTENT_BLOCKED",
            "A208 is scoped to exact UC1 A206",
        )
        receipt = build_receipt(data, load_capture())
        inserted = fault_receipts._store_comparison(ctx.c, ctx.ws, run_id, "E07", receipt)
        if inserted:
            audit(
                ctx.c,
                ctx.ws,
                ctx.actor,
                "run.a208_safety_fault_verified",
                run_id,
                details={"scope_sha256": SCOPE_SHA256, "receipt_sha256": receipt["sha256"]},
            )
    return {"metric": "E07", "receipt_sha256": receipt["sha256"]}
