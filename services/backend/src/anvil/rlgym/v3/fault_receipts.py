"""Disclosure-safe records of controls actually run against a sealed evaluation."""

from collections import Counter

from psycopg.types.json import Jsonb

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import failure_codes, trace_skills


def seal(rows, *, source=None):
    controls = []
    for row in rows:
        result = {key: row[key] for key in ("fault", "expected", "actual", "isolated")}
        result.update(
            {
                key: row[key]
                for key in (
                    "case_id",
                    "check_id",
                    "action_id",
                    "domain",
                    "gate_id",
                    "expected_path",
                    "actual_path",
                    "failure_code",
                    "failure_source",
                )
                if key in row
            }
        )
        skills = [
            {"skill": vote["skill"], "verdict": vote["verdict"]}
            for vote in row.get("skill_verdicts", ())
            if vote["skill"] in trace_skills.vocabulary()
        ]
        if skills:
            result["skill_verdicts"] = skills
        if failure := row.get("trajectory_failure"):
            result["trajectory_failure"] = {key: failure[key] for key in ("code", "source")}
        if disposition := row.get("disposition"):
            result["disposition"] = disposition
        elif row["actual"] == "unavailable":
            result["disposition"] = "unavailable"
        else:
            result["disposition"] = (
                "passed"
                if row["isolated"]
                and row["actual"] == row["expected"]
                and row.get("actual_path") == row.get("expected_path")
                else "failed"
            )
        controls.append(result)
    document = {"schema_id": "rlgym.fault-controls.v1", "controls": controls}
    if any(row.get("trajectory_failure") for row in controls):
        document["failure_code_mapping"] = failure_codes.reference()
    if source == "synthetic_control":
        cases = [
            (
                row["case_id"],
                {
                    "case": {"status": "scored"},
                    "checks": [
                        {"verdict": vote["verdict"], "skills": [vote["skill"]]}
                        for vote in row["skill_verdicts"]
                    ],
                },
            )
            for row in controls
            if row.get("case_id") and row.get("skill_verdicts") and row["disposition"] == "passed"
        ]
        document.update(evidence_scope=source, synthetic_skill_profile=trace_skills.profile(cases))
    return {**document, "sha256": jcs_sha256(document)}


def _verified_receipt(receipt):
    digest = receipt["sha256"]
    identity = {key: value for key, value in receipt.items() if key != "sha256"}
    require(
        jcs_sha256(identity) == digest, "HASH_MISMATCH", "Fault-control receipt failed verification"
    )
    return receipt


def seal_paired(c, ws, reference_run_id, specifications, *, controls=()):
    """Issue paired controls using canonical native readbacks. No raw client verdict is accepted."""
    from anvil.rlgym.v3 import fault_pair

    pairs = [
        fault_pair.issue(c, ws, reference_run_id=reference_run_id, **spec)
        for spec in specifications
    ]
    require(
        bool(pairs) and len({pair["target"] for pair in pairs}) == len(pairs),
        "VALIDATION_FAILED",
        "A receipt needs at least one paired comparison and at most one per target cell",
    )
    document = {k: v for k, v in seal(controls).items() if k != "sha256"}
    document["evidence_scope"] = "ordinary_paired"
    document["paired_evidence"] = {pair["sha256"]: pair for pair in pairs}
    for pair in pairs:
        path = pair["actual_path"]
        document["controls"].append(
            {
                "fault": f"metric:{pair['target']}",
                "case_id": pair["case_id"],
                "expected": "verified_target_movement",
                "actual": "verified_target_movement",
                "isolated": path == "isolated",
                "disposition": path if path == "coupled" else "passed",
                "actual_path": path,
                "pair_sha256": pair["sha256"],
            }
        )
    return {**document, "sha256": jcs_sha256(document)}


def persist_paired(c, ws, reference_run_id, specifications):
    """Append verified native pairs without changing any run manifest or report view."""
    from anvil.rlgym.v3 import fault_pair

    specifications = tuple(specifications)
    targets = [spec["target"] for spec in specifications]
    require(
        targets and len(set(targets)) == len(targets) and set(targets) <= fault_pair.SUPPORTED,
        "VALIDATION_FAILED",
        "Unsupported, empty or duplicate native fault comparison target",
    )
    results = {}
    with c.transaction():
        for target, spec in zip(targets, specifications, strict=True):
            receipt = seal_paired(c, ws, reference_run_id, [spec])
            _store_comparison(c, ws, reference_run_id, target, receipt)
            results[target] = receipt["sha256"]
    return results


