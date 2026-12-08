"""Read current Gate 9 evidence alongside the immutable benchmark view."""

from itertools import product
from math import isfinite

from anvil.rlgym.common import require
from anvil.rlgym.live import replay_meter, scripted_ledger
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import a210_gate_policy, benchmark, report, timing_declarations
from anvil.rlgym.v3 import fault_receipts

_MODEL = "scripted-reference"
_REQUIRED = tuple(code for code, *_ in benchmark.METRICS)


def _number(value):
    return type(value) in {int, float} and isfinite(value)


def _priced_cohort(card, manifest, attempts, successes):
    ledger = card.get("scripted_ledger") or {}
    estimates = ledger.get("estimates") or []
    return (
        ledger.get("status") == "measured"
        and ledger.get("source") == scripted_ledger.SOURCE
        and ledger.get("studio_plan") == manifest.get("scripted_ledger_plan")
        and replay_meter.verified_report_meter(ledger.get("studio_plan")) is not None
        and len(estimates) == len(scripted_ledger.PILOT_PRICE_CARDS)
        and {entry.get("catalog_version") for entry in estimates}
        == scripted_ledger.PILOT_PRICE_CARDS.keys()
        and successes > 0
        and all(
            entry.get("scoped_attempts") == attempts
            and entry.get("verified_successes") == successes
            and entry.get("actual_spend_usd") == 0
            and all(
                _number(entry.get(key)) and entry[key] >= 0
                for key in ("estimated_usd", "usd_per_verified_success")
            )
            for entry in estimates
        )
    )


def _metric_evidence(card, manifest, attempts, declaration):
    cells = {row["id"]: row["models"].get(_MODEL, {}) for row in card["metrics"]}
    declared = {row["id"] for row in declaration.get("metrics", ())}
    measured, missing = [], []
    for code in _REQUIRED:
        cell = cells.get(code, {})
        status = cell.get("status", "unmeasured")
        source = scripted_ledger.SOURCE if code in {"E15", "E16"} else "native_ordinary"
        if code == "E13":
            ok = _priced_cohort(card, manifest, attempts["planned"], attempts["passed"])
            status = "unverified_priced_cohort"
        else:
            ok = (
                status == "measured" and cell.get("source") == source and _number(cell.get("value"))
            )
            if status == "measured" and not ok:
                status = "unverified_native_measurement"
        if ok:
            measured.append(code)
        elif code not in declared:
            missing.append({"id": code, "status": status})
    return {
        "required": len(_REQUIRED),
        "verified": measured,
        "missing": missing,
        **({"declared_unavailable": declaration["metrics"]} if declared else {}),
    }


def _attempt_evidence(data, card):
    manifest = data.manifest
    selected = [row["case_id"] for row in (manifest.get("suite_scope") or {}).get("cases", ())]
    attempts = manifest.get("attempts")
    plan = (
        list(product(selected, range(1, attempts + 1)))
        if type(attempts) is int and 1 <= attempts <= 10
        else []
    )
    outcomes = card.get("outcomes", {}).get(_MODEL, {})
    records = {
        "planned": len(plan),
        "recorded": outcomes.get("assigned", 0),
        "graded": outcomes.get("rubric_graded", 0),
        "passed": outcomes.get("passed", 0),
    }
    roster = [(row["case_id"], row["attempt"]) for row in data.cases]
    exact = (
        bool(plan)
        and len(selected) == len(set(selected))
        and plan == roster
        and records["recorded"] == records["planned"]
    )
    return records, exact


def project(data, view):
    """Project current evidence and saved status without granting launch authority."""
    manifest = data.manifest
    if not benchmark._ordinary_rehearsal(manifest):
        return None
    require(
        manifest.get("run_id") == data.run["id"] and jcs_sha256(manifest) == data.manifest_sha256,
        "HASH_MISMATCH",
        "Gate 9 reference manifest failed verification",
    )
    if (
        manifest.get("provider_calls") != 0
        or manifest.get("spent_usd") != 0
        or "fault_diagnostic" in manifest
    ):
        return None
    attempts, exact = _attempt_evidence(data, view["benchmark"])
    card = view["benchmark"]
    declaration = timing_declarations.qualified(
        {row["id"]: row["models"].get(_MODEL, {}) for row in card["metrics"]}, manifest
    )
    metrics = _metric_evidence(card, manifest, attempts, declaration)
    fault_report = fault_receipts.page(data.c, data.ws, data.run["id"], 0, len(_REQUIRED))
    targets = set((fault_report.get("paired_coverage") or {}).get("verified_targets", ()))
    matched = [code for code in _REQUIRED if code in targets]
    missing = [code for code in _REQUIRED if code not in targets]
    faults = {
        "required": len(_REQUIRED),
        "verified_targets": matched,
        "missing_targets": missing,
        **({"receipt_sha256": fault_report["receipt_sha256"]} if matched else {}),
    }
    if policy := a210_gate_policy.for_reference(data):
        faults = a210_gate_policy.project_pairs(policy, fault_report)
    blockers = []
    if (
        data.run["state"] != "completed"
        or not report.available(data.run, data.pass_row)
        or data.pass_row["reason"] != "initial"
    ):
        blockers.append("native_scoring_pass_unavailable")
    if (
        not exact
        or attempts["graded"] != attempts["planned"]
        or attempts["passed"] != attempts["planned"]
    ):
        blockers.append("reference_attempts_not_verified")
    if metrics["missing"]:
        blockers.append("metric_evidence_missing")
    if faults["missing_targets"]:
        blockers.append("paired_fault_evidence_missing")
    if manifest.get("dry_run_passed") is not True:
        blockers.append("approved_pass_missing")
    return {
        "status": "pending" if blockers else "passed",
        "reference_manifest_sha256": data.manifest_sha256,
        "scoring_note": (
            f"{attempts['graded']} of {attempts['planned']} native procedure attempts graded."
        ),
        "attempts": attempts,
        "metrics": metrics,
        **({"timing_declarations": declaration} if declaration else {}),
        "faults": faults,
        "blockers": blockers,
    }
