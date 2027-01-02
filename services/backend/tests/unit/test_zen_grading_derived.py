"""Derived facts as data (ZEN expressions over the case), chained facts, findings on fact values, the party
collection and the business-day calendar: what lets a new use case need screens and data only, no code.

The ZEN tests run the RL Gym's own pinned offline verifier image (no network) and skip without it.
"""

import copy
import json
import pathlib
import subprocess

import pytest
from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS, case, zen_available

from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import expressions, facts, grader, library

needs_zen = pytest.mark.skipif(not zen_available(), reason="The offline ZEN verifier image is not built here")
FIXTURE = json.loads((pathlib.Path(__file__).parent / "fixtures/zen_grading_aggregate_facts.json").read_text())
FAKE_MANIFEST = {"id": "fixture", "version": "1", "image": "fixture"}


def _catalog(ids, availability="case_data"):
    expected = FIXTURE["expected"]
    kind = {bool: "boolean", int: "number", float: "number"}
    return {f: {"id": f, "type": kind.get(type(expected[f]), "string"), "availability": availability} for f in ids}


@needs_zen
def test_aggregate_facts_from_the_canonical_map_are_data_not_code():
    """At least 16 of the derived facts the library session mapped to aml@5 and kyc@3/4 fields (sums, ratios, groups per
    person and business day, periods, business days) are worked out from ZEN expressions in the fact map."""
    case_ids = list(FIXTURE["facts"])
    assert len(case_ids) >= 16
    catalog = _catalog(case_ids)
    fmap = {"calendar": FIXTURE["calendar"],
            "facts": {f: {"from": "expression", "expression": e} for f, e in FIXTURE["facts"].items()}}
    assert facts.check_map(fmap, catalog) == []
    item = {"facts": {}, "context": {"records": FIXTURE["records"]}}
    errors = facts.resolve(fmap, catalog, [item], evaluate=expressions.zen_expressions())
    assert errors == []
    for fact in case_ids:
        want, got = FIXTURE["expected"][fact], item["facts"].get(fact)
        assert got == pytest.approx(want, rel=1e-4) if isinstance(want, (int, float)) and not isinstance(want, bool) \
            else got == want, fact


@needs_zen
def test_time_between_trace_events_is_a_run_fact_expression():
    catalog = _catalog(FIXTURE["run_facts"], "episode_evidence")
    fmap = {"facts": {f: {"from": "expression", "expression": e} for f, e in FIXTURE["run_facts"].items()}}
    item = {"facts": {}, "context": {"trace": FIXTURE["trace"], "steps": FIXTURE["steps"]}}
    facts.resolve(fmap, catalog, [item], evaluate=expressions.zen_expressions())
    assert item["facts"]["agent_hours_to_aml_referral"] == 24


@needs_zen
def test_an_absent_expression_value_leaves_only_its_fact_unknown():
    catalog = {"a": {"type": "number", "availability": "case_data"}, "b": {"type": "number", "availability": "case_data"}}
    fmap = {"facts": {"a": {"from": "expression", "expression": "records.nothing[0].x"},
                      "b": {"from": "expression", "expression": "len(records.rows)"}}}
    item = {"facts": {}, "context": {"records": {"rows": [1, 2]}}}
    facts.resolve(fmap, catalog, [item], evaluate=expressions.zen_expressions())
    assert item["facts"] == {"b": 2}


@needs_zen
def test_zen_expression_error_is_distinct_from_a_null_result():
    evaluate = expressions.zen_expressions()
    [reply] = evaluate([{"expressions": {"invalid": "not-valid(", "absent": "null", "valid": "2"}, "context": {}}])
    assert reply["values"] == {"absent": None, "valid": 2}
    assert set(reply["errors"]) == {"invalid"} and reply["errors"]["invalid"]


