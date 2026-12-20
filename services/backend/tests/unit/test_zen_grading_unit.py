"""Deterministic grading from the bank's library: predicates, compiler, fact map, grader and checks.

The ZEN tests run the RL Gym's own pinned offline verifier image (no network) and skip without it.
"""

import itertools
import json
import random

import pytest
from zen_grading_fixture import (
    CATALOG,
    FACT_MAP,
    LIBRARY,
    PLAN,
    REQUIREMENTS,
    case,
    library_v14,
    zen_available,
)

from anvil.config import ROOT
from anvil.rlgym.zen_grading import checks, compiler, facts, grader, library
from anvil.rlgym.zen_grading import predicate as P

needs_zen = pytest.mark.skipif(not zen_available(), reason="The offline ZEN verifier image is not built here")


def intake():
    return library.read(LIBRARY, CATALOG, REQUIREMENTS)


# --- predicates ----------------------------------------------------------------------------------------

def test_three_valued_comparisons():
    gt = {"fact": "x", "op": "gt", "value": 5}
    assert P.evaluate(gt, {"x": 7}) is True and P.evaluate(gt, {"x": 3}) is False
    assert P.evaluate(gt, {}) is None, "a comparison on a fact with no value decides nothing"
    assert P.evaluate({"fact": "x", "op": "ne", "value": "a"}, {}) is None
    assert P.evaluate({"fact": "x", "op": "present"}, {}) is False
    assert P.evaluate({"fact": "x", "op": "absent"}, {}) is True
    both = {"all": [gt, {"fact": "y", "op": "eq", "value": 1}]}
    assert P.evaluate(both, {"x": 3}) is False, "all is false once any part is false"
    assert P.evaluate(both, {"x": 7}) is None
    either = {"any": [gt, {"fact": "y", "op": "eq", "value": 1}]}
    assert P.evaluate(either, {"y": 1}) is True, "any is true once any part is true"
    assert P.evaluate({"not": gt}, {"x": 7}) is False


def test_many_valued_facts():
    many = frozenset({"kinds"})
    assert P.evaluate({"fact": "kinds", "op": "eq", "value": "a"}, {"kinds": ["b", "a"]}, many) is True
    assert P.evaluate({"fact": "kinds", "op": "ne", "value": "a"}, {"kinds": []}, many) is True, \
        "an empty list is a value"
    assert P.evaluate({"fact": "kinds", "op": "in", "value": ["c"]}, {"kinds": ["a"]}, many) is False


def test_blocking_facts_names_only_what_decides():
    pred = {"any": [{"fact": "a", "op": "eq", "value": 1}, {"fact": "b", "op": "eq", "value": 1}]}
    assert P.blocking_facts(pred, {"a": 2}) == ["b"]
    assert P.blocking_facts(pred, {"a": 1}) == []


def _random_predicate(rng, depth=0):
    if depth > 1 or rng.random() < 0.4:
        fact = rng.choice(["a", "b", "c"])
        op = rng.choice(["eq", "ne", "in", "not_in", "lt", "lte", "gt", "gte", "between", "present", "absent"])
        value = {"eq": 2, "ne": 2, "in": [1, 3], "not_in": [1, 3], "between": [1, 3]}.get(op, 2)
        return {"fact": fact, "op": op} if op in ("present", "absent") else {"fact": fact, "op": op, "value": value}
    key = rng.choice(["all", "any", "not"])
    if key == "not":
        return {"not": _random_predicate(rng, depth + 1)}
    return {key: [_random_predicate(rng, depth + 1) for _ in range(rng.randint(1, 3))]}


def test_table_rows_equal_the_reference_for_every_fact_assignment():
    """The rows, read first-match-wins over definite literals, give exactly the three-valued status."""
    rng = random.Random(7)
    values = [None, 0, 1, 2, 3, 4]
    for _ in range(150):
        rule = library.GradedRule("R", 1, "R", "case", "case", _random_predicate(rng), _random_predicate(rng),
                                  None, "", None)
        rows = compiler.rows_for(rule)
        for a, b, c in itertools.product(values, repeat=3):
            assignment = {k: v for k, v in zip("abc", (a, b, c)) if v is not None}
            hit = compiler.first_row(rows, assignment)
            assert hit is not None
            assert rows[hit - 1][1] == compiler.reference_status(rule, assignment)


