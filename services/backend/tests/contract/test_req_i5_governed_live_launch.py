from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.live import agent, approvals, gateway
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import episodes
from anvil.rlgym.runs import worker
from anvil.rlgym.v3 import governed_run, governed_worker


@pytest.mark.parametrize("failure", ["plan-and-final", "episode-cap", "tool-error"])
def test_governed_failed_turn_log_round_trips_only_to_admin(failure, tmp_path, monkeypatch):
    episode = {
        "id": "run-x-e0001",
        "run_id": "run-x",
        "system_id": "alpha",
        "system_version": 1,
        "kind": "case",
        "task_id": "task-x",
        "task_revision": 1,
        "case_id": "case-x",
        "attempt": 1,
        "tries": 1,
    }
    manifest = {
        "models": [{"system_id": "alpha", "version": 1, "live": {"approval_id": "mock"}}],
        "template": {},
        "governed_v3": {"fixture": True},
    }
    c, session = Mock(), Mock()
    calls = []
    gate = SimpleNamespace(
        plans=[],
        events=[],
        check_tool=lambda: None,
        is_policy_deny=lambda _: False,
        intercept=lambda *_: None,
        effect=lambda _: "READ",
    )

    def call(messages):
        calls.append(list(messages))
        if len(calls) == 2 and failure == "episode-cap":
            raise agent.EpisodeCapReached("episode limit")
        return SimpleNamespace(
            text='{"tool":"read_case","args":{}}'
            if failure == "tool-error"
            else "incomplete reply",
            tokens_in=31,
            tokens_out=5,
            finish_reason="stop",
            reasoning="not actor-visible",
        )

    call.tokens_in, call.tokens_out, call.cost = 31, 5, Decimal("0.004")
    monkeypatch.setattr(agent, "LiveCaller", Mock(return_value=call))
    monkeypatch.setattr(worker, "GATEWAY_FACTORY", Mock())
    monkeypatch.setattr(worker, "_lane_caps", lambda *_: [])
    monkeypatch.setattr(worker, "system_scope", lambda _: nullcontext(c))
    monkeypatch.setattr(governed_worker, "provider_available", lambda _: True)
    monkeypatch.setattr(governed_worker, "resolve_live_grading", Mock())

    def perform(*_, live_provider, turn_log, **kwargs):
        policy = agent.live_agent(
            live_provider,
            "Review the fixture.",
            ["read_case"],
            log=turn_log,
            plan_gate=gate,
            max_tool_calls=2,
        )
        final = next(policy)
        if failure == "tool-error":
            assert final["tool"] == "read_case"
            raise RuntimeError("Offline tool error")
        assert final["final"] is None
        raise GymError(
            "CONTENT_BLOCKED", "The governed agent did not submit a valid plan and final output"
        )

    monkeypatch.setattr(governed_worker, "perform", perform)
    with pytest.raises((RuntimeError, GymError)) as error:
        worker._execute_governed(
            "workspace",
            episode,
            {"id": "run-x", "execution_mode": "live", "episode_timeout_s": 20},
            manifest,
            None,
            {},
            lambda: session,
        )
    assert error.value.partial["live"] is True
    assert error.value.partial["tokens"] == {"in": 31, "out": 5}
    session.close.assert_called_once()
    monkeypatch.setattr(worker.scoring, "EVIDENCE_ROOT", tmp_path)
    ref, digest = worker.keep_trajectory(
        "workspace", episode, error.value, "errored", str(error.value)
    )
    assert worker.keep_trajectory("workspace", episode, error.value, "errored", "other") is None

    monkeypatch.setattr(episodes, "_episode", lambda *_: {**episode, "manifest": manifest})
    outbox_ref = {"bundle_ref": ref, "sealed_sha256": digest, "attempt": "1"}
    c.execute.return_value.fetchall.return_value = [outbox_ref]
    admin = Actor("owner", "person", "Owner", "admin")
    with pytest.raises(GymError, match="Only workspace admins"):
        episodes.failed_turn_logs(
            c, "workspace", Actor("other", "person", "Other", "viewer"), episode["id"]
        )
    output = episodes.failed_turn_logs(c, "workspace", admin, episode["id"])
    assert output["governed"] is True
    [log] = output["logs"]
    assert log["state"] == "available" and log["sha256"] == digest
    assert log["messages"][1]["content"] == "Review the fixture."
    assert len(log["turns"]) == (2 if failure == "plan-and-final" else 1)
    assert all("reasoning" not in row for row in log["turns"])
    if failure == "plan-and-final":
        assert log["unreadable_final"]["turns"] == [1, 2]
        assert log["turns"][0]["nudge"]
    elif failure == "episode-cap":
        assert log["failed_call"] == {"turn": 2, "code": "LIVE_EPISODE_CAP"}
    outbox_ref["sealed_sha256"] = "a" * 64
    assert episodes.failed_turn_logs(c, "workspace", admin, episode["id"])["logs"] == [
        {"attempt": 1, "state": "unavailable"}
    ]


