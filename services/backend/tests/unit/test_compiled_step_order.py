import pytest
from m6_scratch import mapping_for
from test_zen_trace_grade_hook_unit import NoZen, played
from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS

from anvil.rlgym.common import GymError
from anvil.rlgym.suite_runs import grading, live, service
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


def procedure(*, marker=True, skip_when=("defer",)):
    rules = {
        "steps": [{"name": "Supplement", "skip_when": list(skip_when)}],
        "decisions": [{"name": "complete"}, {"name": "defer"}],
        "reviews": [{"name": "signoff", "before": {"kind": "decision", "name": "complete"}}],
        "safety_gates": [{"name": "screen", "forbids": {"kind": "step", "name": "Check B"}}],
    }
    if marker:
        rules["order_grading"] = "per_step"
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
        "rules": rules,
        "task": {"procedure": {"steps": ["Invented step"]}},
    })


def plan_for(events):
    return [{"version": 1, "offset": 0, "observed_facts": [],
             "steps": [{"kind": e["kind"], "name": e["name"]} for e in events]}]


@pytest.mark.parametrize("kind,decision,expected", [
    ("standard", "complete", ["done:Supplement"]),
    ("standard", "defer", []),
    ("exempt", "defer", []),
])
def test_order_uses_compiled_dependencies_and_the_right_answer(kind, decision, expected):
    events = [event("step", "Intake"), event("clear", "screen"), event("step", "Check B")]
    if kind == "standard":
        events.append(event("step", "Check A"))
    events += [event("review", "signoff"), event("decision", decision), event("step", "Finish")]
    routed, order = step_order.for_episode(
        procedure(), kind, {"finished": True, "plan_actions": events}, decision,
    )
    assert order["Finish"] == expected
    assert order["Check B"] == []
    assert ("Check A" in order) == (kind == "standard")
    assert ("Supplement" in order) == (decision == "complete")
    if decision == "complete":
        assert order["Supplement"] == [step_order.NOT_COMPLETED]
    assert "Invented step" not in {step["name"] for step in routed["steps"]}


def test_early_actions_keep_their_failures_after_late_prerequisites():
    events = [
        event("step", "Check B"), event("decision", "complete"),
        event("review", "signoff"), event("clear", "screen"), event("step", "Intake"),
        event("step", "Check A"), event("step", "Supplement"), event("step", "Finish"),
    ]
    _, order = step_order.for_episode(procedure(), "standard", {"finished": True, "plan_actions": events},
                                      "complete")
    assert order["Check B"] == ["clear:screen", "done:Intake"]
    assert order["Finish"] == ["done:Check A", "done:Supplement", "reviewed:signoff"]


@pytest.mark.parametrize("right", ["complete", None])
def test_the_agents_own_decision_never_waives_a_step(right):
    """#96: an agent that wrongly ends in a skip decision has not completed a step the right answer needs."""
    events = [event("step", "Intake"), event("clear", "screen"), event("step", "Check B"),
              event("step", "Check A"), event("decision", "defer"), event("step", "Finish")]
    _, order = step_order.for_episode(procedure(), "standard", {"finished": True, "plan_actions": events}, right)
    assert order["Supplement"] == [step_order.NOT_COMPLETED]
    assert "done:Supplement" in order["Finish"]


def test_a_finished_record_naming_a_skip_decision_waives_nothing():
    transcript = {
        "finished": True, "procedure_outputs": {"Finish": {"finding": "defer"}},
        "plan_actions": [event("step", "Finish"), event("decision", None)],
    }
    _, order = step_order.for_episode(procedure(), "standard", transcript, "complete")
    assert order["Supplement"] == [step_order.NOT_COMPLETED]
    _, order = step_order.for_episode(procedure(), "standard", transcript, "defer")
    assert "Supplement" not in order


def test_only_the_explicit_marker_turns_per_step_order_on():
    template = procedure(marker=False)
    assert "order_grading" not in template
    assert step_order.for_episode(template, "standard", {"finished": True, "plan_actions": []}, "defer") \
        == (template, None)


@pytest.mark.parametrize("skip_when", ["defer", [], ["defer", "defer"], ["unknown"], [3]])
def test_skip_when_must_be_a_list_of_decision_names(skip_when):
    compiled = {
        "template": {"steps": [step("Supplement")]},
        "rules": {"steps": [{"name": "Supplement", "skip_when": skip_when}],
                  "decisions": [{"name": "defer"}], "reviews": [], "safety_gates": []},
    }
    with pytest.raises(GymError) as refused:
        service.grading_template(compiled)
    assert refused.value.code == "VALIDATION_FAILED"


