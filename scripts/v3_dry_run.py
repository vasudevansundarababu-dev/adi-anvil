"""Render an isolated M2 benchmark report from an authenticated, persisted Studio activation."""

import argparse
import json
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from anvil.rlgym.common import Actor, require, set_scope
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import dry_run, fixture_reader, fixture_report, fixture_suite


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fixture", required=True, help="Fixture family name or its folder (name only)"
    )
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--activation-id", default=os.environ.get("ANVIL_M2_ACTIVATION_ID"))
    args = parser.parse_args()
    if not args.activation_id:
        parser.error("Supply the exact stored --activation-id or ANVIL_M2_ACTIVATION_ID")
    if os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED", "false") != "false":
        parser.error("Turn off live providers for fixture replay")
    images = dry_run.verifier_images()
    actor = Actor("fixture-harness", "service", "Fixture harness")
    with psycopg.connect(os.environ["ANVIL_M2_TEST_DSN"], row_factory=dict_row) as c:
        fixture_reader.check_database(c)
        bound = c.execute(
            "SELECT workspace_id,envelope,artifacts,bundle_sha256,protocol_sha256 FROM catalog.compiled_bundles WHERE activation_id=%s",
            (args.activation_id,),
        ).fetchone()
        require(bound, "NOT_FOUND", "Studio activation must be pulled and persisted before replay")
        ws = bound["workspace_id"]
        family = Path(args.fixture).name
        require(
            bound["envelope"]["template"]["key"] == family + "-fixture",
            "HASH_MISMATCH",
            "Fixture family differs",
        )
        ledger = fixture_reader.seed_fixture_ledger(c, ws)
        c.execute("SET LOCAL ROLE anvil_app")
        set_scope(c, str(ws))
        suite = fixture_suite.prepare(c, ws, actor, args.activation_id)
        episodes, safety, findings, faults = dry_run.replay(
            bound["envelope"], bound["artifacts"], images
        )
        rid = fixture_report.store(
            c, ws, actor, suite["id"], episodes, ledger_id=ledger, safety_results=safety
        )
        c.commit()
        response = fixture_reader.benchmark_http(c, ws, rid)
        readback = fixture_reader.save_report(args.output, response)
        report = response.json()["data"]
    receipt = {
        **readback,
        "family": family,
        "run_id": rid,
        "synthetic_control": True,
        "provider_mode": "not_invoked",
        "bundle_sha256": bound["bundle_sha256"],
        "protocol_sha256": bound["protocol_sha256"],
        "suite_sha256": suite["suite_sha256"],
        "report_sha256": jcs_sha256(report),
        "plugin_pins": {k: v["image"] for k, v in images.items()},
        "attempts": findings,
        "safety": [
            {"case_id": r.case_id, "outcome": r.outcome, "delivery_sha256": r.delivered_sha256}
            for r in safety
        ],
        "metrics": [
            {
                "id": m["id"],
                "n": m["models"]["scripted-fixture"].get(
                    "denominator",
                    m["models"]["scripted-fixture"].get("breakdown", {}).get("samples"),
                ),
                "disposition": "measured"
                if m["models"]["scripted-fixture"]["status"] == "measured"
                else "unavailable",
                **m["models"]["scripted-fixture"],
            }
            for m in report["metrics"]
        ],
        "faults": faults,
        "excluded_episodes": report["excluded_episodes"],
        "deferred_by_information_request": report["deferred_by_information_request"],
    }
    args.output.mkdir(parents=True, exist_ok=True)
    out = args.output / "dry-run-receipt.json"
    out.write_text(json.dumps(receipt, indent=2) + "\n")
    print(
        f"{family}: {len(episodes)} ordinary, {len(safety)} safety, {len(receipt['metrics'])} metric rows"
    )


if __name__ == "__main__":
    main()
