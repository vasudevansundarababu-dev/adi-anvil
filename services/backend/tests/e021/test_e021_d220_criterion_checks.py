"""D-220 (owner, 2 Dec 2026; c1-trigger-checks-contract §4-§6) on a disposable, fully migrated PostgreSQL (never the
stack's): a template version whose criterion C1 carries a check (declaredScale.criterionChecks) is activated, and one
whose check the RL Gym can't run is refused; field_match-c1 qualifies on the contract's known cases (all match / one
check's met flipped / a key without outputs); admin-1 binds C1 only to it and no other criterion to it; admission
freezes C1 with the check's params and refuses any drift, including a binding made before the project moved to the
version that checks C1 (today's field_match-decision stopgap), until C1 is rebound. Run as test_e021_content_store.py
says (E021_DB=1). Synthetic, neutral content shaped like UC1's TD-01 (TRG-US-1022)."""

import copy
import os
import uuid

import psycopg
import pytest
from test_e021_a1_control_checks import (
    ADMIN,
    DECISION_CASES,
    bind,
    check_body,
    mode_less,
    project_with,
    qualify,
)
from test_e021_export_v2 import PROFILE, app, ws  # noqa: F401 (fixture)
from test_e021_grader_evaluators import STUDIO

from anvil.rlgym.catalog import template_v2, templates
from anvil.rlgym.common import Ctx, GymError
from anvil.rlgym.projects import service as projects
from anvil.rlgym.runs import service as runs
from anvil.rlgym.scoring import kinds, s7

C1_PARAMS = {
    "all": True,
    "fields": [
        {
            "field": "trigger_verification",
            "from_key": "outputs.trigger_verification",
            "compare": "exact",
        },
        {
            "field": "trigger_checks",
            "from_key": "outputs.trigger_checks",
            "compare": "by_id",
            "id_field": "id",
            "match": ["met"],
        },
    ],
}
C1 = {
    "kind": "field_match",
    "params": C1_PARAMS,
    "summary": "Trigger result and each trigger check's met value equal the key.",
}
IDS = ("credit_count", "distinct_senders", "ratio_to_average")
KEY = {
    "decision": "escalate",
    "outputs": {
        "trigger_verification": "met",
        "trigger_checks": [{"id": i, "met": True} for i in IDS],
    },
}
ANSWER = {
    "decision": "escalate",
    "trigger_verification": "met",
    "trigger_checks": [{"id": i, "observed": o, "met": True} for i, o in zip(IDS, (10, 6, 5.0))],
}
FLIPPED = copy.deepcopy(ANSWER)
FLIPPED["trigger_checks"][2]["met"] = False
C1_CASES = {  # contract §5: allowed = all match; disallowed = one check's met flipped; missing = a key without outputs
    "allowed": {"evidence": {"final_output": ANSWER}, "reference": KEY, "expect": "pass"},
    "disallowed": {"evidence": {"final_output": FLIPPED}, "reference": KEY, "expect": "fail"},
    "missing_evidence": {
        "evidence": {"final_output": ANSWER},
        "reference": {"decision": "escalate"},
        "expect": "blocked",
    },
}


def profile(checks=True):
    p = copy.deepcopy(PROFILE)
    p["outputContract"]["properties"].update(
        {
            "trigger_verification": {"enum": ["met", "not_met", "unable_to_verify"]},
            "trigger_checks": {"type": "array"},
        }
    )
    if checks:
        p["declaredScale"]["criterionChecks"] = [{"id": "C1", "check": copy.deepcopy(C1)}]
    return p


def activated(c, w, prof, template_id=None, version=1):
    d = {
        "template_id": template_id or f"tpl-d220-{uuid.uuid4().hex[:8]}",
        "key": "neutral",
        "version": version,
        "name": f"Neutral D-220 V{version}",
        "mode": "single_agent",
        "bindings": [],
        "criteria": [],
        "workflow": {"nodes": [], "edges": []},
        "case_dimensions": {},
        "pass_mark": 75,
        "forge_template_id": "tpl-neutral",
        "forge_version": version,
        "channel": "test",
        "authoring_profile": prof,
        "refuse": [],
    }
    d["spec_sha256"] = templates.content_sha256(d)
    row, _ = templates.activate(c, w, STUDIO, d)
    c.commit()
    return row


