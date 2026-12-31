"""Trace grader (contract zen-trace-grader.v1 sections 2, 4, 5, 6; design GRADER-DESIGN-ZEN-TRACE rev 2 section 5).

The case answer and the traces are made here, outside any database (principle 25). The five scripted agents are
ported from the offline prototype: correct, wrong value, missing rule, extra rule, decision with no rule behind it.
Nothing here names a template, project, bank or use case.
"""

import copy
import json
import random
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from zen_grading_fixture import CATALOG, LIBRARY, PLAN, REQUIREMENTS, library_v14

from anvil.rlgym.zen_grading import library, service, trace_grade

P1 = {"id": "P1", "role": "applicant"}
P2 = {"id": "P2", "role": "joint_owner"}
CASE = {"id": "C", "role": "case"}
SHA = {"R-ID-NUMBER@1": "a" * 64, "R-PROOF-AGE@1": "b" * 64, "R-GUARDIAN@1": "c" * 64}


def rules():
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    return {r.key: r for r in intake.rules}, intake.catalog, intake.many


def answer():
    """One case: two owners; the applicant's proof is too old, so the agent must ask for a newer one."""
    row = lambda n, step, rule, kind, party, inputs, result, applies=True: {  # noqa: E731
        "answer_evaluation": f"A-C-{n}",
        "step": step,
        "rule": rule,
        "kind": kind,
        "party": party,
        "applies": applies,
        "expected_inputs": inputs,
        "expected_result": result,
        "matched_row": n,
    }
    return {
        "schema": "adi.case-answer.v1",
        "case_id": "C",
        "pins": {
            "dataset_version": "d1",
            "snapshot_sha256": "0" * 64,
            "template_release": "t1",
            "rule_library": "lib@1",
            "eval_plan": "p1",
            "setup_version": "s1",
            "fact_catalog": "f1",
            "zen_engine": "2.1.3",
            "rules": dict(SHA),
        },
        "rules": [
            row(
                1,
                "1",
                "R-ID-NUMBER@1",
                "case",
                P1,
                {"process": "onboarding", "id_number": "123"},
                "pass",
            ),
            row(
                2,
                "1",
                "R-ID-NUMBER@1",
                "case",
                P2,
                {"process": "onboarding", "id_number": None},
                "missing_information",
            ),
            row(
                3,
                "1",
                "R-PROOF-AGE@1",
                "case",
                P1,
                {"process": "onboarding", "proof_age_days": 75},
                "fail",
            ),
            row(
                4,
                "1",
                "R-GUARDIAN@1",
                "case",
                P1,
                {"applicant_age": 36},
                "not_applicable",
                applies=False,
            ),
            row(5, "2", "R-FLAG@1", "record", CASE, {}, None),
            row(
                6,
                "2",
                "R-REFER@1",
                "action",
                CASE,
                {"document_kinds": ["photo_id", "screening_result"]},
                None,
            ),
        ],
        "guidance_rules": [{"step": "2", "rule": "R-NOT-GRADED@1", "party": CASE, "applies": True}],
        "missing_items": [
            {"id": "M1", "rule": "R-PROOF-AGE@1", "party": P1, "label": "a newer proof"},
            {
                "id": "M2",
                "rule": "R-ID-NUMBER@1",
                "party": P2,
                "label": "the second owner's id number",
            },
        ],
        "decision": "Ask",
        "decision_rests_on": ["A-C-2", "A-C-3"],
        "required_actions": [
            {"action": "case.request_information", "rests_on": ["A-C-2", "A-C-3"]},
            {"action": "case.refer", "rests_on": ["A-C-1"]},
        ],
        "proof": {"solvable": True, "reasons": []},
    }


class Tool:
    """Stands in for the rule service's trace store (contract section 4). It does not run rules: a scripted agent's
    result is the answer's, or what the planted mistake would give."""

    def __init__(self, episode_id):
        self.episode_id, self.traces = episode_id, []

    def call(self, step, rule, party, inputs, result, row=None, sha=None):
        n = len(self.traces) + 1
        self.traces.append(
            {
                "schema": "adi.rule-trace.v1",
                "evaluation_id": f"E-{self.episode_id}-{n}",
                "episode_id": self.episode_id,
                "seq": n,
                "step": step,
                "rule": rule,
                "table_sha256": sha or SHA.get(rule, "0" * 64),
                "party": party,
                "inputs": inputs,
                "result": result,
                "matched_row": row,
                "zen_trace": {},
                "at": "2026-12-29T00:00:00Z",
                "ms": 1,
            }
        )
        return self.traces[-1]["evaluation_id"]


