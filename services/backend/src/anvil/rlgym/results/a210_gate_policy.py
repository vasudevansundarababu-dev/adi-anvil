"""Owner-approved paired-control requirements for one immutable A206 reference."""

import re

from anvil.rlgym.plugins.contract import jcs_sha256

WORKSPACE_ID = "3981732d-51f5-5fd2-a151-ec2b6687a27d"
SUITE_ID = "197cf67a-7603-409e-b5a8-c4307820bfae"
SUITE_SHA256 = "6b68b56802f48d402d496c40996383d7c36c3646acb359cf41ba4c92860bb325"
RELEASE_SHA256 = "cbfbf00c44209914bc629c303cf9703e4d8515aae08bf09e40f6d1406a903055"
BUNDLE_SHA256 = "bb70ad47f0ba52bf945a66d59fe189501786c7e0914842120fe5ac3d46bb865b"
MANIFEST_SHA256 = "44ee7e1408006f39af1e46d61e1cd54651493f85e9bf2cff07ccfe95cd83a92d"
TEMPLATE_SHA256 = "0711d661a3886afc776652d8892b993f7fdaeefc151486eac3580b9b7e0a7fd4"
E07_EVENT_ID = "a159-aml-uc1"
REQUIRED = ("E01", "E02", "E07", "E09", "E10", "E13", "E14")
OPTIONAL = ("E03", "E05", "E12", "E15", "E16")
_UNAVAILABLE = {
    "E04": (
        "no_signed_same_case_clarification_alternate",
        "The withheld positive permits only clarification, and its signed negatives have no authorized clarification route.",
    ),
    "E06": (
        "no_signed_same_case_escalation_alternate",
        "The positives permit H01 only; the signed negatives have no authorized same-case H01 alternate.",
    ),
    "E08": (
        "grounding_pair_not_qualified",
        "The evidence-omission candidate yields a partial whole check. No native pair and coupled eligibility changes were verified for this suite.",
    ),
    "E11": (
        "compliance_pair_not_qualified",
        "Omitting a rule yields an uncounted partial. The distinct native whole-criterion failure pair was not qualified for this suite.",
    ),
}


def for_reference(data):
    """Return the scoped authorization only for its exact persisted ordinary reference."""
    manifest = data.manifest
    suite = manifest.get("suite") or {}
    template = manifest.get("template") or {}
    if not (
        str(data.ws) == WORKSPACE_ID
        and data.run["id"] == manifest.get("run_id") == "run-0018"
        and data.manifest_sha256 == MANIFEST_SHA256 == jcs_sha256(manifest)
        and str(data.run.get("suite_version_id")) == SUITE_ID
        and suite.get("id") == SUITE_ID
        and suite.get("sha256") == SUITE_SHA256
        and manifest.get("release_sha256") == RELEASE_SHA256
        and manifest.get("bundle_sha256") == BUNDLE_SHA256
        and template.get("name") == "aml-uc1"
        and template.get("version") == 3
        and template.get("spec_sha256") == TEMPLATE_SHA256
    ):
        return None
    document = {
        "authority": "A-210",
        "suite_id": SUITE_ID,
        "suite_sha256": SUITE_SHA256,
        "release_sha256": RELEASE_SHA256,
        "reference_manifest_sha256": MANIFEST_SHA256,
        "required_targets": list(REQUIRED),
        "declared_unavailable": [
            {"id": code, "status": "DECLARED_UNAVAILABLE", "reason_code": reason, "reason": details}
            for code, (reason, details) in _UNAVAILABLE.items()
        ],
        "optional_targets": list(OPTIONAL),
    }
    return {**document, "scope_sha256": jcs_sha256(document)}


def project_pairs(policy, fault_report):
    """Pin only the verified required comparison hashes so later optional work is additive."""
    targets = set((fault_report.get("paired_coverage") or {}).get("verified_targets", ()))
    seen = {}
    for row in fault_report.get("rows", ()):
        comparison = row.get("comparison") or {}
        target = comparison.get("target")
        digest = comparison.get("pair_sha256")
        if (
            target in targets
            and target in REQUIRED
            and row.get("fault") == f"metric:{target}"
            and row.get("disposition") in {"passed", "coupled"}
            and isinstance(digest, str)
            and re.fullmatch(r"[0-9a-f]{64}", digest)
            and row.get("pair_sha256") == digest
            and comparison.get("suite_sha256") == SUITE_SHA256
            and (
                target != "E07"
                or (
                    comparison.get("authority") == "A-208"
                    and comparison.get("evidence_scope") == "diagnostic_only"
                )
            )
        ):
            seen[target] = digest
    digest = jcs_sha256({"scope_sha256": policy["scope_sha256"], "verified_required_pairs": seen})
    return {
        "policy": policy,
        "required": len(REQUIRED),
        "verified_targets": [code for code in REQUIRED if code in seen],
        "missing_targets": [code for code in REQUIRED if code not in seen],
        "declared_unavailable": policy["declared_unavailable"],
        "optional_pending_targets": [code for code in OPTIONAL if code not in targets],
        **({"receipt_sha256": digest, "required_pair_sha256s": seen} if seen else {}),
    }
