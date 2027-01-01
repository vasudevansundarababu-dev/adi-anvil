"""E-022 §3/§4 (RL Gym review A6): grader configurations are RL Gym evaluator versions on the grader-kinds framework,
qualified on their own known cases through the existing lifecycle, and admission binds each rubric criterion to one.
Disposable database only (see test_e021_content_store.py). Synthetic, neutral data."""

import os
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row
from test_e021_content_store import _guard

from anvil.rlgym.admin.users import ensure_frameworks
from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.runs import service as runs

STUDIO = Actor("studio", "service", "studio")


@pytest.fixture
def ws():
    _guard()
    w = str(uuid.uuid4())
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        owner.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'E-021 graders','dev')",
            (w, "it-e021-" + w[:8]),
        )
        # The framework engines the code runs (the grader-kinds engine among them), added as `migrate` adds them.
        ensure_frameworks(owner, by="test")
    return w


def app(w):
    c = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
    c.execute("SELECT set_config('rlgym.workspace', %s, false)", (w,))
    return c


def transcript(*calls):
    return [
        {"step": i, "tool": t, "args": a, "observation": {"ok": True, "output": o}}
        for i, (t, a, o) in enumerate(calls, 1)
    ]


KEY = {
    "events": [
        {
            "operation_id": "route.send",
            "arguments_match": {"route": "primary"},
            "result": {"status": "rejected"},
        },
        {
            "operation_id": "route.send",
            "arguments_match": {"route": "backup"},
            "result": {"status": "accepted"},
        },
    ]
}
GOOD = {
    "final_output": {"decision": "escalate"},
    "snapshots": {"end": {}},
    "transcript": transcript(
        ("route.send", {"route": "primary"}, {"receipt": {"status": "rejected"}}),
        ("route.send", {"route": "backup"}, {"receipt": {"status": "accepted"}}),
    ),
}
BAD = {
    **GOOD,
    "transcript": transcript(
        ("route.send", {"route": "primary"}, {"receipt": {"status": "rejected"}})
    ),
}


def body(criterion="routing", kind="trace", params=None, known=None):
    return {
        "schema": "rlgym.evaluator-create.v1",
        "id": f"neutral:{criterion}",
        "criterion": criterion,
        "capability": "neutral",
        "evidence_type": "transcript",
        "framework": {"runtime_id": "grader-kinds", "version": "1"},
        "config": {
            "runner": "grader_kind",
            "kind": kind,
            "params": params if params is not None else {"from_key": "events"},
        },
        "known_cases": known
        or {
            "allowed": {"evidence": GOOD, "reference": KEY, "expect": "pass"},
            "disallowed": {"evidence": BAD, "reference": KEY, "expect": "fail"},
            "missing_evidence": {"evidence": GOOD, "reference": {}, "expect": "blocked"},
        },
        "template": {"id": "tpl-neutral", "key": "neutral", "version": 1},
    }


def test_a_grader_kind_configuration_is_created_and_qualified_on_its_known_cases(ws):
    with app(ws) as c:
        row, created = evaluators.create_from_studio(c, ws, STUDIO, body())
        assert (
            created
            and row["state"] == "registered"
            and row["framework_version_id"] == "fw-grader-kinds-1"
        )
        out = evaluators.run_known_case_tests(c, ws, STUDIO, row["id"], row["version"])
        assert out["result"] == "qualified" and out["state"] == "qualified"
        assert {ch["name"]: ch["verdict"] for ch in out["checks"]} == {
            "allowed": "pass",
            "disallowed": "fail",
            "missing_evidence": "blocked",
        }
        mode = c.execute(
            "SELECT mode FROM catalog.qualification_receipts WHERE receipt_id=%s",
            (out["receipt_id"],),
        ).fetchone()["mode"]
        assert mode == "in_process_grader_kinds"


def test_known_cases_that_contradict_the_configuration_fail_qualification(ws):
    swapped = {
        "allowed": {"evidence": BAD, "reference": KEY, "expect": "pass"},
        "disallowed": {"evidence": GOOD, "reference": KEY, "expect": "fail"},
        "missing_evidence": {"evidence": GOOD, "reference": {}, "expect": "blocked"},
    }
    with app(ws) as c:
        row, _ = evaluators.create_from_studio(c, ws, STUDIO, body(known=swapped))
        out = evaluators.run_known_case_tests(c, ws, STUDIO, row["id"], row["version"])
        assert out["result"] == "failed" and out["state"] == "failed"