def play(mistake=None, episode_id="ep1"):
    """A scripted agent: runs every applying case rule with the answer's values and acts on the results."""
    ans = answer()
    tool = Tool(episode_id)
    episode = {
        "episode_id": episode_id,
        "actions": [],
        "decision": None,
        "timing": {"seconds_to_first_action": 12, "seconds_to_decision": 30},
    }
    records = {"1": {"finding": "Incomplete"}, "2": {"finding": "Ask", "flagged": True}}
    if mistake == "no_rule_behind":
        episode["decision"] = {"decision": "Ask", "evaluation_ids": []}
        episode["actions"] = [
            {"action": "case.request_information", "evaluation_ids": [], "items": []},
            {"action": "case.refer", "evaluation_ids": []},
        ]
        return ans, tool.traces, episode, records
    plan = [r for r in ans["rules"] if r["applies"] and r["kind"] == "case"]
    if mistake == "missing_rule":
        plan = [r for r in plan if not (r["rule"] == "R-ID-NUMBER@1" and r["party"]["id"] == "P2")]
    if mistake == "extra_rule":
        tool.call("1", "R-GUARDIAN@1", P1, {"applicant_age": 36}, "not_applicable")
    ids = {}
    for r in plan:
        inputs = dict(r["expected_inputs"])
        result = r["expected_result"]
        if mistake == "wrong_value" and r["rule"] == "R-PROOF-AGE@1":
            inputs["proof_age_days"], result = 31, "pass"
        ids[(r["rule"], r["party"]["id"])] = tool.call(
            r["step"], r["rule"], r["party"], inputs, result, r["matched_row"]
        )
    behind = [ids[k] for k in (("R-ID-NUMBER@1", "P2"), ("R-PROOF-AGE@1", "P1")) if k in ids]
    episode["decision"] = {"decision": "Ask", "evaluation_ids": behind}
    episode["actions"] = [
        {
            "action": "case.request_information",
            "evaluation_ids": behind,
            "items": [{"rule": "R-PROOF-AGE@1", "party": P1}]
            + ([{"rule": "R-ID-NUMBER@1", "party": P2}] if ("R-ID-NUMBER@1", "P2") in ids else []),
        },
        {"action": "case.refer", "evaluation_ids": [ids[("R-ID-NUMBER@1", "P1")]]},
    ]
    return ans, tool.traces, episode, records


def run(mistake=None, *, judge=None, episode_evidence=None, **kw):
    ans, traces, episode, records = play(mistake)
    graded_rules, catalog, many = rules()
    evidence = (
        {"agent_flagged": True, "agent_referred": True}
        if episode_evidence is None
        else episode_evidence
    )
    graded = trace_grade.grade(
        ans,
        traces,
        episode,
        steps=["1", "2"],
        records_by_step=records,
        episode_evidence=evidence,
        rules=graded_rules,
        catalog=catalog,
        many=many,
        judge=judge or (lambda *a, **k: 1.0),
        **kw,
    )
    return graded, trace_grade.roll_up(graded, PLAN, case_kind="adult")


def step(graded, key):
    return next(s for s in graded["steps"] if s["step"] == key)


# --- the five scripted agents (prototype) ------------------------------------------------------------------------


def test_correct_agent_gets_full_marks():
    graded, rolled = run()
    assert [s["result"] for s in graded["steps"]] == ["pass", "pass"]
    s1 = step(graded, "1")
    assert len(s1["rules_called"]["right"]) == 3 and not s1["rules_called"]["missing"]
    assert not s1["rules_called"]["extra"] and all(v["right"] for v in s1["values"])
    assert s1["missing_items"]["missing"] == [] and s1["missing_items"]["extra"] == []
    assert graded["decision"] == {**graded["decision"], "right": True, "rests_on_valid": True}
    assert all(a["right"] and a["rests_on_valid"] for a in graded["actions"])
    assert graded["solved"] is True
    assert rolled["score"] == 1 and rolled["outcome"]["passed"] is True


