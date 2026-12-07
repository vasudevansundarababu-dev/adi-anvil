"""Check native fixture evidence and return a nonzero G2 disposition for open findings."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results.skills import v3_vocabulary


def verify(folder):
    receipt = json.loads((folder / "dry-run-receipt.json").read_bytes())
    body = (folder / "benchmark-report.json").read_bytes()
    data = json.loads(body)["data"]
    if (
        hashlib.sha256(body).hexdigest() != receipt["report_file_sha256"]
        or jcs_sha256(data) != receipt["report_sha256"]
        or data["header"]["run_id"] != receipt["run_id"]
        or data["synthetic_control"] is not True
        or data["provider_mode"] != "not_invoked"
    ):
        raise ValueError("Native report and synthetic run receipt differ")
    metric_ids = [f"E{i:02d}" for i in range(1, 17)]
    if [row["id"] for row in data["metrics"]] != metric_ids or [
        row["id"] for row in receipt["metrics"]
    ] != metric_ids:
        raise ValueError("Incomplete metric inventory")
    if set(data["agent_skills"]) != set(v3_vocabulary()):
        raise ValueError("Incomplete v3 skill surface")
    attempts = receipt["attempts"]
    unique = {(row["case_id"], row["attempt"]) for row in attempts}
    if (
        not attempts
        or len(unique) != len(attempts)
        or len(attempts) != data["header"]["cases"] * data["header"]["attempts"]
        or {row["case_id"] for row in attempts}
        != {f["case_id"] for f in receipt["faults"] if "case_id" in f}
    ):
        raise ValueError("Missing or duplicate fixture attempts or case-level controls")
    by_case = {row["case_id"]: row.get("deferred_reasons", {}) for row in attempts}
    not_passing = {row["case_id"] for row in attempts if row["case_pass"] is not True}
    deferred = Counter(
        cid
        for row in attempts
        for cid, reason in row.get("deferred_reasons", {}).items()
        if reason == "gap_deferred"
    )
    if data.get("deferred_by_information_request", {}) != dict(deferred):
        raise ValueError("Deferred check counts differ from the native report")
    missing = []
    for result, stored in zip(data["metrics"], receipt["metrics"], strict=True):
        cell = result["models"]["scripted-fixture"]
        count = cell.get("denominator", cell.get("breakdown", {}).get("samples"))
        if any(stored.get(k) != v for k, v in cell.items()) or stored["n"] != count:
            raise ValueError("Metric differs from native observation")
        if cell["status"] != "measured" or count is None or count <= 0:
            missing.append(result["id"])
    unresolved = []
    documented = []
    for fault in receipt["faults"]:
        disposition = fault.get("disposition")
        if (
            disposition == "deferred"
            and fault["actual"] == "unavailable"
            and fault.get("reason") == "gap_deferred"
            and by_case.get(fault.get("case_id"), {}).get(fault["check_id"]) == fault["reason"]
        ) or (
            disposition == "not_applicable"
            and fault["actual"] == "not_applicable"
            and fault["fault"] == "missing_review"
            and fault.get("reason")
        ):
            documented.append(fault)
        elif not (
            fault["isolated"]
            and fault["actual"] == fault["expected"]
            and (
                not fault.get("expected_path") or fault["expected_path"] == fault.get("actual_path")
            )
        ):
            unresolved.append(fault)
    return {
        "family": receipt["family"],
        "run_id": receipt["run_id"],
        "missing": missing,
        "ordinary_attempts": len(attempts),
        "truth_cases": len(by_case),
        "truth_not_passing": len(not_passing),
        "deferred_truth_cases": sum(bool(reasons) for reasons in by_case.values()),
        "unverified_faults": len(unresolved),
        "documented_faults": len(documented),
        "unverified_fault_reasons": dict(
            Counter(
                f.get("reason", "Observed verdict, path or collateral differs") for f in unresolved
            )
        ),
        "documented_fault_reasons": dict(Counter(f["reason"] for f in documented)),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folders", nargs=8, type=Path)
    results = [verify(path) for path in parser.parse_args().folders]
    if len({row["family"] for row in results}) != 8:
        parser.error("Supply eight distinct fixture families")
    print(json.dumps(results, indent=2))
    return int(
        any(r["missing"] or r["truth_not_passing"] or r["unverified_faults"] for r in results)
    )


if __name__ == "__main__":
    raise SystemExit(main())
