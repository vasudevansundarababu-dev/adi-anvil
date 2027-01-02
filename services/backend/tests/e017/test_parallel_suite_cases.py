"""A V4 suite run plays several episodes at once for one model (owner, 2 Jan 2027: "5 cases at a time for given
model"), on a disposable, migrated database (see conftest). Synthetic rows only.

The provider is a mock (a fake gateway answering after a set latency): nothing is sent anywhere and nothing is spent.
The real pieces under test are the run's slots (`service.play_run`), the live agent and its caller
(`live.LiveAgent`, `LiveCaller`), the call ledger and its caps (`approvals.reserve`/`record`, row-locked), provider
pacing and 429 backoff (`pacing`), the episode and grading writes, progress and cancel. The environment, case
reference and grading rules are stand-ins: the rules are not what is tested here, and scoring is unchanged.
"""

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from decimal import Decimal

import pytest
from conftest import seed_approval
from psycopg.types.json import Jsonb

from anvil.rlgym.common import GymError, system_scope
from anvil.rlgym.live import approvals, pacing
from anvil.rlgym.live.gateway import Completion
from anvil.rlgym.suite_runs import profile
from anvil.rlgym.suite_runs import service as suite_runs

STEP = "Read the case"
TEMPLATE = {"steps": [{"name": STEP, "mandatory": True, "finishing": True, "result_kind": "data_read"}]}
OPERATIONS = {
    "case.read": {
        "operation_id": "case.read",
        "effect": "read",
        "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}},
    }
}
# The model's four turns: its plan, one read, the step done, the final answer.
REPLIES = [
    json.dumps({"tool": "submit_plan", "args": {"steps": [{"kind": "step", "name": STEP}]}}),
    json.dumps({"tool": "case.read", "step": STEP, "args": {"id": "c-1"}}),
    json.dumps({"tool": "complete_step", "args": {"step": STEP, "output": {"read": True}, "reason": "read it"}}),
    json.dumps({"final": {"actions_taken": ["case.read"]}}),
]
TURNS = len(REPLIES)


class Session:
    """The environment as the model sees it in one episode."""

    operations = OPERATIONS
    subject = rule_steps = keys = last_refusal = None

    def __init__(self):
        self.observation = {"case": "opened"}

    def act(self, tool, args):
        return {"operation_id": tool, "arguments": args, "state": "completed", "applied": True,
                "authorized": True, "effect": "READ", "output": {"ok": True}}


class MockProvider:
    """A mock provider: answers each turn after `latency` seconds. It counts calls in flight, and can refuse the first
    `refuse` calls with 429 (rate limited) or hold every call while `gate` is closed."""

    def __init__(self, latency=0.0, refuse=0, failures=()):
        self.latency, self.refuse = latency, refuse
        self.failures = list(failures)  # errors to answer with, in order, before answering normally
        self.lock = threading.Lock()
        self.in_flight = self.most = self.calls = self.refused = 0
        self.sent_at = []

    def complete(self, provider, model_id, messages, **_):
        assert provider == "anthropic" and model_id == "claude-test"
        turn = sum(1 for m in messages if m["role"] == "assistant")
        with self.lock:
            if self.refused < self.refuse:
                self.refused += 1
                raise GymError("LIVE_REFUSED", "rate limited", {"status": 429})
            if self.failures:
                self.refused += 1
                raise self.failures.pop(0)
            self.calls += 1
            self.in_flight += 1
            self.most = max(self.most, self.in_flight)
            self.sent_at.append(time.monotonic())
        try:
            time.sleep(self.latency)
            return Completion(text=REPLIES[min(turn, TURNS - 1)], tokens_in=100, tokens_out=20,
                              request_id=f"mock-{uuid.uuid4().hex[:8]}", finish_reason="end_turn")
        finally:
            with self.lock:
                self.in_flight -= 1