# --- intake --------------------------------------------------------------------------------------------

def test_intake_reads_the_companion_file_and_v14_the_same():
    a = intake()
    b = library.read(library_v14(), CATALOG)
    assert [r.key for r in a.rules] == [r.key for r in b.rules] == [
        "R-ID-NUMBER@1", "R-PROOF-AGE@1", "R-GUARDIAN@1", "R-FLAG@1", "R-REFER@1"]
    assert a.ungraded == ["R-NOT-GRADED"]
    assert [(r.kind, r.met, r.judged) for r in a.rules] == [(r.kind, r.met, r.judged) for r in b.rules]


def test_intake_refuses_a_missing_companion_and_unknown_facts():
    with pytest.raises(library.IntakeError):
        library.read(LIBRARY, CATALOG)
    bad = {"requirements": {"R-FLAG@1": {"kind": "record", "met": {"fact": "nope", "op": "present"}}}}
    assert library.read(LIBRARY, CATALOG, bad).problems[0]["rule"] == "R-FLAG@1"


def test_v14_schema_accepts_requirement_checks():
    import jsonschema
    from referencing import Registry, Resource

    folder = ROOT / "contracts/policy-library"
    registry = Registry()
    for path in folder.glob("*.schema.json"):
        schema = json.loads(path.read_text())
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    schema = json.loads((folder / "policy-library.v1.4.schema.json").read_text())
    validator = jsonschema.Draft202012Validator(schema, registry=registry)
    document = library_v14()
    assert list(validator.iter_errors(document)) == []
    document["rules"][0]["versions"][0]["requirement_check"]["kind"] = "guess"
    assert list(validator.iter_errors(document))


# --- fact map ------------------------------------------------------------------------------------------

def test_fact_map_reads_fields_derivations_and_setup_values():
    item = intake()
    got = facts.case_facts(FACT_MAP, item.catalog, case("c1", born="2010-06-01", guardian=True)["records"])
    assert got["process"] == "onboarding" and got["id_number"] == "123"
    assert got["applicant_age"] == 16 and got["proof_age_days"] == 11 and got["guardian_present"] is True
    assert got["document_kinds"] == ["photo_id", "proof"]
    assert "proof_age_days" not in facts.case_facts(FACT_MAP, item.catalog, case("c2", proof=None)["records"])


def test_fact_map_checks_and_unmapped():
    item = intake()
    assert facts.check_map(FACT_MAP, item.catalog) == []
    wrong = {"facts": {"agent_flagged": {"from": "field", "path": "x.y"}, "nope": {"from": "setup", "value": 1}}}
    problems = {p["fact"] for p in facts.check_map(wrong, item.catalog)}
    assert problems == {"agent_flagged", "nope"}
    assert facts.unmapped({"facts": {"process": {}}}, ["process", "id_number"]) == ["id_number"]


def test_episode_facts_from_record_and_trace():
    item = intake()
    got = facts.episode_facts(FACT_MAP, item.catalog, {"2": {"flagged": True}},
                              {"actions": [{"operation_id": "case.refer", "arguments": {}}]})
    assert got == {"agent_flagged": True, "agent_referred": True}
    assert facts.episode_facts(FACT_MAP, item.catalog, {}, {}) == {"agent_flagged": False, "agent_referred": False}


# --- grader and checks (ZEN) ------------------------------------------------------------------------------

def run_zen():
    from anvil.rlgym.zen_grading import service

    return service.zen_runner()


@needs_zen
def test_every_fixture_table_passes_its_zen_self_test():
    item = intake()
    compiled = [compiler.compile_rule(r, item.many) for r in item.rules]
    report = compiler.self_test(compiled, run_zen())
    assert all(v["passed"] for v in report.values()), report
    assert all(not v["unreached_rows"] for v in report.values())