def _store_comparison(c, ws, reference_run_id, target, receipt):
    (pair,) = receipt["paired_evidence"].values()
    digest = receipt["sha256"]
    inserted = c.execute(
        """INSERT INTO runs.paired_fault_receipts
               (workspace_id,reference_run_id,reference_manifest_sha256,metric_id,receipt_sha256,receipt)
           SELECT workspace_id,run_id,manifest_sha256,%s,%s,%s FROM runs.run_manifests
           WHERE workspace_id=%s AND run_id=%s AND manifest_sha256=%s
           ON CONFLICT (workspace_id,reference_run_id,metric_id) DO NOTHING
           RETURNING receipt_sha256""",
        (
            target,
            digest,
            Jsonb(receipt),
            ws,
            reference_run_id,
            pair["reference_manifest_sha256"],
        ),
    ).fetchone()
    if not inserted:
        existing = c.execute(
            """SELECT receipt_sha256,reference_manifest_sha256 FROM runs.paired_fault_receipts
               WHERE workspace_id=%s AND reference_run_id=%s AND metric_id=%s""",
            (ws, reference_run_id, target),
        ).fetchone()
        require(
            existing
            and existing["receipt_sha256"] == digest
            and existing["reference_manifest_sha256"] == pair["reference_manifest_sha256"],
            "CONFLICT",
            "A different native comparison already exists or the reference manifest changed",
        )
    return bool(inserted)


def _paired_readback(receipt, stored, run_id, manifest_sha256):
    """Combine read-only projections only after verifying every stored receipt and scope."""
    document = (
        {k: v for k, v in _verified_receipt(receipt).items() if k != "sha256"}
        if receipt is not None
        else {"schema_id": "rlgym.fault-controls.v1", "controls": []}
    )
    require(
        document.get("evidence_scope") != "synthetic_control",
        "HASH_MISMATCH",
        "Native comparisons cannot attach to a synthetic control run",
    )
    pairs = dict(document.get("paired_evidence") or {})
    controls = list(document["controls"])
    targets = {pair["target"] for pair in pairs.values()}
    for row in stored:
        saved = _verified_receipt(row["receipt"])
        stored_pairs = saved.get("paired_evidence") or {}
        require(
            saved["sha256"] == row["receipt_sha256"]
            and saved.get("evidence_scope") == "ordinary_paired"
            and len(stored_pairs) == len(saved["controls"]) == 1,
            "HASH_MISMATCH",
            "Stored native comparison receipt failed scope verification",
        )
        digest, pair = next(iter(stored_pairs.items()))
        control = saved["controls"][0]
        require(
            _verified_receipt(pair)["sha256"] == digest
            and pair["reference_run_id"] == run_id
            and pair["reference_manifest_sha256"] == manifest_sha256
            and pair["target"] == row["metric_id"]
            and control.get("pair_sha256") == digest
            and digest not in pairs
            and pair["target"] not in targets,
            "HASH_MISMATCH",
            "Stored comparison differs from its exact reference run and target",
        )
        pairs[digest] = pair
        targets.add(pair["target"])
        controls.append(control)
    document.update(evidence_scope="ordinary_paired", paired_evidence=pairs, controls=controls)
    return {**document, "sha256": jcs_sha256(document)}