@pytest.mark.parametrize("reply", [
    {"values": {}, "errors": {}},
    {"values": {"a": 1}, "errors": {"a": "duplicate"}},
    {"values": {"a": 1}, "errors": {"extra": "unexpected"}},
    {"values": {}, "errors": {"a": None}},
])
def test_expression_batch_rejects_invalid_fact_results(reply):
    def invoke(command, stdin, timeout):
        return 0, json.dumps(reply).encode(), b""

    evaluate = expressions.zen_expressions(invoke, manifest=FAKE_MANIFEST)
    with pytest.raises(GymError, match="offline ZEN"):
        evaluate([{"expressions": {"a": "1"}, "context": {}}])


def _fake_evaluate(jobs):
    """Stand-in for ZEN in the pure tests: expressions here are 'facts.<x> + n' only."""
    out = []
    for job in jobs:
        values = {}
        for key, expression in job["expressions"].items():
            name, _, n = expression.removeprefix("facts.").partition(" + ")
            if name in job["context"]["facts"]:
                values[key] = job["context"]["facts"][name] + int(n)
        out.append({"values": values, "errors": {}})
    return out


def test_chained_facts_run_in_dependency_order_and_cycles_are_refused():
    catalog = {k: {"type": "number", "availability": "case_data"} for k in ("base", "one", "two", "three")}
    fmap = {"facts": {"base": {"from": "setup", "value": 1},
                      "three": {"from": "expression", "expression": "facts.two + 1"},
                      "one": {"from": "expression", "expression": "facts.base + 1"},
                      "two": {"from": "expression", "expression": "facts.one + 1"}}}
    layers, cycle = facts.chain_order(fmap, catalog)
    assert layers == [["one"], ["two"], ["three"]] and cycle is None
    item = {"facts": facts.case_facts(fmap, catalog, {}), "context": {}}
    facts.resolve(fmap, catalog, [item], evaluate=_fake_evaluate)
    assert item["facts"] == {"base": 1, "one": 2, "two": 3, "three": 4}
    loop = copy.deepcopy(fmap)
    loop["facts"]["one"]["expression"] = "facts.three + 1"
    problems = facts.check_map(loop, catalog)
    assert any("cycle" in p["problem"] and "one" in p["problem"] for p in problems)
    with pytest.raises(facts.FactMapError):
        facts.resolve(loop, catalog, [item], evaluate=_fake_evaluate)


def test_expression_errors_are_reported_only_on_the_affected_case():
    from anvil.rlgym.zen_grading import service

    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    fmap = {**FACT_MAP, "facts": {**FACT_MAP["facts"],
        "proof_age_days": {"from": "expression", "expression": "records.age"},
    }}

    def evaluate(jobs):
        return [
            {"values": {}, "errors": {"proof_age_days": "Could not read age"}}
            if "age" not in job["context"]["records"]
            else {"values": {"proof_age_days": job["context"]["records"]["age"]}, "errors": {}}
            for job in jobs
        ]

    cases = [case("missing"), {**case("present"), "records": {"age": 30}}]
    missing, present = service._case_inputs(intake, fmap, cases, evaluate)
    assert "proof_age_days" not in missing["facts"]
    assert missing["fact_errors"] == [{"fact": "proof_age_days", "error": "Could not read age"}]
    assert present["facts"]["proof_age_days"] == 30
    assert present["fact_errors"] == []


def test_library_derived_facts_are_worked_out_without_a_map_entry():
    lib = copy.deepcopy(LIBRARY)
    cat = copy.deepcopy(CATALOG)
    cat["facts"].append({"id": "minor_without_guardian", "type": "boolean", "availability": "case_data"})
    lib["derived_facts"] = [{"id": "minor_without_guardian", "type": "boolean", "defined_by": {"rule_id": "R-GUARDIAN",
                             "version": 1}, "definition": {"all": [{"fact": "applicant_age", "op": "lt", "value": 18},
                                                                   {"fact": "guardian_present", "op": "eq", "value": False}]}}]
    intake = library.read(lib, cat, REQUIREMENTS)
    assert set(intake.derived) == {"minor_without_guardian"}
    assert facts.unmapped(FACT_MAP, ["minor_without_guardian"], intake.derived) == []
    known = {"facts": facts.case_facts(FACT_MAP, intake.catalog, case("c", born="2012-01-01", guardian=True)["records"]),
             "context": {}}
    unknown = {"facts": facts.case_facts(FACT_MAP, intake.catalog, case("d", born="2012-01-01")["records"]),
               "context": {}}
    facts.resolve(FACT_MAP, intake.catalog, [known, unknown], derived=intake.derived)
    assert known["facts"]["minor_without_guardian"] is False
    assert "minor_without_guardian" not in unknown["facts"], "a definition that can't be decided gives no value"