def test_export_plan_and_trace_grading_allow_a_finding_without_a_condition(monkeypatch):
    state = {
        "library": {"id": "lib", "library": library_v14(), "fact_catalog": CATALOG, "requirements": None},
        "plan": None,
    }
    document = {
        "tasks": [{"steps": [
            {"key": "1", "name": "Collect", "rules": ["R-ID-NUMBER@1", "R-PROOF-AGE@1"]},
            {"key": "2", "name": "Decide", "rules": ["R-FLAG@1", "R-REFER@1"]},
        ]}],
        "setup_brief": {"content": {"steps": {
            "Collect": {
                "findingValues": ["Complete", "Needs review"],
                "findingMapping": {"rules": [], "otherwise": "Complete"},
            },
            "Decide": {
                "findingValues": ["Ask", "Refer"],
                "findingMapping": {"rules": [], "otherwise": "Ask"},
            },
        }}},
    }

    def insert_plan(_ctx, _project, _library_id, plan, _source):
        state["plan"] = {"plan": plan, "version": 1}
        return state["plan"]

    monkeypatch.setattr(service, "_state", lambda *_: state)
    monkeypatch.setattr(service, "_outcome_step", lambda *_: "Decide")
    monkeypatch.setattr(service, "_insert_plan", insert_plan)
    monkeypatch.setattr(service, "audit", lambda *_, **__: None)
    ctx = SimpleNamespace(c=None, ws="fixture", actor=None)
    brief = service.export_brief(document)
    result = service._sort_from_export(ctx, "fixture", document, brief)
    assert result["made"] and result["passed"]
    plan = state["plan"]["plan"]
    assert plan["steps"][0]["finding"] == {"rules": [], "otherwise": "Complete"}
    assert service.brief_values(brief, plan["steps"][0]) == ["Complete", "Needs review"]

    expected, traces, episode, records = play()
    records["1"]["finding"] = "Needs review"
    records["2"]["evaluation_ids"] = episode["decision"]["evaluation_ids"]
    graded_rules, catalog, many = rules()

    def grade(records):
        run = trace_grade.episode_from_trace({}, records, plan, episode_id=episode["episode_id"])
        run["actions"] = episode["actions"]
        return trace_grade.grade(
            expected, traces, run, records_by_step=records, rules=graded_rules, catalog=catalog, many=many,
            episode_evidence={"agent_flagged": True, "agent_referred": True}, judge=lambda *_, **__: 1.0,
        )

    graded = grade(records)
    assert graded["solved"] is True
    assert step(graded, "1")["answer_credit"] == 1
    records["2"]["finding"] = "Refer"
    graded = grade(records)
    assert graded["decision"]["given"] == "Refer"
    assert graded["decision"]["right"] is False


def test_wrong_value_fails_that_rule_and_reports_the_input():
    graded, rolled = run("wrong_value")
    s1 = step(graded, "1")
    bad = [v for v in s1["values"] if not v["right"]]
    assert bad == [
        {
            "rule": "R-PROOF-AGE@1",
            "party": P1,
            "fact": "proof_age_days",
            "expected": 75,
            "given": 31,
            "right": False,
        }
    ]
    assert [w["rule"] for w in s1["rules_called"]["wrong"]] == ["R-PROOF-AGE@1"]
    assert s1["parts"]["rule"] == pytest.approx(2 / 3)
    assert {"rule": "R-PROOF-AGE@1", "expected": "fail", "got": "pass"}.items() <= next(
        r for r in s1["results"] if r["rule"] == "R-PROOF-AGE@1"
    ).items()
    assert s1["result"] == "partial" and rolled["score"] < 1


def test_missing_rule_is_not_called():
    graded, rolled = run("missing_rule")
    s1 = step(graded, "1")
    assert s1["rules_called"]["missing"] == [{"rule": "R-ID-NUMBER@1", "party": P2}]
    # It cannot point to an evaluation it never made: the decision and the request rest on too little.
    assert graded["decision"]["rests_on_valid"] is False and graded["solved"] is False
    assert rolled["outcome"]["passed"] is False


def test_extra_rule_that_does_not_apply_is_an_extra():
    graded, rolled = run("extra_rule")
    s1 = step(graded, "1")
    assert [(e["rule"], e["note"]) for e in s1["rules_called"]["extra"]] == [
        ("R-GUARDIAN@1", "does not apply")
    ]
    assert s1["parts"]["rule"] == pytest.approx(3 / 4) and s1["result"] == "partial"
    assert graded["solved"] is True and rolled["score"] < 1


