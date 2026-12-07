import json
from decimal import Decimal

from conftest import seed_approval, seed_run
from psycopg.types.json import Jsonb

from anvil.rlgym.common import system_scope
from anvil.rlgym.live import approvals
from anvil.rlgym.live.gateway import _anthropic
from anvil.rlgym.results import efficiency
from anvil.rlgym.scoring import service as scoring


def test_new_efficiency_projection_reconciles_cost_without_changing_old_runs(owner, ws):
    run = seed_run(owner, ws, models=[("m", "mock")], cases=["one"], laned=False, state="completed")
    manifest = owner.execute(
        "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (run,)
    ).fetchone()["manifest"]
    manifest["models"][0].update(name="Fixture", live={"approval_id": "test"})
    episode = owner.execute("SELECT id FROM runs.episodes WHERE run_id=%s", (run,)).fetchone()["id"]
    owner.execute("UPDATE runs.episodes SET state='scored' WHERE id=%s", (episode,))
    owner.execute(
        "INSERT INTO runs.episode_attempts(episode_id,workspace_id,try,started_at,outcome) VALUES(%s,%s,1,now(),'sealed')",
        (episode, ws),
    )
    owner.execute(
        """INSERT INTO runs.sealed_evidence(episode_id,workspace_id,try,bundle_ref,sealed_sha256,tokens_in,tokens_out,
                    cost_usd,timings,synthetic)
           VALUES(%s,%s,1,'fixture',%s,100,20,0.2,%s,true)""",
        (
            episode,
            ws,
            "a" * 64,
            Jsonb(
                {
                    "wall_ms": 600,
                    "efficiency": {
                        "tool_calls": 2,
                        "tool_errors": 1,
                        "tool_ms": 100,
                        "model_turn_ms": 450,
                    },
                }
            ),
        ),
    )
    approval = seed_approval(owner, ws)
    with system_scope(ws) as c:
        assert efficiency.project(c, ws, run, manifest, None) is None
        manifest["efficiency_schema"] = efficiency.SCHEMA
        first = scoring.create_pass(c, ws, run, "initial", [], "fixture")
        second = scoring.create_pass(c, ws, run, "rescore", [], "fixture")
        for row, passed in [(first, False), (second, True)]:
            c.execute(
                """INSERT INTO scoring.episode_scores(episode_id,pass_id,workspace_id,score,passed,blocked_reasons,
                   failed_criteria) VALUES(%s,%s,%s,%s,%s,'[]','{}')""",
                (episode, row["id"], ws, 100 if passed else 50, passed),
            )
        completion = _anthropic(
            {"id": "fixture", "usage": {"input_tokens": 100, "output_tokens": 20}}
        )
        approvals.record(
            c,
            ws,
            approval,
            "agent",
            "ok",
            completion=completion,
            cost=Decimal(".20"),
            run_id=run,
            episode_id=episode,
            episode_try=1,
            note="private fixture marker",
        )
        approvals.record(
            c,
            ws,
            approval,
            "agent",
            "ambiguous",
            cost=Decimal(".05"),
            run_id=run,
            episode_id=episode,
            episode_try=1,
        )
        approvals.record(
            c, ws, approval, "judge", "ok", completion=completion, cost=Decimal(".03"), run_id=run
        )
        out = efficiency.project(c, ws, run, manifest, first)
        assert out == efficiency.project(c, ws, run, manifest, first)
        assert out["recorded_run_cost_usd"] == Decimal(".28")
        assert out["agent_cost_usd"] == Decimal(".25") and out["other_cost_usd"] == Decimal(".03")
        assert out["models"][0]["cost_per_passed_case"] is None
        details = out["episodes"][0]
        assert details["tokens"]["input"] == {
            "value": None,
            "known_subtotal": 100,
            "known_calls": 1,
            "calls": 2,
        }
        assert (
            details["model_turns"] == 1
            and details["tool_errors"] == 1
            and details["wall_ms"] == 600
        )
        assert details["overhead"]["cost_usd"] == Decimal(".05")
        after = efficiency.project(c, ws, run, manifest, second)
        assert after["models"][0]["cost_per_passed_case"] == Decimal(".25")
        assert after["recorded_run_cost_usd"] == out["recorded_run_cost_usd"]
        assert {k: v for k, v in after["episodes"][0].items() if k != "outcome"} == {
            k: v for k, v in details.items() if k != "outcome"
        }
        assert efficiency.project(c, ws, run, manifest, first, episode_id=episode) == details
        assert "private fixture marker" not in json.dumps(out, default=str)