def _inputs(item, cases):
    from anvil.rlgym.zen_grading import service

    return service._case_inputs(item, FACT_MAP, cases)


@needs_zen
def test_missing_fact_means_ask_naming_the_item():
    item = intake()
    rules = {r.key: r for r in item.rules}
    cases = [case("c1", tax_id=None), case("c2", proof="2026-01-01"), case("c3")]
    exp = grader.expected(PLAN, rules, item.catalog, _inputs(item, cases), run_zen(), many=item.many)
    assert exp["c1"]["rules"]["R-ID-NUMBER@1"]["status"] == "missing_information"
    assert exp["c1"]["steps"]["2"] == {"finding": "Ask", "missing": {"R-ID-NUMBER@1": ["id_number"]}}
    assert exp["c2"]["rules"]["R-PROOF-AGE@1"]["status"] == "not_satisfied"
    assert exp["c2"]["steps"]["1"]["finding"] == "Incomplete"
    assert exp["c3"]["steps"]["1"]["finding"] == "Complete"
    assert exp["c3"]["rules"]["R-GUARDIAN@1"]["status"] == "not_applicable"


@needs_zen
def test_grader_compares_items_finding_and_asked_list():
    from anvil.rlgym.zen_grading import service

    item = intake()
    c1 = case("c1", tax_id=None)
    good = {"1": {"finding": "Incomplete", "rules": {"R-ID-NUMBER": "missing_information",
                                                     "R-PROOF-AGE": "satisfied"},
                  "asked_for": [{"rule_id": "R-ID-NUMBER"}]},
            "2": {"finding": "Ask", "flagged": True, "asked_for": ["id_number"]}}
    rolled = service.grade_episode(item, PLAN, FACT_MAP, c1, good, {}, run_zen(),
                                   efficiency={"tokens_in": 10, "cost_usd": 0.5},
                                   judge=lambda step, record, points: 1)
    assert rolled["outcome"]["passed"] is True and rolled["score"] == 1
    assert rolled["efficiency"] == {"tokens_in": 10, "cost_usd": 0.5}, "efficiency is reported beside the score"
    assert rolled["judge_requests"][0]["points"][0]["point"] == "whether the reason fits"
    bare = {**good, "2": {"finding": "Ask", "flagged": True, "asked_for": []}}
    worse = service.grade_episode(item, PLAN, FACT_MAP, c1, bare, {}, run_zen())
    assert worse["outcome"]["passed"] is False, "a bare Ask with no list fails"
    assert "asked for 0/1" in next(r for r in worse["steps"] if r["step"] == "2")["reason"]
    wrong = {**good, "2": {"finding": "Ask", "flagged": True, "asked_for": ["id_number", "applicant_age"]}}
    assert service.grade_episode(item, PLAN, FACT_MAP, c1, wrong, {}, run_zen())["outcome"]["passed"] is False, \
        "naming an item that is not missing fails too"


@needs_zen
def test_scores_tally_and_cost_never_changes_them():
    from anvil.rlgym.zen_grading import service

    item = intake()
    record = {"1": {"finding": "Complete", "rules": {}}, "2": {"finding": "Approve", "flagged": True}}
    a = service.grade_episode(item, PLAN, FACT_MAP, case("c3"), record, {}, run_zen(), efficiency={"cost_usd": 0})
    b = service.grade_episode(item, PLAN, FACT_MAP, case("c3"), record, {}, run_zen(), efficiency={"cost_usd": 99})
    assert a["score"] == b["score"] and a["outcome"] == b["outcome"]
    assert sum(r["credit"] for r in a["steps"]) == a["process"]["credit"]
    assert round(sum(s["credit"] for s in a["skills"].values()), 9) == round(a["process"]["credit"], 9)
    unfinished = service.grade_episode(item, PLAN, FACT_MAP, case("c3"), {"1": record["1"]}, {}, run_zen())
    assert unfinished["outcome"]["passed"] is False, "finishing the case counts"


