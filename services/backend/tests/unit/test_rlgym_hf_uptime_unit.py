"""Hourly endpoints: the meter is never below HF's bill (coordinator, 26 Nov 2026, change to 376e5e2). HF bills from the
moment a replica starts, so:
- the scale-to-zero wake is metered at the hourly price and charged to the run as its own "endpoint wake" line (still
  never an episode step or a timeout); the approval's caps are checked for a full wake before waiting;
- the meter runs continuously through the run: an episode's first call is charged from the run's last metered moment on
  that approval (the wake's end, or the previous episode's last call), so time between episodes is not lost;
- after the run's last call the endpoint keeps billing until scale-to-zero (15 min): recorded at the run's end as an
  "idle until scale-to-zero" line, labelled an estimate;
- admission reserves a full wake and the idle tail on top of the episodes' projection."""

import inspect
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.live import approvals
from anvil.rlgym.runs import worker

HOURLY = {
    "id": "la-hf",
    "provider": "huggingface",
    "model_id": "openai/gpt-oss-120b",
    "price_per_hour_usd": "2.75",
    "price_in_per_mtok_usd": "0",
    "price_out_per_mtok_usd": "0",
    "per_run_cap_usd": "10",
    "total_cap_usd": "50",
}
TOKENS = {**HOURLY, "price_per_hour_usd": None}


def test_uptime_cost_is_the_hourly_price_by_the_second():
    assert approvals.uptime_cost(HOURLY, 3600) == Decimal("2.75")
    assert approvals.uptime_cost(HOURLY, 900) == Decimal("0.6875")
    assert approvals.uptime_cost(TOKENS, 900) == 0


class Conn:
    def __init__(self, answers=()):
        self.sql, self.answers = [], list(answers)

    def execute(self, sql, params=None):
        self.sql.append((" ".join(sql.split()), params))
        row = self.answers.pop(0) if self.answers else None

        class R:
            def fetchone(self_inner):
                return row

            def fetchall(self_inner):
                return row or []

        return R()


def test_an_uptime_line_is_recorded_apart_from_model_calls():
    c = Conn()
    cost = approvals.record_uptime(
        c, "ws", HOURLY, 125.0, note="endpoint wake", run_id="run-1", episode_id="e1"
    )
    sql, params = c.sql[-1]
    assert "INSERT INTO systems.live_calls" in sql
    assert params[2] == "uptime" and "ok" in params and "endpoint wake" in params
    assert cost == approvals.uptime_cost(HOURLY, 125.0)
    c = Conn()
    approvals.record_uptime(
        c,
        "ws",
        HOURLY,
        900,
        note="idle until scale-to-zero (estimate, 15 min)",
        run_id="r",
        estimate=True,
    )
    assert "estimate" in c.sql[-1][1]


@pytest.fixture
def wake_env(monkeypatch):
    rec = {"uptime": [], "lease": [], "room": True, "fail": False}
    now = [1000.0]

    class Gateway:
        def hf_wake(self, serving, **k):
            now[0] += 140.0  # two minutes and twenty seconds asleep
            if rec["fail"]:
                raise GymError("LIVE_UNAVAILABLE", "The endpoint did not wake within 10 min")
            return {
                "waited_s": 140.0,
                "served_model": "openai/gpt-oss-120b",
                "max_model_len": 131072,
            }

    class Scope:
        def __init__(self, ws=None):
            pass

        def __enter__(self):
            return Conn([dict(HOURLY)] * 5)

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(worker, "GATEWAY_FACTORY", Gateway)
    monkeypatch.setattr(worker, "system_scope", Scope)
    monkeypatch.setattr(worker.time, "monotonic", lambda: now[0])
    # E-017: the full wake is reserved (row lock), not checked; the reservation id, or None without room.
    monkeypatch.setattr(
        approvals,
        "reserve",
        lambda ws, a, worst, use, **k: (
            (rec.setdefault("worst", worst) and 1) if rec["room"] else None
        ),
    )
    monkeypatch.setattr(worker, "manifest_of", lambda episode: {})
    monkeypatch.setattr(worker, "_lane_caps", lambda ws, m: [])
    monkeypatch.setattr(
        worker,
        "_begin_live_dispatch",
        lambda c, episode, hold, seconds: rec["lease"].append((hold, seconds)),
    )
    monkeypatch.setattr(
        approvals,
        "record_uptime",
        lambda c, ws, a, seconds, **k: (
            rec["uptime"].append((seconds, k)) or approvals.uptime_cost(a, seconds)
        ),
    )
    return rec


EP = {"id": "e1", "workspace_id": "ws", "run_id": "run-1", "system_id": "hf-gpt-oss", "tries": 1}
RUN = {"id": "run-1", "episode_timeout_s": 600}
MODEL = {
    "live": {
        "approval_id": "la-hf",
        "serving": {"engine": "vllm", "endpoint_url": "https://x.endpoints.huggingface.cloud"},
    }
}