def test_calendar_and_party_collection_are_checked_settings():
    catalog = {f["id"]: f for f in CATALOG["facts"]}
    bad = {**FACT_MAP, "calendar": {"holidays": ["not a date"], "weekend": [8]}, "party_collection": ""}
    problems = {p["problem"] for p in facts.check_map(bad, catalog)}
    assert any("Holiday" in p for p in problems) and any("Weekend" in p for p in problems)
    assert any("collection" in p for p in problems)
    days = expressions.calendar_context({"from": "2026-11-23", "to": "2026-11-29", "holidays": ["2026-11-26"]})
    assert len(days["business_days"]) == 4, "Mon to Fri less the holiday"


def test_party_collection_comes_from_the_map():
    from anvil.rlgym.zen_grading import service

    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    records = case("c")["records"]
    records["people"] = [{"tax_id": "1", "born_on": "1990-01-01"}, {"tax_id": None, "born_on": "2012-01-01"}]
    without = service._case_inputs(intake, FACT_MAP, [{"case_id": "c", "case_kind": "adult", "records": records}])[0]
    assert "parties" not in without, "no party collection named: rules are checked once per case"
    named = service._case_inputs(intake, {**FACT_MAP, "party_collection": "people"},
                                 [{"case_id": "c", "case_kind": "adult", "records": records}])[0]
    assert [p.get("applicant_age") for p in named["parties"]] == [36, 14]


@needs_zen
def test_a_finding_can_read_a_fact_value():
    from anvil.rlgym.zen_grading import service

    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    plan = copy.deepcopy(PLAN)
    plan["steps"][1]["finding"]["rules"].insert(0, {"when": [{"fact": "applicant_age", "op": "lt", "value": 18}],
                                                    "value": "Refer a minor"})
    assert grader.check_plan(plan, set(intake.all_keys), intake.catalog) == []
    bad = copy.deepcopy(plan)
    bad["steps"][1]["finding"]["rules"][0]["when"][0]["fact"] = "nope"
    assert grader.check_plan(bad, set(intake.all_keys), intake.catalog)
    rules = {r.key: r for r in intake.rules}
    items = service._case_inputs(intake, FACT_MAP, [case("minor", born="2012-01-01", guardian=True), case("adult")])
    exp = grader.expected(plan, rules, intake.catalog, items, service.zen_runner(), many=intake.many)
    assert exp["minor"]["steps"]["2"]["finding"] == "Refer a minor"
    assert exp["adult"]["steps"]["2"]["finding"] == "Approve"
    assert "applicant_age" in service.needed_facts(intake, plan)


def test_a_mapped_derived_fact_does_not_need_its_definition_inputs():
    from anvil.rlgym.zen_grading import service

    lib = copy.deepcopy(LIBRARY)
    cat = copy.deepcopy(CATALOG)
    cat["facts"] += [{"id": "flag", "type": "boolean", "availability": "case_data"},
                     {"id": "hidden_input", "type": "boolean", "availability": "case_data"}]
    lib["derived_facts"] = [{"id": "flag", "type": "boolean", "defined_by": {"rule_id": "R-FLAG", "version": 1},
                             "definition": {"fact": "hidden_input", "op": "eq", "value": True}}]
    plan = copy.deepcopy(PLAN)
    requirements = copy.deepcopy(REQUIREMENTS)
    requirements["requirements"]["R-ID-NUMBER@1"]["met"] = {"fact": "flag", "op": "eq", "value": True}
    intake = library.read(lib, cat, requirements)
    assert "hidden_input" in service.needed_facts(intake, plan), "the library's definition is used: its input is needed"
    mapped = {**FACT_MAP, "facts": {**FACT_MAP["facts"], "flag": {"from": "setup", "value": False}}}
    assert "hidden_input" not in service.needed_facts(intake, plan, mapped), "the map gives it a source of its own"


