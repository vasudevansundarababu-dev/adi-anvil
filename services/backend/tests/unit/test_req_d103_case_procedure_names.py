"""D-103: one environment version serves every template; each case brings its own procedure's names at reset.

The decision, review and gate tools say which procedure list an argument takes (`choices`), and the environment
version names no template's decisions, reviews or gates. The RL Gym sends the case's names with every reset (content
part `procedure`, echoed by hash), and D-98's reference play takes the names from the same template.
"""

import copy
import json
from pathlib import Path

import pytest

from anvil.rlgym.catalog import case_reference as cr
from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content
from anvil.rlgym.scoring import kinds

FIXTURE = json.loads((Path(__file__).parents[1] / "fixtures/d103/studio-shared-version-engine.json").read_text())
SPEC, SUBJECT = FIXTURE["spec"], FIXTURE["subject"]
STEPS = [
    {"name": "Read", "result_kind": "data_read", "finishing": False, "mandatory": True,
     "reads": ["case.case_type"], "rule_refs": [], "parts": ["evidence", "performed"]},
    {"name": "Review", "result_kind": "human_review", "finishing": False, "mandatory": True,
     "reads": [], "rule_refs": [], "parts": ["performed"]},
    {"name": "Decide", "result_kind": "decision", "finishing": True, "mandatory": True,
     "reads": [], "rule_refs": ["limit"], "parts": ["rule", "performed", "end_state"]},
]
MAPPING = [
    {"step": "Read", "evaluator_id": 9}, {"step": "Review", "evaluator_id": 9},
    {"step": "Decide", "evaluator_id": 1, "reference": "limit"}, {"step": "Decide", "evaluator_id": 3},
    {"step": "Decide", "evaluator_id": 9}, {"step": "Decide", "evaluator_id": 11},
]
WORK = {"case_decision", "review_request", "gate_clearance"}


class Recorded:
    """The shared engine's own answers to the replay of one case, recorded in order."""

    def __init__(self, engine):
        self.engine = list(engine)

    def call(self, method, path, body=None):
        expected = self.engine.pop(0)
        assert (method, path, body) == (expected["method"], expected["path"], expected["request"])
        return expected["response"]


def test_d103_the_studio_made_version_names_no_templates_decisions():
    tools = {op["operation_id"]: op for op in SPEC["operations"]}
    assert {name: tools[name].get("choices") for name in ("case.decide", "review.request", "gate.clear")} == {
        "case.decide": {"decision": "decisions"}, "review.request": {"review": "reviews"},
        "gate.clear": {"gate": "safety_gates"},
    }
    for case in FIXTURE["templates"].values():
        for item in case["template"]["decisions"]:
            assert item["name"] not in json.dumps(SPEC)


@pytest.mark.parametrize("label", ["first", "second"])
def test_d103_two_templates_with_different_decisions_both_get_an_end_state_on_one_version(label):
    case = FIXTURE["templates"][label]
    template = {"steps": copy.deepcopy(STEPS), **case["template"]}
    # The reset carries exactly this case's names.
    assert content.procedure_names(SPEC, template) == case["procedure"]
    answers = {"limit": {"answer": {"decision": case["answer"]}, "rule": {"id": "r"}, "trace": []}}
    play = [{"operation_id": "case.read", "arguments": {"case_id": SUBJECT["id"]}, "collection": "case",
             "records": case["case_row"]}]
    reference, missing, plan = cr.derive(template, MAPPING, SPEC, "k", SUBJECT, answers, play, sources={},
                                         rule_fields={"limit": [("case_type",)]}, judgment_refs=set())
    assert reference["exemplar"]["decision"]["arguments"] == {"case_id": SUBJECT["id"], "decision": case["answer"]}
    engine = Recorded(case["engine"])
    start, end, reason = cr.replay(engine, SPEC, case["generation"], SUBJECT, plan)
    assert reason is None and engine.engine == []
    assert end == case["end_state"]
    assert {"collection": "case_decision", "match": {"case_id": SUBJECT["id"]},
            "fields": {"decision": case["answer"]}} in end
    assert cr.finish(reference, missing, plan, start, end, reason)["ready"]
    final = case["engine"][-1]["response"]["body"]["collections"]
    assert {k: v for k, v in final.items() if k not in WORK} == {k: v for k, v in start.items() if k not in WORK}
    assert kinds.state({}, {"state": final}, {"state": end})["verdict"] == "pass"


def test_d103_the_reset_sends_the_procedure_names_only_for_a_spec_whose_tools_take_them():
    template = {"steps": [], **FIXTURE["templates"]["second"]["template"]}
    names = content.procedure_names(SPEC, template)
    assert names == {"decisions": ["decision-x", "decision-y", "decision-z"], "reviews": ["review-x"],
                     "safety_gates": []}
    block, sent = content.reset_content(clock={"now": "2026-06-10T15:00:00", "time_zone": "UTC"}, procedure=names)
    assert block["procedure"] == names and sent["procedure"] == content.content_sha256(names)
    # No acting tool with choices, or no template: nothing is sent, and older engines see the reset as before.
    plain = {**SPEC, "operations": [{k: v for k, v in op.items() if k != "choices"} for op in SPEC["operations"]]}
    assert content.procedure_names(plain, template) is None
    assert content.procedure_names(SPEC, None) is None
    block, sent = content.reset_content(clock={"now": "2026-06-10T15:00:00", "time_zone": "UTC"})
    assert "procedure" not in block and "procedure" not in sent


def test_d103_an_engine_that_loaded_other_names_blocks_the_episode():
    names = {"decisions": ["decision-a"], "reviews": [], "safety_gates": []}
    _, sent = content.reset_content(procedure=names)
    assert content.check_echo(sent, {"content": {"procedure_sha256": sent["procedure"]}}) == sent
    with pytest.raises(GymError) as blocked:
        content.check_echo(sent, {"content": {"procedure_sha256": "0" * 64}})
    assert blocked.value.code == "CONTENT_BLOCKED" and "procedure" in blocked.value.message


def test_d103_the_reference_play_takes_the_names_from_the_template_not_the_schema():
    decide = next(op for op in SPEC["operations"] if op["operation_id"] == "case.decide")
    assert "enum" not in decide["input_schema"]["properties"]["decision"]
    template = {"decisions": [{"name": "decision-y"}]}
    assert cr._arguments(decide, SUBJECT, "decision-y", template=template) == {
        "case_id": SUBJECT["id"], "decision": "decision-y",
    }
    assert cr._arguments(decide, SUBJECT, "decision-a", template=template) is None  # not this template's
    assert cr._arguments(decide, SUBJECT, "decision-y") is None  # no template: no name is guessed
