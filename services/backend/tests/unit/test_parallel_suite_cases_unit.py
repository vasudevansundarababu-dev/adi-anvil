"""Several episodes of a V4 suite run at once (owner, 2 Jan 2027): the figure, its validation, the environment cap, the
per-episode agent and the shared queue. No database, no model calls. The run itself, the ledger under concurrency,
cancel and 429 backoff are proven on a disposable database in tests/e017/test_parallel_suite_cases.py."""

import threading
import time

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.suite_runs import live
from anvil.rlgym.suite_runs import service as suite_runs
from anvil.rlgym.suite_runs.mock_agent import MockAgent

LINE = {"provider": "anthropic", "model_id": "claude-test", "system_id": "s-1", "version": 1, "config_sha256": "x",
        "live": {"approval_id": "la-1", "params": {}}}


@pytest.mark.parametrize("value", [1, 2, 3, 4])
def test_the_run_screen_figure_is_cases_at_a_time_in_fives(value):
    assert suite_runs._parallel({"parallel": value}) == value
    assert suite_runs.PARALLEL_STEP == 5 and suite_runs.MAX_CONCURRENCY == 20


def test_without_the_figure_a_run_plays_five_at_a_time():
    assert suite_runs._parallel({}) == 1


@pytest.mark.parametrize("value", [0, 5, -1, "2", True, 2.5, None])
def test_any_other_figure_is_refused(value):
    with pytest.raises(GymError) as refused:
        suite_runs._parallel({"parallel": value})
    assert refused.value.code == "VALIDATION_FAILED" and "whole number from 1 to 4" in refused.value.message


def test_a_run_started_before_the_field_uses_the_setting_else_five(monkeypatch):
    monkeypatch.delenv("ANVIL_RLGYM_EPISODE_CONCURRENCY", raising=False)
    assert suite_runs.episode_concurrency({"agent": {}}) == 5
    monkeypatch.setenv("ANVIL_RLGYM_EPISODE_CONCURRENCY", "3")
    assert suite_runs.episode_concurrency({"agent": {}}) == 3
    assert suite_runs.episode_concurrency({"agent": {"concurrency": 2}}) == 2
    monkeypatch.setenv("ANVIL_RLGYM_EPISODE_CONCURRENCY", "99")
    assert suite_runs.episode_concurrency({"agent": None}) == 20
    assert suite_runs.episode_concurrency({"agent": {"parallel": 2, "concurrency": 10}}) == 10
    monkeypatch.setenv("ANVIL_RLGYM_EPISODE_CONCURRENCY", "0")
    assert suite_runs.episode_concurrency({"agent": {}}) == 1
    monkeypatch.setenv("ANVIL_RLGYM_EPISODE_CONCURRENCY", "five")
    assert suite_runs.episode_concurrency({"agent": {}}) == 5


def test_environment_instances_are_not_capped_unless_set(monkeypatch):
    monkeypatch.delenv("ANVIL_RLGYM_MAX_ENVIRONMENTS", raising=False)
    with suite_runs.environment_slot(threading.Event()) as ready:
        assert ready is True


def test_the_environment_cap_holds_across_threads_and_a_stop_ends_the_wait(monkeypatch):
    monkeypatch.setenv("ANVIL_RLGYM_MAX_ENVIRONMENTS", "2")
    lock, now, most, stop = threading.Lock(), [0], [0], threading.Event()

    def use():
        with suite_runs.environment_slot(stop) as ready:
            assert ready
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(0.05)
            with lock:
                now[0] -= 1

    threads = [threading.Thread(target=use) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert most[0] == 2
    # Both instances held: a waiting slot gives up when its run stops.
    hold = threading.Event()
    release = threading.Event()

    def holder():
        with suite_runs.environment_slot(threading.Event()):
            hold.set()
            release.wait()

    holders = [threading.Thread(target=holder) for _ in range(2)]
    for thread in holders:
        thread.start()
    hold.wait()
    time.sleep(0.05)
    stop.set()
    with suite_runs.environment_slot(stop) as ready:
        assert ready is False
    release.set()
    for thread in holders:
        thread.join()


def test_each_episode_has_its_own_agent_and_a_stopped_run_sends_no_more_calls():
    agent = live.LiveAgent(LINE, "w-1", "r-1", gateway=None)
    stop = threading.Event()
    first = suite_runs._episode_agent(agent, {"id": "e-1"}, stop)
    second = suite_runs._episode_agent(agent, {"id": "e-2"}, stop)
    assert (first.episode_id, second.episode_id, agent.episode_id) == ("e-1", "e-2", None)
    assert agent.before_dispatch is None and not first.interrupted
    first.before_dispatch("hold-1")  # running: nothing happens
    stop.set()
    with pytest.raises(GymError) as stopped:
        first.before_dispatch("hold-2")
    assert stopped.value.code == "RUN_STOPPED" and first.interrupted and not second.interrupted


def test_the_live_caller_is_given_the_episode_stop_check(monkeypatch):
    seen = {}

    class Caller:
        def __init__(self, *_args, before_dispatch=None, **_kwargs):
            seen["hook"] = before_dispatch
            raise GymError("LIVE_DISABLED", "stop here")

    from anvil.rlgym.live import agent as live_loop

    monkeypatch.setattr(live_loop, "LiveCaller", Caller)
    mine = suite_runs._episode_agent(live.LiveAgent(LINE, "w-1", "r-1", gateway=None), {"id": "e-1"},
                                     threading.Event())

    class Session:
        operations, observation = {}, {}

    with pytest.raises(GymError):
        mine.play(Session(), {"steps": []}, {"case_id": "c", "case_kind": "k"})
    assert seen["hook"] is mine.before_dispatch


def test_a_mock_episode_gets_its_own_copy_too():
    agent = MockAgent({"mode": "scripted"})
    mine = suite_runs._episode_agent(agent, {"id": "e-1"}, threading.Event())
    assert mine is not agent and mine.config == agent.config and mine.interrupted is False


def test_the_queue_is_taken_in_order_once_each_and_not_after_a_stop():
    play = suite_runs._RunPlay([{"id": n} for n in range(20)])
    taken, lock = [], threading.Lock()

    def slot():
        while (row := play.take()) is not None:
            with lock:
                taken.append(row["id"])
            play.finished()

    threads = [threading.Thread(target=slot) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(taken) == list(range(20)) and play.done == 20
    stopped = suite_runs._RunPlay([{"id": 1}, {"id": 2}])
    first, second = RuntimeError("first"), RuntimeError("second")
    stopped.fail(first)
    stopped.fail(second)
    assert stopped.take() is None and stopped.failure is first and stopped.stop.is_set()