def test_export_associations_read_the_agreed_v4_shape():
    from anvil.rlgym.zen_grading import service

    document = {"tasks": [{"task_id": "t1", "steps": [
        {"key": "1", "name": "Collect", "rules": [{"rule_id": "R-ID-NUMBER", "version": 1, "applies_to": "applicant",
                                                    "rationale": "ID number collected"}]},
        {"key": "2", "name": "Decide", "rules": []}]}]}
    assert service.export_associations(document) == {"1": ["R-ID-NUMBER@1"]}


def _ownership(edges, parties):
    return {"entity": [{"party_id": "E"}], "ownership_edge": [{"owned": a, "owner": b, "pct": p} for a, b, p in edges],
            "parties": [{"party_id": k, "kind": v} for k, v in parties.items()]}


TRUST = {"from": "path", "relation": "ownership_edge", "edge": {"from": "owned", "to": "owner", "value": "pct"},
         "source": {"path": "entity.party_id"}, "target": {"collection": "parties", "key": "party_id",
                                                             "where": {"kind": "trust"}},
         "combine": "product", "scale": 100, "then": "sum", "max_depth": 10}


def test_path_aggregate_three_tier_trust():
    """E -> H1 (50%) -> H2 (60%) -> trust T (80%), and E -> T (10%) directly: 0.5 x 0.6 x 0.8 = 24%, plus 10% = 34%."""
    records = _ownership([("E", "H1", 50), ("H1", "H2", 60), ("H2", "T", 80), ("E", "T", 10)],
                         {"H1": "company", "H2": "company", "T": "trust"})
    assert facts.path_aggregate(records, TRUST) == pytest.approx(34)
    assert facts.check_path(TRUST) == []


def test_path_aggregate_natural_persons_per_target():
    """Each natural person's effective ownership (paths summed per person), then the largest: P1 = 30% + 20% = 50%."""
    records = _ownership([("E", "H", 60), ("H", "P1", 50), ("H", "P2", 50), ("E", "P1", 20), ("E", "P3", 20)],
                         {"H": "company", "P1": "natural_person", "P2": "natural_person", "P3": "natural_person"})
    entry = {**TRUST, "target": {"collection": "parties", "key": "party_id", "where": {"kind": "natural_person"}},
             "per_target": "sum", "then": "max"}
    assert facts.path_aggregate(records, entry) == pytest.approx(50)
    assert facts.path_aggregate(records, {**entry, "then": "count_targets"}) == 3


def test_path_aggregate_refuses_a_cycle_on_a_path_to_a_target_and_names_it():
    """A ↔ B, and B owns part of the trust: endless paths reach the target, so the fact is refused, naming the cycle."""
    records = _ownership([("E", "A", 50), ("A", "B", 50), ("B", "A", 50), ("B", "T", 40)],
                         {"A": "company", "B": "company", "T": "trust"})
    with pytest.raises(facts.FactMapError) as refused:
        facts.path_aggregate(records, TRUST)
    assert "A → B → A" in str(refused.value)
    catalog = {"trust_effective_pct": {"type": "number", "availability": "case_data"}}
    errors = []
    got = facts.case_facts({"facts": {"trust_effective_pct": TRUST}}, catalog, records, errors=errors)
    assert got == {} and "cycle" in errors[0]["error"], "the fact has no value and the cycle is reported"


def test_path_aggregate_skips_a_cycle_that_reaches_no_target():
    """Review fix 6: C ↔ D is reachable from E but leads to no trust, so it is skipped; E → T (10%) still counts."""
    records = _ownership([("E", "T", 10), ("E", "C", 50), ("C", "D", 50), ("D", "C", 50)],
                         {"C": "company", "D": "company", "T": "trust"})
    assert facts.path_aggregate(records, TRUST) == pytest.approx(10)
    # Without a target, a path ends at a node with no owner: a pure cycle has none, so it is skipped too.
    assert facts.path_aggregate(_ownership([("E", "A", 50), ("A", "B", 50), ("B", "A", 50), ("E", "Z", 30)],
                                           {"A": "company", "B": "company", "Z": "company"}),
                                {**TRUST, "target": None}) == pytest.approx(30)


