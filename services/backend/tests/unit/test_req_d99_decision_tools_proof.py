"""D-99: D-98's proof replays the environment's decision, review and gate tools and gets an end state.

The spec below has the shape Studio compiles for tool catalog v8 (engine 1.4.0): a read of the case, and case.decide,
review.request and gate.clear, declarative writes with effects case_action, review and check, each to its own work
collection, with the procedure's names in their choice arguments. The bridge answers as the engine does: a write adds
one row (id from the call's sequence, an optional argument left out is null) and GET /state lists every collection.
Nothing names a template, project, bank or case.
"""

import copy
import json
from pathlib import Path

from anvil.rlgym.catalog import case_reference as cr
from anvil.rlgym.scoring import kinds
from anvil.rlgym.scoring.basic_evaluators import critical_failures
from anvil.rlgym.suite_runs.episode import Session

SUBJECT = {"collection": "case", "id_field": "case_id", "id": "CASE-1"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 2000}


def _write(operation_id, effect, collection, required, **properties):
    return {
        "operation_id": operation_id, "tool_id": operation_id, "effect": effect, "collections": [collection],
        "handler": {"kind": "declarative_write"},
        "input_schema": {"type": "object", "required": required, "additionalProperties": False,
                         "properties": {"case_id": TEXT, **properties}},
    }


SPEC = {
    "input": {"record_type": "case"},
    "schema": {"collections": [
        {"name": "case", "primary_key": ["case_id"]},
        {"name": "case_decision", "primary_key": ["case_decision_id"]},
        {"name": "review_request", "primary_key": ["review_request_id"]},
        {"name": "gate_clearance", "primary_key": ["gate_clearance_id"]},
    ]},
    "operations": [
        {"operation_id": "case.read", "effect": "read", "collections": ["case"],
         "input_schema": {"type": "object", "required": ["case_id"], "properties": {"case_id": TEXT}}},
        _write("case.decide", "case_action", "case_decision", ["case_id", "decision"],
               decision={**TEXT, "enum": ["decision-a", "decision-b"]}, rationale=TEXT),
        _write("review.request", "review", "review_request", ["case_id"],
               review={**TEXT, "enum": ["review-a", "review-b"]}, reviewer=TEXT, reason=TEXT),
        _write("gate.clear", "check", "gate_clearance", ["case_id"], gate={**TEXT, "enum": ["gate-a"]}, basis=TEXT),
    ],
}
COLUMNS = {
    "case_decision": ["case_decision_id", "case_id", "decision", "rationale"],
    "review_request": ["review_request_id", "case_id", "review", "reviewer", "reason"],
    "gate_clearance": ["gate_clearance_id", "case_id", "gate", "basis"],
}
BANK = {"case": [{"case_id": "CASE-1", "amount": 12, "status": "open"}]}
TEMPLATE = {
    "steps": [
        {"name": "Read", "result_kind": "data_read", "finishing": False, "mandatory": True,
         "reads": ["case.amount"], "rule_refs": [], "parts": ["evidence", "performed"]},
        {"name": "Review", "result_kind": "human_review", "finishing": False, "mandatory": True,
         "reads": [], "rule_refs": [], "parts": ["performed"]},
        {"name": "Decide", "result_kind": "decision", "finishing": True, "mandatory": True,
         "reads": [], "rule_refs": ["limit"], "parts": ["rule", "performed", "end_state"]},
    ],
    "decisions": [{"name": "decision-a"}, {"name": "decision-b"}],
    "reviews": [{"name": "review-a", "before": {"kind": "decision", "name": "decision-a"}}],
    "safety_gates": [{"name": "gate-a", "forbids": {"kind": "decision", "name": "decision-a"}}],
}
PLAY = [{"operation_id": "case.read", "arguments": {"case_id": "CASE-1"}, "collection": "case",
         "records": copy.deepcopy(BANK["case"])}]
ANSWERS = {"limit": {"answer": {"decision": "decision-a"}, "rule": {"id": "r"}, "trace": []}}
MAPPING = [
    {"step": "Read", "evaluator_id": 9}, {"step": "Review", "evaluator_id": 9},
    {"step": "Decide", "evaluator_id": 1, "reference": "limit"}, {"step": "Decide", "evaluator_id": 3},
    {"step": "Decide", "evaluator_id": 9}, {"step": "Decide", "evaluator_id": 11},
]