def test_the_wake_is_metered_and_charged_to_the_run(wake_env):
    woke = worker._wake_endpoint(EP, RUN, MODEL)
    assert woke["waited_s"] == 140.0
    ((seconds, k),) = wake_env["uptime"]
    assert (
        seconds == 140.0
        and k["note"] == "endpoint wake"
        and k["run_id"] == "run-1"
        and k["episode_id"] == "e1"
    )
    assert wake_env["worst"] == approvals.uptime_cost(
        HOURLY, 600
    )  # a full 10-minute wake, checked first
    assert wake_env["lease"] == [(1, 1260)]


def test_a_failed_wake_is_still_charged(wake_env):
    wake_env["fail"] = True
    with pytest.raises(GymError):
        worker._wake_endpoint(EP, RUN, MODEL)
    assert wake_env["uptime"][0][0] == 140.0


def test_no_room_for_a_full_wake_refuses_before_waiting(wake_env):
    wake_env["room"] = False
    with pytest.raises(GymError) as e:
        worker._wake_endpoint(EP, RUN, MODEL)
    assert "cap" in e.value.message and wake_env["uptime"] == []


def test_the_meter_runs_from_the_runs_last_metered_moment():
    from anvil.rlgym.live.agent import LiveCaller

    model = {"live": {"approval_id": "la-hf", "params": {}}, "spend_per_episode_usd": 3}
    lc = LiveCaller(None, "ws", "run-1", "e2", model, metered_for_s=95.0)
    import time

    assert 94.0 <= time.monotonic() - lc._last <= 96.0
    src = inspect.getsource(worker.execute)
    assert "metered_for_s=" in src and "_unmetered_s(" in src
    gap = inspect.getsource(worker._unmetered_s)
    assert "max(at)" in gap and "clock_timestamp()" in gap and "price_per_hour_usd" in gap


def test_the_idle_tail_is_recorded_at_the_runs_end_as_an_estimate(monkeypatch):
    seen = []
    monkeypatch.setattr(
        approvals,
        "record_uptime",
        lambda c, ws, a, seconds, **k: seen.append((a["id"], seconds, k)),
    )
    manifest = {
        "manifest": {
            "models": [
                {"system_id": "hf", "live": {"approval_id": "la-hf"}},
                {"system_id": "haiku", "live": {"approval_id": "la-tok"}},
                {"system_id": "mock"},
            ]
        }
    }
    c = Conn(
        [
            {"manifest": manifest["manifest"]},
            dict(HOURLY),
            {"n": 3},
            dict(TOKENS, id="la-tok"),
            {"n": 9},
        ]
    )
    worker._idle_tail(c, "ws", {"id": "run-1"})
    assert seen == [
        (
            "la-hf",
            900,
            {
                "note": "idle until scale-to-zero (estimate, 15 min)",
                "run_id": "run-1",
                "estimate": True,
            },
        )
    ]


def test_no_calls_no_idle_tail(monkeypatch):
    seen = []
    monkeypatch.setattr(approvals, "record_uptime", lambda *a, **k: seen.append(a))
    c = Conn(
        [
            {"manifest": {"models": [{"system_id": "hf", "live": {"approval_id": "la-hf"}}]}},
            dict(HOURLY),
            {"n": 0},
        ]
    )
    worker._idle_tail(c, "ws", {"id": "run-1"})
    assert seen == []


def test_finishing_a_run_records_its_idle_tail():
    src = inspect.getsource(worker.finish_runs)
    assert src.count("_idle_tail(") >= 1


def test_admission_reserves_a_full_wake_and_the_idle_tail():
    assert approvals.uptime_reserve(HOURLY, wakes=True) == approvals.uptime_cost(HOURLY, 600 + 900)
    assert approvals.uptime_reserve(HOURLY, wakes=False) == approvals.uptime_cost(HOURLY, 900)
    assert approvals.uptime_reserve(TOKENS, wakes=True) == 0
    from anvil.rlgym.runs import service

    assert "uptime_reserve(" in inspect.getsource(service)


def test_the_run_cost_shows_the_lines_apart():
    from anvil.rlgym.runs import service

    src = inspect.getsource(service)
    assert "FILTER (WHERE use='uptime' AND status='estimate')" in src
    assert '"label": "endpoint wake"' in src and '"label": "idle until scale-to-zero"' in src


def test_migration_widens_use_and_status_only():
    root = Path(__file__).resolve().parents[4]
    sql = (root / "services/backend/migrations/078_rlgym_uptime_lines.sql").read_text()
    assert "'uptime'" in sql and "'estimate'" in sql
    for keep in (
        "'agent'",
        "'judge'",
        "'generator'",
        "'probe'",
        "'key_test'",
        "'ok'",
        "'error'",
        "'ambiguous'",
        "'refused'",
    ):
        assert keep in sql
    assert "DROP TABLE" not in sql and "DELETE" not in sql and "UPDATE" not in sql
    assert (root / "services/backend/alembic/versions/078_rlgym_uptime_lines.py").exists()
    assert SimpleNamespace  # noqa: B018