def _wide(layers, width):
    edges, prev = [], ["E"]
    for n in range(layers):
        layer = [f"L{n}_{k}" for k in range(width)]
        edges += [(a, b, 50) for a in prev for b in layer]
        prev = layer
    return _ownership(edges, {node: "company" for node in prev})


def test_path_aggregate_stops_at_the_path_cap_and_the_time_budget():
    """Review fix 5: a 7-layer, 6-wide graph has 6^7 paths; the fact stops with a reason instead of running away."""
    records = _wide(7, 6)
    entry = {**TRUST, "target": None, "then": "count"}
    with pytest.raises(facts.FactMapError) as capped:
        facts.path_aggregate(records, {**entry, "max_paths": 500})
    assert "max_paths" in str(capped.value)
    with pytest.raises(facts.FactMapError) as slow:
        facts.path_aggregate(records, {**entry, "max_paths": 100_000, "time_budget_ms": 1})
    assert "time_budget_ms" in str(slow.value) or "max_paths" in str(slow.value)
    assert facts.path_aggregate(_wide(3, 3), {**entry}) == 27, "a small graph is unaffected"
    assert facts.check_path({**TRUST, "max_paths": 0}) and facts.check_path({**TRUST, "time_budget_ms": 10**6})
    catalog = {"reach": {"type": "number", "availability": "case_data"}}
    errors = []
    got = facts.case_facts({"facts": {"reach": {**entry, "max_paths": 500}}}, catalog, records, errors=errors)
    assert got == {} and "max_paths" in errors[0]["error"], "unknown, with the reason"


def test_booleans_are_parsed_strictly():
    """Review fix 4: "false", "N", "no" are false (not true); anything not a clear yes or no is unknown."""
    item = {"type": "boolean"}
    for raw in ("false", "False", "N", "no", 0, "0"):
        assert facts._typed(raw, item) is False, raw
    for raw in ("true", "Y", "yes", 1, "1"):
        assert facts._typed(raw, item) is True, raw
    for raw in ("maybe", "", 2, "-"):
        assert facts._typed(raw, item) is None, raw


def test_expression_references_any_case_and_brackets():
    """Review fix 8: facts.<id> in any case and facts["id"] are both dependencies."""
    assert expressions.references('facts.Cash_Total + facts["ach-returns"] + facts[\'x\'] + facts.lower') == [
        "Cash_Total", "ach-returns", "lower", "x"]


@pytest.mark.parametrize("failure", ["timeout", "exit", "bad_json", "incomplete"])
def test_failed_expression_batch_refuses_the_entire_evaluation(failure):
    calls = []

    def invoke(command, stdin, timeout):
        calls.append(stdin)
        if len(calls) == 1:
            return 0, b'{"values":{"a":1},"errors":{}}\n', b""
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, timeout)
        if failure == "exit":
            return 137, b"", b""
        return 0, b"invalid" if failure == "bad_json" else b"", b""

    evaluate = expressions.zen_expressions(invoke, batch=1, manifest=FAKE_MANIFEST)
    with pytest.raises(GymError, match="offline ZEN") as failure_info:
        evaluate([{"expressions": {"a": "1"}, "context": {}},
                  {"expressions": {"b": "2"}, "context": {}}])
    assert failure_info.value.code == "CONTENT_BLOCKED"
    assert len(calls) == 2


