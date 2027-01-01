"""Live estimate and confirmation paths with PostgreSQL-shaped approval rows."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest

from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.live import approvals
from anvil.rlgym.runs import service as models
from anvil.rlgym.suite_runs import service as runs
from anvil.rlgym.zen_grading import readiness

MODEL = {"system_id": "frontier", "version": 2}
JUDGE_ID = UUID("e16c26fc-616b-4a89-8dc4-3bbec1a898f7")


@pytest.fixture
def estimate(monkeypatch):
    approval = {
        "id": "agent-approval",
        "provider": "anthropic",
        "model_id": "claude-sonnet-5-5",
        "per_run_cap_usd": Decimal("12.50"),
        "total_cap_usd": Decimal("25"),
        "price_in_per_mtok_usd": Decimal("1"),
        "price_out_per_mtok_usd": Decimal("2"),
        "expires_at": datetime(2030, 4, 5, 12, 30, 1, 123456, tzinfo=UTC),
    }
    judge = {**approval, "id": "judge-approval", "provider": "google", "model_id": "gemini-judge"}
    state = SimpleNamespace(calibrated=True, judge_approved=True, persisted=[])
    pins = {
        "suite_version_id": "suite-1",
        "cases": [{"case_id": "case-1", "case_kind": "review"}],
        "project": {"id": "project-1"},
        "library_check": {"fact_map_id": "map-1", "plan_id": "plan-1"},
        "eval_set": {
            "source": readiness.SOURCE,
            "sha256": "a" * 64,
            "mapping": [
                {"step": "Check evidence", "step_key": "check", "judge_points": [{"rule": "r1"}]},
                {
                    "step": "Optional source",
                    "step_key": "optional",
                    "judge_points": [{"rule": "gap"}],
                },
            ],
        },
    }

    def execute(sql, params=()):
        if "FROM systems.live_approvals" in sql:
            return SimpleNamespace(fetchone=lambda: judge if params[1] == judge["id"] else approval)
        if "FROM results.v4_gradings" in sql:
            return SimpleNamespace(fetchone=lambda: {"n": 2})
        if "SELECT count(*) AS n FROM results.v4_episodes" in sql:
            return SimpleNamespace(fetchone=lambda: {"n": 1})
        if "FROM results.v4_runs" in sql:
            return SimpleNamespace(fetchone=lambda: {"n": 1})
        if "INSERT INTO results.v4_runs" in sql:
            state.persisted.append(params)
            return SimpleNamespace(fetchone=lambda: {"id": JUDGE_ID})
        if "INSERT INTO results.v4_episodes" in sql:
            return None
        raise AssertionError(sql)

    monkeypatch.setattr(runs, "_run_pins", lambda *args: deepcopy(pins))
    monkeypatch.setattr(runs, "_safety_line", lambda pins: None)
    monkeypatch.setattr(runs, "_summary", lambda row: row)
    monkeypatch.setattr(runs, "audit", lambda *args, **kwargs: None)
    monkeypatch.setattr(runs, "emit", lambda *args: None)
    monkeypatch.setattr(
        models,
        "_model_line",
        lambda *args, **kwargs: {
            **MODEL,
            "name": "Frontier",
            "provider": approval["provider"],
            "model_id": approval["model_id"],
            "ok": True,
            "config_sha256": "b" * 64,
            "spend_per_episode_usd": 1.25,
            "live": {"approval_id": approval["id"]},
        },
    )
    monkeypatch.setattr(
        approvals,
        "find",
        lambda c, ws, provider, model, use, hf_revision=None: (
            approval if use == "agent" else judge if state.judge_approved else None
        ),
    )
    monkeypatch.setattr(approvals, "spent", lambda *args: Decimal("2.10"))
    monkeypatch.setattr(approvals, "held", lambda *args: Decimal("1.20"))
    monkeypatch.setattr(
        "anvil.rlgym.judge.providers.configured_judges",
        lambda: {
            "google": {"provider": judge["provider"], "model": judge["model_id"], "key_set": True},
        },
    )
    monkeypatch.setattr(
        readiness.zen, "_by_id", lambda *args: {"fact_map": {}, "library_id": "lib-1"}
    )
    monkeypatch.setattr(readiness.zen, "_intake", lambda row: None)
    monkeypatch.setattr(readiness.zen, "known_gap_rules", lambda *args: {"gap"})
    monkeypatch.setattr(
        readiness.zen,
        "calibrated_version",
        lambda *args, **kwargs: {"id": JUDGE_ID, "sha256": "c" * 64} if state.calibrated else None,
    )
    state.ctx = SimpleNamespace(
        c=SimpleNamespace(execute=execute), ws="ws", actor=Actor("p", "person", "Admin", "admin")
    )
    state.body = {"suite_version_id": pins["suite_version_id"], "models": [{"model": MODEL}]}
    state.approval = approval
    return state


def test_paid_set_estimate_is_json_and_recomputed_at_start(estimate):
    ctx, body = estimate.ctx, estimate.body
    preview = runs.preview_set(ctx, "project-1", body)
    assert json.loads(json.dumps(preview)) == preview
    row = preview["models"][0]
    assert row["limits"] == {
        "approval_id": "agent-approval",
        "per_run_cap_usd": "12.50",
        "remaining_usd": "21.70",
        "expires_at": "2030-04-05T12:30:01.123456+00:00",
    }
    assert row["judge"]["library_versions"] == {"check": {"id": str(JUDGE_ID), "sha256": "c" * 64}}
    assert preview["blockers"] == []
    assert estimate.persisted == []

    estimate.approval["expires_at"] = estimate.approval["expires_at"].astimezone(
        timezone(timedelta(hours=5))
    )
    request = {**body, "confirm": preview["confirm"], "paid_confirmed": True}
    started = runs.start_set(ctx, "project-1", request)
    assert started["runs"] == [{"id": JUDGE_ID}]
    (_, _, _, _, _, _, agent, judge, *_) = estimate.persisted[0]
    assert agent.obj["confirmed"] == row["confirm"]
    assert judge.obj["live"]["approval_id"] == "judge-approval"

    estimate.approval["expires_at"] += timedelta(seconds=1)
    with pytest.raises(GymError, match="They changed") as refused:
        runs.start_set(ctx, "project-1", request)
    assert refused.value.code == "CONFLICT"
    assert len(estimate.persisted) == 1


def test_missing_library_judge_calibration_and_approval_are_reported(estimate):
    estimate.calibrated = estimate.judge_approved = False
    seen = runs.preview_set(estimate.ctx, "project-1", estimate.body)
    blockers = seen["models"][0]["blockers"]
    assert any(
        message.startswith("Judge approval:") and "gemini-judge" in message for message in blockers
    )
    assert any(
        message.startswith("Judge calibration:") and "Check evidence" in message
        for message in blockers
    )
    assert all("Optional source" not in message for message in blockers)
    with pytest.raises(GymError) as refused:
        runs.start_set(
            estimate.ctx,
            "project-1",
            {**estimate.body, "confirm": seen["confirm"], "paid_confirmed": True},
        )
    assert refused.value.code == "ADMISSION_REFUSED"
    assert estimate.persisted == []


def test_live_rescore_preview_hashes_saved_json_pin_and_decimal_cost(estimate, monkeypatch):
    pin = {
        "family": "google",
        "model": "gemini-judge",
        "provider": "google",
        "approval_id": "judge-approval",
    }
    run = {
        "id": JUDGE_ID,
        "state": "graded",
        "agent": {"live": {"approval_id": "agent-approval"}},
        "judge": {
            "live": pin,
            "library_versions": {
                "check": {"id": str(JUDGE_ID), "sha256": "c" * 64},
            },
        },
        "pins": {"eval_set": {"source": readiness.SOURCE}, "scoring_profile": {}},
    }
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    monkeypatch.setattr(runs, "_run", lambda *args: run)
    monkeypatch.setattr(runs.profile, "resolve", lambda pin: {"weights": {}})
    seen = runs.preview_rescore(estimate.ctx, JUDGE_ID)
    assert json.loads(json.dumps(seen)) == seen
    assert seen["run_id"] == str(JUDGE_ID) and seen["judge"] == pin
    assert Decimal(seen["estimate"]["judge_max_usd"]) > 0 and not seen["blockers"]
    assert runs.preview_rescore(estimate.ctx, JUDGE_ID)["confirm"] == seen["confirm"]
    with pytest.raises(GymError, match="They changed") as refused:
        runs.rescore(
            estimate.ctx, JUDGE_ID, {"reason": "Correct a grader fault", "confirm": "stale"}
        )
    assert refused.value.code == "CONFLICT"