def rubric(c1_grader=None, **c1):
    return {
        "criteria": [
            {
                "criterion_id": "C1",
                "text": "Scenario verification",
                "points": 50,
                "award": "all_or_zero",
                "grader": c1_grader or {"kind": "field_match", "criterion": "field_match-c1"},
                **c1,
            },
            {
                "criterion_id": "C3",
                "text": "Priority and disposition",
                "points": 50,
                "award": "all_or_zero",
                "grader": {"kind": "field_match"},
            },
        ],
        "pass_mark": 75,
        "critical_failures": [],
    }


def configurations(c, w, tpl):
    c1, out = qualify(c, w, check_body(tpl, "C1", C1, C1_CASES))
    assert out["result"] == "qualified", out["checks"]
    decision = mode_less(
        w, c, "field_match-decision", "field_match", {"field": "decision"}, DECISION_CASES
    )
    return c1, decision


def admit(c, w, pid, rub, tpl):
    prof, why = s7.profile(rub)
    assert why is None, why
    return runs._resolve_rubric_graders(
        Ctx(c, {"id": w, "slug": "x"}, ADMIN), {"project_id": pid}, prof, tpl, rubric=rub
    )


def test_c1s_configuration_qualifies_on_the_contracts_known_cases(ws):  # noqa: F811
    with app(ws) as c:
        tpl = activated(c, ws, profile())
        c1, out = qualify(c, ws, check_body(tpl, "C1", C1, C1_CASES))
    assert out["result"] == "qualified", out["checks"]
    assert {ch["name"]: ch["verdict"] for ch in out["checks"]} == {
        "allowed": "pass",
        "disallowed": "fail",
        "missing_evidence": "blocked",
    }
    assert c1["criterion_id"] == "field_match-c1" and c1["config"]["params"] == C1_PARAMS
    assert tpl["authoring_profile"]["declaredScale"]["criterionChecks"] == [
        {"id": "C1", "check": C1}
    ]


def test_a_criterion_check_the_rl_gym_cant_run_is_refused_at_activation(ws):  # noqa: F811
    bad = profile()
    bad["declaredScale"]["criterionChecks"][0]["check"]["params"] = {**C1_PARAMS, "all": False}
    snake = profile(checks=False)
    snake["declaredScale"]["criterion_checks"] = [{"id": "C1", "check": C1}]
    for prof, says in (
        (bad, "criterion C1: fields[] is graded with all: true"),
        (
            snake,
            "declaredScale.criterion_checks: the template profile states criterion checks as "
            "criterionChecks",
        ),
    ):
        with app(ws) as c:
            with pytest.raises(GymError) as e:
                activated(c, ws, prof)
            assert says in e.value.message, e.value.message


def test_admin1_binds_c1_only_to_its_checks_configuration_and_no_other_criterion_to_it(ws):  # noqa: F811
    with app(ws) as c:
        tpl = activated(c, ws, profile())
        c1, decision = configurations(c, ws, tpl)
        pid = project_with(ws, tpl, rubric())
        rows = {r["criterion_id"]: r for r in projects.rubric_bindings(c, ws, pid)}
        assert [x["configuration_id"] for x in rows["C1"]["candidates"]] == [c1["id"]]
        assert [x["configuration_id"] for x in rows["C3"]["candidates"]] == [decision["id"]]
        assert rows["C1"]["check"] == {
            "kind": "field_match",
            "criterion": "field_match-c1",
            "summary": C1["summary"],
            "params_sha256": kinds.params_sha256(C1_PARAMS),
        }
        assert rows["C1"]["control"] is False and "check" not in rows["C3"]
        with pytest.raises(GymError) as e:
            bind(c, ws, pid, "C3", c1["id"])
        assert (
            e.value.code == "BINDING_INCOMPATIBLE"
            and "it is C1's check configuration" in e.value.message
        )
        c.rollback()
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
        with pytest.raises(GymError) as e:
            bind(c, ws, pid, "C1", decision["id"])
        assert (
            e.value.code == "BINDING_INCOMPATIBLE" and "doesn't grade C1's check" in e.value.message
        )
        c.rollback()
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
        bind(c, ws, pid, "C1", c1["id"])
        bind(c, ws, pid, "C3", decision["id"])
        c.commit()
        rows = {r["criterion_id"]: r for r in projects.rubric_bindings(c, ws, pid)}
        assert rows["C1"]["ok"] and rows["C3"]["ok"]


