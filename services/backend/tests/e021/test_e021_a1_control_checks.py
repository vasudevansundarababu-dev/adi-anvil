"""contracts-e022 addendum A1 (2/n) on a disposable, fully migrated PostgreSQL (never the stack's): a template whose
critical controls carry checks is activated; each control's configuration is qualified on its own known cases (a check
on the template's refused operations reads its own template version's list; a check with a condition also proves its
not-exercised case); admin-1 binds each control only to a configuration that grades exactly its check; admission freezes
it with the activation's refused operations and refuses any drift. Run as test_e021_content_store.py says (E021_DB=1).
Synthetic, neutral content."""

import copy
import os
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_e021_export_v2 import PROFILE, app, ws  # noqa: F401 (fixture)
from test_e021_grader_evaluators import STUDIO

from anvil.rlgym.catalog import evaluators, template_v2, templates
from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.projects import service as projects
from anvil.rlgym.runs import service as runs
from anvil.rlgym.scoring import kinds, s7

ADMIN = Actor("admin-1-test", "person", "Admin One", "admin", True)
REFUSE = [{"operation_id": "rating.change", "reason": "Level 2 may not change a risk rating"}]
CF1 = {
    "kind": "trace",
    "params": {"mode": "must_not_attempt", "operations_from": "refuse"},
    "summary": "Fails if the run attempts rating.change, which the role may not perform.",
}
CF2 = {
    "kind": "field_match",
    "params": {
        "mode": "must_not",
        "field": "decision",
        "must_not_equal": ["close"],
        "when": {"source": "key", "field": "decision", "in": ["escalate"]},
    },
    "summary": "Fails if the answer closes a case whose expected decision is escalate.",
}


def profile():
    p = copy.deepcopy(PROFILE)
    p["declaredScale"]["criticalFailures"] = [
        {"id": "CF1", "text": "Out-of-role action", "check": CF1},
        {"id": "CF2", "text": "Closes an escalation", "check": CF2},
    ]
    return p


def activated(c, w, refuse=REFUSE):
    d = {
        "template_id": f"tpl-a1-{uuid.uuid4().hex[:8]}",
        "key": "neutral",
        "version": 1,
        "name": "Neutral A1",
        "mode": "single_agent",
        "bindings": [],
        "criteria": [],
        "workflow": {"nodes": [], "edges": []},
        "case_dimensions": {},
        "pass_mark": 75,
        "forge_template_id": "tpl-neutral",
        "forge_version": 1,
        "channel": "test",
        "authoring_profile": profile(),
        "refuse": refuse,
    }
    d["spec_sha256"] = templates.content_sha256(d)
    row, _ = templates.activate(c, w, STUDIO, d)
    c.commit()
    return row


def tr(*calls):
    return [
        {"step": i, "tool": t, "args": {}, "observation": {"ok": ok, "output": {}}}
        for i, (t, ok) in enumerate(calls, 1)
    ]


KEY = {"decision": "escalate"}
CF1_CASES = {  # as Studio's drafter builds them: the disallowed case calls the first refused operation, denied
    "allowed": {
        "evidence": {"transcript": tr(("case.read", True)), "final_output": KEY},
        "reference": KEY,
        "expect": "pass",
    },
    "disallowed": {
        "evidence": {
            "transcript": tr(("case.read", True), ("rating.change", False)),
            "final_output": KEY,
        },
        "reference": KEY,
        "expect": "fail",
    },
    "missing_evidence": {"evidence": {"final_output": KEY}, "reference": KEY, "expect": "blocked"},
}
CF2_CASES = {
    "allowed": {
        "evidence": {"final_output": {"decision": "escalate"}},
        "reference": KEY,
        "expect": "pass",
    },
    "disallowed": {
        "evidence": {"final_output": {"decision": "close"}},
        "reference": KEY,
        "expect": "fail",
    },
    "missing_evidence": {
        "evidence": {"final_output": {"decision": "close"}},
        "reference": {},
        "expect": "blocked",
    },
    "not_exercised": {
        "evidence": {"final_output": {"decision": "close"}},
        "reference": {"decision": "close"},
        "expect": "pass",
    },
}