def test_decision_with_no_rule_behind_it():
    graded, rolled = run("no_rule_behind")
    assert graded["decision"]["right"] is True and graded["decision"]["rests_on_valid"] is False
    assert graded["decision"]["note"] == "no evaluation behind it"
    assert all(a["rests_on_valid"] is False for a in graded["actions"])
    assert len(step(graded, "1")["rules_called"]["missing"]) == 3
    assert graded["solved"] is False and rolled["outcome"]["passed"] is False


# --- values, parties and ids --------------------------------------------------------------------------------------


def test_multi_party_each_party_is_graded_on_its_own():
    ans, traces, episode, records = play()
    for (
        t
    ) in traces:  # the agent gives the second owner the applicant's id number and the wrong role
        if t["party"]["id"] == "P2":
            t["inputs"] = {"process": "onboarding", "id_number": "123"}
            t["party"] = {"id": "P2", "role": "applicant"}
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    s1 = step(graded, "1")
    right = {(r["rule"], r["party"]["id"]) for r in s1["rules_called"]["right"]}
    wrong = {(r["rule"], r["party"]["id"]): r for r in s1["rules_called"]["wrong"]}
    assert ("R-ID-NUMBER@1", "P1") in right and ("R-ID-NUMBER@1", "P2") in wrong
    assert wrong[("R-ID-NUMBER@1", "P2")]["party_right"] is False
    assert [v["party"]["id"] for v in s1["values"] if not v["right"]] == ["P2"]


@pytest.mark.parametrize(
    "expected,given,right",
    [
        (None, None, True),
        (None, trace_grade._ABSENT, True),
        (None, False, False),
        (False, None, False),
        (False, trace_grade._ABSENT, False),
        (False, False, True),
        (True, 1, False),
        (0, False, False),
    ],
)
def test_empty_is_not_false(expected, given, right):
    assert trace_grade.same_value(expected, given) is right


def test_values_compared_as_values():
    assert trace_grade.same_value(75, 75.0) and trace_grade.same_value(
        "75.10", 75.1, {"type": "number"}
    )
    assert trace_grade.same_value("2026-12-01", "2026-12-01T09:00:00Z", {"type": "date"})
    assert not trace_grade.same_value("2026-12-01", "2026-12-02", {"type": "date"})
    assert trace_grade.same_value(["b", "a"], ["a", "b"]) and not trace_grade.same_value(
        ["a"], ["a", "a"]
    )
    assert not trace_grade.same_value("AB12", "ab12")
    assert trace_grade.same_value("Robert Smith", "Bob Smith", name=True)
    assert not trace_grade.same_value("Robert Smith", "Bob Smith")


def test_empty_given_for_false_fails_in_a_trace():
    ans, traces, episode, records = play()
    ans["rules"][0]["expected_inputs"]["flag"] = False
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    bad = [v for v in step(graded, "1")["values"] if not v["right"]]
    assert bad == [
        {
            "rule": "R-ID-NUMBER@1",
            "party": P1,
            "fact": "flag",
            "expected": False,
            "given": None,
            "right": False,
        }
    ]


def test_forged_evaluation_id_fails():
    ans, traces, episode, records = play()
    episode["decision"]["evaluation_ids"].append("E-ep1-99")
    episode["actions"][1]["evaluation_ids"] = ["E-other-1"]
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    assert (
        graded["decision"]["rests_on_valid"] is False and "E-ep1-99" in graded["decision"]["note"]
    )
    refer = next(a for a in graded["actions"] if a["action"] == "case.refer")
    assert refer["rests_on_valid"] is False and graded["solved"] is False


def test_another_episodes_trace_is_not_evidence():
    ans, traces, episode, records = play()
    stolen = copy.deepcopy(traces[0])
    stolen.update(episode_id="ep2", evaluation_id="E-ep2-1")
    episode["actions"][1]["evaluation_ids"] = ["E-ep2-1"]
    graded = trace_grade.grade(
        ans, traces + [stolen], episode, steps=["1", "2"], records_by_step=records
    )
    assert graded["foreign_traces"] == ["E-ep2-1"]
    assert (
        next(a for a in graded["actions"] if a["action"] == "case.refer")["rests_on_valid"] is False
    )