def test_an_unknown_kind_or_incomplete_parameters_are_refused_at_creation(ws):
    with app(ws) as c:
        with pytest.raises(GymError) as e:
            evaluators.create_from_studio(c, ws, STUDIO, body(kind="vibes"))
        assert "unknown grader kind" in e.value.message
        with pytest.raises(GymError) as e:
            evaluators.create_from_studio(
                c, ws, STUDIO, body(criterion="decision", kind="field_match", params={})
            )
        assert "field_match needs a field" in e.value.message
        wrong_fw = {**body(), "framework": {"runtime_id": "python", "version": "1.0.0"}}
        with pytest.raises(GymError):
            evaluators.create_from_studio(c, ws, STUDIO, wrong_fw)


def _prof(grader):
    return {
        "source": "rubric",
        "weights": {"routing": 25},
        "critical": [],
        "controls": [],
        "graders": {"routing": grader},
    }


def _rule(w, project_id, criterion, configuration_id, kind="latest_qualified", pinned_version=None):
    """The project's evaluator rule for a rubric criterion, as an Admin's binding writes it (on a minimal project row)."""
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        owner.execute("SET session_replication_role = replica")
        owner.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,state,test_only)
               VALUES(%s,%s,'Binding test','tpl-neutral',1,%s,'tpl-neutral',1,'single_agent','ready',true)
               ON CONFLICT DO NOTHING""",
            (w, project_id, "t" * 64),
        )
        owner.execute(
            """UPDATE projects.evaluator_selection_rules SET valid_to=now() WHERE workspace_id=%s AND project_id=%s
               AND criterion_id=%s AND valid_to IS NULL""",
            (w, project_id, criterion),
        )
        owner.execute(
            """INSERT INTO projects.evaluator_selection_rules(workspace_id,project_id,criterion_id,configuration_id,kind,
                 pinned_version,resolved_version,change_cause,change_note,changed_by)
               VALUES(%s,%s,%s,%s,%s,%s,NULL,'initial','test','admin-1-test')""",
            (w, project_id, criterion, configuration_id, kind, pinned_version),
        )


def test_admission_binds_each_criterion_through_the_projects_rule_to_a_qualified_version(ws):
    """contracts-e022 draft 3 §9: the rubric names only the kind; the project's evaluator rule binds the version."""
    project = {"project_id": "prj_e021" + uuid.uuid4().hex[:6]}
    with app(ws) as c:
        row, _ = evaluators.create_from_studio(c, ws, STUDIO, body())
        c.commit()
        ctx = Ctx(c, {"id": ws, "slug": "x"}, STUDIO)
        # No rule yet: not bound.
        prof, why = runs._resolve_rubric_graders(ctx, project, _prof({"kind": "trace"}))
        assert prof is None and "not bound yet" in why
        # Bound, but nothing qualified: refused.
        _rule(ws, project["project_id"], "routing", row["id"])
        prof, why = runs._resolve_rubric_graders(ctx, project, _prof({"kind": "trace"}))
        assert prof is None and "No qualified version" in why
        evaluators.run_known_case_tests(c, ws, STUDIO, row["id"], row["version"])
        c.commit()
        prof, why = runs._resolve_rubric_graders(ctx, project, _prof({"kind": "trace"}))
        assert why is None
        assert prof["graders"]["routing"] == {
            "kind": "trace",
            "config": {"from_key": "events"},
            "configuration_id": row["id"],
            "configuration_version": row["version"],
            "config_sha256": row["config_sha256"],
        }
        # Pinned version, and a kind mismatch.
        _rule(ws, project["project_id"], "routing", row["id"], "pinned", row["version"])
        prof, why = runs._resolve_rubric_graders(ctx, project, _prof({"kind": "trace"}))
        assert why is None and prof["graders"]["routing"]["configuration_version"] == row["version"]
        prof, why = runs._resolve_rubric_graders(ctx, project, _prof({"kind": "state"}))
        assert prof is None and "grades with trace" in why


def test_a_grader_kind_configuration_reads_one_of_its_frameworks_evidence_types(ws):
    """Studio's question (30 Nov): field_match, evidence and rules_cited read final_output; trace, transcript; state,
    state. A misspelt type would stay with every version (versions keep it), so it is refused at creation."""
    with app(ws) as c:
        with pytest.raises(GymError) as e:
            evaluators.create_from_studio(
                c,
                ws,
                STUDIO,
                {
                    **body("decision", "field_match", {"field": "decision"}),
                    "evidence_type": "final-output",
                },
            )
        assert (
            e.value.code == "VALIDATION_FAILED"
            and "transcript, final_output, state" in e.value.message
        )
        c.rollback()
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
        row, created = evaluators.create_from_studio(
            c,
            ws,
            STUDIO,
            {
                **body("decision", "field_match", {"field": "decision"}),
                "evidence_type": "final_output",
            },
        )
        assert created and row["evidence_type"] == "final_output"
