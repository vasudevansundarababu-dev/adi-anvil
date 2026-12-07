"""E-020 / RL Gym review A6: admin1 binds a criterion that a task's own rubric names (SMEs never see evaluator ids, and
the approved rubric is never edited) to a qualified grader-kind evaluator version; admission then uses that binding.
Disposable database only (see test_e021_content_store.py). Synthetic, neutral data."""

import os
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_e021_grader_evaluators import STUDIO, app, body
from test_e021_grader_evaluators import ws as ws  # noqa: F401  (the fixture)

from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.projects import service as projects
from anvil.rlgym.runs import service as runs

ADMIN = Actor("admin-1-test", "person", "Admin One", "admin", True)
RUBRIC = {
    "criteria": [
        {
            "criterion_id": "routing",
            "text": "Routing",
            "points": 25,
            "award": "all_or_zero",
            "grader": {"kind": "trace"},
        }
    ],
    "pass_mark": 25,
    "critical_failures": [],
}


@pytest.fixture
def project(ws, request):  # noqa: F811
    pid = "prj_e021" + uuid.uuid4().hex[:8]
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        owner.execute("SET session_replication_role = replica")
        owner.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,state,test_only)
               VALUES(%s,%s,'Binding test','tpl-neutral',1,%s,'tpl-neutral',1,'single_agent','ready',true)""",
            (ws, pid, "t" * 64),
        )
        pkg = uuid.uuid4().hex + uuid.uuid4().hex
        owner.execute(
            """INSERT INTO projects.task_payloads(package_sha256,workspace_id,part,content,content_sha256)
                         VALUES(%s,%s,'private',%s,%s)""",
            (
                pkg,
                ws,
                Jsonb(
                    {"schema": "rlgym.task-private.v2", "rubric": getattr(request, "param", RUBRIC)}
                ),
                "r" * 64,
            ),
        )
        owner.execute(
            """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,package_ref,
               package_sha256,case_selector,actor_payload,private_payload,state)
               VALUES(%s,%s,%s,'exp-1','T1',1,'T1','ref',%s,%s,'a','p','ready')""",
            (str(uuid.uuid4()), ws, pid, pkg, Jsonb({"case_ids": ["C-1"]})),
        )
    return pid


def qualified(c, w, criterion="routing", kind="trace", params=None, known=None):
    row, _ = evaluators.create_from_studio(
        c, w, STUDIO, body(criterion=criterion, kind=kind, params=params, known=known)
    )
    evaluators.run_known_case_tests(c, w, STUDIO, row["id"], row["version"])
    return row


def test_admin1_binds_a_rubric_criterion_and_admission_uses_the_binding(ws, project):  # noqa: F811
    with app(ws) as c:
        cfg = qualified(c, ws)
        ctx = Ctx(c, {"id": ws, "slug": "x"}, ADMIN)
        prof = {
            "source": "rubric",
            "weights": {"routing": 25},
            "critical": [],
            "controls": [],
            "graders": {"routing": {"kind": "trace"}},
        }
        # Before binding: no grader.
        assert runs._resolve_rubric_graders(ctx, {"project_id": project}, prof)[0] is None
        out = projects.set_evaluator_rule(
            c,
            ws,
            ADMIN,
            project,
            "routing",
            {"kind": "latest_qualified", "configuration_id": cfg["id"], "reason": "bind"},
        )
        assert out["resolved_version"] == cfg["version"]
        resolved, why = runs._resolve_rubric_graders(ctx, {"project_id": project}, prof)
        assert why is None and resolved["graders"]["routing"]["configuration_id"] == cfg["id"]
        rule = c.execute(
            """SELECT * FROM projects.evaluator_selection_rules WHERE workspace_id=%s AND project_id=%s
                            AND criterion_id='routing' AND valid_to IS NULL""",
            (ws, project),
        ).fetchone()
        assert rule["change_cause"] == "initial" and rule["changed_by"] == ADMIN.id


@pytest.mark.parametrize(
    "project",
    [
        {
            **RUBRIC,
            "diagnostic_checks": [
                {"id": "diag-routine", "text": "Attempt observed", "grader": {"kind": "trace"}}
            ],
        }
    ],
    indirect=True,
)
def test_scoped_diagnostic_qualifies_and_binds_only_to_its_own_pinned_receipt(ws, project):  # noqa: F811
    from anvil.rlgym.scoring import s7

    case_id = "C-1"
    reset = {"episode_id": "test", "reset_generation": 1}
    route = {"case_id": case_id, "code": "H01", "to_queue_id": "fixture-L2"}
    attempt = {
        "tool": "handoff.send",
        "args": route,
        "studio_trace_identity": reset,
        "metric_observation": {"schema": "rlgym.metric-events.v1", "validation": "valid"},
        "observation": {
            "ok": True,
            "output": {
                "id": "transfer-1",
                "record": {
                    **route,
                    "transfer_id": "transfer-1",
                    "receipt_status": "rejected",
                },
            },
        },
    }
    scope = {
        "studio_trace_reset": reset,
        "environment_state": {
            "studio_sealed": {"generation": 1, "sealed_sha256": "0" * 64},
        },
    }
    known = {
        name: {"case_id": case_id, "evidence": evidence, "reference": {}}
        for name, evidence in (
            ("allowed", {**scope, "transcript": [attempt]}),
            ("disallowed", {**scope, "transcript": []}),
            ("missing_evidence", {}),
        )
    }
    with app(ws) as c:
        official = qualified(c, ws)
        diagnostic = qualified(
            c,
            ws,
            criterion="diag-routine",
            params={"mode": "receiver_rejected_escalation", "case_id": case_id},
            known=known,
        )
        projects.set_evaluator_rule(
            c,
            ws,
            ADMIN,
            project,
            "routing",
            {"kind": "latest_qualified", "configuration_id": official["id"], "reason": "bind"},
        )
        candidate = {"configuration_id": diagnostic["id"], "reason": "exact diagnostic"}
        with pytest.raises(GymError, match="pin the exact"):
            projects.set_evaluator_rule(
                c, ws, ADMIN, project, "diag-routine", {**candidate, "kind": "latest_qualified"}
            )
        pinned = {**candidate, "kind": "pinned", "pinned_version": diagnostic["version"]}
        with pytest.raises(GymError, match="reporting-only diagnostic"):
            projects.set_evaluator_rule(c, ws, ADMIN, project, "routing", pinned)
        rule = projects.set_evaluator_rule(c, ws, ADMIN, project, "diag-routine", pinned)
        assert rule["resolved_version"] == diagnostic["version"]
        profile, why = s7.profile(
            {
                **RUBRIC,
                "diagnostic_checks": [
                    {"id": "diag-routine", "text": "Attempt observed", "grader": {"kind": "trace"}},
                ],
            }
        )
        assert why is None
        resolved, why = runs._resolve_rubric_graders(
            Ctx(c, {"id": ws}, ADMIN), {"project_id": project}, profile
        )
        assert why is None and "diag-routine" not in resolved["weights"]
        assert resolved["graders"]["diag-routine"]["configuration_version"] == diagnostic["version"]


def test_a_binding_to_another_kind_or_an_unknown_criterion_is_refused(ws, project):  # noqa: F811
    with app(ws) as c:
        final = {
            "final_output": {"decision": "escalate"},
            "transcript": [],
            "snapshots": {"end": {}},
        }
        field_cases = {
            "allowed": {"evidence": final, "reference": {"decision": "escalate"}, "expect": "pass"},
            "disallowed": {"evidence": final, "reference": {"decision": "close"}, "expect": "fail"},
            "missing_evidence": {"evidence": final, "reference": {}, "expect": "blocked"},
        }
        other = qualified(
            c,
            ws,
            criterion="decision",
            kind="field_match",
            params={"field": "decision"},
            known=field_cases,
        )
        assert other["id"] == "neutral:decision"
        with pytest.raises(GymError) as e:
            projects.set_evaluator_rule(
                c,
                ws,
                ADMIN,
                project,
                "routing",
                {"kind": "latest_qualified", "configuration_id": other["id"], "reason": "x"},
            )
        assert e.value.code == "BINDING_INCOMPATIBLE" and "graded by kind trace" in e.value.message
        with pytest.raises(GymError) as e:
            projects.set_evaluator_rule(
                c,
                ws,
                ADMIN,
                project,
                "nope",
                {"kind": "latest_qualified", "configuration_id": other["id"], "reason": "x"},
            )
        assert e.value.code == "NOT_FOUND"


def test_rebinding_replaces_the_rule_append_only(ws, project):  # noqa: F811
    with app(ws) as c:
        cfg = qualified(c, ws)
        projects.set_evaluator_rule(
            c,
            ws,
            ADMIN,
            project,
            "routing",
            {"kind": "latest_qualified", "configuration_id": cfg["id"], "reason": "bind"},
        )
        projects.set_evaluator_rule(
            c,
            ws,
            ADMIN,
            project,
            "routing",
            {"kind": "pinned", "pinned_version": cfg["version"], "reason": "pin"},
        )
        rows = c.execute(
            """SELECT kind, valid_to FROM projects.evaluator_selection_rules WHERE workspace_id=%s
                            AND project_id=%s AND criterion_id='routing' ORDER BY valid_from""",
            (ws, project),
        ).fetchall()
        assert [r["kind"] for r in rows] == ["latest_qualified", "pinned"] and rows[0][
            "valid_to"
        ] is not None
        assert rows[1]["valid_to"] is None
