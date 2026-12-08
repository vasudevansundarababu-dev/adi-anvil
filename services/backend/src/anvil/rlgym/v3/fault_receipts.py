"""Disclosure-safe records of controls actually run against a sealed evaluation."""

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256


def seal(rows):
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
                )
                if key in row
            }
        )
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
    return {**document, "sha256": jcs_sha256(document)}


def page(c, ws, run_id, offset, limit):
    row = c.execute(
        """SELECT m.manifest->'fault_controls' AS receipt
             FROM runs.runs AS r LEFT JOIN runs.run_manifests AS m
               ON r.id=m.run_id AND r.workspace_id=m.workspace_id
            WHERE r.workspace_id=%s AND r.id=%s""",
        (ws, run_id),
    ).fetchone()
    require(row, "NOT_FOUND", "Run not found")
    receipt = row["receipt"]
    if receipt is None:
        return {
            "run_id": run_id,
            "status": "unavailable",
            "rows": [],
            "total": None,
            "next_offset": None,
        }
    digest = receipt["sha256"]
    identity = {key: value for key, value in receipt.items() if key != "sha256"}
    require(
        jcs_sha256(identity) == digest, "HASH_MISMATCH", "Fault-control receipt failed verification"
    )
    rows = receipt["controls"]
    return {
        "run_id": run_id,
        "status": "measured",
        "receipt_sha256": digest,
        "rows": rows[offset : offset + limit],
        "total": len(rows),
        "next_offset": offset + limit if offset + limit < len(rows) else None,
    }