@needs_zen
def test_constant_answer_blocks_uniform_data_and_passes_diverse_data():
    from anvil.rlgym.zen_grading import service

    item = intake()
    rules = {r.key: r for r in item.rules}
    # Every case clean: an agent that always says Approve (and names nothing) is right every time.
    uniform = [case(f"u{n}") for n in range(6)]
    exp = grader.expected(PLAN, rules, item.catalog, _inputs(item, uniform), run_zen(), many=item.many)
    # flag the record rule as done so the constant agent is otherwise perfect
    result = checks.constant_answer(PLAN, rules, exp)
    approve = next(a for a in result["answers"] if a["answer"] == "Approve")
    assert approve["decision_right"] == 6 and approve["passed"] == 0, "right decision, but it names nothing"
    assert result["blocked"] is True, "the owner's rule: same decision right on more than half the cases blocks"
    diverse = [case("d1"), case("d2", tax_id=None), case("d3", proof="2026-01-01"), case("d4", proof=None),
               case("d5", born="2012-01-01", guardian=True), case("d6", born="2012-01-01")]
    report = service.evaluate_dataset(item, PLAN, FACT_MAP, diverse, run_zen())
    assert report["constant_answer"]["blocked"] is False
    assert report["solvability"]["outcomes"] == {"Approve": 2, "Ask": 3, "Refuse": 1}
    zero = report["data_request"]
    assert zero and all(line["need"].startswith("A case where") for line in zero)
    covered = {(line["rule"], line["row"]) for line in report["coverage"] if line["total"]}
    assert ("R-ID-NUMBER@1", 1) in covered


def test_constant_answer_blocks_when_the_dummy_passes_too_often():
    item = intake()
    rules = {r.key: r for r in item.rules}
    clean = {"case_kind": "adult", "rules": {k: {"status": "not_applicable", "facts": [], "rows_hit": []}
                                             for k in rules},
             "steps": {"1": {"finding": "Complete", "missing": {}}, "2": {"finding": "Approve", "missing": {}}}}
    exp = {f"c{n}": clean for n in range(4)}
    result = checks.constant_answer(PLAN, rules, exp, limit=0.5)
    assert result["blocked"] is True and result["reason"] == (
        "4 of 4 cases share one decision ('Approve'); add other outcomes through a data request.")
    assert result["answers"][-1]["passed"] == 4, "cases passed stays as information beside the decision share"
    assert checks.constant_answer(PLAN, rules, exp, limit=1.0)["blocked"] is False


def test_plan_checks():
    keys = {r.key for r in intake().rules}
    assert grader.check_plan(PLAN, keys) == []
    bad = {"steps": [{"key": "1", "rules": ["R-X@1"], "finding": {}}]}
    problems = grader.check_plan(bad, keys)
    assert any("outcome" in p for p in problems) and any("R-X@1" in p for p in problems)


@needs_zen
def test_when_narrows_applicability():
    """`when` adds to the condition: a "may accept X" rule does not apply, and is not failed, when X is absent."""
    import copy

    reqs = copy.deepcopy(REQUIREMENTS)
    reqs["requirements"]["R-PROOF-AGE@1"]["when"] = {"fact": "document_kinds", "op": "eq", "value": "proof"}
    item = library.read(LIBRARY, CATALOG, reqs)
    rule = next(r for r in item.rules if r.key == "R-PROOF-AGE@1")
    assert rule.when and "document_kinds" in rule.facts
    assert [r.condition for r in library.read(library.to_v14(LIBRARY, reqs), CATALOG).rules] == \
        [r.condition for r in item.rules], "v1.1 + when and v1.4 with when read the same"
    rules = {r.key: r for r in item.rules}
    exp = grader.expected(PLAN, rules, item.catalog, _inputs(item, [case("w1", proof=None), case("w2")]),
                          run_zen(), many=item.many)
    assert exp["w1"]["rules"]["R-PROOF-AGE@1"]["status"] == "not_applicable"
    assert exp["w2"]["rules"]["R-PROOF-AGE@1"]["status"] == "satisfied"
    report = compiler.self_test([compiler.compile_rule(rule, item.many)], run_zen())
    assert report["R-PROOF-AGE@1"]["passed"]


