"""A-597: the run screen for any project's saved suite. One or more models (mock and registered) on a suite, one price
limit, one check and one confirmation; one run per model, played side by side; live progress; the agent's trace on the
graded case. No grading or scoring changes (P19); nothing paid starts without the owner's confirmation (P22)."""

import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.suite_runs import live
from anvil.rlgym.suite_runs import service as runs
from anvil.rlgym.zen_grading.service import episode_trace

ADMIN = Actor("admin-1", "person", "RL Admin", "admin")
SUITE = "suite-1"
PINS = {"suite_version_id": SUITE, "cases": [{"case_id": "a"}, {"case_id": "b"}], "trust_and_safety": None}
SCRIPTED = {"mock": {"mode": "scripted"}}
WRONG = {"mock": {"mode": "faulty", "fault": "wrong_answer"}}
PAID = {"model": {"system_id": "frontier", "version": 2}}


def _ctx(profile="admin"):
    return SimpleNamespace(c=None, ws="ws", actor=Actor("p", "person", "Person", profile))


def _body(*models, limit="0", **extra):
    return {"suite_version_id": SUITE, "attempts": 1, "price_limit_usd": limit, "models": list(models), **extra}


def _no_limit(*models, **extra):
    """The New run screen sends no price limit (owner, 1 Jan 2027): each model's live approval is the limit."""
    body = _body(*models, **extra)
    body.pop("price_limit_usd")
    return body


@pytest.fixture
def pinned(monkeypatch):
    monkeypatch.setattr(runs, "_run_pins", lambda ctx, project, body: dict(PINS))
    monkeypatch.setattr(runs, "_safety_line", lambda pins: "Not included in this suite")
    calls = []

    def preview(ctx, pins, model, attempts):
        calls.append(model)
        return {"model": {"system_id": model["system_id"], "name": "Frontier", "approval_id": "appr-model"},
                "episodes": {"cases": 2, "safety": 0, "total": 2},
                "judge": {"used": True, "label": "Other-family", "provider": "p", "model": "judge-m",
                          "approval_id": "appr-judge"},
                "estimate": {"agent_max_usd": "1.50", "judge_max_usd": "0.50", "total_max_usd": "2.00", "basis": "b"},
                "blockers": [], "confirm": "member-confirm", "line": {"provider": "p", "model_id": "m", "live": {}}}

    monkeypatch.setattr(live, "preview", preview)
    monkeypatch.setattr(runs, "_limits_for", lambda ctx, approval_id: approval_id and {
        "approval_id": approval_id, "per_run_cap_usd": "5.00", "remaining_usd": "40.00", "expires_at": None})
    return calls


def test_mock_models_need_no_spend_and_are_checked_against_the_price_limit(pinned):
    seen = runs.preview_set(_ctx(), "prj", _body(SCRIPTED, WRONG))
    assert [m["key"] for m in seen["models"]] == ["mock:scripted", "mock:wrong_answer"]
    assert seen["total_max_usd"] == "0.00" and not seen["paid"] and not seen["blockers"]
    assert all(m["episodes"]["total"] == 2 for m in seen["models"])
    assert pinned == []  # no live preview for a mock model


def test_a_paid_model_above_the_price_limit_cannot_start(pinned, monkeypatch):
    seen = runs.preview_set(_ctx(), "prj", _body(SCRIPTED, PAID, limit="1.99"))
    assert seen["paid"] and seen["total_max_usd"] == "2.00"
    assert any("above the price limit" in b for b in seen["blockers"])
    started = []
    monkeypatch.setattr(runs, "start", lambda *a, **k: started.append(a) or {})
    with pytest.raises(GymError) as refused:
        runs.start_set(_ctx(), "prj", _body(SCRIPTED, PAID, limit="1.99", confirm=seen["confirm"],
                                            paid_confirmed=True))
    assert refused.value.code == "ADMISSION_REFUSED" and started == []


def test_nothing_paid_starts_without_the_matching_confirmation(pinned, monkeypatch):
    seen = runs.preview_set(_ctx(), "prj", _body(SCRIPTED, PAID, limit="2"))
    assert not seen["blockers"]
    started = []
    monkeypatch.setattr(runs, "start", lambda ctx, project, request, extra=None: started.append(
        (request, extra)) or {"id": f"run-{len(started)}", "number": len(started)})
    for body in (_body(SCRIPTED, PAID, limit="2", confirm="other", paid_confirmed=True),
                 _body(SCRIPTED, PAID, limit="2", confirm=seen["confirm"]),
                 _body(SCRIPTED, PAID, limit="3", confirm=seen["confirm"], paid_confirmed=True)):
        with pytest.raises(GymError) as refused:
            runs.start_set(_ctx(), "prj", body)
        assert refused.value.code == "CONFLICT"
    assert started == []
    out = runs.start_set(_ctx(), "prj", _body(SCRIPTED, PAID, limit="2", confirm=seen["confirm"],
                                               paid_confirmed=True))
    assert [r for r, _ in started] == [
        {"suite_version_id": SUITE, "attempts": 1, "parallel": 1, "model": "mock", "mock": {"mode": "scripted"}},
        # The live member is admitted again through its own approval and confirmation (G1).
        {"suite_version_id": SUITE, "attempts": 1, "parallel": 1, "model": PAID["model"], "confirm": "member-confirm"},
    ]
    assert len(out["runs"]) == 2 and len({extra["run_set"]["id"] for _, extra in started}) == 1
    assert started[0][1]["run_set"]["price_limit_usd"] == "2.00"


