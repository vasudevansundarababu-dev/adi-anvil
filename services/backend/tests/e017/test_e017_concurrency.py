"""E-017 concurrency, against a disposable PostgreSQL: the budget counter (reservations under a row lock), the lane
share, provider pacing, per-lane leasing, the lane cap, and the single coordinator. Threads hit the real database at
the same time; nothing is mocked below the SQL."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from conftest import seed_approval, seed_run

from anvil.rlgym.common import system_scope
from anvil.rlgym.live import approvals, pacing
from anvil.rlgym.runs import lanes, worker


def _together(n, fn):
    """Run fn(i) in n threads released at the same moment; returns the results in order."""
    gate, out = threading.Barrier(n), [None] * n

    def go(i):
        gate.wait()
        out[i] = fn(i)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return out


# --- the budget counter -----------------------------------------------------------------------------------------


def test_concurrent_reservations_never_cross_the_total_cap(owner, ws):
    a = seed_approval(owner, ws, per_run=1, total=1)
    got = _together(20, lambda i: approvals.reserve(ws, a, "0.15", "probe"))
    granted = [g for g in got if g is not None]
    assert len(granted) == 6  # 6 × 0.15 = 0.90 ≤ 1.00; a 7th would cross it
    with system_scope(ws) as c:
        assert approvals.held(c, ws, a["id"]) == Decimal("0.90")


def test_concurrent_reservations_never_cross_the_run_budget(owner, ws):
    a = seed_approval(owner, ws, per_run=5, total=50)
    run = seed_run(owner, ws, models=[("m1", "mock/diligent-v1")], cases=["c1"], budget="0.5")
    got = _together(
        12,
        lambda i: approvals.reserve(ws, a, "0.1", "agent", run_id=run, episode_id=f"{run}-e0001"),
    )
    assert (
        sum(1 for g in got if g is not None) == 5
    )  # the run budget, not the approval's per-run cap of 5


def test_concurrent_reservations_never_cross_the_per_run_cap(owner, ws):
    a = seed_approval(owner, ws, per_run="0.3", total=50)
    run = seed_run(owner, ws, models=[("m1", "mock/diligent-v1")], cases=["c1"], budget=50)
    got = _together(10, lambda i: approvals.reserve(ws, a, "0.1", "agent", run_id=run))
    assert sum(1 for g in got if g is not None) == 3


def test_a_lane_cannot_starve_another_lane(owner, ws):
    """Budget fairness: two lanes whose per-run caps (1 + 1) exceed the run budget (1) get half each. Lane A spending
    as fast as it can stops at its share; lane B still has its whole share."""
    a1 = seed_approval(owner, ws, per_run=1, total=50, model="opus")
    a2 = seed_approval(owner, ws, per_run=1, total=50, model="haiku")
    run = seed_run(
        owner, ws, models=[("opus", "mock/a"), ("haiku", "mock/b")], cases=["c1"], budget=1
    )
    caps = [a1["per_run_cap_usd"], a2["per_run_cap_usd"]]
    greedy = _together(
        10,
        lambda i: approvals.reserve(
            ws, a1, "0.1", "agent", run_id=run, system_id="opus", lane_caps=caps
        ),
    )
    assert sum(1 for g in greedy if g is not None) == 5  # its share: 0.5
    other = [
        approvals.reserve(ws, a2, "0.1", "agent", run_id=run, system_id="haiku", lane_caps=caps)
        for _ in range(6)
    ]
    assert sum(1 for g in other if g is not None) == 5  # untouched by lane A


def test_lane_share_scales_only_when_the_caps_exceed_the_budget():
    assert approvals.lane_share(10, [3, 3], 3) == Decimal(3)
    assert approvals.lane_share(3, [3, 3], 3) == Decimal("1.5")
    assert approvals.lane_share(2, [1, 3], 1) == Decimal("0.5")


def test_settling_replaces_the_reservation_with_the_real_cost(owner, ws):
    a = seed_approval(owner, ws, per_run=1, total=1)
    rid = approvals.reserve(ws, a, "0.9", "probe")
    assert approvals.reserve(ws, a, "0.2", "probe") is None  # 0.9 held
    with system_scope(ws) as c:
        approvals.record(c, ws, a, "probe", "ok", cost=Decimal("0.05"), reservation=rid)
    with system_scope(ws) as c:
        assert approvals.held(c, ws, a["id"]) == 0 and approvals.spent(c, ws, a["id"]) == Decimal(
            "0.05"
        )
    assert approvals.reserve(ws, a, "0.9", "probe") is not None  # 0.05 spent + 0.9 ≤ 1


def test_an_expired_reservation_stops_counting(owner, ws):
    a = seed_approval(owner, ws, per_run=1, total=1)
    assert approvals.reserve(ws, a, "0.9", "probe", hold_s=1) is not None
    assert approvals.reserve(ws, a, "0.5", "probe") is None
    time.sleep(1.2)
    assert approvals.reserve(ws, a, "0.5", "probe") is not None  # the crashed call's hold expired


def test_a_revoked_approval_reserves_nothing(owner, ws):
    a = seed_approval(owner, ws)
    owner.execute(
        "UPDATE systems.live_approvals SET revoked_at=now(), revoked_by='owner', revoke_reason='test' WHERE id=%s",
        (a["id"],),
    )
    assert approvals.reserve(ws, a, "0.01", "probe") is None


# --- provider pacing --------------------------------------------------------------------------------------------


def test_lanes_on_one_provider_share_its_slots(owner):
    key = f"provider:test-{time.time_ns()}"
    waits = sorted(
        _together(10, lambda i: pacing.claim(key, 600))
    )  # 600 rpm: one request every 0.1 s
    assert waits[0] < 0.05
    gaps = [b - a for a, b in zip(waits, waits[1:], strict=False)]
    assert all(0.07 < g < 0.13 for g in gaps), gaps  # ten requests, spaced, whoever sends them


def test_a_429_holds_every_lane_on_that_provider(owner):
    key = f"provider:test-{time.time_ns()}"
    pacing.claim(key, 6000)
    pacing.hold(key, 2)
    assert 1.5 < pacing.claim(key, 6000) <= 2.1


def test_a_429_is_paced_and_sent_again_but_another_error_is_not(owner):
    from anvil.rlgym.common import GymError

    calls, slept, retries = [], [], []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise GymError("LIVE_REFUSED", "Provider answered 429", {"status": 429})
        return "answer"

    out = pacing.send(f"t-{time.time_ns()}", 6000, flaky, retries=retries, sleep=slept.append)
    assert out == "answer" and len(calls) == 3 and len(retries) == 2
    assert all(r["cost_usd"] == 0 for r in retries)
    with pytest.raises(GymError):
        pacing.send(
            f"t-{time.time_ns()}",
            6000,
            lambda: (_ for _ in ()).throw(
                GymError("LIVE_REFUSED", "Provider answered 400", {"status": 400})
            ),
            sleep=slept.append,
        )


def test_pacing_rate_prefers_the_runner_setting_then_the_model():
    assert pacing.rpm_for("anthropic", 50, {"anthropic": 20}) == 20
    assert pacing.rpm_for("anthropic", 50, {}) == 50
    assert pacing.rpm_for("anthropic", None, None) == pacing.DEFAULT_RPM


# --- leasing per lane, the cap, the coordinator -----------------------------------------------------------------


def test_one_running_episode_per_lane_and_lanes_lease_in_parallel(owner, ws):
    run = seed_run(
        owner,
        ws,
        models=[("m1", "mock/diligent-v1"), ("m2", "mock/diligent-v1"), ("m3", "mock/diligent-v1")],
        cases=["c1", "c2", "c3", "c4"],
    )
    worker.SESSION_FACTORY = object()  # no containers in this test
    try:
        worker.start_lanes(ws)  # the default cap (4) admits all three
    finally:
        worker.SESSION_FACTORY = None
    got = _together(9, lambda i: worker.lease(ws))
    leased = [g for g in got if g]
    assert sorted(e["system_id"] for e in leased) == [
        "m1",
        "m2",
        "m3",
    ]  # one per lane, all three at once
    rows = owner.execute(
        "SELECT system_id, count(*) n FROM runs.episodes WHERE run_id=%s AND state='running' GROUP BY 1",
        (run,),
    ).fetchall()
    assert {r["system_id"]: r["n"] for r in rows} == {"m1": 1, "m2": 1, "m3": 1}
    # Each lane's first episode by queue order: a lane runs its episodes in the order a serial run would.
    for e in leased:
        first = owner.execute(
            "SELECT id FROM runs.episodes WHERE run_id=%s AND system_id=%s ORDER BY queued_at, id LIMIT 1",
            (run, e["system_id"]),
        ).fetchone()["id"]
        assert e["id"] == first


def test_lanes_beyond_the_cap_wait_in_order(owner, ws):
    owner.execute("INSERT INTO runs.runner_settings(workspace_id,max_lanes) VALUES(%s,2)", (ws,))
    worker.SESSION_FACTORY = object()  # no containers in this test
    try:
        run = seed_run(
            owner, ws, models=[("a", "mock/x"), ("b", "mock/x"), ("c", "mock/x")], cases=["c1"]
        )
        _together(
            4, lambda i: worker.start_lanes(ws)
        )  # four coordinators at once still respect the cap
        states = {
            r["system_id"]: r["state"]
            for r in owner.execute(
                "SELECT system_id, state FROM runs.run_lanes WHERE run_id=%s", (run,)
            )
        }
        assert states == {"a": "active", "b": "active", "c": "waiting"}
        owner.execute(
            "UPDATE runs.episodes SET state='errored' WHERE run_id=%s AND system_id='a'", (run,)
        )
        worker.finish_lanes(ws)
        worker.start_lanes(ws)
        states = {
            r["system_id"]: r["state"]
            for r in owner.execute(
                "SELECT system_id, state FROM runs.run_lanes WHERE run_id=%s", (run,)
            )
        }
        assert states == {"a": "done", "b": "active", "c": "active"}
    finally:
        worker.SESSION_FACTORY = None


def test_req_i4_run_and_lane_cleanup_share_the_workspace_lock(owner, ws):
    run = seed_run(owner, ws, models=[("m1", "mock/diligent-v1")], cases=["c1"])
    owner.execute("UPDATE runs.episodes SET state='errored' WHERE run_id=%s", (run,))

    with ThreadPoolExecutor(max_workers=2) as pool:
        with system_scope(ws) as guard:
            lanes.lock_lifecycle(guard, ws)
            futures = [
                pool.submit(finish, ws) for finish in (worker.finish_lanes, worker.finish_runs)
            ]
            deadline = time.monotonic() + 5
            waiting = 0
            while waiting != 2 and time.monotonic() < deadline:
                waiting = owner.execute(
                    """SELECT count(*) n FROM pg_locks waiting
                       JOIN pg_locks held USING (locktype, database, classid, objid, objsubid)
                       WHERE waiting.locktype='advisory' AND NOT waiting.granted
                         AND held.granted AND held.pid=%s""",
                    (guard.info.backend_pid,),
                ).fetchone()["n"]
                if waiting != 2:
                    time.sleep(0.02)
            assert waiting == 2
        for future in futures:
            future.result(timeout=10)

    assert (
        owner.execute("SELECT state FROM runs.runs WHERE id=%s", (run,)).fetchone()["state"]
        == "failed"
    )
    assert (
        owner.execute("SELECT state FROM runs.run_lanes WHERE run_id=%s", (run,)).fetchone()[
            "state"
        ]
        == "done"
    )


def test_only_one_process_coordinates(owner):
    from anvil.rlgym.common import _connect

    held = _connect()
    held.autocommit = True
    assert held.execute("SELECT pg_try_advisory_lock(hashtext('rlgym.coordinator')) ok").fetchone()[
        "ok"
    ]
    try:
        worker._guard = None
        assert worker.hold_coordinator_lock() is False  # another process holds it: workers only
    finally:
        held.close()
    assert worker.hold_coordinator_lock() is True
    worker._guard.close()
    worker._guard = None