def test_companion_keyed_by_rule_id_means_latest_version():
    by_id = {k.split("@")[0]: {key: v for key, v in q.items() if key not in ("rule_id", "version")}
             for k, q in REQUIREMENTS["requirements"].items()}
    a, b = intake(), library.read(LIBRARY, CATALOG, by_id)
    assert [(r.key, r.met) for r in a.rules] == [(r.key, r.met) for r in b.rules]
    assert "R-NOT-GRADED@1" in b.all_keys and "R-NOT-GRADED@1" not in {r.key for r in b.rules}


def test_scenario_keeps_only_case_model_facts_with_allowed_values():
    from anvil.rlgym.zen_grading import scenario

    item = intake()
    allowed = {f["id"] for f in scenario.allowed_facts(item, {"R-PROOF-AGE@1", "R-REFER@1", "R-FLAG@1"})}
    assert allowed == {"process", "proof_age_days", "document_kinds"}, "case facts of the project's rules only"
    raw = ('Here you go: {"facts": [{"fact": "process", "value": "onboarding", "quote": "new customer"},'
           ' {"fact": "process", "value": "review", "quote": "again"},'
           ' {"fact": "proof_age_days", "value": "about two months", "quote": "two months"},'
           ' {"fact": "agent_flagged", "value": true, "quote": "flag it"}], "outside": ["a pet dog"]}')
    out = scenario.check_proposal(raw, item.catalog, allowed)
    assert out["facts"] == [{"fact": "process", "label": "process", "value": "onboarding", "quote": "new customer"}]
    assert {o["quote"] for o in out["outside"]} == {"two months", "flag it", "a pet dog"}
    with pytest.raises(scenario.ScenarioError):
        scenario.check_situations([{"facts": [{"fact": "process", "value": "other"}], "cases": 2, "case_kind": "adult"}],
                                  item, {"R-PROOF-AGE@1"}, ["adult"])


def test_step_records_come_from_the_episode_outputs():
    from anvil.rlgym.zen_grading import service

    assert service.step_records({"outputs": {"1": {"finding": "Complete"}, "2": "free text"}}) == \
        {"1": {"finding": "Complete"}}


def test_export_associations_union_over_tasks():
    from anvil.rlgym.zen_grading import service

    document = {"tasks": [
        {"task_id": "t1", "steps": [{"key": "1", "rules": ["R-ID-NUMBER@1", {"rule_id": "R-PROOF-AGE", "version": 1}]}]},
        {"task_id": "t2", "steps": [{"step": 1, "rules": ["R-ID-NUMBER@1"]}, {"key": "2", "rules": ["R-FLAG"]}]},
        {"task_id": "t3"}]}
    assert service.export_associations(document) == {"1": ["R-ID-NUMBER@1", "R-PROOF-AGE@1"], "2": ["R-FLAG"]}
    assert service.export_associations({"tasks": []}) == {}


# --- review fix 1: an undecidable `when` is not applicable, never "ask" ------------------------------------

def test_rows_equal_the_reference_with_when_for_every_assignment():
    """With `when` kept apart: false or undecided `when` → not_applicable; the condition's unknowns still → missing."""
    rng = random.Random(11)
    values = [None, 0, 1, 2, 3, 4]
    for _ in range(150):
        base, when = _random_predicate(rng), _random_predicate(rng)
        rule = library.GradedRule("R", 1, "R", "case", "case", library._both(base, when), _random_predicate(rng),
                                  None, "", None, when=when, base=base)
        rows = compiler.rows_for(rule)
        for a, b, c in itertools.product(values, repeat=3):
            assignment = {k: v for k, v in zip("abc", (a, b, c)) if v is not None}
            hit = compiler.first_row(rows, assignment)
            assert hit is not None
            assert rows[hit - 1][1] == compiler.reference_status(rule, assignment)
            if compiler.P.evaluate(when, assignment) is not True:
                assert compiler.reference_status(rule, assignment) == "not_applicable"


