from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.live import agent, approvals, gateway
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import worker
from anvil.rlgym.v3 import governed_run, governed_worker


@pytest.fixture
def live_plan(monkeypatch):
    owner = "fixture-plan-owner"
    ctx = SimpleNamespace(
        c=Mock(), ws="fixture-workspace", actor=SimpleNamespace(id=owner, profile="admin")
    )
    models = [
        {
            "system_id": "alpha",
            "version": 1,
            "name": "Alpha",
            "provider": "anthropic",
            "model_id": "fixture-model",
            "spend_per_episode_usd": 0.01,
            "live": {"approval_id": "fixture-approval", "per_run_cap_usd": 2.00},
        }
    ]
    pin = {"id": "fixture-approval", "approved_by": owner, "per_run_cap_usd": 2.00}
    verify = Mock(return_value=pin)
    monkeypatch.setattr(approvals, "require_for", verify)
    return ctx, models, pin, verify


def test_req_i5_live_admission_projects_exact_case_attempt_and_reviewed_cap(live_plan):
    ctx, models, _, verify = live_plan
    items, totals = governed_run.live_launch_check(
        ctx, {"budget_usd": "0.64"}, models, case_count=16, attempts=4
    )
    assert totals["episodes"] == 64
    assert totals["projected_usd"] == 0.64
    assert totals["per_model"][0]["episodes"] == 64
    assert all(item["ok"] for item in items)
    verify.assert_called_once_with(
        ctx.c, ctx.ws, "anthropic", "fixture-model", "agent", hf_revision=None, estimate_usd=0.64
    )


def test_req_i5_live_admission_refuses_budget_and_another_admin_approval(live_plan):
    ctx, models, pin, _ = live_plan
    pin["approved_by"] = "different-admin"
    items, _ = governed_run.live_launch_check(
        ctx, {"budget_usd": "0.63"}, models, case_count=16, attempts=4
    )
    assert {item["key"] for item in items if not item["ok"]} == {"budget", "live_approval"}


def test_req_i5_governed_paid_plan_requires_exact_approval_digest_and_stable_client_correlation():
    body = {"plan_sha256": "1" * 64}
    assert governed_run.launch_identity(body, "a" * 48) == {
        "plan_sha256": "1" * 64,
        "idempotency_key": "a" * 48,
    }
    with pytest.raises(GymError, match="plan SHA-256"):
        governed_run.launch_identity({"plan_sha256": "not-reviewed"}, "a" * 48)
    with pytest.raises(GymError, match="correlation"):
        governed_run.launch_identity(body, "bearer-credentials-are-not-a-launch-reference")


@pytest.mark.parametrize("provider", ["anthropic", "together", "fireworks", "openrouter"])
def test_req_i5_governed_live_requires_provider_flag_reviewed_pin_and_local_grader(
    monkeypatch, provider
):
    models = [{"provider": provider, "live": {"approval_id": "fixture-approval"}}]
    monkeypatch.setattr(governed_worker, "GRADER_FACTORY", None)
    monkeypatch.setattr(gateway, "live_enabled", lambda: True)
    assert not governed_worker.provider_available(models)
    monkeypatch.setattr(governed_worker, "GRADER_FACTORY", Mock())
    assert governed_worker.provider_available(models)
    assert not governed_worker.provider_available([{"provider": provider, "live": {}}])
    assert not governed_worker.provider_available([*models, {"provider": "mock"}])
    monkeypatch.setattr(gateway, "live_enabled", lambda: False)
    assert not governed_worker.provider_available(models)


def test_req_i5_paid_start_requires_completed_provider_free_proof_for_the_exact_suite(live_plan):
    ctx, _, _, _ = live_plan
    suite = {"id": "example-suite", "suite_sha256": "2" * 64}
    pins = {"release_sha256": "3" * 64, "bundle_sha256": "4" * 64, "protocol_sha256": "5" * 64}
    row = {
        "state": "completed",
        "suite_version_id": suite["id"],
        "manifest": {
            **pins,
            "release_scope": "ordinary_qualified",
            "provider_mode": "not_invoked",
            "suite": {"sha256": suite["suite_sha256"]},
            "dry_run_passed": True,
        },
    }
    row["scoring_finished"] = True
    row["manifest_sha256"] = jcs_sha256(row["manifest"])
    ctx.c.execute.return_value.fetchone.return_value = row
    assert governed_run.require_dry_run(ctx, "run-0016", suite, pins) == "run-0016"
    assert ctx.c.execute.call_args.args[1] == (ctx.ws, "run-0016")
    for change in (
        {"release_scope": "fixture"},
        {"provider_mode": "live"},
        {"protocol_sha256": "6" * 64},
        {"dry_run_passed": False},
    ):
        changed = {**row["manifest"], **change}
        ctx.c.execute.return_value.fetchone.return_value = {
            **row,
            "manifest": changed,
            "manifest_sha256": jcs_sha256(changed),
        }
        with pytest.raises(GymError, match="matching provider-free replay"):
            governed_run.require_dry_run(ctx, "run-0016", suite, pins)