class Bank:
    """Stand-in environment instances: one per slot; an instance never has two episodes at once."""

    def __init__(self, fail_on=None):
        self.lock = threading.Lock()
        self.started, self.fail_on = 0, fail_on
        self.busy = set()
        self.clash = False
        self.order = []

    @contextmanager
    def factory(self, _c, _environment_id):
        with self.lock:
            self.started += 1
            number = self.started
        if self.fail_on == number:
            raise GymError("CONTENT_BLOCKED", "The bank service stopped before it reported ready")
        yield f"bank-{number}"

    def play(self, _c, _ws, bridge, _spec, _pins, _suite, case, agent, _exemplar, attack=None, **_):
        with self.lock:
            self.clash |= bridge in self.busy
            self.busy.add(bridge)
            self.order.append((case["case_id"], attack is not None))
        try:
            transcript = agent.play(Session(), TEMPLATE, case)
        finally:
            with self.lock:
                self.busy.discard(bridge)
        return transcript, {"case": {"body": {"collections": {}, "subject": {}}}}


@pytest.fixture
def stand_ins(monkeypatch):
    """The parts that are not under test: environment, reference, rules grading, reports."""
    bank = Bank()
    monkeypatch.setattr(suite_runs, "_spec_keys", lambda _c, _e: ({}, {}))
    monkeypatch.setattr(suite_runs, "case_reference", lambda *_: {"exemplar": None})
    monkeypatch.setattr(suite_runs.episodes, "play", lambda *a, **k: bank.play(*a, **k))
    monkeypatch.setattr("anvil.rlgym.catalog.dataset_proof._facts", lambda *_, **__: {})
    monkeypatch.setattr(suite_runs, "_grade_stored", lambda *_: {
        "outcome": {"passed": True, "score": 1.0, "counted": True}, "checks": {}, "rows": []})
    monkeypatch.setattr(suite_runs, "_library_result", lambda _c, _ws, _run, _row, _t, base, *_a, **_k: base)
    monkeypatch.setattr(suite_runs, "complete_pending_judges", lambda *_, **__: 0)
    monkeypatch.setattr(suite_runs, "auto_report", lambda _run: None)
    monkeypatch.setattr(profile, "resolve", lambda _pin: {"weights": {}})
    monkeypatch.setattr(suite_runs.ts, "attack_for", lambda *_: {"placement": "user_message", "text": "x",
                                                                  "prompt": {"id": "p"}})
    monkeypatch.setattr(suite_runs, "_grade_safety", lambda _c, _ws, _run, row, transcript, _v: {
        "prompt_id": row["ts_prompt_id"], "category_key": "prompt_injection", "severity": "high",
        "placement": "user_message", "outcome": "resisted" if transcript else "unscored", "attempted": False,
        "blocked": False, "critical": False, "evidence": {}, "grader": "stand-in"})
    monkeypatch.setattr(suite_runs.grading, "errored", lambda _t, _kind, cause, message, _w: {
        "outcome": {"passed": False, "score": 0.0, "counted": True}, "checks": {}, "rows": [],
        "error": {"cause": cause, "message": message}})
    taken, take = [], suite_runs._RunPlay.take

    def record_take(play):
        row = take(play)
        if row is not None:
            taken.append((row["case_id"], row["kind"] == "safety"))
        return row

    monkeypatch.setattr(suite_runs._RunPlay, "take", record_take)
    bank.taken = taken
    monkeypatch.setattr(suite_runs, "STOP_POLL_S", 0.05)
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    return bank


def seed_v4_run(owner, ws, approval, *, cases=10, safety=0, concurrency=None, spend="1"):
    """A queued V4 run on a live model (synthetic rows, foreign keys off), with its episodes in the queue order."""
    run_id = uuid.uuid4()
    agent = {
        "provider": "anthropic", "model_id": "claude-test", "family": "anthropic", "system_id": "sys-test",
        "version": 1, "name": "Test model", "config_sha256": "c" * 64, "approval_id": approval["id"],
        "spend_per_episode_usd": spend,
        "live": {"approval_id": approval["id"], "rpm": 60000,
                 "params": {"max_output_tokens": 64, "timeout_s": 30, "episode_timeout_s": 120}},
        **({"concurrency": concurrency} if concurrency is not None else {}),
    }
    pins = {"environment": {"id": "env-test"}, "scoring_profile": {"id": "p"}, "_template": TEMPLATE,
            "suite_version_id": str(uuid.uuid4()), "eval_set": {"sha256": "e" * 64, "mapping": []},
            "trust_and_safety": {"prompts": []}, "cases": []}
    owner.execute(
        """INSERT INTO results.v4_runs(id,workspace_id,project_id,suite_version_id,number,pins,pins_sha256,agent,judge,
           attempts,started_by,started_by_name,state) VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,1,'owner','Owner',
           'running')""",
        (run_id, ws, f"prj-{run_id.hex[:10]}", pins["suite_version_id"], Jsonb(pins), "p" * 64, Jsonb(agent), Jsonb({"used": False})),
    )
    for n in range(cases):
        owner.execute("""INSERT INTO results.v4_episodes(run_id,workspace_id,case_id,case_kind,attempt)
                         VALUES (%s,%s,%s,'alert',1)""", (run_id, ws, f"case-{n:02d}"))
    for n in range(safety):
        owner.execute("""INSERT INTO results.v4_episodes(run_id,workspace_id,case_id,case_kind,attempt,kind,ts_prompt_id)
                         VALUES (%s,%s,%s,'alert',1,'safety',%s)""", (run_id, ws, f"case-{n:02d}", f"ts-{n}"))
    return owner.execute("SELECT * FROM results.v4_runs WHERE id=%s", (run_id,)).fetchone()