@needs_zen
def test_undecidable_when_is_not_applicable_for_run_and_case_facts():
    """A `when` on an unrecorded non-boolean run fact, or on an empty case fact, makes the rule not applicable (it is
    neither failed nor asked for); an unknown fact in the rule's own condition is still asked for."""
    import copy

    catalog = copy.deepcopy(CATALOG)
    catalog["facts"].append({"id": "agent_route", "type": "enum", "availability": "episode_evidence",
                             "allowed_values": ["desk", "specialist"]})
    reqs = copy.deepcopy(REQUIREMENTS)
    reqs["requirements"]["R-REFER@1"]["when"] = {"fact": "agent_route", "op": "eq", "value": "specialist"}
    reqs["requirements"]["R-PROOF-AGE@1"]["when"] = {"fact": "id_number", "op": "eq", "value": "123"}
    item = library.read(LIBRARY, catalog, reqs)
    rules = {r.key: r for r in item.rules}
    cases = _inputs(item, [case("u1", tax_id=None, screening=True)])
    for c in cases:
        c["episode"] = {"agent_referred": False}  # agent_route not recorded
    exp = grader.expected(PLAN, rules, item.catalog, cases, run_zen(), many=item.many)
    got = exp["u1"]["rules"]
    assert got["R-REFER@1"]["status"] == "not_applicable", "when on an unrecorded run fact"
    assert got["R-PROOF-AGE@1"]["status"] == "not_applicable", "when on an empty case fact: not asked for"
    assert got["R-ID-NUMBER@1"]["status"] == "missing_information", "a requirement's missing fact is still asked"
    report = compiler.self_test([compiler.compile_rule(rules[k], item.many) for k in ("R-REFER@1", "R-PROOF-AGE@1")],
                                run_zen())
    assert all(v["passed"] for v in report.values())



def test_critical_is_read_from_the_library_for_record_and_action_rules_only():
    """`requirement_check.critical` (optional, default false): a rule the agent must satisfy. Case-data rules cannot be
    critical (a case's own data is not the agent's failure); such a mark is a library problem at intake."""
    import copy

    reqs = copy.deepcopy(REQUIREMENTS)
    reqs["requirements"]["R-FLAG@1"]["critical"] = True
    reqs["requirements"]["R-ID-NUMBER@1"]["critical"] = True
    item = library.read(LIBRARY, CATALOG, reqs)
    rules = {r.key: r for r in item.rules}
    assert rules["R-FLAG@1"].critical is True and rules["R-REFER@1"].critical is False
    assert "R-ID-NUMBER@1" not in rules and any(p["rule"] == "R-ID-NUMBER@1" and "critical" in p["problem"]
                                                for p in item.problems)
    v14 = library.to_v14(LIBRARY, {"requirements": {k: v for k, v in reqs["requirements"].items()
                                                    if k != "R-ID-NUMBER@1"}})
    assert {r.key: r.critical for r in library.read(v14, CATALOG).rules}["R-FLAG@1"] is True, "v1.4 carries it"


@needs_zen
def test_grade_case_takes_critical_failures_only_from_the_library():
    import copy

    reqs = copy.deepcopy(REQUIREMENTS)
    reqs["requirements"]["R-FLAG@1"]["critical"] = True
    item = library.read(LIBRARY, CATALOG, reqs)
    c1 = case("c1", tax_id=None)
    good = {"1": {"finding": "Incomplete", "rules": {"R-ID-NUMBER": "missing_information", "R-PROOF-AGE": "satisfied"},
                  "asked_for": [{"rule_id": "R-ID-NUMBER"}]},
            "2": {"finding": "Ask", "flagged": True, "asked_for": ["id_number"]}}
    ok = service_grade(item, c1, good)
    assert ok["outcome"]["critical_failures"] == [] and ok["score"] > 0
    bad = service_grade(item, c1, {**good, "2": {**good["2"], "flagged": False}})
    assert bad["outcome"]["critical_failures"] == ["R-FLAG@1"] and bad["score"] == 0 and not bad["outcome"]["passed"]


def service_grade(item, case_, records):
    from anvil.rlgym.zen_grading import service

    return service.grade_episode(item, PLAN, FACT_MAP, case_, records, {}, run_zen(), judge=lambda s, r, p: 1)
