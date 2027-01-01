from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS

from anvil.rlgym.catalog import environment_readiness, retirement
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects import service as projects
from anvil.rlgym.zen_grading import answers
from anvil.rlgym.zen_grading import service as zen

WS, PID, RELEASE = "workspace", "project", "release"


class ProjectRows:
    def __init__(self):
        self.project = {
            "project_id": PID,
            "template_id": "procedure",
            "template_version": 1,
            "config": {"v4_arrival": {"template": {"release_id": RELEASE}, "setup_revision": 1}},
            "state": "blocked",
            "state_reason": "Suite checks are pending.",
        }
        self.datasets = []
        self.active_run = None

    def execute(self, sql, params):
        if "FROM projects.projects" in sql:
            assert params == (WS, PID)
            return SimpleNamespace(fetchone=lambda: self.project)
        if "FROM catalog.dataset_versions" in sql:
            assert params == (WS, PID, RELEASE)
            return SimpleNamespace(fetchall=lambda: self.datasets)
        if "FROM results.v4_runs" in sql:
            assert params == (WS, PID)
            assert "state IN ('queued','running')" in sql
            return SimpleNamespace(
                fetchone=lambda: {"active": 1} if self.active_run in {"queued", "running"} else None
            )
        if "FROM catalog.template_activations" in sql or "FROM projects.project_exports" in sql:
            return SimpleNamespace(fetchone=lambda: None)
        if sql.startswith("UPDATE projects.task_imports"):
            return SimpleNamespace(fetchall=lambda: [])
        if "FROM projects.task_imports" in sql or "FROM projects.rule_overrides" in sql:
            return SimpleNamespace(fetchone=lambda: {"n": 0})
        if "FROM catalog.zen_plans" in sql:
            return SimpleNamespace(fetchone=lambda: {"present": 1})
        if sql.startswith("UPDATE projects.projects"):
            state, reason, ws, pid = params
            assert (ws, pid) == (WS, PID)
            self.project.update(state=state, state_reason=reason)
            return None
        raise AssertionError(sql)


def test_refresh_moves_v4_between_ready_and_first_missing_check(monkeypatch):
    rows = ProjectRows()
    state = {
        "library": {"library": LIBRARY, "fact_catalog": CATALOG, "requirements": REQUIREMENTS,
                    "compiled": {"rules": {"rule": {"passed": False}}}},
        "plan": {"id": "plan", "plan": deepcopy(PLAN)},
        "approvals": {"plan": {}},
        "fact_map": {"id": "map", "fact_map": FACT_MAP},
    }
    monkeypatch.setattr(zen, "_state", lambda *_: state)
    judge = Mock(side_effect=AssertionError("Project readiness queried judge calibration"))
    monkeypatch.setattr(zen, "calibrated_version", judge)
    environment = Mock(return_value=(None, []))
    monkeypatch.setattr(environment_readiness, "fitted_environment", environment, raising=False)
    monkeypatch.setattr(retirement, "require_release", lambda *_: None)
    monkeypatch.setattr("anvil.rlgym.suites.service.sync_drafts", lambda *_: None)
    document = {"bank": {"release_id": RELEASE}, "cases": [{"case_id": "case"}]}
    rows.datasets = [{"id": "data", "document": document, "sha256": jcs_sha256(document)}]
    proof = {
        "scoring_profile": zen.scoring_profile_pin(),
        "expected": {"case": {}},
        "solvability": {"scorable": 1},
    }
    receipt = {
        "id": "receipt", "plan_id": "plan", "fact_map_id": "map", "receipt": proof,
        "sha256": jcs_sha256(proof), "blocked": False,
    }
    def latest(conn, ws, table, project, extra="", args=()):
        if table == "zen_libraries":
            return state["library"]
        assert table == "zen_check_receipts"
        return receipt if args == ("data",) else None

    monkeypatch.setattr(zen, "_latest", latest)
    monkeypatch.setattr(zen, "_by_id", lambda *_: receipt)
    answer = Mock(return_value=None)
    monkeypatch.setattr(answers, "load", answer)

    def refresh(expected, reason):
        assert projects.refresh_state(rows, WS, PID) == expected
        assert (rows.project["state"], rows.project["state_reason"]) == (expected, reason)

    refresh("blocked", "Make the rules ready for a run.")
    state["library"]["compiled"]["rules"]["rule"]["passed"] = True
    refresh("blocked", "Make a data set ready for a run.")
    answer.return_value = {
        "proof": {"solvable": True},
        "pins": {"dataset_version": "data", "snapshot_sha256": None, "template_release": RELEASE,
                 "eval_plan": "plan", "setup_version": "1"},
    }
    refresh("blocked", "Qualify an environment for the project.")
    environment.return_value = ({"id": "environment"}, [])
    rows.datasets.insert(0, {**rows.datasets[0], "id": "newer-unchecked"})
    refresh("ready", None)
    state["fact_map"] = {**state["fact_map"], "id": "new-map"}
    refresh("blocked", "Make a data set ready for a run.")
    judge.assert_not_called()


def test_v4_view_uses_current_runs_and_preserves_archive(monkeypatch):
    rows = ProjectRows()
    readiness = Mock(return_value=("blocked", "Make a data set ready for a run."))
    monkeypatch.setattr(projects, "v4_readiness", readiness, raising=False)
    monkeypatch.setattr(projects, "environment_lines", lambda *_: [])
    monkeypatch.setattr(projects, "suggested_actions", lambda *_: [])

    def view():
        summary = projects.project_summary(rows, WS, rows.project)
        return summary["state"], summary["state_reason"]

    rows.active_run = "queued"
    assert view() == ("running", None)
    rows.active_run = "running"
    assert view() == ("running", None)
    readiness.assert_not_called()
    rows.active_run = "graded"
    assert view() == ("blocked", "Make a data set ready for a run.")

    rows.project.update(state="archived", state_reason="Archived by an Admin")
    rows.active_run = "running"
    assert view() == ("archived", "Archived by an Admin")
    assert projects.refresh_state(rows, WS, PID) == "archived"