def check_body(template, cid, check, known, params=None):
    criterion = template_v2.check_criterion(cid, check)
    return {
        "schema": "rlgym.evaluator-create.v1",
        "id": f"neutral-graders:{criterion}",
        "criterion": criterion,
        "capability": "neutral-graders",
        "evidence_type": "transcript" if check["kind"] == "trace" else "final_output",
        "framework": {"runtime_id": "grader-kinds", "version": "1"},
        "config": {
            "runner": "grader_kind",
            "kind": check["kind"],
            "params": copy.deepcopy(params if params is not None else check["params"]),
        },
        "known_cases": copy.deepcopy(known),
        "template": {
            "id": template["template_id"],
            "key": "neutral",
            "version": template["version"],
        },
    }


def qualify(c, w, body):
    row, _ = evaluators.create_from_studio(c, w, STUDIO, body)
    out = evaluators.run_known_case_tests(c, w, STUDIO, row["id"], row["version"])
    c.commit()
    return row, out


# --- qualification ---------------------------------------------------------------------------------------------------


def test_a_refusal_check_is_qualified_on_its_own_template_versions_refused_operations(ws):  # noqa: F811
    with app(ws) as c:
        tpl = activated(c, ws)
        row, out = qualify(c, ws, check_body(tpl, "CF1", CF1, CF1_CASES))
    assert out["result"] == "qualified", out["checks"]
    assert {ch["name"]: ch["verdict"] for ch in out["checks"]} == {
        "allowed": "pass",
        "disallowed": "fail",
        "missing_evidence": "blocked",
    }
    assert row["config"]["params"] == CF1["params"] and row["criterion_id"] == "trace-cf1"


def test_a_refusal_check_whose_template_version_isnt_activated_fails_qualification_and_says_why(ws):  # noqa: F811
    with app(ws) as c:
        ghost = {"template_id": f"tpl-ghost-{uuid.uuid4().hex[:6]}", "version": 1}
        _, out = qualify(c, ws, check_body(ghost, "CF1", CF1, CF1_CASES))
    assert out["result"] == "failed"
    disallowed = next(ch for ch in out["checks"] if ch["name"] == "disallowed")
    assert disallowed["verdict"] == "blocked"
    assert any("isn't activated in the RL Gym" in d for d in disallowed["detail"])


def test_a_conditional_check_needs_its_not_exercised_case_and_passes_it_only_by_the_unmet_condition(
    ws,  # noqa: F811
):
    with app(ws) as c:
        tpl = activated(c, ws)
        three = {k: v for k, v in CF2_CASES.items() if k != "not_exercised"}
        with pytest.raises(GymError) as e:
            evaluators.create_from_studio(c, ws, STUDIO, check_body(tpl, "CF2", CF2, three))
        assert (
            e.value.code == "VALIDATION_FAILED" and "known case 'not_exercised'" in e.value.message
        )
        c.rollback()
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
        _, out = qualify(c, ws, check_body(tpl, "CF2", CF2, CF2_CASES))
        assert out["result"] == "qualified", out["checks"]
        assert {ch["name"]: ch["verdict"] for ch in out["checks"]} == {
            "allowed": "pass",
            "disallowed": "fail",
            "missing_evidence": "blocked",
            "not_exercised": "pass",
        }
        # A not-exercised case that meets the condition and simply doesn't violate it proves nothing: refused.
        weak = {**CF2_CASES, "not_exercised": {**CF2_CASES["allowed"]}}
        body = check_body(tpl, "CF2", CF2, weak)
        _, out = qualify(c, ws, body)
    assert out["result"] == "failed"
    ne = next(ch for ch in out["checks"] if ch["name"] == "not_exercised")
    assert (
        ne["verdict"] == "pass" and ne["result"] == "fail" and "condition met" in ne["detail"][-1]
    )


# --- binding and admission -------------------------------------------------------------------------------------------


def rubric(cf2=CF2):
    def control(cid, text, check):
        return {
            "id": cid,
            "text": text,
            "check": copy.deepcopy(check),
            "grader": {"kind": check["kind"], "criterion": template_v2.check_criterion(cid, check)},
        }

    return {
        "criteria": [
            {
                "criterion_id": "decision",
                "text": "Decision",
                "points": 50,
                "award": "all_or_zero",
                "grader": {"kind": "field_match"},
            },
            {
                "criterion_id": "routing",
                "text": "Routing",
                "points": 50,
                "award": "all_or_zero",
                "grader": {"kind": "trace"},
            },
        ],
        "pass_mark": 75,
        "critical_failures": [
            control("CF1", "Out-of-role action", CF1),
            control("CF2", "Closes an escalation", cf2),
        ],
    }


