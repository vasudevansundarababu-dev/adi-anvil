import pytest
from m6_scratch import mapping_for
from test_zen_trace_grade_hook_unit import NoZen, played
from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS

from anvil.rlgym.suite_runs import grading, service
from anvil.rlgym.v3 import eval_plan, step_order
from anvil.rlgym.zen_grading import library
from anvil.rlgym.zen_grading import service as zen


def step(name, *needs, **fields):
    return {
        "name": name, "needs_first": list(needs), "mandatory": True, "finishing": False,
        "result_kind": "data_read", "parts": ["order"], **fields,
    }


def event(kind, name, *, applied=True):
    prefix = {"step": "done", "clear": "clear", "review": "reviewed"}.get(kind)
    return {
        "kind": kind, "name": name, "applied": applied, "effect": "READ",
        "established_facts": [f"{prefix}:{name}"] if prefix else [], "observed_facts": [],
    }


def procedure():
    return service.grading_template({
        "template": {
            "steps": [
                step("Intake"), step("Check A", "Intake", applies_to=["standard"]),
                step("Check B", "Intake"),
                step("Supplement", "Intake"),
                step("Finish", "Check A", "Check B", "Supplement", finishing=True,
                     result_kind="decision"),
            ],
        },
        "rules": {
            "steps": [{"name": "Supplement", "skip_when": ["defer"]}],
            "decisions": [{"name": "complete"}, {"name": "defer"}],
            "reviews": [{"name": "signoff", "before": {"kind": "decision", "name": "complete"}}],
            "safety_gates": [{"name": "screen", "forbids": {"kind": "step", "name": "Check B"}}],
        },
        "task": {"procedure": {"steps": ["Invented step"]}},
    })


@pytest.mark.parametrize("kind,decision,expected", [
    ("standard", "complete", ["done:Supplement"]),
    ("standard", "defer", []),
    ("exempt", "defer", []),
])
def test_order_uses_compiled_dependencies_and_recorded_decision(kind, decision, expected):
    events = [event("step", "Intake"), event("clear", "screen"), event("step", "Check B")]
    if kind == "standard":
        events.append(event("step", "Check A"))
    events += [event("review", "signoff"), event("decision", decision), event("step", "Finish")]
    routed, order = step_order.for_episode(
        procedure(), kind, {"finished": True, "plan_actions": events},
    )
    assert order["Finish"] == expected
    assert order["Check B"] == []
    assert ("Check A" in order) == (kind == "standard")
    assert ("Supplement" in order) == (decision == "complete")
    assert "Invented step" not in {step["name"] for step in routed["steps"]}


def test_early_actions_keep_their_failures_after_late_prerequisites():
    events = [
        event("step", "Check B"), event("decision", "complete"),
        event("review", "signoff"), event("clear", "screen"), event("step", "Intake"),
        event("step", "Check A"), event("step", "Supplement"), event("step", "Finish"),
    ]
    _, order = step_order.for_episode(procedure(), "standard", {"finished": True, "plan_actions": events})
    assert order["Check B"] == ["clear:screen", "done:Intake"]
    assert order["Finish"] == ["done:Check A", "done:Supplement", "reviewed:signoff"]


def test_refused_decision_does_not_waive_required_steps():
    transcript = {
        "finished": True, "outputs": {"Finish": {"finding": "defer"}},
        "plan_actions": [event("step", "Finish"), event("decision", "defer", applied=False)],
    }
    _, order = step_order.for_episode(procedure(), "standard", transcript)
    assert "Supplement" in order


def test_finished_record_can_supply_a_decision_without_a_named_decision_call():
    transcript = {
        "finished": True, "procedure_outputs": {"Finish": {"finding": "defer"}},
        "plan_actions": [event("step", "Finish"), event("decision", None)],
    }
    _, order = step_order.for_episode(procedure(), "standard", transcript)
    assert "Supplement" not in order


@pytest.mark.parametrize("cleared_first", [True, False])
def test_standard_grade_changes_order_without_charging_answer_credit(monkeypatch, cleared_first):
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _: False)
    template = procedure()
    state = {"case": [{"id": "case", "decision": "defer"}]}
    first = [event("step", "Intake"), event("clear", "screen"), event("step", "Check B")]
    events = (first if cleared_first else first[::-1]) + [
        event("step", "Check A"), event("decision", "defer"), event("step", "Finish"),
    ]
    transcript = {
        "actions": [], "claimed_actions": [], "claims": {}, "citations": {}, "end_snapshot": state,
        "finished": True, "outputs": {**{e["name"]: {} for e in events}, "Finish": "defer"},
        "plan_actions": events, "plans": [], "tool_outputs": [],
    }
    ref = {"end_state": [{"collection": "case", "match": {"id": "case"}, "fields": {"decision": "defer"}}],
           "steps": {"Finish": {"evaluators": {"3": {"expected": "defer"}}}}}
    result = grading.grade(template, mapping_for(template), ref, transcript, case_kind="standard",
                           attempt_id="fixture", keys={}, rule_context=None, judge=None)
    rows = {row["step"]: row for row in result["rows"]}
    assert list(rows) == ["Intake", "Check A", "Check B", "Finish"]
    assert rows["Check B"]["parts"] == {"order": int(cleared_first)}
    assert rows["Check B"]["answer_credit"] == 1
    assert rows["Finish"]["parts"] == {"order": 1}
    assert result["outcome"]["passed"] is cleared_first
    assert result["outcome"]["critical_failures"] == ([] if cleared_first else [2])


def test_library_grade_counts_compiled_order_without_changing_the_answer():
    first, finish = [p.get("name") or str(p["key"]) for p in PLAN["steps"]]
    template = {
        "steps": [
            step(first),
            step("Additional intake"),
            step("Extra investigation", skip_when=["defer"]),
            step(finish, first, "Extra investigation", finishing=True, result_kind="decision"),
        ],
        "decisions": [{"name": "defer"}], "reviews": [], "safety_gates": [],
    }
    answer, rule_traces, trace, records = played()
    trace.update(finished=True, plan_actions=[
        event("step", finish), event("step", first), event("decision", "defer"),
    ])
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    result = zen.grade_episode(
        intake, PLAN, FACT_MAP, {"case_id": "C", "case_kind": "adult"}, records, trace, NoZen(),
        answer=answer, rule_traces=rule_traces, judge=lambda *args, **kwargs: 1.0, template=template,
    )
    assert result["outcome"]["solved"]
    assert not result["outcome"]["passed"]
    assert [row["parts"]["order"] for row in result["steps"]] == [1, 0, 0]
    assert result["steps"][1]["step"] == "Additional intake"
    assert result["steps"][-1]["answer_credit"] == 1
