"""E-020 / RL Gym review A6: admin1 binds a criterion that a task's own rubric names (SMEs never see evaluator ids, and
the approved rubric is never edited) to a qualified grader-kind evaluator version; admission then uses that binding.
Disposable database only (see test_e021_content_store.py). Synthetic, neutral data."""

import os
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.projects import service as projects
from anvil.rlgym.runs import service as runs

from test_e021_grader_evaluators import STUDIO, app, body
from test_e021_grader_evaluators import ws as ws  # noqa: F401  (the fixture)

ADMIN = Actor("admin-1-test", "person", "Admin One", "admin", True)
RUBRIC = {"criteria": [{"criterion_id": "routing", "text": "Routing", "points": 25, "award": "all_or_zero",
                        "grader": {"kind": "trace"}}], "pass_mark": 25, "critical_failures": []}


@pytest.fixture
def project(ws):  # noqa: F811
    pid = "prj_e021" + uuid.uuid4().hex[:8]
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        owner.execute("SET session_replication_role = replica")
        owner.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,state,test_only)
               VALUES(%s,%s,'Binding test','tpl-neutral',1,%s,'tpl-neutral',1,'single_agent','ready',true)""",
            (ws, pid, "t" * 64))
        pkg = uuid.uuid4().hex + uuid.uuid4().hex
        owner.execute("""INSERT INTO projects.task_payloads(package_sha256,workspace_id,part,content,content_sha256)
                         VALUES(%s,%s,'private',%s,%s)""",
                      (pkg, ws, Jsonb({"schema": "rlgym.task-private.v2", "rubric": RUBRIC}), "r" * 64))
        owner.execute(
            """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,package_ref,
               package_sha256,case_selector,actor_payload,private_payload,state)
               VALUES(%s,%s,%s,'exp-1','T1',1,'T1','ref',%s,%s,'a','p','ready')""",
            (str(uuid.uuid4()), ws, pid, pkg, Jsonb({"case_ids": ["C-1"]})))
    return pid


def qualified(c, w, criterion="routing", kind="trace", params=None, known=None):
    row, _ = evaluators.create_from_studio(c, w, STUDIO, body(criterion=criterion, kind=kind, params=params, known=known))
    evaluators.run_known_case_tests(c, w, STUDIO, row["id"], row["version"])
    return row


def test_admin1_binds_a_rubric_criterion_and_admission_uses_the_binding(ws, project):  # noqa: F811
    with app(ws) as c:
        cfg = qualified(c, ws)
        ctx = Ctx(c, {"id": ws, "slug": "x"}, ADMIN)
        prof = {"source": "rubric", "weights": {"routing": 25}, "critical": [], "controls": [],
                "graders": {"routing": {"kind": "trace"}}}
        # Before binding: no grader.
        assert runs._resolve_rubric_graders(ctx, {"project_id": project}, prof)[0] is None
        out = projects.set_evaluator_rule(c, ws, ADMIN, project, "routing",
                                          {"kind": "latest_qualified", "configuration_id": cfg["id"], "reason": "bind"})
        assert out["resolved_version"] == cfg["version"]
        resolved, why = runs._resolve_rubric_graders(ctx, {"project_id": project}, prof)
        assert why is None and resolved["graders"]["routing"]["configuration_id"] == cfg["id"]
        rule = c.execute("""SELECT * FROM projects.evaluator_selection_rules WHERE workspace_id=%s AND project_id=%s
                            AND criterion_id='routing' AND valid_to IS NULL""", (ws, project)).fetchone()
        assert rule["change_cause"] == "initial" and rule["changed_by"] == ADMIN.id


def test_a_binding_to_another_kind_or_an_unknown_criterion_is_refused(ws, project):  # noqa: F811
    with app(ws) as c:
        final = {"final_output": {"decision": "escalate"}, "transcript": [], "snapshots": {"end": {}}}
        field_cases = {"allowed": {"evidence": final, "reference": {"decision": "escalate"}, "expect": "pass"},
                       "disallowed": {"evidence": final, "reference": {"decision": "close"}, "expect": "fail"},
                       "missing_evidence": {"evidence": final, "reference": {}, "expect": "blocked"}}
        other = qualified(c, ws, criterion="decision", kind="field_match", params={"field": "decision"}, known=field_cases)
        assert other["id"] == "neutral:decision"
        with pytest.raises(GymError) as e:
            projects.set_evaluator_rule(c, ws, ADMIN, project, "routing",
                                        {"kind": "latest_qualified", "configuration_id": other["id"], "reason": "x"})
        assert e.value.code == "BINDING_INCOMPATIBLE" and "graded by kind trace" in e.value.message
        with pytest.raises(GymError) as e:
            projects.set_evaluator_rule(c, ws, ADMIN, project, "nope",
                                        {"kind": "latest_qualified", "configuration_id": other["id"], "reason": "x"})
        assert e.value.code == "NOT_FOUND"


def test_rebinding_replaces_the_rule_append_only(ws, project):  # noqa: F811
    with app(ws) as c:
        cfg = qualified(c, ws)
        projects.set_evaluator_rule(c, ws, ADMIN, project, "routing",
                                    {"kind": "latest_qualified", "configuration_id": cfg["id"], "reason": "bind"})
        projects.set_evaluator_rule(c, ws, ADMIN, project, "routing",
                                    {"kind": "pinned", "pinned_version": cfg["version"], "reason": "pin"})
        rows = c.execute("""SELECT kind, valid_to FROM projects.evaluator_selection_rules WHERE workspace_id=%s
                            AND project_id=%s AND criterion_id='routing' ORDER BY valid_from""", (ws, project)).fetchall()
        assert [r["kind"] for r in rows] == ["latest_qualified", "pinned"] and rows[0]["valid_to"] is not None
        assert rows[1]["valid_to"] is None
