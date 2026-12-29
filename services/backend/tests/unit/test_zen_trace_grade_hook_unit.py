"""The grade_episode hook: with a pinned case answer, an episode is graded from its rule traces, with ZEN unavailable.

Data is made here, outside any database (principle 25). Nothing here names a template, project, bank or use case.
"""

import pytest
from test_zen_trace_grade_unit import play
from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS

from anvil.rlgym.zen_grading import library, service, trace_grade


class NoZen:
    """A ZEN runner that is not there: any table or expression run fails the test."""

    calls = 0

    def __call__(self, *a, **k):
        NoZen.calls += 1
        raise AssertionError("the trace grader ran a rule table")

    def expressions(self, *a, **k):
        NoZen.calls += 1
        raise AssertionError("the trace grader ran ZEN expressions")


def played(mistake=None):
    ans, traces, episode, records = play(mistake)
    trace = {
        "episode_id": episode["episode_id"],
        "timing": episode["timing"],
        "actions": [
            {
                "operation_id": a["action"],
                "arguments": {"evaluation_ids": a["evaluation_ids"], "items": a.get("items")},
            }
            for a in episode["actions"]
        ],
    }
    records["2"]["evaluation_ids"] = episode["decision"]["evaluation_ids"]
    return ans, traces, trace, records


def grade(mistake=None, judge=lambda *a, **k: 1.0):
    ans, traces, trace, records = played(mistake)
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    case = {"case_id": "C", "case_kind": "adult", "records": {}}
    return service.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        case,
        records,
        trace,
        NoZen(),
        judge=judge,
        answer=ans,
        rule_traces=traces,
    )


def test_hook_grades_from_traces_without_zen():
    NoZen.calls = 0
    rolled = grade()
    assert NoZen.calls == 0
    assert rolled["graded_by"] == trace_grade.SCHEMA
    assert rolled["score"] == 1 and rolled["outcome"]["passed"] is True
    assert [s["step"] for s in rolled["steps"]] == ["1", "2"]
    # Path 3 read the episode's own evidence: the step record's flag and the applied referral.
    rows = {e["rule"]: e for e in rolled["steps"][1]["trace_grade"]["episode_rules"]}
    assert rows["R-FLAG@1"]["right"] is True and rows["R-REFER@1"]["right"] is True


@pytest.mark.parametrize("mistake", ["wrong_value", "missing_rule", "extra_rule", "no_rule_behind"])
def test_hook_marks_each_planted_mistake(mistake):
    rolled = grade(mistake)
    assert rolled["score"] < 1


def test_hook_unapplied_referral_is_not_done():
    ans, traces, trace, records = played()
    for call in trace["actions"]:
        if call["operation_id"] == "case.refer":
            call["applied"] = False
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    rolled = service.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        {"case_id": "C", "case_kind": "adult", "records": {}},
        records,
        trace,
        NoZen(),
        judge=lambda *a, **k: 1.0,
        answer=ans,
        rule_traces=traces,
    )
    rows = {e["rule"]: e for e in rolled["steps"][1]["trace_grade"]["episode_rules"]}
    assert rows["R-REFER@1"]["right"] is False
    assert rolled["outcome"]["passed"] is False  # a required action not taken: not solved