def test_models_sharing_an_approval_are_checked_together(pinned, monkeypatch):
    from anvil.rlgym.live import approvals

    checked = []

    def require_for(c, ws, provider, model_id, use, *, hf_revision=None, estimate_usd=None, run_id=None):
        checked.append((use, str(estimate_usd)))
        raise GymError("ADMISSION_REFUSED", "not enough left")

    monkeypatch.setattr(approvals, "require_for", require_for)
    other = {"model": {"system_id": "second", "version": 1}}
    seen = runs.preview_set(_ctx(), "prj", _body(PAID, other, limit="10"))
    assert ("judge", "1.00") in checked and ("agent", "3.00") in checked
    assert any("for the chosen models together" in b for b in seen["blockers"])


@pytest.mark.parametrize("body,message", [
    (_body(SCRIPTED, SCRIPTED), "each model once"),
    (_body({"mock": {"mode": "faulty", "fault": "invented"}}), "listed mock model"),
    (_body(), "Choose 1 to"),
    (_body(SCRIPTED, limit="-1"), "price limit"),
    (_body(SCRIPTED, limit="0.001"), "price limit"),
    (_body(SCRIPTED, attempts=10), "Attempts must be 1 to 9"),
])
def test_requests_are_validated(pinned, body, message):
    with pytest.raises(GymError) as refused:
        runs.preview_set(_ctx(), "prj", body)
    assert message in refused.value.message


def test_only_the_rl_admin_checks_or_starts(pinned):
    for call in (runs.preview_set, runs.start_set):
        with pytest.raises(GymError) as refused:
            call(_ctx("viewer"), "prj", _body(SCRIPTED))
        assert refused.value.code == "FORBIDDEN"


def test_queued_runs_are_claimed_once_and_played_side_by_side(monkeypatch):
    pending = {f"run-{i}": {"id": f"run-{i}", "workspace_id": "ws", "created_at": i} for i in range(3)}
    executed = []
    lock = threading.Lock()

    class Conn:
        def execute(self, sql, params=()):
            with lock:
                executed.append(sql)
                if sql.lstrip().startswith("SELECT"):
                    rows = list(pending.values())
                    return SimpleNamespace(fetchall=lambda: rows)
                row = pending.pop(params[-1], None)
                return SimpleNamespace(fetchone=lambda: row)

    @contextmanager
    def scope(_ws=None):
        yield Conn()

    monkeypatch.setattr(runs, "system_scope", scope)
    monkeypatch.setattr(runs, "all_workspaces", lambda c: [{"id": "ws"}])
    monkeypatch.setattr(runs, "parallel_runs", lambda: 3)
    playing, overlap = set(), []

    def play(run, *_):
        with lock:
            playing.add(run["id"])
            overlap.append(len(playing))
        time.sleep(0.2)
        with lock:
            playing.discard(run["id"])

    monkeypatch.setattr(runs, "play_run", play)
    runs.tick()
    runs.tick()
    assert any("state='queued'" in sql and "SET state='running'" in sql for sql in executed)
    assert len(overlap) == 3  # each run was claimed once
    assert max(overlap) == 3  # all three runs were playing at once


def test_progress_is_committed_after_every_episode():
    calls = []
    c = SimpleNamespace(execute=lambda sql, params=(): calls.append(sql), commit=lambda: calls.append("COMMIT"))
    runs._episode_done(c, "ws", {"id": "run"}, 3, 18)
    assert calls[0].startswith("UPDATE results.v4_runs SET progress") and calls[1] == "COMMIT"
    assert "set_config" in calls[2]  # the workspace scope is set again after the commit


