"""Paid dispatch recovery with real PostgreSQL and a simulated provider."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from conftest import seed_approval, seed_run

from anvil.rlgym.common import GymError, system_scope
from anvil.rlgym.live import agent, approvals
from anvil.rlgym.live.gateway import Ambiguous, Completion
from anvil.rlgym.runs import worker


@pytest.fixture
def live_run(owner, ws, monkeypatch):
    run = seed_run(owner, ws, models=[("m1", "m1"), ("m2", "m2")], cases=["c1", "c2"], budget=10)
    owner.execute("UPDATE runs.runs SET execution_mode='live',infra_retries=2 WHERE id=%s", (run,))
    for model in ("m1", "m2"):
        instance_id = "inst-" + uuid4().hex[:10]
        owner.execute(
            """INSERT INTO runs.instances(id,workspace_id,run_id,environment_version_id,local_image_id,container,
                       idle_timeout_s,lane_id)
               SELECT %s,workspace_id,run_id,'test-env@1','test-image',%s,900,id
               FROM runs.run_lanes WHERE run_id=%s AND system_id=%s""",
            (instance_id, instance_id, run, model),
        )
        owner.execute(
            "UPDATE runs.run_lanes SET state='active',instance_id=%s WHERE run_id=%s AND system_id=%s",
            (instance_id, run, model),
        )
    monkeypatch.setattr(worker, "_live_ok", lambda: True)
    monkeypatch.setattr(worker, "SESSION_FACTORY", lambda instance: None)
    monkeypatch.setattr(
        worker, "_context", lambda *args: ({"infra_retries": 2}, {"manifest": {}}, {}, None)
    )
    monkeypatch.setattr(worker.content, "load_episode", lambda *args: None)
    return run


def expire(owner, episode):
    owner.execute(
        "UPDATE runs.episodes SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s",
        (episode["id"],),
    )


@pytest.mark.parametrize("late_outcome", ["success", "failure"])
def test_live_recovery_after_dispatch_never_replays_or_accepts_a_stale_finish(
    owner, ws, live_run, late_outcome, monkeypatch
):
    first = worker.lease(ws)
    assert first["system_id"] == "m1"
    approval = seed_approval(owner, ws, total=2, per_run=2)
    ready, finish = Event(), Event()
    provider_calls = []

    def before_dispatch(hold):
        with system_scope(ws) as c:
            worker._begin_live_dispatch(c, first, hold)

    def provider(*args, **kwargs):
        provider_calls.append(first["id"])
        owner.execute(
            """UPDATE systems.live_reservations SET expires_at=clock_timestamp()-interval '1 second'
               WHERE episode_id=%s AND settled_at IS NULL""",
            (first["id"],),
        )
        ready.set()
        assert finish.wait(20)
        if late_outcome == "failure":
            raise Ambiguous("simulated disconnect")
        return Completion('{"final":{}}', 10, 10)

    def execute(*args, **kwargs):
        caller([{"role": "user", "content": "synthetic case"}])
        return {}

    monkeypatch.setattr(approvals, "max_cost", lambda *args, **kwargs: Decimal("0.75"))
    monkeypatch.setattr(agent.pacing, "send", lambda _provider, _rpm, call, **kwargs: call())
    caller = agent.LiveCaller(
        SimpleNamespace(complete=provider),
        ws,
        live_run,
        first["id"],
        {
            "provider": approval["provider"],
            "model_id": approval["model_id"],
            "live": {"approval_id": approval["id"]},
        },
        system_id="m1",
        before_dispatch=before_dispatch,
    )
    monkeypatch.setattr(worker, "execute", execute)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(worker.run_episode, ws, first, score=False)
        try:
            assert ready.wait(20)
            with system_scope(ws) as c:
                assert approvals.held(c, ws, approval["id"]) == Decimal("0.75")
            expire(owner, first)
            pool.submit(worker.recover_leases, ws).result(timeout=20)
            second = worker.lease(ws)
            assert second["system_id"] == "m2"  # Recovery did not stop the healthy lane.
            worker.start_lanes(ws)
            following = worker.lease(ws)
            assert (following["system_id"], following["case_id"], following["tries"]) == (
                "m1",
                "c2",
                1,
            )
            old = owner.execute(
                "SELECT state,tries,last_error FROM runs.episodes WHERE id=%s",
                (first["id"],),
            ).fetchone()
            assert (
                old["state"] == "errored"
                and old["tries"] == 1
                and "replay blocked" in old["last_error"]
            )
            lanes = owner.execute(
                """SELECT i.container FROM runs.run_lanes l JOIN runs.instances i ON i.id=l.instance_id
                   WHERE l.run_id=%s AND l.system_id='m1'""",
                (live_run,),
            ).fetchone()
            assert lanes["container"].startswith("test-lane-")
            old_instance = owner.execute(
                """SELECT count(*) AS n FROM runs.instances i JOIN runs.run_lanes l ON l.id=i.lane_id
                   WHERE l.run_id=%s AND l.system_id='m1' AND i.stopped_at IS NOT NULL""",
                (live_run,),
            ).fetchone()
            assert old_instance["n"] == 1
        finally:
            finish.set()
        assert future.result(timeout=20) == "lease"
    assert provider_calls == [first["id"]]
    attempt = owner.execute(
        "SELECT outcome,error_code FROM runs.episode_attempts WHERE episode_id=%s",
        (first["id"],),
    ).fetchone()
    assert attempt == {"outcome": "lease_lost", "error_code": "LIVE_LEASE_EXPIRED"}
    assert (
        owner.execute(
            "SELECT 1 FROM runs.sealed_evidence WHERE episode_id=%s", (first["id"],)
        ).fetchone()
        is None
    )
    assert (
        owner.execute(
            "SELECT 1 FROM scoring.episode_scores WHERE episode_id=%s", (first["id"],)
        ).fetchone()
        is None
    )
    with system_scope(ws) as c:
        ledger = c.execute(
            "SELECT status,cost_usd FROM systems.live_calls WHERE episode_id=%s", (first["id"],)
        ).fetchall()
        assert ledger == [{"status": "ambiguous", "cost_usd": Decimal("0.75")}]
        assert approvals.held(c, ws, approval["id"]) == 0


def test_pre_dispatch_expiry_can_retry_on_a_new_instance_but_old_attempt_cannot_send(
    owner, ws, live_run
):
    first = worker.lease(ws)
    approval = seed_approval(owner, ws)
    hold = approvals.reserve(
        ws,
        approval,
        "0.10",
        "agent",
        run_id=live_run,
        episode_id=first["id"],
        system_id=first["system_id"],
    )
    expire(owner, first)
    worker.recover_leases(ws)
    worker.start_lanes(ws)
    second = worker.lease(ws)
    assert (second["id"], second["tries"]) == (first["id"], 2)
    with (
        pytest.raises(GymError, match="lease expired before provider dispatch"),
        system_scope(ws) as c,
    ):
        worker._begin_live_dispatch(c, first, hold)
    assert (
        owner.execute(
            "SELECT count(*) AS n FROM systems.live_calls WHERE episode_id=%s",
            (first["id"],),
        ).fetchone()["n"]
        == 0
    )


def test_database_recovery_settles_answered_dispatch_without_replaying_the_episode(
    owner, ws, live_run
):
    first = worker.lease(ws)
    approval = seed_approval(owner, ws)
    hold = approvals.reserve(
        ws,
        approval,
        "0.10",
        "agent",
        run_id=live_run,
        episode_id=first["id"],
        system_id=first["system_id"],
    )
    with system_scope(ws) as c:
        worker._begin_live_dispatch(c, first, hold)

    def pending(c):
        approvals.record(
            c,
            ws,
            approval,
            "agent",
            "ok",
            cost=Decimal("0.05"),
            run_id=live_run,
            episode_id=first["id"],
            reservation=hold,
        )

    exc = agent.DatabaseLost("simulated database failure", pending=(pending,))
    assert worker.database_lost(ws, first, {"infra_retries": 2}, exc, wait_s=0) == "errored"
    assert owner.execute(
        "SELECT state,tries FROM runs.episodes WHERE id=%s",
        (first["id"],),
    ).fetchone() == {"state": "errored", "tries": 1}
    with system_scope(ws) as c:
        assert approvals.held(c, ws, approval["id"]) == 0
        assert c.execute(
            "SELECT status,cost_usd FROM systems.live_calls WHERE episode_id=%s",
            (first["id"],),
        ).fetchall() == [{"status": "ok", "cost_usd": Decimal("0.05")}]


@pytest.mark.parametrize("status", [401, 403, 429])
def test_first_auth_refusal_stops_only_its_lane(owner, ws, live_run, status, monkeypatch):
    import httpx
    from pydantic import SecretStr

    from anvil.rlgym.live.gateway import Gateway
    from anvil.rlgym.runs import lanes

    first = worker.lease(ws)
    assert first["system_id"] == "m1"
    approval = seed_approval(owner, ws, total=2, per_run=2)
    responses = []

    def provider_response(_request):
        responses.append(status)
        return httpx.Response(status, json={"error": {"message": "mock provider rejected"}})

    def before_dispatch(hold):
        with system_scope(ws) as c:
            worker._begin_live_dispatch(c, first, hold)

    monkeypatch.setattr(
        worker,
        "_context",
        lambda *args: ({"infra_retries": 2, "execution_mode": "live"}, {"manifest": {}}, {}, None),
    )
    monkeypatch.setattr(agent.pacing, "send", lambda _provider, _rpm, call, **kwargs: call())
    caller = agent.LiveCaller(
        Gateway(
            transport=httpx.MockTransport(provider_response),
            credentials={approval["provider"]: SecretStr("fake-transport-only-value")},
        ),
        ws,
        live_run,
        first["id"],
        {
            "provider": approval["provider"],
            "model_id": approval["model_id"],
            "live": {"approval_id": approval["id"]},
        },
        system_id="m1",
        before_dispatch=before_dispatch,
        episode_try=first["tries"],
    )
    monkeypatch.setattr(
        worker,
        "execute",
        lambda *args, **kwargs: caller([{"role": "user", "content": "synthetic case"}]),
    )
    assert worker.run_episode(ws, first, score=False) == "errored"
    assert responses == [status]
    worker.finish_lanes(ws)
    with system_scope(ws) as c:
        notes = {lane["system_id"]: lane for lane in lanes.progress(c, live_run)}
        ledger = c.execute(
            "SELECT status,cost_usd FROM systems.live_calls WHERE episode_id=%s", (first["id"],)
        ).fetchall()
        assert ledger == [{"status": "error", "cost_usd": Decimal(0)}]
        assert approvals.held(c, ws, approval["id"]) == 0
    assert (
        notes["m2"]["state"] == "active" and notes["m2"]["queued"] == 2 and not notes["m2"]["note"]
    )
    if status in (401, 403):
        assert notes["m1"]["state"] == "done" and notes["m1"]["queued"] == 0
        assert f"HTTP {status}" in notes["m1"]["note"]
        assert worker.lease(ws)["system_id"] == "m2"
        queue = owner.execute(
            """SELECT tries,last_error FROM runs.episodes
               WHERE run_id=%s AND system_id='m1' AND case_id='c2'""",
            (live_run,),
        ).fetchone()
        assert queue["tries"] == 0 and "Remaining episodes were not run" in queue["last_error"]
    else:
        assert notes["m1"]["state"] == "active" and notes["m1"]["queued"] == 1
        assert not notes["m1"]["note"]


def test_owner_selected_lanes_reserve_against_frozen_allocations_and_run_budget(owner, ws):
    run = seed_run(owner, ws, models=[("m1", "m1"), ("m2", "m2")], cases=["only"], budget="0.50")
    first = seed_approval(owner, ws, total=1, per_run="0.50", model="model-1")
    second = seed_approval(owner, ws, total=1, per_run="0.50", model="model-2")
    caps = worker._lane_caps(
        ws,
        {
            "owner_selection": True,
            "models": [
                {"system_id": "m1", "live": {"run_allocation_usd": "0.40"}},
                {"system_id": "m2", "live": {"run_allocation_usd": "0.10"}},
            ],
        },
    )

    def hold(pin, system, amount):
        return approvals.reserve(
            ws, pin, Decimal(amount), "agent", run_id=run, system_id=system, lane_caps=caps
        )

    assert hold(first, "m1", "0.30")
    assert hold(first, "m1", "0.11") is None
    assert hold(second, "m2", "0.11") is None
    assert hold(second, "m2", "0.10")
    assert hold(first, "m1", "0.10")
    assert hold(first, "m1", "0.01") is None
    with system_scope(ws) as c:
        assert approvals.held(c, ws, run_id=run) == Decimal("0.50")
