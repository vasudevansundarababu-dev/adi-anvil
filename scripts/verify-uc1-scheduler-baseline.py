"""Read only the signed UC1 Scheduler panel, version pins and historical digests."""

import hashlib
import json
import sys
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from anvil.config import setting
from anvil.rlgym.common import set_scope, sha, workspace_row
from anvil.rlgym.runs import sampling
from anvil.rlgym.suites import cases
from anvil.rlgym.suites import service as suites

APPROVED = "8453fdb29e6b2d7cfd2cedabc8c970533da52a1c3c769558382919826f1d56d0"
PLAN = "24e3c888000ac0fdddab7669433537ba535a0fcd2ebf645c5c7b1d533b2058fd"
AUTHORING = "f3bd233ce6e8b41657c25669a8e80638ab32e2a9d8503fff147aab3f95aec476"
SUITE = "686eaf7e-7c56-4314-a733-59420ee8b304"
SIGNED = [f"TRG-US-{n}" for n in (1015, 1064, 1022, 1118, 1007, 1062, 1097, 1130)]


def connect():
    for delay in (0.4, 0.8, 1.6, None):
        try:
            return psycopg.connect(
                setting("MIGRATION_DATABASE_URL"),
                row_factory=dict_row,
                options="-c default_transaction_read_only=on",
                connect_timeout=5,
            )
        except psycopg.OperationalError:
            if delay is None:
                raise
            time.sleep(delay)


def main(approved_path, plan_path, authoring_path):
    raw = Path(approved_path).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == APPROVED
    assert hashlib.sha256(Path(plan_path).read_bytes()).hexdigest() == PLAN
    approved = json.loads(raw)
    raw_authoring = Path(authoring_path).read_bytes()
    assert hashlib.sha256(raw_authoring).hexdigest() == AUTHORING
    authoring = json.loads(raw_authoring)
    baseline = authoring["pins"]
    with connect() as db:
        assert db.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"] == "on"
        workspace_id = workspace_row(db, "adi-labs-research")["id"]
        set_scope(db, workspace_id)
        row = suites._sv(db, workspace_id, SUITE)
        body = suites._content(db, SUITE)
        assert row["state"] == "saved" and row["version"] == 12
        assert row["suite_sha256"] == sha(body) == approved["suite_sha256"]
        assert sha(body["plan"]["enterprise_metrics"]) == approved["protocol_sha256"]
        native_plan = body["plan"]["own_cases"]
        assert set(native_plan) == {"case_ids"} and set(native_plan["case_ids"]) == set(SIGNED)
        (task,) = db.execute(
            """SELECT t.id, t.task_id, t.revision, t.package_sha256, t.case_selector
               FROM suites.suite_tasks s JOIN projects.task_imports t ON t.id=s.task_import_id
               WHERE s.suite_version_id=%s AND t.workspace_id=%s""",
            (SUITE, workspace_id),
        ).fetchall()
        assert (
            str(task["id"]) == baseline["task_import_id"]
            and task["revision"] == baseline["task_revision"] == 9
        )
        assert task["package_sha256"] == baseline["package_sha256"]
        imported = sampling.task_case_ids(task)
        assert task["package_sha256"] == authoring["pins"]["package_sha256"]
        assert len(imported) == authoring["imported_case_count"]
        assert sha(imported) == authoring["import_selector_order_sha256"]
        assert SIGNED == authoring["ordered_signed_case_ids"]
        assert all(sum(i.lower() == case.lower() for i in imported) == 1 for case in SIGNED)
        preview = cases.case_set(db, workspace_id, SUITE)
        assert preview["environment"] == "uc1-us-a2@7"
        effective = [item["case_id"] for item in preview["cases"]]
        assert effective == sorted(SIGNED) == authoring["ordered_native_case_ids"]
        historical = db.execute(
            "SELECT manifest_sha256 FROM runs.run_manifests WHERE workspace_id=%s AND manifest_sha256=%s",
            (workspace_id, approved["run_0277"]["manifest_sha256"]),
        ).fetchone()
        assert historical
        prior_activity = approved["live_activity_before_after"]
        activity = db.execute(
            """SELECT (SELECT count(*) FROM runs.runs) AS runs,
                                     count(*) AS ledger_rows, count(*) FILTER (WHERE use='judge') AS judge_rows,
                                     coalesce(sum(cost_usd),0)::text AS spend_usd
                                 FROM systems.live_calls WHERE workspace_id=%s""",
            (workspace_id,),
        ).fetchone()
        assert activity == prior_activity
    print(
        json.dumps(
            {
                "milestone": "M0",
                "status": "PASS",
                "suite_id": SUITE,
                "suite_version": 12,
                "suite_sha256": row["suite_sha256"],
                "protocol_sha256": approved["protocol_sha256"],
                "task_import_id": str(task["id"]),
                "task_id": task["task_id"],
                "revision": task["revision"],
                "import_sha256": task["package_sha256"],
                "imported_case_count": len(imported),
                "authoring_comparison_sha256": AUTHORING,
                "import_selector_order_sha256": sha(imported),
                "signed": SIGNED,
                "signed_sha256": sha(SIGNED),
                "native": effective,
                "native_sha256": sha(effective),
                "run_0277_manifest_sha256": historical["manifest_sha256"],
                "serving_counts_match_m4": {
                    key: activity[key] for key in ("runs", "ledger_rows", "judge_rows")
                },
                "provider_calls": 0,
                "ledger_delta": 0,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
