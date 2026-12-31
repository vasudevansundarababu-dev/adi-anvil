"""Fact-map function scripts on the same offline ZEN image used for grading."""

from types import SimpleNamespace

import pytest
from zen_grading_fixture import zen_available

from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import facts, service

needs_zen = pytest.mark.skipif(not zen_available(), reason="The offline ZEN verifier image is not built here")
CATALOG = {"address_match": {"type": "boolean", "availability": "case_data"}}


@pytest.fixture
def fact_map():
    return {"facts": {"address_match": {
        "compute": {
            "from": "zen_script",
            "inputs": {"left": {"first": {"values": "addresses.left"}},
                       "right": {"first": {"values": "addresses.right"}}},
            "script": """export const handler = ({ left, right }) => ({
                matches: left == null || right == null
                    ? null
                    : left.trim().toLowerCase() === right.trim().toLowerCase()
            });""",
            "output": "matches",
        },
        "self_test": [
            {"name": "same address", "input": {"left": "7 Elm Lane", "right": " 7 ELM LANE "}, "expected": True},
            {"name": "different addresses", "input": {"left": "7 Elm Lane", "right": "8 Elm Lane"}, "expected": False},
            {"name": "missing address", "input": {"left": "7 Elm Lane", "right": None}, "expected": None},
        ],
    }}}


@needs_zen
def test_zen_script_examples_pass_and_case_builder_returns_true_false_and_unknown(fact_map):
    assert facts.check_map(fact_map, CATALOG) == []
    records = {"addresses": [{"left": "5 Birch Walk", "right": " 5 BIRCH WALK "}]}
    assert facts.case_facts(fact_map, CATALOG, records) == {"address_match": True}
    cases = [
        {"case_id": "match", "case_kind": "fixture", "records": records},
        {"case_id": "different", "case_kind": "fixture",
         "records": {"addresses": [{"left": "5 Birch Walk", "right": "6 Birch Walk"}]}},
        {"case_id": "missing", "case_kind": "fixture", "records": {"addresses": [{"left": "5 Birch Walk"}]}},
    ]
    batches = []
    offline = service.zen_runner()

    def run(jdm, inputs):
        batches.append(len(inputs))
        return offline(jdm, inputs)

    items = service._case_inputs(SimpleNamespace(catalog=CATALOG, derived=[]), fact_map, cases, run_zen=run)
    assert [item["facts"] for item in items] == [{"address_match": True}, {"address_match": False}, {}]
    assert [item["fact_errors"] for item in items] == [[], [], []]
    assert batches == [3, 1, 1, 1]


@pytest.mark.parametrize("examples", [None, [], [{"name": "no expected value", "input": {}}]])
def test_missing_or_incomplete_zen_script_examples_are_refused_without_execution(fact_map, examples):
    entry = fact_map["facts"]["address_match"]
    if examples is None:
        del entry["self_test"]
    else:
        entry["self_test"] = examples
    assert "example" in facts.check_map(fact_map, CATALOG)[0]["problem"]
    with pytest.raises(facts.FactMapError, match="example"):
        facts.case_facts(fact_map, CATALOG, {})


def test_a_zen_script_runtime_error_refuses_case_facts(fact_map):
    def run(jdm, inputs):
        if len(inputs) == 3:
            return [{"result": {"matches": True}}, {"result": {"matches": False}}, {"result": {}}]
        return [{"error": "function execution failed"}]

    case = {"case_id": "failed", "case_kind": "fixture", "records": {}}
    with pytest.raises(GymError, match="function execution failed"):
        service._case_inputs(SimpleNamespace(catalog=CATALOG, derived=[]), fact_map, [case], run_zen=run)


@needs_zen
@pytest.mark.parametrize("expected", [False, 1])
def test_failing_zen_script_example_is_refused(fact_map, expected):
    fact_map["facts"]["address_match"]["self_test"][0]["expected"] = expected
    assert "same address" in facts.check_map(fact_map, CATALOG)[0]["problem"]
    with pytest.raises(facts.FactMapError, match="same address"):
        facts.case_facts(fact_map, CATALOG, {})


@needs_zen
def test_zen_script_inputs_use_each_partys_linked_rows(fact_map):
    fact_map["facts"]["address_match"]["party"] = True
    fact_map["party"] = {"collection": "people", "key": "id", "links": {"addresses": "person_id"}}
    records = {"people": [{"id": 1}, {"id": 2}],
               "addresses": [{"person_id": 1, "left": "1 Ash Way", "right": "2 Ash Way"},
                             {"person_id": 2, "left": "2 Ash Way", "right": "2 ASH WAY"}]}
    case = {"case_id": "party", "case_kind": "fixture", "records": records}
    [item] = service._case_inputs(SimpleNamespace(catalog=CATALOG, derived=[]), fact_map, [case])
    assert item["facts"] == {"address_match": False}
    assert item["parties"] == [{"address_match": False}, {"address_match": True}]
