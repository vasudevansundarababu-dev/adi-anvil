import hashlib
from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.config import setting
from anvil.rlgym.common import GymError, set_scope
from anvil.rlgym.live import approvals
from anvil.rlgym.live.scripted_ledger import PILOT_PRICE_CARDS, ScriptedTurn, estimates, pin
from anvil.rlgym.runs.service import _next_id


def _suite(c, ws):
    suite_id, task_id = uuid4(), uuid4()
    c.execute(
        "INSERT INTO admin.workspaces (id,slug,name,tier) VALUES (%s,%s,'Ledger test','dev')",
        (ws, str(ws)),
    )
    c.execute(
        """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,
           spec_sha256,forge_template_id,forge_version,mode,state)
           VALUES (%s,'prj_ledger','Ledger','test',1,%s,'test',1,'single_agent','ready')""",
        (ws, "a" * 64),
    )
    c.execute(
        """INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by)
           VALUES (%s,'prj_ledger','ledger','Ledger','fixture')""",
        (ws,),
    )
    c.execute(
        """INSERT INTO suites.suite_versions(id,workspace_id,project_id,suite_id,name,state,version,
           suite_sha256,planned_on_env_version,created_by)
           VALUES (%s,%s,'prj_ledger','ledger','Ledger','saved',1,%s,'test','fixture')""",
        (suite_id, ws, "b" * 64),
    )
    c.execute(
        """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,
           title,package_ref,package_sha256,case_selector,actor_payload,private_payload,state)
           VALUES (%s,%s,'prj_ledger','ledger','ledger-task',1,'Ledger','local-test',%s,'{}','{}','{}','ready')""",
        (task_id, ws, "c" * 64),
    )
    return suite_id, task_id


def _case(c, ws, suite, model, *, execution_mode="controlled_mock", **manifest_changes):
    suite_id, task_id = suite
    run_id, episode_id = _next_id(c), str(uuid4())
    manifest = {
        "release_scope": "ordinary_qualified",
        "provider_mode": "not_invoked",
        "provider_calls": 0,
        "spent_usd": 0,
        **manifest_changes,
    }
    c.execute(
        """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,
           attempts,budget_usd,execution_mode,state,created_by)
           VALUES (%s,%s,'prj_ledger','Ledger',%s,'{}',1,1,%s,'completed','fixture')""",
        (run_id, ws, suite_id, execution_mode),
    )
    c.execute(
        """INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256)
           VALUES (%s,%s,%s,%s)""",
        (run_id, ws, Jsonb(manifest), hashlib.sha256(run_id.encode()).hexdigest()),
    )
    c.execute(
        """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,
           case_id,application_type,completeness,edge_cases,system_id,system_version,attempt,state)
           VALUES (%s,%s,%s,'case',%s,'ledger-task',1,'case-1','test','complete',ARRAY[]::text[],
                   %s,1,1,'scored')""",
        (episode_id, run_id, ws, task_id, model),
    )
    return {"run_id": run_id, "episode_id": episode_id}


def test_req_g4_scripted_append_is_ordinary_tenant_scoped_and_charge_independent():
    dsn = setting("MIGRATION_DATABASE_URL")
    ws, foreign_ws = uuid4(), uuid4()
    model = "scripted-reference"
    turn = ScriptedTurn(
        1,
        1,
        12,
        7,
        75,
        "d" * 64,
        "e" * 64,
        PILOT_PRICE_CARDS["claude-haiku-5.5-live@12"],
        tokenizer_name="integration-test-meter",
        approximate_tokenizer=True,
    )
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        suite = _suite(c, ws)
        ordinary = _case(c, ws, suite, model)
        fixture = _case(c, ws, suite, model, synthetic_control=True)
        paid = _case(c, ws, suite, model, execution_mode="live")
        c.execute("SET LOCAL ROLE anvil_app")
        set_scope(c, ws)
        approvals.record(c, ws, None, "agent", "ok", **ordinary, scripted_turn=turn)
        with pytest.raises(psycopg.errors.UniqueViolation), c.transaction():
            approvals.record(c, ws, None, "agent", "ok", **ordinary, scripted_turn=turn)
        for invalid in (paid, fixture, {**ordinary, "episode_id": paid["episode_id"]}):
            with pytest.raises(GymError, match="ordinary rehearsal case"):
                approvals.record(c, ws, None, "agent", "ok", **invalid, scripted_turn=turn)

        row = c.execute("SELECT * FROM systems.scripted_provider_turns").fetchone()
        assert (row["tokens_in"], row["tokens_out"], row["replay_latency_ms"]) == (12, 7, 75)
        assert row["estimated_usd"] == Decimal("0.0000047")
        assert row["price_card_sha256"] == turn.price.sha256
        priced = tuple(replace(turn, price=card) for card in PILOT_PRICE_CARDS.values())
        report_args = (c, ws, ordinary["run_id"], {ordinary["episode_id"]: pin(priced)}, 1)
        assert estimates(*report_args)["status"] == "unavailable"
        for version, card in PILOT_PRICE_CARDS.items():
            if version != turn.price.catalog_version:
                approvals.record(
                    c, ws, None, "agent", "ok", **ordinary, scripted_turn=replace(turn, price=card)
                )
        report = estimates(*report_args)
        assert report["source"] == "scripted_ledger" and report["status"] == "measured"
        assert (
            estimates(c, ws, ordinary["run_id"], {ordinary["episode_id"]: "0" * 64}, 1)["status"]
            == "unavailable"
        )

        assert [r["estimated_usd"] for r in report["estimates"]] == [
            0.0000047,
            0.000012,
            0.000094,
            0.0000495,
        ]
        assert all(r["actual_spend_usd"] == 0 for r in report["estimates"])
        assert all(r["approximate_tokenizer"] for r in report["estimates"])
        assert (
            estimates(*report_args, tokenizer_pin=("wrong meter", "9" * 64, True))["status"]
            == "unavailable"
        )
        observed = report["estimates"][0]
        assert (
            estimates(
                *report_args,
                tokenizer_pin=(observed["tokenizer"], observed["tokenizer_sha256"], True),
            )
            == report
        )
        assert estimates(*report_args[:-1], 0)["status"] == "unavailable"
        assert approvals._run_spent(c, ws, ordinary["run_id"]) == Decimal(0)
        for table in ("live_calls", "live_approvals", "live_reservations"):
            assert c.execute(f"SELECT count(*) n FROM systems.{table}").fetchone()["n"] == 0
        set_scope(c, foreign_ws)
        assert c.execute("SELECT * FROM systems.scripted_provider_turns").fetchall() == []
        with pytest.raises(GymError, match="ordinary rehearsal case"):
            approvals.record(c, ws, None, "agent", "ok", **ordinary, scripted_turn=turn)
