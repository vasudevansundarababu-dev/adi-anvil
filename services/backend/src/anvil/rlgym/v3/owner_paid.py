"""A-265 paid admission restricted to the owner's exact reviewed run."""

import os
from itertools import product

from anvil import config
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.owner_check_fault import (
    MANIFEST_PINS,
    OWNER_BINDING_SHA256,
    SUITE_ID,
    SUITE_SHA256,
    WORKSPACE_ID,
)

PROJECT_ID = "prj_c2ae2b0abaf7592d882766f83ff3f8dd"
OPERATOR_ID = "cbd51f5f-edd2-4669-b0fb-b40d8fe531dc"
REFERENCE_ID = "run-0041"
REFERENCE_SHA256 = "8329fe98a40551a9c18d6dd5fce60eda7a8a7113e5ec775a3de640e3509e2533"
PLAN_SHA256 = "627ebb35c23b2e4d63892a10e0bb466a5895aefe80929746b49ad668a1397254"
REQUEST_SHA256 = "8b792eb7a233f8bcd89e586b036a2cdccede53ddca905003414b6ce2446d55db"
LAUNCH_KEY = "e6db46cb80de51904908403f6ccce19b4e36be01da88182a"
SECOND_LAUNCH_KEY = "1891e5fbf8f6956800cfc7b3ecb48d291e7df98fdfe11068"
RULE_VERIFIER = {
    "version": "1.0.0",
    "image": "sha256:97853340cf17a79889d11249ee4706c58718d606a77cbec148cc71f2ecb2c2a7",
}
MODEL_PINS = {
    "claude-haiku-5.5-live": (
        "8e743b42d9a69c1ad24b4eab13316472886f82ddb11f1eb1ba6c4fa1bd8a03fa",
        "la-14115f29f1df",
        2.4,
        0.0375,
    ),
    "deep-seek": (
        "221e54ecc1e7f422170b2f8882d02be96454eb1269d85650bbea508d8c21474c",
        "la-e3e2133cc70a",
        3.84,
        0.06,
    ),
    "moon-shot-kimi": (
        "caf0a348083faea0e9034ceb2375f7386bc030b9e2952b025b9fbb87bdcf4816",
        "la-f88dd92d3a0e",
        25.6,
        0.4,
    ),
    "qwen-4-max": (
        "cab761e0b9b537dbb78d61fd76f33d7f3883c8b29cea08463ac3b4552dafd9f4",
        "la-78746b3a4231",
        18.08,
        0.2825,
    ),
}


def require_request(ctx, body):
    require(
        os.environ.get("ANVIL_RLGYM_OWNER_PAID_PLAN_SHA256") == PLAN_SHA256
        and os.environ.get("ANVIL_FIXTURE_MODE", "false") == "false"
        and os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED") == "true"
        and os.environ.get("ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED") == "true"
        and str(ctx.ws) == WORKSPACE_ID
        and ctx.actor.kind == "person"
        and ctx.actor.profile == "admin"
        and str(ctx.actor.id) == OPERATOR_ID
        and config.single_operator_live(ctx.ws)
        and jcs_sha256(body) == REQUEST_SHA256,
        "CONTENT_BLOCKED",
        "The verified owner suite is limited to its provider-free reference or the exact approved paid plan",
    )


def require_correlation(key, ctx=None):
    require(
        key in (LAUNCH_KEY, SECOND_LAUNCH_KEY),
        "ADMISSION_REFUSED",
        "The exact reviewed owner launch key is required",
    )
    if key == LAUNCH_KEY:
        return
    require(ctx is not None, "ADMISSION_REFUSED", "The first owner benchmark must be verified")
    first = ctx.c.execute(
        """SELECT r.state,r.created_by,r.project_id,r.suite_version_id,r.execution_mode,
                  m.manifest,m.manifest_sha256
           FROM runs.runs r JOIN runs.run_manifests m
             ON (r.workspace_id,r.id)=(m.workspace_id,m.run_id)
           WHERE r.workspace_id=%s AND r.id='run-0042'""",
        (ctx.ws,),
    ).fetchone()
    doc = first["manifest"] if first else {}
    require(
        first
        and str(ctx.ws) == WORKSPACE_ID
        and first["state"] in {"completed", "failed", "cancelled"}
        and str(first["created_by"]) == str(ctx.actor.id) == OPERATOR_ID
        and first["project_id"] == PROJECT_ID
        and str(first["suite_version_id"]) == SUITE_ID
        and first["execution_mode"] == "live"
        and doc.get("run_id") == "run-0042"
        and doc.get("idempotency_key") == LAUNCH_KEY
        and is_live_scope(ctx.ws, doc)
        and jcs_sha256(doc) == first["manifest_sha256"],
        "ADMISSION_REFUSED",
        "The exact first owner benchmark must be finished before the second start",
    )


def rule_verifiers():
    from anvil.rlgym.v3.dry_run import verifier_images

    verifiers = verifier_images({"gorules-zen"})
    require(
        all(verifiers["gorules-zen"].get(key) == value for key, value in RULE_VERIFIER.items()),
        "CONTENT_BLOCKED",
        "The owner suite requires the local rule verifier pinned by its native reference",
    )
    return verifiers