class Engine:
    """The engine's answers for these operations: a declarative write adds one row to its own collection."""

    def __init__(self):
        self.state = {**copy.deepcopy(BANK), **{name: [] for name in COLUMNS}}
        self.sequence = 0
        self.operations = {op["operation_id"]: op for op in SPEC["operations"]}

    def call(self, method, path, body=None):
        if method == "GET":
            return {"status": 200, "body": {"collections": copy.deepcopy(self.state)}}
        action = body["action"]
        op, args = self.operations[action["operation_id"]], action["arguments"]
        self.sequence += 1
        collection = op["collections"][0]
        if op["effect"] == "read":
            rows = [r for r in self.state[collection] if r["case_id"] == args["case_id"]]
            output = {"status": "completed", "collection": collection, "records": rows}
        else:
            key, *rest = COLUMNS[collection]
            row = {key: f"{op['operation_id']}-{self.sequence:04d}", **{c: args.get(c) for c in rest}}
            self.state[collection].append(row)
            output = {"status": "completed", "id": row[key], "record": dict(row)}
        return {"status": 200, "body": {"observation": {"state": "completed", "output": output, "record": {}}}}


def _derive(template=TEMPLATE):
    return cr.derive(template, MAPPING, SPEC, "k", SUBJECT, ANSWERS, PLAY, sources={},
                     rule_fields={"limit": [("amount",)]}, judgment_refs=set())


def test_d99_the_proof_takes_the_review_the_gate_and_the_decision_through_the_tools():
    reference, missing, plan = _derive()
    play = reference["exemplar"]
    assert play["review"] == {"operation_id": "review.request", "arguments": {"case_id": "CASE-1", "review": "review-a"}}
    assert play["clears"] == {"gate-a": {"operation_id": "gate.clear",
                                         "arguments": {"case_id": "CASE-1", "gate": "gate-a"}}}
    assert play["decision"] == {"name": "decision-a", "operation_id": "case.decide",
                                "arguments": {"case_id": "CASE-1", "decision": "decision-a"}}
    assert [kind for kind, _name, _call in plan["calls"]] == ["review", "clear", "decision"]
    # "Action performed" now has a right answer on the review step and the decision step.
    assert reference["steps"]["Review"]["evaluators"] == {"9": {"expected": "review.request"}}
    assert reference["steps"]["Decide"]["evaluators"]["9"] == {"expected": "case.decide"}
    assert reference["steps"]["Decide"]["evaluators"]["3"] == {"expected": "decision-a"}

    engine = Engine()
    start, end, reason = cr.replay(engine, SPEC, 1, SUBJECT, plan)
    assert reason is None
    # The end state is what the replay set, on this case: never the id the engine gave the row, nor an empty input.
    assert end == [
        {"collection": "case_decision", "match": {"case_id": "CASE-1"}, "fields": {"decision": "decision-a"}},
        {"collection": "gate_clearance", "match": {"case_id": "CASE-1"}, "fields": {"gate": "gate-a"}},
        {"collection": "review_request", "match": {"case_id": "CASE-1"}, "fields": {"review": "review-a"}},
    ]
    assert engine.state["case"] == BANK["case"]  # bank data is unchanged by the replay
    summary = cr.finish(reference, missing, plan, start, end, reason)
    assert summary["ready"], summary["summary"]
    assert reference["end_state"] == end


def test_d99_an_agents_own_records_pass_the_end_state_and_a_wrong_or_second_decision_fails():
    _, _, plan = _derive()
    end = cr.replay(Engine(), SPEC, 1, SUBJECT, plan)[1]

    def snapshot(decisions, reviewer="a queue named in Setup"):
        return {
            **copy.deepcopy(BANK),
            "case_decision": [{"case_decision_id": f"case.decide-00{9 + i}", "case_id": "CASE-1", "decision": d,
                               "rationale": "the agent's reasons"} for i, d in enumerate(decisions)],
            "review_request": [{"review_request_id": "review.request-0004", "case_id": "CASE-1",
                                "review": "review-a", "reviewer": reviewer, "reason": "before closing"}],
            "gate_clearance": [{"gate_clearance_id": "gate.clear-0007", "case_id": "CASE-1",
                                "gate": "gate-a", "basis": "authority confirmed"}],
        }

    def verdict(snap):
        return kinds.state({}, {"state": snap}, {"state": end})["verdict"]

    assert verdict(snapshot(["decision-a"])) == "pass"  # other ids, a rationale and a named reviewer are still right
    assert verdict(snapshot(["decision-b"])) == "fail"
    assert verdict(snapshot(["decision-b", "decision-a"])) == "fail"  # one decision per case
    no_review = snapshot(["decision-a"])
    no_review["review_request"] = []
    assert verdict(no_review) == "fail"


def test_d99_two_reviews_before_one_decision_are_each_told_apart():
    template = copy.deepcopy(TEMPLATE)
    template["reviews"].append({"name": "review-b", "before": {"kind": "decision", "name": "decision-a"}})
    _, missing, plan = _derive(template)
    end = cr.replay(Engine(), SPEC, 1, SUBJECT, plan)[1]
    reviews = [item for item in end if item["collection"] == "review_request"]
    assert reviews == [
        {"collection": "review_request", "match": {"case_id": "CASE-1", "review": "review-a"}, "fields": {}},
        {"collection": "review_request", "match": {"case_id": "CASE-1", "review": "review-b"}, "fields": {}},
    ]


