"""D-98 pieces that need no database: how a proven case's right answer is worked out, what stays missing, and that
judge-only checks never hold a case back. Fixture shapes only; nothing names a template, project, bank or case."""

import pytest

from anvil.rlgym.catalog import case_reference as cr
from anvil.rlgym.suite_runs import service as suite_runs
from anvil.rlgym.suite_runs.mock_agent import EpisodeError

SUBJECT = {"collection": "item", "id_field": "id", "id": "c-1"}
SPEC = {
    "schema": {"collections": [{"name": "item", "primary_key": ["id"]}, {"name": "note", "primary_key": ["note_id"]}]},
    "operations": [
        {"operation_id": "item.read", "effect": "read", "collections": ["item"]},
        {"operation_id": "note.list", "effect": "read", "collections": ["note"]},
        {
            "operation_id": "case.decide", "effect": "case_action",
            "input_schema": {
                "type": "object", "required": ["id", "decision"],
                "properties": {"id": {"type": "string"}, "decision": {"enum": ["go", "stop"]}},
            },
        },
    ],
}
PLAY = [
    {"operation_id": "item.read", "arguments": {"id": "c-1"}, "collection": "item",
     "records": [{"id": "c-1", "amount": 12}]},
    {"operation_id": "note.list", "arguments": {"id": "c-1"}, "collection": "note",
     "records": [{"note_id": "n-1", "text": "fine"}]},
]
TEMPLATE = {
    "steps": [
        {"name": "Read", "result_kind": "data_read", "finishing": False, "mandatory": True,
         "reads": ["item.id", "item.amount"], "rule_refs": [], "parts": ["evidence", "performed"]},
        {"name": "Explain", "result_kind": "write_up", "finishing": False, "mandatory": True,
         "reads": [], "rule_refs": ["judged-rule"], "parts": ["rule"]},
        {"name": "Decide", "result_kind": "decision", "finishing": True, "mandatory": True,
         "reads": [], "rule_refs": ["limit"], "parts": ["evidence", "rule", "performed"]},
    ],
    "decisions": [{"name": "go"}, {"name": "stop"}],
    "reviews": [],
    "safety_gates": [],
}
SOURCES = {"limit": {"document": "Policy", "section": "4.2"}, "judged-rule": {"document": "Policy", "section": "5"}}
ANSWERS = {"limit": {"answer": {"decision": "go"}, "rule": {"id": "r"}, "trace": []}}


def row(step, identifier, **extra):
    return {"step": step, "evaluator_id": identifier, **extra}


MAPPING = [
    row("Read", 6), row("Read", 9), row("Read", 14), row("Read", 3),
    row("Explain", 13, judge_points=[{"id": "p1", "text": "The rule applied"}]),
    row("Decide", 1, reference="limit"), row("Decide", 3), row("Decide", 6), row("Decide", 7),
    row("Decide", 9), row("Decide", 11),
]


def _derive(mapping=MAPPING, answers=ANSWERS, spec=SPEC, template=TEMPLATE):
    return cr.derive(template, mapping, spec, "k", SUBJECT, answers, PLAY, sources=SOURCES,
                     rule_fields={"limit": [("amount",)]}, judgment_refs={"judged-rule"})


class Bridge:
    """A reference environment: the decision tool writes a decision row."""

    def __init__(self, refuse=False):
        self.state, self.refuse = {"decisions": []}, refuse

    def call(self, method, path, body=None):
        if method == "GET":
            return {"status": 200, "body": {"collections": {k: list(v) for k, v in self.state.items()}}}
        if self.refuse:
            return {"status": 200, "body": {"observation": {"state": "refused", "record": {"authorized": False}}}}
        args = body["action"]["arguments"]
        self.state["decisions"].append({"id": args["id"], "decision": args["decision"]})
        return {"status": 200, "body": {"observation": {"state": "completed"}}}


def test_d98_right_answer_comes_from_rule_answers_bank_facts_and_the_environment():
    reference, missing, plan = _derive()
    assert missing == []
    steps = reference["steps"]
    assert steps["Read"]["evaluators"] == {
        "3": {"expected": {"item": [{"id": "c-1", "amount": 12}]}}, "9": {"expected": "item.read"},
    }
    assert steps["Decide"]["evaluators"] == {
        "3": {"expected": "go"}, "7": {"setup_citations": ["Policy / 4.2"]}, "9": {"expected": "case.decide"},
    }
    assert steps["Explain"]["evaluators"] == {}  # the judge grades it against the policy quote
    play = reference["exemplar"]
    assert play["steps"]["Read"]["actions"] == [{"operation_id": "item.read", "arguments": {"id": "c-1"}}]
    assert play["steps"]["Read"]["claims"] == [
        {"ref": "item/c-1/id", "value": "c-1"}, {"ref": "item/c-1/amount", "value": 12},
    ]
    # A step that reads nothing cites the facts its rule read, as the tools returned them.
    assert play["steps"]["Decide"]["claims"] == [{"ref": "item/c-1/amount", "value": 12}]
    assert "output" not in play["steps"]["Explain"]
    assert play["decision"] == {"name": "go", "operation_id": "case.decide",
                                "arguments": {"id": "c-1", "decision": "go"}}
    start, end, reason = cr.replay(Bridge(), SPEC, 1, SUBJECT, plan)
    assert reason is None and start == {"decisions": []}
    assert end == [{"collection": "decisions", "match": {"id": "c-1"}, "fields": {"decision": "go"}}]
    summary = cr.finish(reference, missing, plan, start, end, reason)
    assert summary["ready"] and summary["summary"] == "Right answer: ready"
    assert reference["end_state"] == end and summary["reference_sha256"]