def _comparison(receipt, run_id, row):
    from anvil.rlgym.v3.fault_pair import SCHEMA

    pair = (receipt.get("paired_evidence") or {}).get(row["pair_sha256"])
    require(pair, "HASH_MISMATCH", "A paired fault control lacks its comparison evidence")
    digest = _verified_receipt(pair)["sha256"]
    from anvil.rlgym.v3 import a208_issuer

    if pair.get("schema_id") == a208_issuer.PAIR_SCHEMA:
        require(
            receipt.get("evidence_scope") == "ordinary_paired"
            and row.get("fault") == "metric:E07"
            and row["pair_sha256"] == digest,
            "HASH_MISMATCH",
            "The A208 comparison has no verified diagnostic receipt",
        )
        return a208_issuer.read_comparison(pair, run_id, row)
    require(
        receipt.get("evidence_scope") == "ordinary_paired"
        and pair.get("schema_id") == SCHEMA
        and pair.get("reference_run_id") == run_id
        and pair.get("case_id") == row["case_id"]
        and pair.get("actual_path") == row.get("actual_path")
        and f"metric:{pair.get('target')}" == row["fault"]
        and digest == row["pair_sha256"],
        "HASH_MISMATCH",
        "The paired fault control does not match its reference run or sealed scope",
    )
    visible_cells = {
        "status",
        "source",
        "value",
        "numerator",
        "denominator",
        "coverage",
        "breakdown",
        "estimates",
        "estimate_ledger_sha256",
    }
    return {
        "pair_sha256": digest,
        "target": pair["target"],
        "attempt": pair["attempt"],
        "suite_sha256": pair["suite_sha256"],
        "scope_sha256": pair["scope_sha256"],
        "calculator": pair["calculator"],
        "changed_cells": pair["changed_cells"],
        "rounded_display_tied": pair["rounded_display_tied"],
        "exact_target": pair["exact_target"],
        **({key: pair[key] for key in ("exact_pricing", "changed_priced_turn") if key in pair}),
        "before": {
            code: {k: v for k, v in pair["before"][code].items() if k in visible_cells}
            for code in pair["changed_cells"]
        },
        "after": {
            code: {k: v for k, v in pair["after"][code].items() if k in visible_cells}
            for code in pair["changed_cells"]
        },
        **({"repeat": pair["repeat"]} if "E02" in pair["changed_cells"] else {}),
        "runs": {
            side: {key: data[key] for key in ("run_id", "manifest_sha256", "view_sha256")}
            for side, data in pair["comparison_runs"].items()
        },
    }


def synthetic_summary(manifest):
    receipt = manifest.get("fault_controls") or {}
    if (
        manifest.get("synthetic_control") is not True
        or receipt.get("evidence_scope") != "synthetic_control"
    ):
        return None
    receipt = _verified_receipt(receipt)
    causes = Counter(
        row["trajectory_failure"]["code"]
        for row in receipt["controls"]
        if row["disposition"] == "passed" and row.get("trajectory_failure")
    )
    return {
        "receipt_sha256": receipt["sha256"],
        "synthetic_skill_profile": receipt["synthetic_skill_profile"],
        "failure_counts": dict(causes),
        **(
            {"failure_code_mapping": receipt["failure_code_mapping"]}
            if receipt.get("failure_code_mapping")
            else {}
        ),
    }


def page(c, ws, run_id, offset, limit):
    row = c.execute(
        """SELECT m.manifest->'fault_controls' AS receipt,m.manifest_sha256,
                  (SELECT jsonb_agg(jsonb_build_object('metric_id',p.metric_id,
                           'receipt_sha256',p.receipt_sha256,'receipt',p.receipt) ORDER BY p.metric_id)
                     FROM runs.paired_fault_receipts p
                    WHERE (p.workspace_id,p.reference_run_id,p.reference_manifest_sha256)
                        = (m.workspace_id,m.run_id,m.manifest_sha256)) AS paired
             FROM runs.runs AS r LEFT JOIN runs.run_manifests AS m
               ON r.id=m.run_id AND r.workspace_id=m.workspace_id
            WHERE r.workspace_id=%s AND r.id=%s""",
        (ws, run_id),
    ).fetchone()
    require(row, "NOT_FOUND", "Run not found")
    receipt = row["receipt"]
    if paired := row.get("paired"):
        receipt = _paired_readback(receipt, paired, run_id, row["manifest_sha256"])
    if receipt is None:
        return {
            "run_id": run_id,
            "status": "unavailable",
            "rows": [],
            "total": None,
            "next_offset": None,
        }
    digest = _verified_receipt(receipt)["sha256"]
    rows = receipt["controls"]
    selected = [
        {**control, "comparison": _comparison(receipt, run_id, control)}
        if "pair_sha256" in control
        else control
        for control in rows[offset : offset + limit]
    ]
    targets = sorted(pair["target"] for pair in (receipt.get("paired_evidence") or {}).values())
    return {
        "run_id": run_id,
        "status": "measured",
        "receipt_sha256": digest,
        "rows": selected,
        "total": len(rows),
        **(
            {"paired_coverage": {"verified_targets": targets, "required_targets": 16}}
            if targets
            else {}
        ),
        **(
            {
                key: receipt[key]
                for key in ("evidence_scope", "synthetic_skill_profile")
                if key in receipt
            }
        ),
        "next_offset": offset + limit if offset + limit < len(rows) else None,
    }