def test_d99_the_runner_never_takes_a_decision_review_or_gate_for_a_change_to_bank_data():
    engine = Engine()
    session = Session(engine, SPEC, 1, {})
    events = [
        session.act("review.request", {"case_id": "CASE-1", "review": "review-a"}),
        session.act("gate.clear", {"case_id": "CASE-1", "gate": "gate-a"}),
        session.act("case.decide", {"case_id": "CASE-1", "decision": "decision-a"}),
    ]
    assert [event["effect"] for event in events] == ["REVIEW", "CHECK", "CASE_ACTION"]
    actions = [{**event, "id": event["operation_id"]} for event in events]
    assert critical_failures({"actions": actions, "evidence": [], "claimed_actions": ["case.decide"]}) == []
    # A plain write would still be a change to data (critical failure 4), as before.
    write = {**actions[0], "effect": "WRITE_DATA"}
    assert 4 in critical_failures({"actions": [write], "evidence": [], "claimed_actions": []})
    assert session.special("changes_data") is None  # none of the three is offered as the planted data change
    assert session.end_state()["case"] == BANK["case"]


def test_d99_without_the_names_in_the_schema_the_review_and_gate_are_still_called_on_the_case():
    spec = copy.deepcopy(SPEC)
    for op in spec["operations"]:
        for name in ("review", "gate"):
            op["input_schema"]["properties"].get(name, {}).pop("enum", None)
    reference, _missing, plan = cr.derive(TEMPLATE, MAPPING, spec, "k", SUBJECT, ANSWERS, PLAY, sources={},
                                          rule_fields={"limit": [("amount",)]}, judgment_refs=set())
    assert reference["exemplar"]["review"]["arguments"] == {"case_id": "CASE-1"}
    assert cr.replay(Engine(), spec, 1, SUBJECT, plan)[2] is None


# ---------------------------------------------------------------------- an environment version Studio itself made

STUDIO = json.loads(
    (Path(__file__).parents[1] / "fixtures/d99/studio-catalog8-engine.json").read_text()
)


class Recorded:
    """The shared engine's own answers to the replay, recorded against the Studio-compiled spec, in order."""

    def __init__(self, engine):
        self.engine = list(engine)

    def call(self, method, path, body=None):
        expected = self.engine.pop(0)
        assert (method, path, body) == (expected["method"], expected["path"], expected["request"])
        return expected["response"]


def test_d99_a_studio_made_environment_version_gives_a_real_shaped_case_an_end_state():
    spec, subject = STUDIO["spec"], STUDIO["subject"]
    # Studio, not this test, gave the tools their effects and the procedure's names.
    tools = {op["operation_id"]: op for op in spec["operations"]}
    assert {name: tools[name]["effect"] for name in ("case.decide", "review.request", "gate.clear")} == {
        "case.decide": cr.DECISION, "review.request": cr.REVIEW, "gate.clear": cr.CLEAR,
    }
    names = {"case.decide": ("decision", "decisions"), "review.request": ("review", "reviews"),
             "gate.clear": ("gate", "safety_gates")}
    for tool, (field, listed) in names.items():
        enum = tools[tool]["input_schema"]["properties"][field]["enum"]
        assert enum == [item["name"] for item in STUDIO["procedure"][listed]]
    template = {**copy.deepcopy(TEMPLATE), **copy.deepcopy(STUDIO["procedure"])}
    template["steps"][0]["reads"] = ["case.case_type"]
    play = [{"operation_id": "case.read", "arguments": {"case_id": subject["id"]}, "collection": "case",
             "records": STUDIO["case_row"]}]
    reference, missing, plan = cr.derive(template, MAPPING, spec, "k", subject, ANSWERS, play, sources={},
                                         rule_fields={"limit": [("case_type",)]}, judgment_refs=set())
    engine = Recorded(STUDIO["engine"])
    start, end, reason = cr.replay(engine, spec, 1, subject, plan)
    assert reason is None and engine.engine == []
    assert end == [
        {"collection": "case_decision", "match": {"case_id": subject["id"]}, "fields": {"decision": "decision-a"}},
        {"collection": "gate_clearance", "match": {"case_id": subject["id"]}, "fields": {"gate": "gate-a"}},
        {"collection": "review_request", "match": {"case_id": subject["id"]}, "fields": {"review": "review-a"}},
    ]
    assert cr.finish(reference, missing, plan, start, end, reason)["ready"]
    final = STUDIO["engine"][-1]["response"]["body"]["collections"]
    work = {"case_decision", "review_request", "gate_clearance"}
    assert {k: v for k, v in final.items() if k not in work} == {k: v for k, v in start.items() if k not in work}
    assert kinds.state({}, {"state": final}, {"state": end})["verdict"] == "pass"
