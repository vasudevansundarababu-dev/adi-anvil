"""The project's Run area (owner's design, 1 Jan 2027): New run without a price limit, checked against each model's
live approval; attempts 1 to 9; the run page's figures; Cancel; the Result charts; SME review picks. Summaries of
stored results only: no grading or scoring change (P19); nothing paid starts without the owner's confirmation (P22)."""

from types import SimpleNamespace

import pytest

from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.suite_runs import charts, live, review, stats
from anvil.rlgym.suite_runs import service as runs

SUITE = "suite-1"
PINS = {"suite_version_id": SUITE, "cases": [{"case_id": "a"}, {"case_id": "b"}], "trust_and_safety": None}
SCRIPTED = {"mock": {"mode": "scripted"}}
PAID = {"model": {"system_id": "frontier", "version": 2}}


def _ctx(profile="admin", c=None):
    return SimpleNamespace(c=c, ws="ws", actor=Actor("p", "person", "Person", profile))


def _body(*models, **extra):
    return {"suite_version_id": SUITE, "attempts": 1, "models": list(models), **extra}


@pytest.fixture
def pinned(monkeypatch):
    monkeypatch.setattr(runs, "_run_pins", lambda ctx, project, body: dict(PINS))
    monkeypatch.setattr(runs, "_safety_line", lambda pins: "Not included in this suite")

    def preview(ctx, pins, model, attempts):
        return {"model": {"system_id": model["system_id"], "name": "Frontier", "approval_id": "appr-model"},
                "episodes": {"cases": 2 * attempts, "safety": 0, "total": 2 * attempts},
                "judge": {"used": False}, "blockers": [], "confirm": "member-confirm",
                "estimate": {"agent_max_usd": f"{attempts:.2f}", "judge_max_usd": "0.00",
                             "total_max_usd": f"{attempts:.2f}", "basis": "b"},
                "line": {"provider": "p", "model_id": "m", "live": {}}}

    monkeypatch.setattr(live, "preview", preview)
    monkeypatch.setattr(runs, "_limits_for", lambda ctx, approval_id: {
        "approval_id": approval_id, "per_run_cap_usd": "5.00", "remaining_usd": "40.00", "expires_at": None})


def test_new_run_needs_no_price_limit_and_shows_each_approvals_limit(pinned):
    seen = runs.preview_set(_ctx(), "prj", _body(SCRIPTED, PAID, attempts=3))
    paid = next(m for m in seen["models"] if m["paid"])
    assert paid["limits"]["approval_id"] == "appr-model" and paid["limits"]["remaining_usd"] == "40.00"
    assert seen["total_max_usd"] == "3.00" and not seen["blockers"]
    assert paid["episodes"]["total"] == 6  # every record times the attempts


@pytest.mark.parametrize("attempts", [0, 10, "2"])
def test_attempts_are_one_to_nine(pinned, attempts):
    with pytest.raises(GymError) as refused:
        runs.preview_set(_ctx(), "prj", _body(SCRIPTED, attempts=attempts))
    assert "Attempts must be 1 to 9" in refused.value.message


def test_a_run_name_has_one_to_eighty_characters(pinned, monkeypatch):
    seen = runs.preview_set(_ctx(), "prj", _body(SCRIPTED))
    monkeypatch.setattr(runs, "start", lambda *a, **k: {"id": "r1", "number": 1})
    with pytest.raises(GymError):
        runs.start_set(_ctx(), "prj", _body(SCRIPTED, confirm=seen["confirm"], name="x" * 81))


def test_likely_range_is_the_means_95_percent_range_and_needs_two_scores():
    assert stats._likely_range([0.5]) is None
    low, high = stats._likely_range([0.0, 1.0, 0.0, 1.0])
    assert 0 <= low < 0.5 < high <= 1


def test_the_fitted_line_needs_three_models():
    assert charts._fit([(0.1, 0.2), (0.5, 0.6)]) is None
    fit = charts._fit([(0.0, 0.0), (0.5, 0.5), (1.0, 1.0)])
    assert fit == {"slope": 1.0, "intercept": 0.0, "r2": 1.0}


class _Cursor:
    def __init__(self, row):
        self.row, self.sql = row, []

    def execute(self, sql, params=()):
        self.sql.append(sql)
        return self

    def fetchone(self):
        return self.row


@pytest.mark.parametrize("profile", ["rl_engineer", "viewer"])
def test_only_the_rl_admin_cancels(profile, monkeypatch):
    monkeypatch.setattr(runs, "_run", lambda c, ws, run_id: {"id": "r1", "state": "running", "progress": {},
                                                             "project_id": "prj"})
    with pytest.raises(GymError) as refused:
        stats.cancel(_ctx(profile), "r1")
    assert refused.value.code == "FORBIDDEN"


def test_a_finished_run_cannot_be_cancelled(monkeypatch):
    monkeypatch.setattr(runs, "_run", lambda c, ws, run_id: {"id": "r1", "state": "graded", "progress": {},
                                                             "project_id": "prj"})
    with pytest.raises(GymError) as refused:
        stats.cancel(_ctx(), "r1")
    assert refused.value.code == "CONFLICT"


@pytest.mark.parametrize("state", ["queued", "running"])
def test_cancel_stores_cancelled_and_keeps_progress(state, monkeypatch):
    progress = {"done": 3, "total": 9, "stage": "Cancelled", "error": "Cancelled by Person"}
    monkeypatch.setattr(runs, "_run", lambda c, ws, run_id: {"id": "r1", "state": state,
                                                             "progress": {"done": 1, "total": 9}, "project_id": "prj"})
    audits = []
    monkeypatch.setattr("anvil.rlgym.common.audit", lambda *a, **k: audits.append(a[3]))
    cursor = _Cursor({"state": "cancelled", "progress": progress})
    out = stats.cancel(_ctx(c=cursor), "r1")
    assert out == {"id": "r1", "state": "cancelled", "progress": progress}
    assert "state='cancelled'" in cursor.sql[0]
    assert "progress=progress ||" in cursor.sql[0]
    assert "AND state IN ('queued','running')" in cursor.sql[0]
    assert audits == ["suite_run.cancelled"]


def test_cancel_does_not_overwrite_a_concurrently_finished_run(monkeypatch):
    monkeypatch.setattr(runs, "_run", lambda *_: {
        "id": "r1", "state": "running", "progress": {}, "project_id": "prj",
    })
    audits = []
    monkeypatch.setattr("anvil.rlgym.common.audit", lambda *a, **k: audits.append(a[3]))
    with pytest.raises(GymError, match="Only a queued or running run"):
        stats.cancel(_ctx(c=_Cursor(None)), "r1")
    assert audits == []


def test_the_random_sample_is_stable_and_small():
    picked = [review._sampled("run-1", f"case-{n}") for n in range(2000)]
    assert picked == [review._sampled("run-1", f"case-{n}") for n in range(2000)]
    assert 0.05 < sum(picked) / len(picked) < 0.15