def test_d98_a_value_with_nothing_behind_it_stays_missing_and_is_labelled():
    reference, missing, plan = _derive(answers={})
    reasons = {(m["step"], m["check"]): m["reason"] for m in missing}
    assert reasons[("Decide", "rule check")] == "No approved fixed rule settles limit for this case."
    assert reasons[("Decide", "exact value")] == "No approved fixed rule names the decision for this case."
    assert "3" not in reference["steps"]["Decide"]["evaluators"]
    start, end, reason = cr.replay(Bridge(), SPEC, 1, SUBJECT, plan)
    summary = cr.finish(reference, missing, plan, start, end, reason)
    assert not summary["ready"] and end is None
    assert ("Decide", "end state") in {(m["step"], m["check"]) for m in summary["missing"]}
    assert summary["summary"].startswith("Right answer not ready: Decide (rule check): No approved fixed rule")


def test_d98_checks_the_proof_does_not_work_out_are_never_guessed():
    _, missing, _ = _derive(mapping=MAPPING + [row("Read", 2), row("Read", 4), row("Read", 5)])
    assert {m["check"] for m in missing} == {"calculation", "list of values", "record retrieval"}


def test_d98_a_read_only_environment_leaves_the_end_state_missing_with_the_reason():
    spec = {**SPEC, "operations": SPEC["operations"][:2]}
    reference, missing, plan = _derive(spec=spec)
    assert {(m["step"], m["check"]) for m in missing} == {("Decide", "action performed")}
    start, end, reason = cr.replay(Bridge(), spec, 1, SUBJECT, plan)
    assert reason == "The environment offers no tool that takes the decision go for this case."
    summary = cr.finish(reference, missing, plan, start, end, reason)
    assert summary["missing"][-1] == {"step": "Decide", "check": "end state", "evaluator_id": 11, "reason": reason}


def test_d98_a_refused_decision_is_not_an_end_state():
    _, _, plan = _derive()
    assert cr.replay(Bridge(refuse=True), SPEC, 1, SUBJECT, plan)[2] == (
        "The environment refused the decision go in the reference play."
    )


def test_d98_a_case_with_only_judge_checks_is_not_held_back():
    mapping = [row("Explain", 13, judge_points=[{"id": "p1", "text": "The rule applied"}]),
               row("Explain", 8), row("Explain", 10), row("Explain", 12)]
    template = {**TEMPLATE, "steps": [TEMPLATE["steps"][1]]}
    reference, missing, plan = _derive(mapping=mapping, answers={}, template=template)
    summary = cr.finish(reference, missing, plan, *cr.replay(Bridge(), SPEC, 1, SUBJECT, plan))
    assert summary["ready"], summary


class _Rows:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _Conn:
    def __init__(self, receipt, judge_doc=None):
        self.receipt, self.judge_doc = receipt, judge_doc

    def execute(self, sql, params=()):
        if "judge_versions" in sql:
            return _Rows({"document": self.judge_doc} if self.judge_doc else None)
        return _Rows({"receipt": self.receipt})


def _pins(mapping):
    return {"dataset": {"readiness_sha256": "x"}, "eval_set": {"mapping": mapping}, "project": {"id": "p"}}


def _receipt(entry):
    return {"dataset_readiness": {"receipt": {"cases": [entry]}}}


def test_d98_case_reference_reads_the_pinned_right_answer_and_gives_the_mock_the_judge_points():
    reference, missing, plan = _derive()
    answer = cr.finish(reference, missing, plan, *cr.replay(Bridge(), SPEC, 1, SUBJECT, plan))
    entry = {"case_id": "c-1", "answers": ANSWERS, "reference": reference, "right_answer": answer}
    out = suite_runs.case_reference(_Conn(_receipt(entry), {"points": [{"text": "Plain point"}]}),
                                    "ws", _pins(MAPPING + [row("Summary", 13)]), {"case_id": "c-1"})
    assert out["rules"] == ANSWERS and out["end_state"] == reference["end_state"]
    assert out["exemplar"]["judge"] == {"Explain": ["The rule applied"], "Summary": ["Plain point"]}
    assert "judge" not in reference["exemplar"]  # the stored proof is not changed by a run


@pytest.mark.parametrize("entry, message", [
    (None, "This case is not in the suite's case proof."),
    ({"case_id": "c-1", "answers": {}}, "This case has no right answer for every mapped check yet."),
    ({"case_id": "c-1", "answers": {}, "reference": {"exemplar": {}},
      "right_answer": {"ready": False, "summary": "Right answer not ready: Decide (end state): why"}},
     "Right answer not ready: Decide (end state): why"),
])
def test_d98_a_case_without_a_ready_right_answer_is_left_out_with_the_reason(entry, message):
    receipt = _receipt(entry) if entry else {"dataset_readiness": {"receipt": {"cases": []}}}
    with pytest.raises(EpisodeError) as raised:
        suite_runs.case_reference(_Conn(receipt), "ws", _pins(MAPPING), {"case_id": "c-1"})
    assert raised.value.cause == "case_not_ready" and raised.value.message == message