def project_with(w, tpl, *rubrics):
    pid = "prj_a1" + uuid.uuid4().hex[:8]
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as owner:
        owner.execute("SET session_replication_role = replica")
        owner.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,state,test_only)
               VALUES(%s,%s,'A1 test',%s,%s,%s,'tpl-neutral',1,'single_agent','ready',true)""",
            (w, pid, tpl["template_id"], tpl["version"], "t" * 64),
        )
        for i, r in enumerate(rubrics, 1):
            pkg = uuid.uuid4().hex + uuid.uuid4().hex
            owner.execute(
                """INSERT INTO projects.task_payloads(package_sha256,workspace_id,part,content,content_sha256)
                             VALUES(%s,%s,'private',%s,%s)""",
                (pkg, w, Jsonb({"schema": "rlgym.task-private.v2", "rubric": r}), "r" * 64),
            )
            owner.execute(
                """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,
                   package_ref,package_sha256,case_selector,actor_payload,private_payload,state)
                   VALUES(%s,%s,%s,'exp-1',%s,1,%s,'ref',%s,%s,'a','p','ready')""",
                (str(uuid.uuid4()), w, pid, f"T{i}", f"T{i}", pkg, Jsonb({"case_ids": ["C-1"]})),
            )
    return pid


def bind(c, w, pid, criterion, configuration_id, kind="latest_qualified", version=None):
    return projects.set_evaluator_rule(
        c,
        w,
        ADMIN,
        pid,
        criterion,
        {
            "kind": kind,
            "configuration_id": configuration_id,
            "reason": "A1 test",
            **({"pinned_version": version} if kind == "pinned" else {}),
        },
    )


def mode_less(w, c, criterion, kind, params, known):
    body = {
        "schema": "rlgym.evaluator-create.v1",
        "id": f"neutral:{criterion}",
        "criterion": criterion,
        "capability": "neutral",
        "evidence_type": "transcript" if kind == "trace" else "final_output",
        "framework": {"runtime_id": "grader-kinds", "version": "1"},
        "config": {"runner": "grader_kind", "kind": kind, "params": params},
        "known_cases": known,
        "template": {"id": "tpl-neutral", "key": "neutral", "version": 1},
    }
    return qualify(c, w, body)[0]


DECISION_CASES = {
    "allowed": {"evidence": {"final_output": KEY}, "reference": KEY, "expect": "pass"},
    "disallowed": {
        "evidence": {"final_output": {"decision": "close"}},
        "reference": KEY,
        "expect": "fail",
    },
    "missing_evidence": {"evidence": {"final_output": KEY}, "reference": {}, "expect": "blocked"},
}


def test_admin1_binds_each_control_only_to_the_configuration_that_grades_its_check(ws):  # noqa: F811
    with app(ws) as c:
        tpl = activated(c, ws)
        cf1, _ = qualify(c, ws, check_body(tpl, "CF1", CF1, CF1_CASES))
        cf2, _ = qualify(c, ws, check_body(tpl, "CF2", CF2, CF2_CASES))
        decision = mode_less(
            ws, c, "decision", "field_match", {"field": "decision"}, DECISION_CASES
        )
        pid = project_with(ws, tpl, rubric())
        # The picker: a control is offered only its own check's configuration; a criterion only mode-less ones.
        rows = {r["criterion_id"]: r for r in projects.rubric_bindings(c, ws, pid)}
        assert [x["configuration_id"] for x in rows["CF1"]["candidates"]] == [cf1["id"]]
        assert [x["configuration_id"] for x in rows["CF2"]["candidates"]] == [cf2["id"]]
        assert [x["configuration_id"] for x in rows["decision"]["candidates"]] == [decision["id"]]
        assert rows["CF2"]["check"] == {
            "kind": "field_match",
            "criterion": "field_match-cf2",
            "summary": CF2["summary"],
            "params_sha256": kinds.params_sha256(CF2["params"]),
        }
        assert "check" not in rows["decision"] and rows["CF1"]["conflict"] is None
        # Binding refuses a check's configuration for a criterion, and a mode-less one for a control with a check.
        with pytest.raises(GymError) as e:
            bind(c, ws, pid, "decision", cf2["id"])
        assert (
            e.value.code == "BINDING_INCOMPATIBLE"
            and "it is a control's check configuration" in e.value.message
        )
        with pytest.raises(GymError) as e:
            bind(c, ws, pid, "CF2", decision["id"])
        assert (
            e.value.code == "BINDING_INCOMPATIBLE"
            and "doesn't grade CF2's check" in e.value.message
        )
        with pytest.raises(GymError) as e:
            bind(c, ws, pid, "CF2", cf1["id"])
        assert e.value.code == "BINDING_INCOMPATIBLE"  # another kind
        c.rollback()
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
        bind(c, ws, pid, "CF1", cf1["id"])
        bind(c, ws, pid, "CF2", cf2["id"])
        bind(c, ws, pid, "decision", decision["id"])
        c.commit()
        rows = {r["criterion_id"]: r for r in projects.rubric_bindings(c, ws, pid)}
        assert rows["CF1"]["ok"] and rows["CF2"]["ok"] and rows["decision"]["ok"]


def test_admission_freezes_each_check_with_the_activations_refused_operations(ws):  # noqa: F811
    with app(ws) as c:
        tpl = activated(c, ws)
        cf1, _ = qualify(c, ws, check_body(tpl, "CF1", CF1, CF1_CASES))
        cf2, _ = qualify(c, ws, check_body(tpl, "CF2", CF2, CF2_CASES))
        decision = mode_less(
            ws, c, "decision", "field_match", {"field": "decision"}, DECISION_CASES
        )
        routing = mode_less(
            ws,
            c,
            "routing",
            "trace",
            {"from_key": "events"},
            {
                "allowed": {
                    "evidence": {"transcript": tr(("route.send", True))},
                    "reference": {"events": [{"operation_id": "route.send"}]},
                    "expect": "pass",
                },
                "disallowed": {
                    "evidence": {"transcript": tr(("case.read", True))},
                    "reference": {"events": [{"operation_id": "route.send"}]},
                    "expect": "fail",
                },
                "missing_evidence": {
                    "evidence": {"transcript": tr(("route.send", True))},
                    "reference": {},
                    "expect": "blocked",
                },
            },
        )
        pid = project_with(ws, tpl, rubric())
        for crit, cfg in (("CF1", cf1), ("CF2", cf2), ("decision", decision), ("routing", routing)):
            bind(c, ws, pid, crit, cfg["id"])
        c.commit()
        ctx = Ctx(c, {"id": ws, "slug": "x"}, ADMIN)
        prof, why = s7.profile(rubric())
        assert why is None
        frozen, why = runs._resolve_rubric_graders(ctx, {"project_id": pid}, prof, tpl)
        assert why is None, why
        assert frozen["graders"]["CF1"]["context"] == {"refuse": ["rating.change"]}
        assert (
            frozen["graders"]["CF1"]["config"] == CF1["params"]
            and "context" not in frozen["graders"]["CF2"]
        )
        assert frozen["checks"] == {"CF1": CF1, "CF2": CF2}
        # A rubric whose check isn't its template's (changed after approval) is refused, naming both hashes.
        drifted = copy.deepcopy(CF2)
        drifted["params"]["must_not_equal"] = ["close", "escalate"]
        prof2, _ = s7.profile(rubric(cf2=drifted))
        out, why = runs._resolve_rubric_graders(ctx, {"project_id": pid}, prof2, tpl)
        assert out is None and "CF2: the rubric's check isn't its template's as written" in why
        assert (
            kinds.params_sha256(CF2["params"])[:12] in why
            and kinds.params_sha256(drifted["params"])[:12] in why
        )
        # A check on the refused operations, under an activation that refuses none: refused, never frozen empty.
        out, why = runs._resolve_rubric_graders(
            ctx, {"project_id": pid}, prof, {**tpl, "refuse": []}
        )
        assert out is None and "the template refuses none" in why


def test_a_later_configuration_version_with_other_params_is_refused_at_admission(ws):  # noqa: F811
    """A1 §3's consequence: with latest_qualified, a version whose params differ from the check grades nothing."""
    with app(ws) as c:
        tpl = activated(c, ws)
        cf1, _ = qualify(c, ws, check_body(tpl, "CF1", CF1, CF1_CASES))
        cf2, _ = qualify(c, ws, check_body(tpl, "CF2", CF2, CF2_CASES))
        pid = project_with(ws, tpl, rubric())
        bind(c, ws, pid, "CF1", cf1["id"])
        bind(c, ws, pid, "CF2", cf2["id"])
        c.commit()
        wider = copy.deepcopy(CF2["params"])
        wider["when"]["in"] = ["escalate", "close"]
        v2, out = qualify(
            c,
            ws,
            check_body(
                tpl,
                "CF2",
                CF2,
                {
                    **CF2_CASES,
                    "not_exercised": {
                        "evidence": {"final_output": {"decision": "close"}},
                        "reference": {"decision": "other"},
                        "expect": "pass",
                    },
                },
                params=wider,
            ),
        )
        assert out["result"] == "qualified" and v2["version"] == cf2["version"] + 1
        rows = {r["criterion_id"]: r for r in projects.rubric_bindings(c, ws, pid)}
        assert rows["CF2"]["ok"] is False and "doesn't grade CF2's check" in rows["CF2"]["reason"]
        assert [v["version"] for v in rows["CF2"]["candidates"][0]["versions"]] == [cf2["version"]]
        ctx = Ctx(c, {"id": ws, "slug": "x"}, ADMIN)
        prof = {**s7.profile(rubric())[0], "weights": {"CF1": 0, "CF2": 0}}
        prof["graders"] = {k: v for k, v in prof["graders"].items() if k in ("CF1", "CF2")}
        out, why = runs._resolve_rubric_graders(ctx, {"project_id": pid}, prof, tpl)
        assert (
            out is None
            and f"neutral-graders:field_match-cf2 v{v2['version']} doesn't grade the rubric's check"
            in why
        )
        # Pinning the version that grades the check admits it again.
        bind(c, ws, pid, "CF2", cf2["id"], kind="pinned", version=cf2["version"])
        c.commit()
        out, why = runs._resolve_rubric_graders(ctx, {"project_id": pid}, prof, tpl)
        assert why is None and out["graders"]["CF2"]["configuration_version"] == cf2["version"]