@pytest.mark.parametrize(
    ("tool", "citation", "right", "valid"),
    [
        ("case.refer", "correct", True, True),
        ("case.route", "correct", True, True),
        ("case.other", "correct", False, False),
        ("case.route", "wrong-rule", True, False),
        ("case.route", "forged", True, False),
        ("case.route", "wrong-value", True, False),
    ],
)
def test_mapped_write_requires_a_listed_tool_and_valid_rule_evaluations(tool, citation, right, valid):
    ans, traces, trace, records = played()
    mapping = [
        {"trigger": "decision", "value": "Ask", "tools": ["case.request_information"],
         "supports": ["R-PROOF-AGE@1"]},
        {"trigger": "rule", "value": "R-REFER@1", "tools": ["case.refer", "case.route"],
         "supports": ["R-ID-NUMBER@1"]},
    ]
    ans["required_actions"] = [
        {"action": "case.request_information", "rests_on": ["A-C-3"]},
        {"action": "case.refer", "rests_on": ["A-C-1", "A-C-2"]},
    ]
    ids = {row["party"]["id"]: row["evaluation_id"] for row in traces if row["rule"] == "R-ID-NUMBER@1"}
    cited = [ids["P1"], ids["P2"]]
    if citation == "wrong-rule":
        cited = [next(row["evaluation_id"] for row in traces if row["rule"] == "R-PROOF-AGE@1")]
    elif citation == "forged":
        cited[0] = "E-made-up"
    elif citation == "wrong-value":
        next(row for row in traces if row["evaluation_id"] == cited[0])["inputs"]["id_number"] = "wrong"
    trace["actions"][1] = {"operation_id": tool, "arguments": {"evaluation_ids": cited}}
    rolled = service.grade_episode(
        library.read(LIBRARY, CATALOG, REQUIREMENTS),
        {**PLAN, "action_mapping": mapping},
        FACT_MAP,
        {"case_id": "C", "case_kind": "adult", "records": {}},
        records,
        trace,
        NoZen(),
        judge=lambda *a, **k: 1.0,
        answer=ans,
        rule_traces=traces,
    )
    action = rolled["trace_grade"]["actions"][1]
    assert action["right"] is right and action["rests_on_valid"] is valid
    assert rolled["outcome"]["passed"] is valid
    if valid:
        assert action["action"] == tool and rolled["score"] == 1


# --- the answer read through lane 3's answers.load ------------------------------------------------------------


class Rows:
    """A connection that serves one saved answer row and counts reads (no database)."""

    def __init__(self, answer, sha256=None):
        from anvil.rlgym.plugins.contract import jcs_sha256

        self.row = {"answer": answer, "sha256": sha256 or jcs_sha256(answer)}
        self.reads = 0

    def execute(self, query, params):
        from types import SimpleNamespace

        assert "catalog.zen_case_answers" in query
        self.reads += 1
        return SimpleNamespace(fetchone=lambda: self.row)


def ctx_for(connection):
    from types import SimpleNamespace

    return SimpleNamespace(c=connection, ws="workspace")


def test_pinned_answer_is_read_through_answers_load():
    ans, traces, _, _ = played()
    connection = Rows(ans)
    run = {"project_id": "project"}
    pin = {"check_receipt": "receipt"}
    got = service.pinned_answer(
        ctx_for(connection), run, pin, {"case_id": "C"}, {"rule_traces": traces}
    )
    assert got == (ans, traces) and connection.reads == 1


def test_pinned_answer_with_a_wrong_digest_is_refused():
    ans, traces, _, _ = played()
    with pytest.raises(Exception, match="failed verification"):
        service.pinned_answer(
            ctx_for(Rows(ans, "0" * 64)),
            {"project_id": "p"},
            {"check_receipt": "r"},
            {"case_id": "C"},
            {"rule_traces": traces},
        )


def test_episode_without_traces_is_graded_as_before():
    connection = Rows({})
    got = service.pinned_answer(
        ctx_for(connection), {"project_id": "p"}, {"check_receipt": "r"}, {"case_id": "C"}, {}
    )
    assert got == (None, None) and connection.reads == 0