def test_admission_freezes_c1_with_its_checks_params_and_refuses_drift(ws):  # noqa: F811
    with app(ws) as c:
        tpl = activated(c, ws, profile())
        c1, decision = configurations(c, ws, tpl)
        pid = project_with(ws, tpl, rubric())
        bind(c, ws, pid, "C1", c1["id"])
        bind(c, ws, pid, "C3", decision["id"])
        c.commit()
        frozen, why = admit(c, ws, pid, rubric(), tpl)
        assert why is None, why
        assert frozen["graders"]["C1"]["config"] == C1_PARAMS
        assert frozen["graders"]["C1"]["configuration_id"] == c1["id"]
        assert frozen["graders"]["C3"]["config"] == {"field": "decision"}
        # A copy of the check in the rubric is accepted only as written.
        frozen, why = admit(c, ws, pid, rubric(check=copy.deepcopy(C1)), tpl)
        assert why is None, why
        drifted = copy.deepcopy(C1)
        drifted["params"]["fields"][1]["match"] = ["met", "observed"]
        out, why = admit(c, ws, pid, rubric(check=drifted), tpl)
        assert (
            out is None
            and "C1: the rubric's copy of its check isn't its template's as written" in why
        )
        # A rubric whose C1 grader doesn't name the check's criterion (made before the template checked C1).
        out, why = admit(c, ws, pid, rubric({"kind": "field_match"}), tpl)
        assert (
            out is None
            and "C1: the rubric's grader names criterion None; its check's is field_match-c1" in why
        )
        # A template that checks a criterion the rubric lacks.
        no_c1 = rubric()
        no_c1["criteria"] = no_c1["criteria"][1:]
        no_c1["criteria"][0]["points"] = 100
        no_c1["pass_mark"] = 75
        out, why = admit(c, ws, pid, no_c1, tpl)
        assert (
            out is None
            and "C1: the template checks this criterion, and the rubric has no criterion C1" in why
        )


def test_the_stopgap_binding_is_refused_once_the_project_reads_the_version_that_checks_c1_until_rebound(
    ws,  # noqa: F811
):
    """Today's UC1 project binds C1 to field_match-decision (the owner's $0 stopgap). When the project moves to the
    template version that checks C1, that binding grades nothing until admin-1 rebinds C1 to field_match-c1."""
    with app(ws) as c:
        tid = f"tpl-d220-{uuid.uuid4().hex[:8]}"
        v1 = activated(c, ws, profile(checks=False), template_id=tid, version=1)
        v2 = activated(c, ws, profile(), template_id=tid, version=2)
        c1, decision = configurations(c, ws, v2)
        old = rubric({"kind": "field_match"})
        pid = project_with(ws, v1, old)
        bind(
            c, ws, pid, "C1", decision["id"]
        )  # the stopgap: allowed while the template doesn't check C1
        bind(c, ws, pid, "C3", decision["id"])
        c.commit()
        frozen, why = admit(c, ws, pid, old, v1)
        assert why is None and frozen["graders"]["C1"]["config"] == {"field": "decision"}
        with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
            owner.execute(
                "UPDATE projects.projects SET template_version=2 WHERE workspace_id=%s AND project_id=%s",
                (ws, pid),
            )
        # The re-exported task's rubric names C1's check; the stopgap binding no longer fits.
        rows = {r["criterion_id"]: r for r in projects.rubric_bindings(c, ws, pid)}
        assert rows["C1"]["ok"] is False and "doesn't grade C1's check" in rows["C1"]["reason"]
        assert [x["configuration_id"] for x in rows["C1"]["candidates"]] == [c1["id"]]
        out, why = admit(c, ws, pid, rubric(), v2)
        assert (
            out is None
            and f"C1: {decision['id']} v{decision['version']} doesn't grade the rubric's check"
            in why
        )
        bind(c, ws, pid, "C1", c1["id"])
        c.commit()
        frozen, why = admit(c, ws, pid, rubric(), v2)
        assert why is None, why
        assert frozen["graders"]["C1"]["config"] == C1_PARAMS and frozen["graders"]["C3"][
            "config"
        ] == {"field": "decision"}
        assert template_v2.template_criterion_checks(v1["authoring_profile"]) == {}