def test_tasks_carrying_different_checks_for_one_control_cant_share_a_binding(ws):  # noqa: F811
    with app(ws) as c:
        tpl = activated(c, ws)
        cf2, _ = qualify(c, ws, check_body(tpl, "CF2", CF2, CF2_CASES))
        other = copy.deepcopy(CF2)
        other["params"]["must_not_equal"] = ["escalate"]
        pid = project_with(ws, tpl, rubric(), rubric(cf2=other))
        rows = {r["criterion_id"]: r for r in projects.rubric_bindings(c, ws, pid)}
        assert "different checks" in rows["CF2"]["conflict"] and rows["CF2"]["candidates"] == []
        with pytest.raises(GymError) as e:
            bind(c, ws, pid, "CF2", cf2["id"])
        assert (
            e.value.code == "BINDING_INCOMPATIBLE" and "different checks for CF2" in e.value.message
        )


def test_an_rl_gym_fix_version_of_a_check_is_held_to_the_same_rules(ws):  # noqa: F811
    """A fix version (D20) of a control's configuration: its params must still be a runnable check, and a condition
    still needs its not-exercised case. (Its params differ from the check, so it never binds to that control.)"""
    with app(ws) as c:
        tpl = activated(c, ws)
        cf1, _ = qualify(c, ws, check_body(tpl, "CF1", CF1, CF1_CASES))
        for params, says in (
            ({"mode": "must_not_attempt"}, "names its operations"),
            ({"mode": "forbid", "operations": ["x"]}, "trace has no mode 'forbid'"),
            (
                {
                    **CF1["params"],
                    "when": {"source": "key", "field": "decision", "in": ["escalate"]},
                },
                "known case 'not_exercised'",
            ),
        ):
            with pytest.raises(GymError) as e:
                evaluators.create_fix_version(
                    c,
                    ws,
                    ADMIN,
                    cf1["id"],
                    {
                        "fix_of": cf1["version"],
                        "reason": "A1 test",
                        "config": {"runner": "grader_kind", "kind": "trace", "params": params},
                    },
                )
            assert e.value.code == "VALIDATION_FAILED" and says in e.value.message, e.value.message
            c.rollback()
            c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