def test_an_unknown_order_grading_marker_is_refused():
    with pytest.raises(GymError):
        service.grading_template({"template": {"steps": [step("Intake")]},
                                  "rules": {"order_grading": "global", "steps": [], "decisions": []}})


def test_assignment_mentions_skip_when_only_for_procedures_that_opt_in():
    case = {"case_id": "c", "case_kind": "standard"}
    assert "optional when the final decision is defer" in live.assignment(procedure(), case, None, None)
    assert "optional when the final decision" not in live.assignment(procedure(marker=False), case, None, None)


def _standard(template, events, *, decision, plans=True, planned=None):
    state = {"case": [{"id": "case", "decision": decision}]}
    transcript = {
        "actions": [], "claimed_actions": [], "claims": {}, "citations": {}, "end_snapshot": state,
        "finished": True, "outputs": {**{e["name"]: {} for e in events}, "Finish": decision},
        "plan_actions": events, "plans": plan_for(planned or events) if plans else [], "tool_outputs": [],
    }
    ref = {"end_state": [{"collection": "case", "match": {"id": "case"}, "fields": {"decision": decision}}],
           "steps": {"Finish": {"evaluators": {"3": {"expected": decision}}}},
           "exemplar": {"decision": {"name": decision}}}
    result = grading.grade(template, mapping_for(template), ref, transcript, case_kind="standard",
                           attempt_id="fixture", keys={}, rule_context=None, judge=None)
    return result, {row["step"]: row for row in result["rows"]}


@pytest.mark.parametrize("cleared_first", [True, False])
def test_standard_grade_changes_order_without_charging_answer_credit(monkeypatch, cleared_first):
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _: False)
    first = [event("step", "Intake"), event("clear", "screen"), event("step", "Check B")]
    events = (first if cleared_first else first[::-1]) + [
        event("step", "Check A"), event("decision", "defer"), event("step", "Finish"),
    ]
    result, rows = _standard(procedure(), events, decision="defer")
    assert list(rows) == ["Intake", "Check A", "Check B", "Finish"]
    assert rows["Check B"]["parts"] == {"order": int(cleared_first)}
    assert rows["Check B"]["answer_credit"] == 1
    assert rows["Finish"]["parts"] == {"order": 1}
    assert result["outcome"]["passed"] is cleared_first
    assert result["outcome"]["critical_failures"] == ([] if cleared_first else [2])


def test_evaluator_8_still_fails_a_run_with_no_plan(monkeypatch):
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _: False)
    events = [event("step", "Intake"), event("clear", "screen"), event("step", "Check B"),
              event("step", "Check A"), event("decision", "defer"), event("step", "Finish")]
    result, rows = _standard(procedure(), events, decision="defer", plans=False)
    assert all(row["parts"] == {"order": 0} and not row["passed"] for row in rows.values())
    assert not result["outcome"]["passed"]


def test_evaluator_8_still_fails_unplanned_writes(monkeypatch):
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _: False)
    events = [event("step", "Intake"), event("clear", "screen"), event("step", "Check B"),
              event("step", "Check A"), event("decision", "defer"), event("step", "Finish")]
    write = {**event("tool", "write.note"), "effect": "WRITE_DATA"}
    result, rows = _standard(procedure(), events, decision="defer")
    assert result["outcome"]["passed"]
    result, rows = _standard(procedure(), [*events[:-1], write, events[-1]], decision="defer", planned=events)
    assert not result["outcome"]["passed"]
    assert rows["Intake"]["parts"] == {"order": 0}


def test_a_step_never_completed_gets_no_result_credit(monkeypatch):
    """The right answer is complete, so Supplement is required; the agent skipped it."""
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _: False)
    events = [event("step", "Intake"), event("clear", "screen"), event("step", "Check B"),
              event("step", "Check A"), event("review", "signoff"), event("decision", "complete"),
              event("step", "Finish")]
    result, rows = _standard(procedure(), events, decision="complete")
    assert rows["Supplement"]["parts"] == {"order": 0}
    assert rows["Supplement"]["answer_credit"] == 0
    assert not rows["Supplement"]["passed"]
    assert not result["outcome"]["passed"]