def test_expression_batches_keep_the_full_context(monkeypatch):
    jobs = [{"expressions": {"result": "len(records.rows) + facts.total"},
             "context": {"records": {"rows": ["x" * 128]}, "facts": {"total": n}}} for n in range(3)]
    delivered = []

    def invoke(command, stdin, timeout):
        [job] = [json.loads(line) for line in stdin.splitlines()]
        delivered.append(job)
        return 0, b'{"values":{"result":1},"errors":{}}\n', b""

    monkeypatch.setattr(expressions, "MAX_BATCH_BYTES", 350)
    assert len(expressions.zen_expressions(invoke, manifest=FAKE_MANIFEST)(jobs)) == len(jobs)
    assert delivered == jobs


def test_calendar_range_is_bounded():
    """Review fix 7: the business-day calendar covers at most 20 years."""
    assert expressions.check_calendar({"from": "1900-01-01", "to": "2100-01-01"})
    assert expressions.check_calendar({"from": "2024-01-01", "to": "2030-12-31"}) == []
    days = expressions.calendar_context({"from": "1900-01-01", "to": "2100-01-01"})["business_days"]
    assert len(days) < 366 * 21


def test_path_aggregate_network_hops_and_fan_out_with_a_depth_cap():
    """A counterparty network: fewest hops to a flagged party, and parties reached within 2 hops."""
    records = {"customer": [{"id": "C"}],
               "payment_edge": [{"payer": a, "payee": b} for a, b in
                                [("C", "X"), ("X", "Y"), ("Y", "Z"), ("C", "W"), ("W", "Z")]],
               "counterparty": [{"id": "Z", "flagged": True}, {"id": "W", "flagged": False}]}
    base = {"from": "path", "relation": "payment_edge", "edge": {"from": "payer", "to": "payee"},
            "source": {"path": "customer.id"}, "combine": "count", "max_depth": 5}
    hops = {**base, "target": {"collection": "counterparty", "key": "id", "where": {"flagged": True}}, "then": "min"}
    assert facts.check_path(hops) == []
    assert facts.path_aggregate(records, hops) == 2, "C -> W -> Z"
    fan_out = {**base, "target": "any", "then": "count_targets", "max_depth": 2}
    assert facts.path_aggregate(records, fan_out) == 4, "X and W in one hop, Y and Z in two"
    assert facts.path_aggregate(records, {**fan_out, "max_depth": 1}) == 2
    capped = {**hops, "max_depth": 1}
    assert facts.path_aggregate(records, capped) is None, "no flagged party within 1 hop"


# --- what grading reads from an Authoring export --------------------------------------------------------------

def test_export_brief_and_requests_are_read_generically():
    from anvil.rlgym.zen_grading import service

    document = {"setup_brief": {"revision": 3, "content_sha256": "c" * 64, "content": {
        "steps": {"Step A": {"meaning": "m", "findingValues": ["Yes", "No"], "notInSop": True,
                             "values": [{"name": "Limit", "value": "5", "unit": "days", "source": "SOP 2"}, {"x": 1}]},
                  "Step B": "not an object"},
        "routing": {"timeZone": "Europe/London"}}},
        "data_requests": [{"schema_version": "adi.forge.coverage-situation.v1", "task_id": "t", "situation": 1,
                           "cases": 4, "facts": [{"fact": "f", "value": 1}, {"value": 2}]},
                          {"schema_version": "something.else"}]}
    brief = service.export_brief(document)
    assert brief["time_zone"] == "Europe/London" and list(brief["steps"]) == ["Step A"]
    assert brief["steps"]["Step A"]["named_values"] == [{"name": "Limit", "value": "5", "unit": "days", "source": "SOP 2"}]
    assert service.export_brief({}) is None
    asks = service.export_data_requests(document)
    assert len(asks) == 1 and asks[0]["facts"] == [{"fact": "f", "value": 1}] and asks[0]["source"] == "authoring"

    assert brief["steps"]["Step A"]["finding_values"] == ["Yes", "No"]

    catalog = {"limit_days": {"type": "number"}}
    fmap, filled, sources = service.fill_from_brief(
        {"facts": {"limit_days": {"from": "setup", "named": "Limit"}}}, brief, catalog
    )
    assert fmap["facts"]["limit_days"]["value"] == 5 and fmap["calendar"] == {"time_zone": "Europe/London"}
    assert fmap["facts"]["limit_days"]["source"] == "Setup brief: Limit (days)" and len(filled) == 2
    assert sources == {}
    kept, _, _ = service.fill_from_brief({"facts": {}, "calendar": {"time_zone": "UTC"}}, brief, catalog)
    assert kept["calendar"]["time_zone"] == "UTC", "the map's own time zone stays"