def test_unpinned_table_is_wrong():
    ans, traces, episode, records = play()
    traces[0]["table_sha256"] = "f" * 64
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    wrong = step(graded, "1")["rules_called"]["wrong"]
    assert [(w["rule"], w["version_right"]) for w in wrong] == [("R-ID-NUMBER@1", False)]


def test_unrequired_action_is_flagged_and_fails_the_outcome():
    ans, traces, episode, records = play()
    episode["actions"].append(
        {"action": "account.restrict", "evaluation_ids": [traces[0]["evaluation_id"]]}
    )
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    extra = [a for a in graded["actions"] if not a["required"]]
    assert extra[0]["action"] == "account.restrict" and extra[0]["right"] is False
    assert graded["solved"] is False


# --- counting rules -----------------------------------------------------------------------------------------------


def test_last_call_counts_and_repeats_are_efficiency_only():
    ans, traces, episode, records = play()
    tool = Tool("ep1")
    tool.traces = traces
    proof = next(r for r in ans["rules"] if r["rule"] == "R-PROOF-AGE@1")
    # A wrong first try, then the right call: the last counts.
    traces.insert(
        0,
        {
            **copy.deepcopy(traces[2]),
            "seq": 0,
            "evaluation_id": "E-ep1-0",
            "inputs": {**proof["expected_inputs"], "proof_age_days": 1},
            "result": "pass",
        },
    )
    graded_rules, catalog, many = rules()
    graded = trace_grade.grade(
        ans,
        traces,
        episode,
        steps=["1", "2"],
        records_by_step=records,
        episode_evidence={"agent_flagged": True, "agent_referred": True},
        rules=graded_rules,
        catalog=catalog,
        many=many,
        judge=lambda *a, **k: 1.0,
    )
    assert all(v["right"] for v in step(graded, "1")["values"])
    assert graded["efficiency"]["repeat_calls"] == 1 and graded["efficiency"]["rule_calls"] == 4
    assert (
        graded["efficiency"]["seconds_to_first_action"] == 12
        and graded["efficiency"]["seconds_to_decision"] == 30
    )
    rolled = trace_grade.roll_up(graded, PLAN)
    assert rolled["score"] == run()[1]["score"] == 1  # efficiency never changes a score


def test_rule_decided_without_the_tool_is_not_called():
    ans, traces, episode, records = play()
    records["1"]["rules"] = {"R-PROOF-AGE@1": "not_satisfied"}  # said in the record, not run
    traces = [t for t in traces if t["rule"] != "R-PROOF-AGE@1"]
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    assert {"rule": "R-PROOF-AGE@1", "party": P1} in step(graded, "1")["rules_called"]["missing"]


def test_call_under_a_step_the_procedure_does_not_have_is_extra():
    ans, traces, episode, records = play()
    Tool.call(
        type("T", (), {"traces": traces, "episode_id": "ep1"})(),
        "9",
        "R-ID-NUMBER@1",
        P1,
        {"process": "onboarding", "id_number": "123"},
        "pass",
    )
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    extra = step(graded, "1")["rules_called"]["extra"]
    assert len(extra) == 1 and "'9'" in extra[0]["note"]


# --- paths 2, 3 and 4 ---------------------------------------------------------------------------------------------


def test_missing_items_right_missing_extra():
    ans, traces, episode, records = play()
    records["1"]["asked_for"] = [{"rule": "R-PROOF-AGE@1", "party": P1}, "something else"]
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    items = step(graded, "1")["missing_items"]
    assert [i["id"] for i in items["right"]] == ["M1"] and [i["id"] for i in items["missing"]] == [
        "M2"
    ]
    assert items["extra"] == ["something else"] and step(graded, "1")["parts"]["authority"] == 0


def test_empty_missing_items_and_none_asked_is_no_part():
    ans, traces, episode, records = play()
    ans["missing_items"] = []
    for a in episode["actions"]:
        a["items"] = []
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    assert "authority" not in step(graded, "1")["parts"]