def test_answer_made_by_lane_3_grades_a_correct_agent_in_full(monkeypatch):
    """Stage A (lane 3) makes the answer with ZEN; the trace grader then grades with ZEN switched off."""
    zen = pytest.importorskip("zen")
    import copy

    from zen_grading_fixture import case as make_case

    from anvil.rlgym.catalog import rule_studio_zen
    from anvil.rlgym.zen_grading import answers

    engine = zen.ZenEngine()

    def run(jdm, inputs):
        decision = engine.create_decision(jdm)
        out = []
        for row in inputs:
            reply = decision.evaluate(row, {"trace": True})
            trace = [
                {"id": n["id"], "row": n["traceData"]["index"] + 1}
                for n in reply["trace"].values()
                if isinstance(n.get("traceData"), dict) and "index" in n["traceData"]
            ]
            out.append({"result": reply["result"], "trace": trace})
        return out

    source = copy.deepcopy(LIBRARY)
    source["rules"][0]["subject"] = "party"
    intake = library.read(source, CATALOG, REQUIREMENTS)
    fmap = {
        **FACT_MAP,
        "party_collection": "people",
        "facts": {**FACT_MAP["facts"], "guardian_present": {"from": "setup", "value": False}},
    }
    sample = make_case("example", screening=True)
    sample["records"]["people"] = [
        {"party_id": "p1", "role": "applicant", "born_on": "1990-01-01", "tax_id": "123"},
        {"party_id": "p2", "role": "joint_owner", "born_on": "1990-01-01", "tax_id": "456"},
    ]
    batch = answers.CaseBatch([sample])
    service.evaluate_dataset(intake, PLAN, fmap, batch, run)
    answer = batch.documents["example"]

    def off(*a, **k):
        raise AssertionError("the trace grader ran ZEN")

    monkeypatch.setattr(rule_studio_zen, "run", off)
    traces, ids = [], {}
    for row in answer["rules"]:
        if row["applies"] and row["kind"] == "case":
            n = len(traces) + 1
            traces.append(
                {
                    "schema": "adi.rule-trace.v1",
                    "evaluation_id": f"E-e-{n}",
                    "episode_id": "e",
                    "seq": n,
                    "step": row["step"],
                    "rule": row["rule"],
                    "table_sha256": answer["pins"]["rules"].get(row["rule"]),
                    "party": row["party"],
                    "inputs": row["expected_inputs"],
                    "result": row["expected_result"],
                    "matched_row": row["matched_row"],
                }
            )
            ids[row["answer_evaluation"]] = f"E-e-{n}"
    cite = lambda refs: [ids[r] for r in refs if r in ids]  # noqa: E731
    trace = {
        "episode_id": "e",
        "actions": [
            {"operation_id": a["action"], "arguments": {"evaluation_ids": cite(a["rests_on"])}}
            for a in answer["required_actions"]
        ],
    }
    records = {
        "1": {"finding": "Complete"},
        "2": {
            "finding": answer["decision"],
            "flagged": True,
            "evaluation_ids": cite(answer["decision_rests_on"]),
        },
    }
    rolled = service.grade_episode(
        intake,
        PLAN,
        fmap,
        {"case_id": "example", "case_kind": "adult"},
        records,
        trace,
        NoZen(),
        judge=lambda *a, **k: 1.0,
        answer=answer,
        rule_traces=traces,
    )
    assert rolled["graded_by"] == trace_grade.SCHEMA
    assert rolled["outcome"]["passed"] is True and rolled["score"] == 1


def test_rule_traces_sealed_as_the_rule_service_dict_are_graded():
    """Step 5 seals the rule service's traces() as they come: a dict keyed by evaluation id."""
    ans, traces, trace, records = played()
    sealed = {t["evaluation_id"]: t for t in traces}
    connection = Rows(ans)
    got_answer, got_traces = service.pinned_answer(
        ctx_for(connection),
        {"project_id": "p"},
        {"check_receipt": "r"},
        {"case_id": "C"},
        {"rule_traces": sealed},
    )
    assert got_answer == ans and got_traces == traces and connection.reads == 1
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    rolled = service.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        {"case_id": "C", "case_kind": "adult", "records": {}},
        records,
        trace,
        NoZen(),
        judge=lambda *a, **k: 1.0,
        answer=got_answer,
        rule_traces=got_traces,
    )
    assert rolled["graded_by"] == trace_grade.SCHEMA and rolled["score"] == 1


def test_sealed_but_empty_traces_are_still_graded_from_traces():
    """An episode that kept traces but ran no rule is graded from traces: every rule is missing."""
    ans, _, _, _ = played()
    got = service.pinned_answer(
        ctx_for(Rows(ans)),
        {"project_id": "p"},
        {"check_receipt": "r"},
        {"case_id": "C"},
        {"rule_traces": {}},
    )
    assert got == (ans, [])