def test_fact_map_save_copies_typed_setup_values_and_records_sources(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from anvil.rlgym.zen_grading import service

    brief = service.export_brief({"setup_brief": {"revision": 2, "content_sha256": "a" * 64, "content": {
        "steps": {"Review": {"values": [
            {"name": "Cutoff", "value": "7.5", "unit": "points"},
            {"name": "Checks", "value": '["First", "Second"]'},
            {"name": "Regions", "value": ["East", "West"]},
            {"name": "Hold", "value": "false"},
            {"name": "Code", "value": "007"},
        ]}},
    }}})
    fact_map = {
        "facts": {"cutoff": {"from": "expr", "expr": {"setup": "limit"}}},
        "setup": {
            "limit": {"named": "Cutoff"}, "checks": {"named": "Checks"}, "regions": {"named": "Regions"},
            "hold": {"named": "Hold"}, "code": {"named": "Code"},
            "literal": "3", "unset": None, "object": {"named": "literal label", "extra": True},
        },
    }
    before = copy.deepcopy(fact_map)
    catalog = {"cutoff": {"type": "number", "availability": "case_data"}}
    monkeypatch.setattr(service, "_state", lambda *args: {"library": {}})
    monkeypatch.setattr(service, "_intake", lambda _: SimpleNamespace(catalog=catalog, derived={}))
    monkeypatch.setattr(service, "export_summary", lambda *args: {"brief": brief})
    audit = Mock()
    monkeypatch.setattr(service, "audit", audit)
    ctx = SimpleNamespace(c=Mock(), ws="workspace", actor=SimpleNamespace(id="operator", name="Operator"))
    ctx.c.execute.return_value.fetchone.return_value = {"id": "map-version"}

    result = service._save_fact_map(ctx, "project", {"fact_map": fact_map})

    assert result == {"id": "map-version", "from_setup_brief": [
        "setup.limit", "setup.checks", "setup.regions", "setup.hold", "setup.code",
    ]}
    saved = ctx.c.execute.call_args.args[1][2].obj
    assert saved["setup"] == {
        "limit": 7.5, "checks": ["First", "Second"], "regions": ["East", "West"], "hold": False, "code": "007",
        "literal": "3", "unset": None, "object": {"named": "literal label", "extra": True},
    }
    assert facts.case_facts(saved, catalog, {}) == {"cutoff": 7.5}
    assert audit.call_args.kwargs["details"] == {
        "fact_map_id": "map-version", "setup_brief_revision": 2, "setup_brief_sha256": "a" * 64,
        "setup_sources": {"limit": "Setup brief: Cutoff (points)", "checks": "Setup brief: Checks",
                          "regions": "Setup brief: Regions", "hold": "Setup brief: Hold", "code": "Setup brief: Code"},
    }
    assert fact_map == before


def test_missing_setup_name_blocks_upload_and_export_with_an_existing_map(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from anvil.rlgym.zen_grading import service

    previous = {"facts": {}, "setup": {"limit": None}}
    incoming = {"facts": {}, "setup": {"limit": {"named": "Missing limit"}}}
    monkeypatch.setattr(service, "_state", lambda *args: {"library": {}, "fact_map": {"fact_map": previous}})
    monkeypatch.setattr(service, "_intake", lambda _: SimpleNamespace(catalog={}, derived={}))
    monkeypatch.setattr(service, "export_summary", lambda *args: None)
    ctx = SimpleNamespace(c=Mock(), ws="workspace")
    audit = Mock()
    monkeypatch.setattr(service, "audit", audit)
    message = "setup.limit: the Setup brief has no named value 'Missing limit'."

    with pytest.raises(service.GymError) as exc:
        service._save_fact_map(ctx, "project", {"fact_map": incoming})
    assert exc.value.message == message
    item = {"map": incoming, "sha256": service.jcs_sha256(incoming)}
    assert service._fact_map_from_export(ctx, "project", item, None) == {"saved": False, "message": message}
    ctx.c.execute.assert_not_called()
    audit.assert_not_called()


def test_coverage_situations_carry_no_free_text_and_take_date_ranges():
    """Authoring's export (20 Dec): a data request has no note, and a date fact's value may be a range {from, to}."""
    from anvil.rlgym.zen_grading import scenario, service

    asks = service.export_data_requests({"data_requests": [
        {"schema_version": "adi.forge.coverage-situation.v1", "task_id": "t", "situation": 1, "cases": 2,
         "facts": [{"fact": "opened_on", "value": {"from": "2026-01-01", "to": "2026-03-31"}}],
         "note": "an older export's free text is not carried"}]})
    assert "note" not in asks[0] and asks[0]["facts"][0]["value"] == {"from": "2026-01-01", "to": "2026-03-31"}
    date_fact = {"type": "date"}
    assert scenario._typed({"from": "2026-01-01", "to": "2026-03-31"}, date_fact) == {"from": "2026-01-01",
                                                                                     "to": "2026-03-31"}
    assert scenario._typed("2026-02-01", date_fact) == "2026-02-01"
    for bad in ({"from": "2026-04-01", "to": "2026-03-31"}, {"from": "2026-01-01"}, "2026-02-30", "soon",
                {"from": "2026-01-01", "to": "2026-02-01", "x": 1}):
        with pytest.raises(scenario.ScenarioError):
            scenario._typed(bad, date_fact)
    with pytest.raises(scenario.ScenarioError):
        scenario._typed({"from": "2026-01-01", "to": "2026-03-31"}, {"type": "string"})
    words = scenario.describe({"facts": [{"fact": "opened_on", "value": {"from": "2026-01-01", "to": "2026-03-31"}}]},
                              {"opened_on": {"label": "Account opened on"}})
    assert words == "Cases where Account opened on: from 2026-01-01 to 2026-03-31."



def test_counting_nodes_reached_needs_no_cycle_refusal():
    """Re-check: with target "any", counting distinct nodes reached uses a visited set, so a cycle is fine; a value
    folded along paths through the cycle is still refused."""
    edges = _ownership([("E", "A", 50), ("A", "B", 50), ("B", "A", 50), ("A", "C", 50)],
                       {"A": "company", "B": "company", "C": "company"})
    fan_out = {**TRUST, "target": "any", "then": "count_targets", "combine": "count"}
    assert facts.path_aggregate(edges, fan_out) == 3, "A, B and C, each once"
    assert facts.path_aggregate(edges, {**fan_out, "max_depth": 1}) == 1, "within one hop: A"
    with pytest.raises(facts.FactMapError):
        facts.path_aggregate(edges, {**TRUST, "target": "any", "then": "sum"})


def test_expressions_stop_at_the_checks_runs_overall_budget(monkeypatch):
    from types import SimpleNamespace

    now = 0
    timeouts = []

    def invoke(command, stdin, timeout):
        nonlocal now
        timeouts.append(timeout)
        now += 3
        return 0, b'{"values":{"a":1},"errors":{}}\n', b""

    monkeypatch.setattr(expressions, "time", SimpleNamespace(monotonic=lambda: now))
    evaluate = expressions.zen_expressions(invoke, manifest=FAKE_MANIFEST)
    evaluate.start(5)
    now += 10  # Other check work does not consume the expression budget.
    jobs = [{"expressions": {"a": "1"}, "context": {}}]
    assert evaluate(jobs)[0]["values"] == {"a": 1}
    with pytest.raises(GymError, match="expression time budget"):
        evaluate(jobs)
    assert timeouts == [5, 2]  # A valid result arriving after the budget still fails.
    problems = facts.check_map({"facts": {}, "expression_budget_s": 0}, {})
    assert any(p["fact"] == "expression_budget_s" for p in problems)