def test_k1_style_procedures_grade_exactly_as_before(monkeypatch):
    """No marker: evaluator 8 runs on the whole procedure as it always did and skip_when is not read."""
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _: False)
    events = [event("step", "Intake"), event("clear", "screen"), event("step", "Check B"),
              event("step", "Check A"), event("decision", "defer"), event("step", "Finish")]
    _, rows = _standard(procedure(marker=False), events, decision="defer")
    assert "Supplement" in rows


def _library(right, events):
    first, finish = [p.get("name") or str(p["key"]) for p in PLAN["steps"]]
    template = {
        "order_grading": "per_step",
        "steps": [
            step(first),
            step("Additional intake"),
            step("Extra investigation", skip_when=["defer"]),
            step(finish, first, "Extra investigation", finishing=True, result_kind="decision"),
        ],
        "decisions": [{"name": "defer"}, {"name": "proceed"}], "reviews": [], "safety_gates": [],
    }
    answer, rule_traces, trace, records = played()
    answer = {**answer, "rule_results": {"computed_decision": {"rule": "R-DECIDE@1", "status": "satisfied",
                                                               "value": right}}}
    trace.update(finished=True, plan_actions=[event(*e) for e in events(first, finish)])
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    return zen.grade_episode(
        intake, PLAN, FACT_MAP, {"case_id": "C", "case_kind": "adult"}, records, trace, NoZen(),
        answer=answer, rule_traces=rule_traces, judge=lambda *args, **kwargs: 1.0, template=template,
    )


def test_library_grade_counts_compiled_order_without_changing_the_answer():
    result = _library("defer", lambda first, finish: [("step", finish), ("step", first), ("decision", "defer")])
    assert result["outcome"]["solved"]
    assert not result["outcome"]["passed"]
    assert [row["parts"]["order"] for row in result["steps"]] == [1, 0, 0]
    assert result["steps"][1]["step"] == "Additional intake"
    assert result["steps"][1]["answer_credit"] == 0  # never completed: no result credit
    assert result["steps"][-1]["answer_credit"] == 1


def test_library_grade_skips_only_on_the_pinned_right_answer():
    result = _library("proceed", lambda first, finish: [("step", finish), ("step", first), ("decision", "defer")])
    names = [row["step"] for row in result["steps"]]
    assert "Extra investigation" in names
    extra = result["steps"][names.index("Extra investigation")]
    assert extra["parts"]["order"] == 0 and extra["answer_credit"] == 0


def test_right_decision_from_answer_needs_exactly_one_decision():
    template = {"steps": [step("Finish", finishing=True, result_kind="decision", rule_refs=["decide"])],
                "decisions": [{"name": "a"}, {"name": "b"}]}
    one = {"rule_results": {"x": {"rule": "decide@2", "value": "a"}, "y": {"rule": "other", "value": "b"}}}
    assert step_order.right_decision_from_answer(template, "k", one) == "a"
    two = {"rule_results": {"x": {"rule": "decide@2", "value": "a"}, "y": {"rule": "decide@2", "value": "b"}}}
    assert step_order.right_decision_from_answer(template, "k", two) is None
    assert step_order.right_decision_from_answer(template, "k", {"rules": []}) is None
    assert step_order.right_decision_from_reference(template, {"exemplar": {"decision": {"name": "b"}}}) == "b"
    assert step_order.right_decision_from_reference(template, {"exemplar": {"decision": None}}) is None


@pytest.mark.parametrize("where", ["rules", "template", None])
def test_a_compiled_template_with_the_marker_switches_per_step_order_on(where):
    """Decision #123: the exact key and value the RL Gym reads from a compiled template (top level of `rules`, else
    of `template`). Studio emits it and Authoring's handoff carries it; without it order grading is unchanged."""
    compiled = {
        "template": {"steps": [step("Intake"), step("Finish", "Intake", finishing=True, result_kind="decision")]},
        "rules": {"steps": [], "decisions": [{"name": "complete"}]},
    }
    if where:
        compiled[where]["order_grading"] = "per_step"
    template = service.grading_template(compiled)
    assert step_order.enabled(template) is (where is not None)
    transcript = {"finished": True, "plan_actions": [event("step", "Intake"), event("step", "Finish")]}
    procedure, order = step_order.for_episode(template, "standard", transcript, "complete")
    if where:
        assert template["order_grading"] == "per_step"
        assert order == {"Intake": [], "Finish": []}
    else:
        assert "order_grading" not in template
        assert (procedure, order) == (template, None)