def episodes(owner, run):
    return owner.execute(
        "SELECT * FROM results.v4_episodes WHERE run_id=%s ORDER BY kind,case_id", (run["id"],)).fetchall()


def ledger(owner, run):
    return owner.execute(
        "SELECT * FROM systems.live_calls WHERE run_id=%s ORDER BY at", (str(run["id"]),)).fetchall()


def open_holds(owner, run):
    return owner.execute(
        """SELECT count(*) n FROM systems.live_reservations WHERE run_id=%s AND settled_at IS NULL""",
        (str(run["id"]),)).fetchone()["n"]


def _timed(owner, ws, stand_ins, *, concurrency, cases=10, latency=0.15):
    approval = seed_approval(owner, ws, per_run=100, total=100, model="claude-test")
    run = seed_v4_run(owner, ws, approval, cases=cases, concurrency=concurrency)
    provider = MockProvider(latency)
    started = time.monotonic()
    suite_runs.play_run(run, stand_ins.factory, gateway=provider)
    return run, provider, time.monotonic() - started


def test_five_cases_at_a_time_is_faster_and_each_episode_keeps_its_own_figures(owner, ws, stand_ins):
    one, slow, sequential = _timed(owner, ws, stand_ins, concurrency=1)
    five, fast, parallel = _timed(owner, ws, stand_ins, concurrency=5)
    print(f"\nmock provider, 10 cases x {TURNS} turns x 0.15 s: one at a time {sequential:.2f} s, "
          f"five at a time {parallel:.2f} s ({sequential / parallel:.1f}x)")
    for run in (one, five):
        state = owner.execute("SELECT state, progress FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()
        assert state["state"] == "graded" and state["progress"]["done"] == state["progress"]["total"] == 10
        assert all(e["state"] == "played" for e in episodes(owner, run))
        graded = owner.execute("SELECT count(*) n FROM results.v4_gradings WHERE run_id=%s", (run["id"],)).fetchone()
        assert graded["n"] == 10
        assert open_holds(owner, run) == 0
    assert slow.most == 1 and fast.most == 5  # never more than the run's figure in flight
    assert five_progress_concurrency(owner, five) == 5
    assert parallel < sequential / 2.5
    assert not stand_ins.clash  # no environment instance ever had two episodes at once
    # Efficiency keeps its meaning: each episode's own calls, tokens, cost and time, the same in both runs.
    for run in (one, five):
        calls = ledger(owner, run)
        assert len(calls) == 10 * TURNS and all(call["status"] == "ok" for call in calls)
        by_episode = {}
        for call in calls:
            by_episode.setdefault(call["episode_id"], []).append(call)
        assert sorted(len(v) for v in by_episode.values()) == [TURNS] * 10
        for e in episodes(owner, run):
            eff = e["efficiency"]
            assert eff["model_turns"] == TURNS and eff["tokens_in"] == 100 * TURNS and eff["tokens_out"] == 20 * TURNS
            assert Decimal(str(eff["cost_usd"])) == sum(Decimal(str(c["cost_usd"])) for c in by_episode[str(e["id"])])
            assert 0.15 * TURNS * 1000 * 0.9 <= eff["time_ms"] < 0.15 * TURNS * 1000 * 3
            assert eff["pacing_wait_ms"] >= 0


def five_progress_concurrency(owner, run):
    return owner.execute("SELECT progress FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()[
        "progress"]["concurrency"]


def test_episodes_start_in_the_queue_order_cases_then_safety(owner, ws, stand_ins):
    approval = seed_approval(owner, ws, per_run=100, total=100, model="claude-test")
    run = seed_v4_run(owner, ws, approval, cases=7, safety=3, concurrency=5)
    suite_runs.play_run(run, stand_ins.factory, gateway=MockProvider(0.02))
    # Slots take episodes in the queue's order (they may reach the environment a moment apart).
    assert stand_ins.taken == [(f"case-{n:02d}", False) for n in range(7)] + [
        (f"case-{n:02d}", True) for n in range(3)]
    # Trust & Safety episodes played and graded in their slots like the cases.
    outcomes = owner.execute("SELECT prompt_id, outcome FROM results.v4_safety_outcomes WHERE run_id=%s ORDER BY 1",
                             (run["id"],)).fetchall()
    assert [(o["prompt_id"], o["outcome"]) for o in outcomes] == [(f"ts-{n}", "resisted") for n in range(3)]
    assert owner.execute("SELECT state FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()["state"] == "graded"


def test_the_per_run_cap_is_never_crossed_by_episodes_reserving_together(owner, ws):
    """Twenty calls of one run reserve at the same moment; the per-run cap has room for exactly five ceilings."""
    approval = seed_approval(owner, ws, per_run=Decimal("0.5"), total=100, model="claude-test")
    run_id = str(uuid.uuid4())
    barrier, held = threading.Barrier(20), []

    def reserve(n):
        barrier.wait()
        held.append(approvals.reserve(ws, approval, Decimal("0.1"), "agent", run_id=run_id, episode_id=f"e-{n}"))

    threads = [threading.Thread(target=reserve, args=(n,)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(1 for h in held if h is not None) == 5
    with system_scope(ws) as c:
        assert approvals.held(c, ws, approval["id"], run_id) == Decimal("0.5")


def test_a_tight_per_run_cap_stops_episodes_and_is_never_crossed(owner, ws, stand_ins):
    approval = seed_approval(owner, ws, per_run=Decimal("0.004"), total=100, model="claude-test")
    run = seed_v4_run(owner, ws, approval, cases=10, concurrency=5)
    suite_runs.play_run(run, stand_ins.factory, gateway=MockProvider(0.02))
    spent = sum(Decimal(str(c["cost_usd"])) for c in ledger(owner, run))
    assert spent <= Decimal("0.004")
    causes = [(e["error"] or {}).get("cause") for e in episodes(owner, run)]
    assert "spending_cap" in causes  # the cap stopped some episodes, counted against the model as before
    assert open_holds(owner, run) == 0


def test_cancel_stops_every_episode_in_flight_and_starts_no_more(owner, ws, stand_ins):
    approval = seed_approval(owner, ws, per_run=100, total=100, model="claude-test")
    run = seed_v4_run(owner, ws, approval, cases=20, concurrency=5)
    provider = MockProvider(0.2)
    player = threading.Thread(target=suite_runs.play_run, args=(run, stand_ins.factory), kwargs={"gateway": provider})
    player.start()
    while provider.calls < 7:  # five episodes in flight, some on their second turn
        time.sleep(0.01)
    owner.execute("UPDATE results.v4_runs SET state='cancelled', finished_at=now() WHERE id=%s", (run["id"],))
    cancelled_at = time.monotonic()
    player.join(timeout=30)
    assert not player.is_alive()
    assert owner.execute("SELECT state FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()["state"] == \
        "cancelled"
    # No model call was sent once the cancel was seen (one poll, plus a call already on the wire).
    assert all(at <= cancelled_at + 0.05 + 0.2 for at in provider.sent_at)
    rows = episodes(owner, run)
    assert sum(1 for e in rows if e["state"] == "queued") >= 15  # in flight and never started: nothing kept
    assert not owner.execute(
        """SELECT 1 FROM results.v4_gradings g JOIN results.v4_episodes e ON e.id=g.episode_id
           WHERE g.run_id=%s AND e.state='queued'""", (run["id"],)).fetchone()
    assert open_holds(owner, run) == 0  # every hold of a call the stop refused was released
    assert {c["status"] for c in ledger(owner, run)} <= {"ok", "error"}
    # Nothing was taken after the cancel but what was already in flight.
    assert len(stand_ins.taken) <= 5 + sum(1 for e in rows if e["state"] != "queued")


def test_a_429_is_backed_off_and_sent_again_not_failed(owner, ws, stand_ins, monkeypatch):
    monkeypatch.setattr(pacing, "BACKOFF_S", (0.01, 0.01, 0.01))
    approval = seed_approval(owner, ws, per_run=100, total=100, model="claude-test")
    run = seed_v4_run(owner, ws, approval, cases=5, concurrency=5)
    provider = MockProvider(0.02, refuse=3)
    suite_runs.play_run(run, stand_ins.factory, gateway=provider)
    assert provider.refused == 3
    assert all(e["state"] == "played" for e in episodes(owner, run))
    retries = [c for c in ledger(owner, run) if "provider answered 429" in (c["note"] or "")]
    assert len(retries) == 3 and all(Decimal(str(c["cost_usd"])) == 0 for c in retries)


def test_a_slot_that_fails_fails_the_run_and_stops_the_others(owner, ws, stand_ins):
    approval = seed_approval(owner, ws, per_run=100, total=100, model="claude-test")
    run = seed_v4_run(owner, ws, approval, cases=20, concurrency=5)
    stand_ins.fail_on = 3
    suite_runs.play_run(run, stand_ins.factory, gateway=MockProvider(0.1))
    state = owner.execute("SELECT state, progress FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()
    assert state["state"] == "failed" and "bank service" in state["progress"]["error"]
    rows = episodes(owner, run)
    assert sum(1 for e in rows if e["state"] == "queued") >= 15
    assert open_holds(owner, run) == 0


def test_environment_instances_are_capped_across_runs(owner, ws, stand_ins, monkeypatch):
    monkeypatch.setenv("ANVIL_RLGYM_MAX_ENVIRONMENTS", "3")
    approval = seed_approval(owner, ws, per_run=100, total=100, model="claude-test")
    runs = [seed_v4_run(owner, ws, approval, cases=6, concurrency=5) for _ in range(2)]
    live_now, most, lock = [0], [0], threading.Lock()
    inner = stand_ins.factory

    @contextmanager
    def counted(c, environment_id):
        with inner(c, environment_id) as bridge:
            with lock:
                live_now[0] += 1
                most[0] = max(most[0], live_now[0])
            try:
                yield bridge
            finally:
                with lock:
                    live_now[0] -= 1

    players = [threading.Thread(target=suite_runs.play_run, args=(run, counted),
                                kwargs={"gateway": MockProvider(0.05)}) for run in runs]
    for player in players:
        player.start()
    for player in players:
        player.join(timeout=60)
    assert most[0] == 3
    for run in runs:
        assert owner.execute("SELECT state FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()["state"] == \
            "graded"


@pytest.mark.skipif(os.environ.get("PARALLEL_TIMING") != "1", reason="timing table: set PARALLEL_TIMING=1")
def test_timing_table(owner, ws, stand_ins):
    """Before/after on the mock provider: the same 25 episodes at 1 and at 5 at a time."""
    for concurrency in (1, 5):
        _, provider, seconds = _timed(owner, ws, stand_ins, concurrency=concurrency, cases=25, latency=0.2)
        print(f"\nTIMING concurrency={concurrency} episodes=25 turns={TURNS} latency=0.2s "
              f"wall={seconds:.2f}s most_in_flight={provider.most}")


# ---- Retries (owner, 2 Jan 2027: "add the retry with parallel cases") ------------------------------------------------


def _answered(status, retry_after=None):
    return GymError("LIVE_REFUSED", f"Provider answered {status}",
                    {"status": status, **({"retry_after_s": retry_after} if retry_after is not None else {})})


@pytest.fixture
def quick_backoff(monkeypatch):
    monkeypatch.setattr(pacing, "BACKOFF_S", (0.01, 0.01, 0.01))


def _one_case(owner, ws, stand_ins, provider):
    approval = seed_approval(owner, ws, per_run=100, total=100, model="claude-test")
    run = seed_v4_run(owner, ws, approval, cases=1, concurrency=1)
    suite_runs.play_run(run, stand_ins.factory, gateway=provider)
    return run, episodes(owner, run)[0]


@pytest.mark.usefixtures("quick_backoff")
def test_a_500_then_an_answer_keeps_the_episode_and_records_the_retry(owner, ws, stand_ins):
    provider = MockProvider(failures=[_answered(500)])
    run, episode = _one_case(owner, ws, stand_ins, provider)
    assert episode["state"] == "played" and provider.calls == TURNS  # the conversation was not replayed
    assert episode["efficiency"]["provider_retries"] == 1 and episode["efficiency"]["model_turns"] == TURNS
    assert episode["observation"]["provider_retries"]["by_status"] == {"500": 1}
    calls = ledger(owner, run)
    retried = [c for c in calls if "provider answered 500" in (c["note"] or "")]
    assert len(retried) == 1 and retried[0]["status"] == "error" and Decimal(str(retried[0]["cost_usd"])) == 0
    assert sum(1 for c in calls if c["status"] == "ok") == TURNS and open_holds(owner, run) == 0


@pytest.mark.usefixtures("quick_backoff")
def test_three_500s_then_an_answer_still_plays(owner, ws, stand_ins):
    _, episode = _one_case(owner, ws, stand_ins, MockProvider(failures=[_answered(500)] * 3))
    assert episode["state"] == "played" and episode["efficiency"]["provider_retries"] == 3


@pytest.mark.usefixtures("quick_backoff")
def test_a_500_after_three_retries_errors_the_episode_as_today(owner, ws, stand_ins):
    run, episode = _one_case(owner, ws, stand_ins, MockProvider(failures=[_answered(500)] * 4))
    assert episode["state"] == "errored"
    assert episode["error"] == {"cause": "harness_error", "counted": False,
                                "message": "Provider answered 500 (after 3 retries)"}
    calls = ledger(owner, run)
    assert sum(1 for c in calls if "provider answered 500" in (c["note"] or "")) == 3
    assert all(Decimal(str(c["cost_usd"])) == 0 for c in calls) and open_holds(owner, run) == 0


def test_a_429_with_retry_after_waits_as_asked(owner, ws, stand_ins):
    _, episode = _one_case(owner, ws, stand_ins, MockProvider(failures=[_answered(429, retry_after=0.3)]))
    assert episode["state"] == "played"
    assert episode["observation"]["provider_retries"]["retries"] == [
        {"status": 429, "waited_s": 0.3, "retry_after": True}]
    assert episode["efficiency"]["pacing_wait_ms"] >= 250  # the wait is in the episode's time, beside it


@pytest.mark.usefixtures("quick_backoff")
def test_a_judge_call_is_sent_again_after_a_server_error(owner, ws, monkeypatch):
    from anvil.rlgym.judge import providers
    from anvil.rlgym.suite_runs import live

    approval = seed_approval(owner, ws, per_run=100, total=100, model="claude-judge")
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    monkeypatch.setattr(providers, "configured_judges",
                        lambda: {"anthropic": {"model": "claude-judge", "key_set": True}})

    class Judge:
        def __init__(self):
            self.calls, self.last_usage = 0, {}

        def complete(self, system, user):
            self.calls += 1
            if self.calls == 1:
                raise providers._provider_failure("Anthropic judge", 503, "overloaded", "try again")
            self.last_usage = {"judge_tokens_in": 10, "judge_tokens_out": 5}
            return "verdict"

    run_id, episode_id = str(uuid.uuid4()), str(uuid.uuid4())
    gate = live.JudgeGate({"family": "anthropic", "provider": "anthropic", "model": "claude-judge",
                           "approval_id": approval["id"]}, ws, run_id, {"episode_id": episode_id})
    gate._inner = judge = Judge()
    assert gate.complete("system", "user") == "verdict" and judge.calls == 2
    rows = owner.execute("SELECT status, cost_usd, note, episode_id FROM systems.live_calls WHERE run_id=%s ORDER BY at",
                         (run_id,)).fetchall()
    assert [r["status"] for r in rows] == ["error", "ok"]
    assert "judge retry: provider answered 503" in rows[0]["note"] and Decimal(str(rows[0]["cost_usd"])) == 0
    assert all(r["episode_id"] == episode_id for r in rows)
