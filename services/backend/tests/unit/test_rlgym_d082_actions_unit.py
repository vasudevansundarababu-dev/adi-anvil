"""D-082 (coordinator, 26 Nov 2026, under the owner's "you should fix"): an action that makes live calls (re-score,
draft re-score, evaluator fix version and known-case tests, model Test now, key test) starts as a background job. The
request returns the job at once; the page shows progress, then the result with a link. A reload or a second click on
the same pending action never starts a new one: the open job is returned instead. The job runs as the person who
asked, re-checked when it runs (a person removed meanwhile can't act through a queued job)."""

import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from anvil.rlgym import actions
from anvil.rlgym.common import GymError

ROOT = Path(__file__).resolve().parents[4]


class Conn:
    """Answers queued rows in order; records SQL."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sql = []

    def execute(self, sql, params=None):
        self.sql.append((" ".join(sql.split()), params))
        row = self.answers.pop(0) if self.answers else None

        class R:
            def fetchone(self_inner):
                return row

            def fetchall(self_inner):
                return row or []

        return R()


ENGINEER = SimpleNamespace(
    id="u-1", kind="person", profile="rl_engineer", name="Eng", binding_approver=False
)


def job(**over):
    return {
        "id": "aj-1",
        "workspace_id": "ws",
        "kind": "rescore",
        "subject": "run-0248",
        "params": {"reason": "r"},
        "state": "queued",
        "result": None,
        "error": None,
        "error_code": None,
        "requested_by": "u-1",
        "created_at": None,
        "started_at": None,
        "finished_at": None,
        **over,
    }


def test_the_live_call_actions_are_jobs():
    assert set(actions.KINDS) == {
        "rescore",
        "draft_rescore",
        "evaluator_fix",
        "evaluator_test",
        "system_probe",
        "key_test",
    }
    sql = (ROOT / "services/backend/migrations/077_rlgym_action_jobs.sql").read_text()
    assert "CREATE TABLE rlgym.action_jobs" in sql or "CREATE TABLE runs.action_jobs" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql and "workspace_isolation" in sql
    assert (ROOT / "services/backend/alembic/versions/077_rlgym_action_jobs.py").exists()


def test_a_new_action_is_queued_and_returned_at_once():
    c = Conn(None, None, job())  # no open job, the savepoint, then the INSERT ... RETURNING
    out = actions.enqueue(c, "ws", ENGINEER, "rescore", "run-0248", {"reason": "r"})
    assert out["id"] == "aj-1" and out["state"] == "queued" and not out.get("already_open")
    assert any(s.startswith("INSERT INTO runs.action_jobs") for s, _ in c.sql)


def test_a_second_click_returns_the_open_job_not_a_new_one():
    c = Conn(job(state="running"))
    out = actions.enqueue(c, "ws", ENGINEER, "rescore", "run-0248", {"reason": "another"})
    assert out["already_open"] is True and out["state"] == "running"
    assert not any("INSERT" in s for s, _ in c.sql)


def test_viewers_and_service_clients_cant_queue():
    with pytest.raises(GymError):
        actions.enqueue(
            Conn(),
            "ws",
            SimpleNamespace(**{**ENGINEER.__dict__, "profile": "viewer"}),
            "rescore",
            "r",
            {},
        )
    with pytest.raises(GymError):
        actions.enqueue(
            Conn(),
            "ws",
            SimpleNamespace(**{**ENGINEER.__dict__, "kind": "service"}),
            "rescore",
            "r",
            {},
        )
    with pytest.raises(GymError):
        actions.enqueue(Conn(), "ws", ENGINEER, "not_a_kind", "r", {})


def test_a_job_runs_as_the_person_who_asked_and_records_its_result(monkeypatch):
    seen = {}

    def fake_rescore(ctx, run_id, params):
        seen.update(actor=ctx.actor.id, ws=ctx.ws, run=run_id, params=params)
        return {"id": run_id, "passes": 3}

    monkeypatch.setitem(actions.KINDS["rescore"], "run", fake_rescore)
    monkeypatch.setattr(
        actions, "_actor", lambda c, ws, uid: SimpleNamespace(**{**ENGINEER.__dict__, "id": uid})
    )
    monkeypatch.setattr(
        actions, "_workspace", lambda c, ws: {"id": ws, "slug": "s", "name": "n", "tier": None}
    )
    finished = []
    monkeypatch.setattr(
        actions,
        "finish",
        lambda c, j, result=None, error=None, code=None: finished.append((result, error, code)),
    )

    class Scope:
        def __init__(self, ws=None):
            pass

        def __enter__(self):
            return Conn()

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(actions, "system_scope", Scope)
    assert actions.execute(job()) is True
    assert seen == {"actor": "u-1", "ws": "ws", "run": "run-0248", "params": {"reason": "r"}}
    result, error, _ = finished[0]
    assert error is None and result["href"] == "/gym/runs/run-0248/report"


def test_a_failed_job_keeps_the_servers_message_and_code(monkeypatch):
    def boom(ctx, run_id, params):
        raise GymError("CONFLICT", "Only a finished run can be re-scored")

    monkeypatch.setitem(actions.KINDS["rescore"], "run", boom)
    monkeypatch.setattr(actions, "_actor", lambda c, ws, uid: ENGINEER)
    monkeypatch.setattr(
        actions, "_workspace", lambda c, ws: {"id": ws, "slug": "s", "name": "n", "tier": None}
    )
    finished = []
    monkeypatch.setattr(
        actions,
        "finish",
        lambda c, j, result=None, error=None, code=None: finished.append((result, error, code)),
    )

    class Scope:
        def __init__(self, ws=None):
            pass

        def __enter__(self):
            return Conn()

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(actions, "system_scope", Scope)
    assert actions.execute(job()) is False
    assert finished[0][1:] == ("Only a finished run can be re-scored", "CONFLICT")


def test_a_person_removed_meanwhile_cant_act_through_a_queued_job():
    c = Conn(None)  # admin.membership answers nothing
    with pytest.raises(GymError):
        actions._actor(c, "ws", "u-1")


def test_a_restart_fails_running_jobs_saying_nothing_was_saved():
    src = inspect.getsource(actions.recover)
    assert "state='running'" in src and "nothing it did was saved" in src


def test_links_to_the_result():
    assert actions.href("rescore", "run-0248", {}) == "/gym/runs/run-0248/report"
    assert (
        actions.href("evaluator_fix", "kyc:rationale", {"version": 6})
        == "/gym/admin/evaluators/kyc%3Arationale/6"
    )
    fix_answer = {"configuration": {"version": 6}, "known_case_test": {"result": "qualified"}}
    assert (
        actions.href("evaluator_fix", "kyc:rationale", fix_answer)
        == "/gym/admin/evaluators/kyc%3Arationale/6"
    )
    assert actions.href("system_probe", "sys-1@3", {}) == "/gym/admin/models"


def test_the_synchronous_rescore_refuses_while_a_job_is_open():
    from anvil.rlgym.runs import service

    assert "actions.open_job(" in inspect.getsource(service.rescore)


def test_the_routes_queue_and_show_jobs():
    from anvil.rlgym import routes

    src = inspect.getsource(routes)
    assert '"/actions"' in src and '"/actions/{job_id}"' in src


WEB = ROOT / "apps/web/src/components/rlgym"


def test_the_ui_starts_live_call_actions_as_jobs():
    import re

    src = {f.name: f.read_text() for f in WEB.glob("*.tsx")}
    started = {k for s in src.values() for k in re.findall(r"startAction\(\s*ws,\s*'([a-z_]+)'", s)}
    assert started == set(actions.KINDS)
    # No live-call route is called directly any more.
    for name, s in src.items():
        for route in ("/rescore`", "/draft-rescore`", "/test`", "/versions/${", "/probe`"):
            hits = [line for line in s.splitlines() if "send(" in line and route in line]
            assert not hits, f"{name}: {hits}"
    assert "test: false" in src["Models.tsx"]  # saving a model never calls it inline


def test_a_reload_follows_open_jobs():
    bar = (WEB / "Activity.tsx").read_text()
    assert "/actions`" in bar and "followAction(" in bar