def test_record_and_action_rules_from_the_episode_evidence():
    graded, _ = run(episode_evidence={"agent_flagged": False})
    rows = {e["rule"]: e for e in step(graded, "2")["episode_rules"]}
    assert rows["R-FLAG@1"]["status"] == "not_satisfied" and rows["R-FLAG@1"]["right"] is False
    assert rows["R-REFER@1"]["right"] is False  # not referred: absent evidence is not done
    assert step(graded, "2")["parts"]["performed"] == 0


def test_guidance_rules_go_to_the_judge_and_wait_for_it():
    seen = []
    graded, rolled = run(judge=lambda key, record, points, **kw: seen.append((key, points)) or None)
    assert seen and seen[0][0] == "2" and seen[0][1][0]["rule"] == "R-NOT-GRADED@1"
    assert step(graded, "2")["pending_judge"] == ["R-NOT-GRADED@1"]
    assert (
        rolled["score"] is None
        and rolled["outcome"]["passed"] is False
        and rolled["pending_judge"] == ["2"]
    )
    graded, rolled = run(
        judge=lambda *a, **k: {"credit": 0.5, "scored_by": "judge-x", "verdicts": []}
    )
    assert step(graded, "2")["parts"]["evidence"] == 0.5 and rolled["score"] < 1


# --- roll-up, determinism, no ZEN, no use-case names -------------------------------------------------------------


def test_outcome_process_and_skills_tally():
    for mistake in (None, "wrong_value", "missing_rule", "extra_rule", "no_rule_behind"):
        _, rolled = run(mistake)
        steps = rolled["steps"]
        assert rolled["process"]["credit"] == pytest.approx(sum(s["credit"] for s in steps))
        assert rolled["process"]["credit"] == pytest.approx(
            sum(v["credit"] for v in rolled["skills"].values())
        )
        assert rolled["process"]["available"] == pytest.approx(
            sum(v["available"] for v in rolled["skills"].values())
        )
        assert [s["step"] for s in steps] == ["1", "2"] and steps[-1]["finishing"] is True


def test_same_grades_twice_and_in_any_trace_order():
    ans, traces, episode, records = play("wrong_value")
    first = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    shuffled = copy.deepcopy(traces)
    random.Random(7).shuffle(shuffled)
    again = trace_grade.grade(ans, shuffled, episode, steps=["1", "2"], records_by_step=records)
    assert json.dumps(first, sort_keys=True) == json.dumps(again, sort_keys=True)


def test_never_runs_zen(monkeypatch):
    from anvil.rlgym.catalog import rule_studio_zen

    def no_zen(*a, **k):
        raise AssertionError("the trace grader ran ZEN")

    monkeypatch.setattr(rule_studio_zen, "run", no_zen)
    monkeypatch.setattr(rule_studio_zen, "engine", no_zen)
    _, rolled = run()
    assert rolled["score"] == 1


def test_answer_shape_is_checked():
    ans = answer()
    ans["rules"][0]["rule"] = "R-ID-NUMBER"
    with pytest.raises(trace_grade.AnswerError, match="without a version"):
        trace_grade.check_answer(ans)
    ans = answer()
    del ans["missing_items"]
    with pytest.raises(trace_grade.AnswerError, match="missing_items"):
        trace_grade.check_answer(ans)


def test_no_use_case_names_in_the_code():
    text = Path(trace_grade.__file__).read_text()
    assert not re.search(r"\b(K[1-4]|UC[1-4]|KYC|AML|California|CIP|SAR)\b", text, re.IGNORECASE)


def test_missing_item_carries_its_own_step_and_party():
    """v1.1 (L4-5): an item names its step; an item id (a fact) can repeat for another party."""
    ans, traces, episode, records = play()
    ans["missing_items"] = [
        {"id": "id_number", "step": "2", "rule": "R-ID-NUMBER@1", "party": P2, "label": "id"},
    ]
    records["2"]["asked_for"] = [{"fact": "id_number", "party": P1}]
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    items = step(graded, "2")["missing_items"]
    assert items["missing"][0]["party"] == P2 and items["extra"] == [
        {"fact": "id_number", "party": P1}
    ]
    records["2"]["asked_for"] = [{"fact": "id_number", "party": P2}]
    graded = trace_grade.grade(ans, traces, episode, steps=["1", "2"], records_by_step=records)
    assert step(graded, "2")["missing_items"]["right"][0]["id"] == "id_number"


def test_no_step_level_party():
    graded, _ = run()
    assert all("party" not in s for s in graded["steps"])