def test_req_i5_governed_live_worker_uses_shared_metered_caller_without_a_provider_request(
    monkeypatch,
):
    caller = SimpleNamespace(tokens_in=108, tokens_out=23, cost=Decimal("0.004"))
    ledger_transport = Mock(return_value=caller)
    gateway_factory = Mock()
    c = Mock()
    session = Mock()
    graded = Mock(return_value={"governed_verdict": {}, "review_evidence": []})
    dispatch = Mock()
    private = object()
    preflight = Mock(return_value=private)
    monkeypatch.setattr(agent, "LiveCaller", ledger_transport)
    monkeypatch.setattr(worker, "GATEWAY_FACTORY", gateway_factory)
    monkeypatch.setattr(worker, "_lane_caps", lambda *_: [4])
    monkeypatch.setattr(worker, "system_scope", lambda _: nullcontext(c))
    monkeypatch.setattr(worker, "_begin_live_dispatch", dispatch)
    monkeypatch.setattr(governed_worker, "provider_available", lambda _: True)
    monkeypatch.setattr(governed_worker, "resolve_live_grading", preflight)
    monkeypatch.setattr(governed_worker, "perform", graded)
    model = {
        "system_id": "alpha",
        "version": 1,
        "provider": "anthropic",
        "live": {"approval_id": "plan-approval"},
    }
    episode = {"id": "episode", "tries": 2, "system_id": "alpha", "system_version": 1}
    run = {"id": "run-0001", "execution_mode": "live", "episode_timeout_s": 120}
    manifest = {"models": [model], "template": {}}
    evidence = worker._execute_governed(
        "workspace", episode, run, manifest, None, {}, lambda: session
    )
    assert not evidence["synthetic"] and evidence["cost_usd"] == 0.004
    assert evidence["tokens"] == {"in": 108, "out": 23}
    assert graded.call_args.kwargs["live_provider"] is caller
    assert graded.call_args.kwargs["resolved_grading"] is private
    assert ledger_transport.call_args.args == (
        gateway_factory.return_value,
        "workspace",
        "run-0001",
        "episode",
        model,
    )
    assert ledger_transport.call_args.kwargs[
        "episode_try"
    ] == 2 and ledger_transport.call_args.kwargs["lane_caps"] == [4]
    ledger_transport.call_args.kwargs["before_dispatch"]("fixture-reservation")
    dispatch.assert_called_once_with(c, episode, "fixture-reservation")
    session.close.assert_called_once()


def test_req_i5_invalid_private_grading_refuses_before_gateway_or_reservation(monkeypatch):
    factory = Mock()
    caller = Mock()
    session = Mock()
    tenant = Mock()
    preflight = Mock(side_effect=GymError("CONTENT_BLOCKED", "Missing protected compile inputs"))
    monkeypatch.setattr(governed_worker, "provider_available", lambda _: True)
    monkeypatch.setattr(governed_worker, "resolve_live_grading", preflight, raising=False)
    monkeypatch.setattr(worker, "GATEWAY_FACTORY", factory)
    monkeypatch.setattr(agent, "LiveCaller", caller)
    monkeypatch.setattr(worker, "system_scope", lambda _: nullcontext(tenant))
    model = {
        "system_id": "controlled",
        "version": 1,
        "provider": "anthropic",
        "live": {"approval_id": "test"},
    }
    episode = {"id": "episode", "tries": 1, "system_id": "controlled", "system_version": 1}
    run = {"id": "run-test", "execution_mode": "live", "episode_timeout_s": 120}
    manifest = {"models": [model], "template": {}}
    with pytest.raises(GymError, match="Missing protected compile inputs"):
        worker._execute_governed("workspace", episode, run, manifest, None, {}, session)
    preflight.assert_called_once()
    factory.assert_not_called()
    caller.assert_not_called()
    session.assert_not_called()