def test_the_graded_case_shows_the_agents_tool_calls_and_rule_evaluations():
    observation = {
        "actions": [{"id": "applications.read", "step": "Collect", "kind": "tool", "arguments": {"id": "a"},
                     "state": "completed", "authorized": True, "effect": "READ"},
                    {"id": "rule.run", "step": "Collect", "kind": "rule", "arguments": {"rule": "R@1"},
                     "applied": False}],
        "rule_traces": {"E-2": {"seq": 2, "evaluation_id": "E-2", "step": "1", "rule": "R-B@1", "inputs": {"x": 1},
                                "result": "not_satisfied", "matched_row": 3, "ms": 4, "zen_trace": {"big": True}},
                        "E-1": {"seq": 1, "evaluation_id": "E-1", "step": "1", "rule": "R-A@1", "inputs": {},
                                "result": "satisfied", "matched_row": 1, "ms": 2}},
        "refused_rule_calls": 1,
    }
    trace = episode_trace(observation)
    assert [c["operation"] for c in trace["calls"]] == ["applications.read", "rule.run"]
    assert trace["calls"][1]["state"] == "refused"
    assert [r["rule"] for r in trace["rule_evaluations"]] == ["R-A@1", "R-B@1"]
    assert "zen_trace" not in trace["rule_evaluations"][1] and trace["refused_rule_calls"] == 1
    assert episode_trace(None) == {"calls": [], "rule_evaluations": [], "refused_rule_calls": 0, "efficiency": None}


def test_models_run_together_are_compared_by_model(monkeypatch):
    from anvil.rlgym.suite_runs import compare, report

    pins = {"suite_version_id": SUITE, "dataset": {"version": 1, "sha256": "d"}, "cases": [{}],
            "template": {"release_id": "r", "version": 1}, "environment": {"image_digest": "e"},
            "eval_set": {"sha256": "s"}, "scoring_profile": {"id": "p", "version": 1}}
    made = {f"run-{i}": {"id": f"run-{i}", "number": i, "project_id": "prj", "state": "graded", "pins": pins,
                         "agent": {"label": label}}
            for i, label in ((1, "Mock model · scripted"), (2, "Mock model · wrong answer"))}
    monkeypatch.setattr(runs, "_run", lambda c, ws, run_id: made[run_id])
    monkeypatch.setattr(report, "build", lambda c, ws, run_id: {"headline": {"automatic": {}}})
    side = compare.compare(_ctx(), "prj", ["run-1", "run-2"])
    assert side["line"] == "Same suite and pins; only the model differs."
    assert side["pins"][0] == {"pin": "Model", "same": False,
                               "values": ["Mock model · scripted", "Mock model · wrong answer"]}
    assert [c["model"] for c in side["columns"]] == ["Mock model · scripted", "Mock model · wrong answer"]


def test_the_top_bar_lists_every_projects_current_runs_with_running_scores(monkeypatch):
    rows = [{"id": "run-2", "number": 2, "project_id": "prj-b", "project_name": "B", "project_state": "active",
             "suite_version_id": SUITE, "state": "running", "attempts": 1, "agent": {"label": "Mock"}, "judge": {},
             "progress": {"done": 3, "total": 18}, "started_by_name": "RL Admin", "created_at": "t2",
             "pins": {"dataset": {"version": 4}}},
            {"id": "run-1", "number": 1, "project_id": "prj-a", "project_name": "A", "project_state": "active",
             "suite_version_id": SUITE, "state": "graded", "attempts": 1, "agent": {"label": "Mock"}, "judge": {},
             "progress": {}, "started_by_name": "RL Admin", "created_at": "t1", "pins": {"dataset": {"version": 1}}}]
    seen = []
    ctx = SimpleNamespace(ws="ws", actor=ADMIN, c=SimpleNamespace(execute=lambda sql, params: seen.append(
        (sql, params)) or SimpleNamespace(fetchall=lambda: rows)))
    monkeypatch.setattr(runs, "running_scores", lambda c, ids: {"run-2": {"cases_graded": 3}})
    items = runs.list_workspace_runs(ctx)
    assert [(i["id"], i["project_name"], i["suite_version"]) for i in items] == [("run-2", "B", 4), ("run-1", "A", 1)]
    assert items[0]["scores"] == {"cases_graded": 3} and items[1]["scores"] is None
    assert "r.workspace_id=%s" in seen[0][0] and seen[0][1][0] == "ws"  # this workspace's runs only
    assert "pins" not in items[0]  # the summary, not the pins


def test_cases_at_a_time_reaches_every_models_run_and_is_checked_first(pinned, monkeypatch):
    seen = runs.preview_set(_ctx(), "prj", _body(SCRIPTED, parallel=2))
    assert (seen["parallel"], seen["cases_at_a_time"]) == (2, 10)
    started = []
    monkeypatch.setattr(runs, "start", lambda ctx, project, request, extra=None: started.append(request)
                        or {"id": "run-1", "number": 1})
    runs.start_set(_ctx(), "prj", _body(SCRIPTED, parallel=2, confirm=seen["confirm"]))
    assert [r["parallel"] for r in started] == [2]
    assert runs.preview_set(_ctx(), "prj", _body(SCRIPTED))["confirm"] != seen["confirm"]
    for bad in (0, 5, "2", 1.5):
        with pytest.raises(GymError) as refused:
            runs.preview_set(_ctx(), "prj", _body(SCRIPTED, parallel=bad))
        assert refused.value.code == "VALIDATION_FAILED"