@pytest.fixture
def live_plan(monkeypatch):
    owner = "fixture-plan-owner"
    ctx = SimpleNamespace(
        c=Mock(),
        ws="fixture-workspace",
        actor=SimpleNamespace(id=owner, profile="admin", kind="person"),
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
    pin = {"id": "fixture-approval", "approved_by": "independent-admin", "per_run_cap_usd": 2.00}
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
    pin["approved_by"] = ctx.actor.id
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
def test_req_i5_governed_live_requires_provider_flag_and_reviewed_pin_without_mock_hook(
    monkeypatch, provider
):
    models = [{"provider": provider, "live": {"approval_id": "fixture-approval"}}]
    monkeypatch.setattr(governed_worker, "GRADER_FACTORY", None)
    monkeypatch.setattr(gateway, "live_enabled", lambda: True)
    assert governed_worker.provider_available(models)
    assert not governed_worker.provider_available([{"provider": "mock"}])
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


def test_req_i6_same_admin_requires_flag_exact_pilot_and_label(live_plan, monkeypatch):
    from anvil import config

    ctx, models, pin, _ = live_plan
    ctx.ws = "3981732d-51f5-5fd2-a151-ec2b6687a27d"
    ctx.actor.kind = "person"
    pin["approved_by"] = ctx.actor.id
    launch = {"budget_usd": "0.64"}
    pin["approval_mode"] = "single_operator"

    def policy():
        return governed_run.live_launch_check(ctx, launch, models, case_count=16, attempts=4)

    monkeypatch.delenv("RLGYM_SINGLE_OPERATOR_LIVE", raising=False)
    assert not policy()[0][0]["ok"]
    monkeypatch.setenv("RLGYM_SINGLE_OPERATOR_LIVE", "true")
    items, totals = policy()
    assert all(item["ok"] for item in items)
    assert totals["live_approval_provenance"]["label"] == "single-operator approval (REQ-I6)"
    del pin["approval_mode"]
    assert not policy()[0][0]["ok"]
    pin["approval_mode"] = "single_operator"
    ctx.ws = "another-workspace"
    assert not policy()[0][0]["ok"]
    ctx.ws = "3981732d-51f5-5fd2-a151-ec2b6687a27d"
    monkeypatch.setattr(config, "ENV", "cloud")
    assert not policy()[0][0]["ok"]


def test_req_i6_single_operator_never_overrides_reviewed_approval_or_budget(live_plan, monkeypatch):
    ctx, models, pin, require_for = live_plan
    ctx.ws = "3981732d-51f5-5fd2-a151-ec2b6687a27d"
    ctx.actor.kind = "person"
    pin["approved_by"] = ctx.actor.id
    pin["approval_mode"] = "single_operator"
    monkeypatch.setenv("RLGYM_SINGLE_OPERATOR_LIVE", "true")
    pin["id"] = "wrong-approval"
    items, _ = governed_run.live_launch_check(
        ctx, {"budget_usd": "0.63"}, models, case_count=16, attempts=4
    )
    assert {item["key"] for item in items if not item["ok"]} == {"live_approval", "budget"}
    require_for.side_effect = GymError("ADMISSION_REFUSED", "Expired or over cap")
    items, _ = governed_run.live_launch_check(
        ctx, {"budget_usd": "0.64"}, models, case_count=16, attempts=4
    )
    assert not items[0]["ok"]


def test_req_i6_persisted_single_operator_label_only_in_live_report_provenance():
    from anvil.rlgym.results.enterprise_view import approval_notes

    manifest = {
        "execution_mode": "live",
        "live_approval_provenance": {
            "label": approvals.SINGLE_OPERATOR_LABEL,
            "operator_id": "owner-person",
            "approval_ids": ["la-verified"],
        },
    }
    assert approval_notes(manifest) == [approvals.SINGLE_OPERATOR_LABEL]
    assert approvals.SINGLE_OPERATOR_LABEL not in approval_notes(
        {**manifest, "execution_mode": "controlled_mock"}
    )


def test_owner_reviewed_launch_requires_room_after_open_holds(live_plan, monkeypatch):
    ctx, models, pin, _ = live_plan
    room = Mock(return_value=False)
    monkeypatch.setattr(approvals, "room", room)
    items, _ = governed_run.live_launch_check(
        ctx, {"budget_usd": "0.64"}, models, case_count=16, attempts=4, include_holds=True
    )
    room.assert_called_once_with(ctx.c, ctx.ws, pin, None, Decimal("0.64"))
    assert [item["key"] for item in items if not item["ok"]] == ["live_approval"]
