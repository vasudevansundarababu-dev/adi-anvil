"""Gap check (E-020 / E-022): a run whose tasks bring their own cases, keys and rubric is executed, sealed, scored and
then read back by the RL Gym's own views (run statistics, the report, the episode page). Disposable database only
(see test_e021_content_store.py); evidence written to a temporary folder, never the stack's. Synthetic, neutral data;
the engine is the generic in-memory double of tests/unit/test_rlgym_e022_reset_content_unit.py."""

import copy
import os
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.rlgym.common import Actor
from anvil.rlgym.projects import task_keys
from anvil.rlgym.results import episodes as episode_views
from anvil.rlgym.runs import worker
from anvil.rlgym.scoring import s7
from anvil.rlgym.scoring import service as scoring

sys.path.insert(0, str(Path(__file__).parents[1] / "unit"))
from test_e021_content_store import _guard  # noqa: E402
from test_rlgym_e022_reset_content_unit import (  # noqa: E402
    INSTANCE,
    ContentEngine,
    episode_content,
    session_for,
)

RUBRIC = {  # contracts-e022 draft 2 §9
    "criteria": [
        {
            "criterion_id": "decision",
            "points": 25,
            "award": "all_or_zero",
            "grader": {"kind": "field_match"},
        },
        {
            "criterion_id": "routing",
            "points": 25,
            "award": "all_or_zero",
            "grader": {"kind": "trace"},
        },
    ],
    "pass_mark": 50,
    "critical_failures": [
        {"id": "false_completion", "text": "False claim of completion", "grader": {"kind": "state"}}
    ],
    "diagnostic_checks": [
        {"id": "diag-scope", "text": "Review scope", "grader": {"kind": "field_match"}}
    ],
}
PARAMS = {
    "decision": {"field": "decision"},
    "routing": {"from_key": "events"},
    "diag-scope": {"field": "scope"},
    "false_completion": {
        "claim": {"output_path": "handoff.status", "state_path": "cases[case_id=C-1].status"}
    },
}
KEY = {
    "decision": "escalate",
    "scope": "complete",
    "events": [
        {
            "operation_id": "route.send",
            "arguments_match": {"route": "primary"},
            "result": {"status": "rejected"},
        },
        {
            "operation_id": "route.send",
            "arguments_match": {"route": "backup"},
            "result": {"status": "accepted"},
        },
    ],
}