def require_models(models):
    require(
        [model["system_id"] for model in models] == list(MODEL_PINS)
        and all(model.get("live") for model in models)
        and all(
            model["version"] == 2
            and (
                model["config_sha256"],
                model["live"]["approval_id"],
                model["live"]["per_run_cap_usd"],
                model["spend_per_episode_usd"],
            )
            == MODEL_PINS[model["system_id"]]
            for model in models
        ),
        "ADMISSION_REFUSED",
        "The four reviewed version-2 model configurations and Live Approvals must match",
    )


def is_reference(data):
    return (
        str(data.ws) == WORKSPACE_ID
        and data.manifest.get("run_id") == REFERENCE_ID
        and data.manifest_sha256 == REFERENCE_SHA256
    )


def is_live_scope(workspace, manifest):
    from anvil.rlgym.v3 import owner_selection

    suite = manifest["suite"]
    scope = manifest.get("suite_scope") or {}
    return (
        str(workspace) == WORKSPACE_ID
        and suite["id"] == SUITE_ID
        and suite["sha256"] == SUITE_SHA256
        and scope.get("owner_task_binding_sha256") == OWNER_BINDING_SHA256
        and manifest.get("dry_run_manifest_sha256") == REFERENCE_SHA256
        and (
            (
                manifest.get("plan_sha256") == PLAN_SHA256
                and manifest.get("idempotency_key") in (LAUNCH_KEY, SECOND_LAUNCH_KEY)
            )
            or (
                manifest.get("owner_selection") is True
                and scope.get("parent_protocol_sha256") == MANIFEST_PINS["protocol_sha256"]
                and owner_selection.is_browser_key(manifest.get("idempotency_key"))
            )
        )
    )


def disclosure():
    return {
        "E04": "not checked (owner instruction)",
        "E06": "not checked (owner instruction)",
        "E08": "not run",
        "E11": "not run",
    }


def report_disclosure(data):
    if is_reference(data):
        return disclosure()
    return data.manifest.get("paired_control_disclosure")


def disclosure_note():
    return "Paired controls E04 and E06 were not checked at the owner's instruction. E08 and E11 were not run."


def require_approvals(check):
    provenance = check.get("live_approval_provenance") or {}
    require(
        provenance.get("operator_id") == OPERATOR_ID
        and provenance.get("approval_ids") == sorted(pin[1] for pin in MODEL_PINS.values())
        and check.get("projected_usd") == 49.92
        and check.get("episodes") == 256,
        "ADMISSION_REFUSED",
        "The reviewed owner approvals must cover the exact 256 attempts and USD 49.92",
    )


def require_reference(ctx, suite, pins):
    return verified_reference(ctx, suite, pins).run["id"]


def verified_reference(ctx, suite, pins):
    """Read the sealed reference. Historical flags and certification stay immutable."""
    from anvil.rlgym.results import benchmark, report

    data = report.Data(ctx.c, ctx.ws, REFERENCE_ID)
    doc = data.manifest
    scope = doc.get("suite_scope") or {}
    case_ids = [row["case_id"] for row in scope.get("cases", ())]
    expected = list(product(case_ids, range(1, 5)))
    pinned = doc.get("native_attempts") or []
    require(
        is_reference(data)
        and jcs_sha256(doc) == data.manifest_sha256
        and data.run["id"] == REFERENCE_ID
        and data.run["state"] == "completed"
        and data.run["execution_mode"] == doc.get("execution_mode") == "controlled_mock"
        and str(data.run["created_by"]) == OPERATOR_ID
        and data.run["project_id"] == suite["project_id"] == PROJECT_ID
        and str(data.run["suite_version_id"]) == str(suite["id"]) == SUITE_ID
        and doc["suite"]["id"] == SUITE_ID
        and doc["suite"]["sha256"] == suite["suite_sha256"] == SUITE_SHA256
        and all(doc.get(key) == value for key, value in MANIFEST_PINS.items())
        and all(doc.get(key) == value for key, value in pins.items())
        and scope.get("owner_task_binding_sha256") == OWNER_BINDING_SHA256
        and doc.get("attempts") == 4
        and benchmark._ordinary_rehearsal(doc)
        and "fault_diagnostic" not in doc
        and doc.get("provider_calls") == doc.get("spent_usd") == 0
        and doc.get("provider_free_verifiers") == {"gorules-zen": RULE_VERIFIER}
        and data.pass_row["reason"] == "initial"
        and report.available(data.run, data.pass_row)
        and len(set(case_ids)) == 16
        and len(data.episodes) == len(data.cases) == len(pinned) == len(expected) == 64
        and [(row["case_id"], row["attempt"]) for row in pinned] == expected
        and len({row["studio_trace_sha256"] for row in pinned}) == 64
        and [(row["case_id"], row["attempt"]) for row in data.cases] == expected
        and all(
            row["system_id"] == "scripted-reference"
            and row["system_version"] == 1
            and row["cost_usd"] == 0
            and row["passed"] is True
            and benchmark.outcome(row, data.refused_ids) == "passed"
            and benchmark._verified_native_grade(data, row, pin)
            for row, pin in zip(data.cases, pinned, strict=True)
        ),
        "ADMISSION_REFUSED",
        "The exact owner-suite zero-spend reference must have all 64 sealed attempts passed",
    )
    return data