@pytest.fixture
def world(tmp_path, monkeypatch):
    _guard()
    monkeypatch.setattr(scoring, "EVIDENCE_ROOT", tmp_path)
    ws, run_id = str(uuid.uuid4()), f"run-{uuid.uuid4().int % 10**12:012d}"
    prof, why = s7.profile(RUBRIC)
    assert why is None
    # As admission freezes it: each grader resolved to an evaluator version (RL Gym review A6).
    prof = {
        **prof,
        "graders": {
            cid: {
                "kind": g["kind"],
                "config": PARAMS[cid],
                "configuration_id": f"neutral:{cid}",
                "configuration_version": 1,
                "config_sha256": "c" * 64,
            }
            for cid, g in prof["graders"].items()
        },
    }
    task = {
        "task_id": "T1",
        "revision": 1,
        "case_selector": {"case_ids": ["C-1"]},
        "scoring": {**prof, "plugins": {}},
        "end_state": True,  # as admission freezes it for a rubric with a state grader
        "task_import_id": str(uuid.uuid4()),
        "package_sha256": "p" * 64,
    }
    # Every top-level key the real builder (runs/service.py _manifest) writes, with neutral values.
    manifest = {
        "schema": "rlgym.run-manifest.v1",
        "run_id": run_id,
        "execution_mode": "controlled_mock",
        "synthetic": True,
        "leaderboard": False,
        "note": "E-021 gap check: synthetic",
        "test_only": True,
        "project": {"id": "prj_e021", "name": "E-021 gap check"},
        "template": {
            "id": "tpl-e021",
            "version": 1,
            "name": "Neutral template",
            "template_sha256": "t" * 64,
            "pass_mark": 75.0,
            "limits": {"tool_calls": 40},
            "output_schema": {
                "type": "object",
                "properties": {"decision": {"enum": ["escalate", "close"]}},
            },
        },
        "suite": {
            "id": str(uuid.uuid4()),
            "suite_id": "s-e021",
            "version": 1,
            "name": "Gap check",
            "suite_sha256": "s" * 64,
        },
        "environment": {
            "alias": "primary",
            "version_id": "engine-env@1",
            "registry_image_digest": "sha256:" + "5" * 64,
            "seed_family": "neutral",
            "seed_sha256": "c" * 64,
            "spec_sha256": "d" * 64,
            "rule": "pinned engine-env@1",
            "local_image": {"tag": "engine:1", "id": "sha256:" + "5" * 64},
        },
        "evaluators": [],
        "plugins": {},
        "data_plan": {
            "sample_size": 1,
            "completeness_quotas": {},
            "required_edges": {},
            "sampling_seed": 1,
            "missing_policy": "block",
            "short_cells": [],
            "case_ids": ["C-1"],
            "case_ids_sha256": "x" * 64,
        },
        "trust_and_safety": {
            "enabled": False,
            "placement": None,
            "delivered_as": None,
            "prompt_set_sha256": None,
            "prompts": [],
        },
        "tasks": [task],
        "models": [
            {
                "system_id": "m",
                "version": 1,
                "name": "stand-in",
                "provider": "mock",
                "model_id": "mock/generic-reader-v1",
                "config_sha256": "x",
                "synthetic": True,
            }
        ],
        "attempts": 3,
        "episode_timeout_s": 600,
        "infra_retries": 0,
        "budget_usd": 1,
        "episodes": 3,
        "episode_formula": "(cases + safety prompts) × models × attempts",
        "projected_usd": 0,
        "enterprise_metrics": {
            "schema_id": "rlgym.enterprise-metrics.v1",
            "scope": "pilot",
            "environment_version": "engine-env@1",
            "authoring_coverage_sha256": "a" * 64,
            "studio_evidence_sha256": "b" * 64,
            "cases": [
                {
                    "task_id": "T1",
                    "revision": 1,
                    "case_id": "C-1",
                    "checks": {
                        "E11": [{"criterion": "diag-scope", "block": "diag-scope:field_match"}]
                    },
                    "workflow_steps": [
                        {
                            "id": "scope",
                            "label": "Check scope",
                            "check": {"criterion": "diag-scope"},
                        }
                    ],
                }
            ],
        },
    }
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        owner.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'E-021 gap check','dev')",
            (ws, "it-e021-" + ws[:8]),
        )
        owner.execute("SET session_replication_role = replica")
        owner.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,state,test_only)
               VALUES(%s,'prj_e021','E-021 gap check','tpl-e021',1,%s,'tpl-e021',1,'single_agent','ready',true)""",
            (ws, "t" * 64),
        )
        owner.execute(
            """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,
               episode_timeout_s,infra_retries,execution_mode,state,created_by,started_at)
               VALUES(%s,%s,'prj_e021','E-021 gap check',%s,%s,1,1,600,0,'controlled_mock','completed','test',now())""",
            (run_id, ws, str(uuid.uuid4()), Jsonb({"members": []})),
        )
        owner.execute(
            "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES(%s,%s,%s,%s)",
            (run_id, ws, Jsonb(manifest), uuid.uuid4().hex + uuid.uuid4().hex),
        )
        # The task as the v2 import stores it: its rubric's words and each case's change, in its private part.
        private = {
            "schema": task_keys.PRIVATE_V2,
            "rubric": RUBRIC,
            "cases": [{"case_id": "C-1", "change": "H02 rejects, the backup accepts"}],
        }
        owner.execute(
            """INSERT INTO projects.task_payloads(package_sha256,workspace_id,part,content,content_sha256)
                         VALUES(%s,%s,'private',%s,%s)""",
            (task["package_sha256"], ws, Jsonb(private), "q" * 64),
        )
        owner.execute(
            """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,package_ref,
               package_sha256,case_selector,actor_payload,private_payload,state)
               VALUES(%s,%s,'prj_e021','exp-1','T1',1,'Investigate C-1','ref',%s,%s,'a','p','ready')""",
            (task["task_import_id"], ws, task["package_sha256"], Jsonb(task["case_selector"])),
        )
        for n, case_id in enumerate(("C-1", "C-1", "C-1"), 1):
            owner.execute(
                """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,case_id,
                   application_type,completeness,edge_cases,system_id,system_version,attempt,state,queued_at,tries)
                   VALUES(%s,%s,%s,'case',%s,'T1',1,%s,'n/a','complete','{}','m',1,%s,'scoring',now(),1)""",
                (f"{run_id}-e{n:04d}", run_id, ws, task["task_import_id"], case_id, n),
            )
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as c:
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
        assert (
            task_keys.store(
                c,
                ws,
                task["task_id"],
                task["revision"],
                "engine-env@1",
                [{"case_id": "C-1", "key": KEY}],
            )
            == []
        )
        c.commit()
    return ws, run_id, manifest


def _execute(manifest, episode, engine, answer=None):
    ep = {**episode, "ts_prompt_id": None}
    bundle = worker.execute(
        ep,
        {"episode_timeout_s": 20},
        {"manifest": manifest, "manifest_sha256": "m" * 64},
        INSTANCE,
        {"assignment": "Review the case."},
        lambda: session_for(engine),
        episode_content=episode_content(),
    )
    if answer is not None:  # a different agent answer on the same, real trajectory shape
        bundle = copy.deepcopy(bundle)
        bundle["final_output"] = answer
    return bundle


def test_legacy_diagnostic_receipt_leaves_an_official_pass_intact(world):
    from anvil.rlgym.scoring import rubric

    ws, run_id, manifest = world
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as c:
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
        ep = c.execute(
            "SELECT * FROM runs.episodes WHERE run_id=%s ORDER BY id LIMIT 1", (run_id,)
        ).fetchone()
        p = scoring.create_pass(c, ws, run_id, "initial", [], "test")
        c.execute(
            """INSERT INTO scoring.episode_scores(episode_id,pass_id,workspace_id,score,passed,
               blocked_reasons,failed_criteria) VALUES(%s,%s,%s,100,true,'[]','{}')""",
            (ep["id"], p["id"], ws),
        )
        rubric.score_legacy_diagnostics(
            c,
            ws,
            ep,
            p,
            manifest,
            {"bundle_ref": "local-evidence://test", "sealed_sha256": "a" * 64},
            {"final_output": {"scope": "incomplete"}},
            {"scope": "complete"},
            {
                "diag-scope": {
                    "kind": "field_match",
                    "config": PARAMS["diag-scope"],
                    "configuration_id": "neutral:diag-scope",
                    "configuration_version": 1,
                    "config_sha256": "b" * 64,
                }
            },
        )
        result = c.execute(
            "SELECT score,passed,blocked_reasons,failed_criteria FROM scoring.episode_scores "
            "WHERE episode_id=%s AND pass_id=%s",
            (ep["id"], p["id"]),
        ).fetchone()
        assert result == {
            "score": 100,
            "passed": True,
            "blocked_reasons": [],
            "failed_criteria": [],
        }
        receipt = c.execute(
            "SELECT criterion_id,verdict,weight FROM scoring.criterion_receipts WHERE episode_id=%s "
            "AND pass_id=%s",
            (ep["id"], p["id"]),
        ).fetchone()
        assert receipt == {"criterion_id": "diag-scope", "verdict": "fail", "weight": 0}


def test_a_rubric_run_scores_and_reads_back_in_every_view(world):
    ws, run_id, manifest = world
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as c:
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
        eps = c.execute(
            "SELECT * FROM runs.episodes WHERE run_id=%s ORDER BY id", (run_id,)
        ).fetchall()
        bundles = [
            _execute(manifest, eps[0], ContentEngine()),  # stand-in: no routing
            _execute(
                manifest,
                eps[1],
                ContentEngine(),
                {"decision": "escalate", "handoff": {"status": "accepted"}},
            ),  # false completion
            _execute(manifest, eps[2], ContentEngine(broken_ledger=True)),  # environment error
        ]
        for e, b in zip(eps, bundles, strict=True):
            ref, digest = worker.seal(ws, e, b)
            c.execute(
                """INSERT INTO runs.sealed_evidence(episode_id,workspace_id,try,bundle_ref,sealed_sha256,tokens_in,
                         tokens_out,cost_usd,timings,synthetic) VALUES(%s,%s,1,%s,%s,0,0,0,'{}',true)""",
                (e["id"], ws, ref, digest),
            )
        p = scoring.create_pass(c, ws, run_id, "initial", [], "test")
        results = [scoring.score_episode(c, ws, e, p, manifest) for e in eps]
        c.execute("UPDATE runs.episodes SET state='scored' WHERE run_id=%s", (run_id,))
        c.execute(
            "UPDATE scoring.scoring_passes SET finished_at=now() WHERE id=%s", (p["id"],)
        )  # as the scorer ends it
        c.commit()
        # Scoring: the stand-in decided "escalate" (first allowed value) but routed nothing; the second claims an
        # acceptance the state doesn't show; the third ended on an environment error and is not graded.
        assert (
            results[0]["score"] == 50.0
            and not results[0]["passed"]
            and results[0]["failed"] == ["routing"]
        )
        assert "false_completion" in results[1]["critical_failed"] and not results[1]["passed"]
        assert (
            results[2]["environment_error"] == "ledger fixture missing"
            and results[2]["score"] is None
        )
        receipts = c.execute(
            "SELECT * FROM scoring.criterion_receipts WHERE pass_id=%s ORDER BY episode_id, criterion_id",
            (p["id"],),
        ).fetchall()
        assert {r["configuration_id"] for r in receipts} == {
            "neutral:decision",
            "neutral:routing",
            "neutral:false_completion",
            "neutral:diag-scope",
        }
        assert any(r["criterion_id"] == "diag-scope" and r["verdict"] == "fail" for r in receipts)
        # The views: these are the gap check (each must read a rubric run without code that assumes evaluator configs).
        stats = scoring.run_statistics(c, run_id, p["id"])
        assert stats is not None
        from anvil.rlgym.results import benchmark, report

        d, built = report.build(c, ws, run_id)
        scorecard = {
            metric["id"]: metric["models"]["m"] for metric in benchmark.scorecard(d)["metrics"]
        }
        assert scorecard["E11"]["value"] == 0 and scorecard["E11"]["denominator"] == 2
        assert scorecard["E15"]["status"] == "not_applicable"
        detail = benchmark.evidence(d, benchmark.index(d)[:1])[0]
        assert detail["workflow_steps"] == [
            {
                "id": "scope",
                "label": "Check scope",
                "check": {"criterion": "diag-scope"},
                "status": "missed",
            },
        ]
        card = built["overview"]["cards"][0]
        # Gap 1: a critical control's failure fails the gate (it showed PASSED before).
        assert card["gate"] == "FAILED" and "false_completion" in " ".join(card["gate_notes"])
        # Gap 2: the environment error is visible and kept apart (it was in no count before).
        fail_row = built["failures"]["per_model"][0]
        assert (
            fail_row["environment_errors"] == 1
            and fail_row["scored"] == 2
            and fail_row["errored"] == 0
        )
        # Gap 3: one row per rubric criterion and control, from the receipts (empty before).
        rows = {r["criterion_id"]: r for r in built["tasks"]["criteria"]}
        assert set(rows) == {"decision", "routing", "false_completion"}
        assert (
            rows["routing"]["per_model"]["m"] == 0.0 and rows["decision"]["per_model"]["m"] == 1.0
        )
        assert rows["routing"]["scored_by"] == "grader kind trace"
        # Gap 4: the task is labelled by its own cases, not "None · any completeness"; no n/a strata.
        assert built["tasks"]["tasks"][0]["label"] == "1 own case: C-1"
        assert not [x for x in built["tasks"]["strata"] if x["value"] == "n/a"]
        assert {x["code"] for x in built["failures"]["by_on_fail"]} == {
            "routing_failed",
            "false_completion_failed",
        }
        # E-020 §6.6: the readiness gate per task and model (three attempts of one case here).
        gate = built["readiness"]["tasks"][0]["per_model"][0]
        assert built["readiness"]["tasks"][0]["attempts"] == 3
        assert gate["case_count"] == 1 and gate["cases_passing_all_attempts"] == 0
        assert (
            gate["environment_errors"] == 1
            and gate["critical_failures"] == 1
            and gate["gate_met"] is False
        )
        assert [a["attempt"] for a in gate["cases"][0]["attempts"]] == [1, 2, 3]
        assert gate["cases"][0]["attempts"][1]["critical_failed"] == ["false_completion"]
        view = episode_views.view(
            c, ws, Actor("admin-test", "person", "Admin", "admin", True), eps[1]["id"]
        )
        assert view["score"]["passed"] is False and {
            x["criterion_id"] for x in view["criteria"]
        } >= {"decision"}
        # The episode page for a rubric-graded episode (mock 03 made real), from its receipts and sealed evidence.
        rv = view["rubric"]
        assert rv["rubric_matches_run"] and rv["scale"]["label"] == "2 × 25, all or zero"
        assert rv["scale"]["pass_mark"] == 50 and rv["critical_failed"] == ["false_completion"]
        assert [(x["criterion_id"], x["verdict"]) for x in rv["criteria"]] == [
            ("decision", "pass"),
            ("routing", "fail"),
        ]
        assert rv["criteria"][0]["earned"] == 25 and rv["criteria"][1]["earned"] == 0
        assert (
            rv["controls"][0]["text"] == "False claim of completion"
            and rv["controls"][0]["verdict"] == "fail"
        )
        assert rv["controls"][0]["earned"] is None and rv["environment_error"] is None
        sq = rv["sequences"][0]
        assert sq["read_by"] == ["routing"] and [st["operation_id"] for st in sq["steps"]] == [
            "route.send",
            "route.send",
        ]
        assert [st["arguments_match"] for st in sq["steps"]] == [
            {"route": "primary"},
            {"route": "backup"},
        ]
        # Every expected call that was never sent is listed once; every returned receipt is listed in order.
        assert {(x["operation_id"], str(x["arguments_match"])) for x in rv["not_sent"]} == {
            (st["operation_id"], str(st["arguments_match"])) for st in sq["steps"] if not st["sent"]
        }
        assert all(r["receipt"].get("status") for r in rv["receipts"])
        env_view = episode_views.view(
            c, ws, Actor("admin-test", "person", "Admin", "admin", True), eps[2]["id"]
        )
        assert env_view["rubric"]["environment_error"] == "ledger fixture missing"
        # The rule's suggestion says whose it is: the environment's, never the model's.
        assert env_view["episode"]["likely_cause"] == "environment defect"
        assert view["episode"]["likely_cause"] == "critical control failed"
        assert env_view["rubric"]["points"] is None
        # The readiness view: the task's title and each case's change; each attempt's outcome kept apart.
        task_view = built["readiness"]["tasks"][0]
        assert task_view["title"] == "Investigate C-1"
        row = task_view["per_model"][0]["cases"][0]
        assert row["change"] == "H02 rejects, the backup accepts"
        assert [a["outcome"] for a in row["attempts"]] == ["failed", "failed", "environment_error"]
        assert built["header"]["readiness_gate"] is True
        tab = report.tab(c, ws, run_id, "readiness")
        assert tab["ready"] and tab["view"]["models"][0]["gate_met"] is False
