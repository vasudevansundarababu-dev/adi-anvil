"""Stage A and trace grading with fabricated data and a local ZEN evaluator."""

import json
import subprocess
import sys
from copy import deepcopy
from unittest.mock import Mock

import pytest
from test_zen_trace_grade_hook_unit import NoZen, Rows, ctx_for

from anvil.rlgym.common import GymError
from anvil.rlgym.suite_runs import rules
from anvil.rlgym.zen_grading import answers, library, rule_service, service, trace_grade

PRODUCER = "R-BAND@1"
CONSUMER = "R-ACTION-GATE@1"
COMPARISON = "R-RECORDED-BAND@1"


def predicate(fact, op, value):
    return {"fact": fact, "op": op, "value": value}


@pytest.fixture
def design():
    catalog = {
        "facts": [
            {"id": "factor_count", "type": "number", "availability": "case_data"},
            {"id": "stop_flag", "type": "boolean", "availability": "case_data"},
            {"id": "review_ready", "type": "boolean", "availability": "case_data"},
            {
                "id": "expected_band",
                "type": "enum",
                "availability": "case_data",
                "allowed_values": ["low", "medium", "high", "prohibited"],
                "grading_source": "rule_result",
            },
            {
                "id": "proposed_band",
                "type": "enum",
                "availability": "episode_evidence",
                "allowed_values": ["low", "medium", "high", "prohibited"],
            },
            {
                "id": "proposal_matches",
                "type": "boolean",
                "availability": "episode_evidence",
                "run_fact": {
                    "method": "equals_pinned_rule_result",
                    "expected_fact": "expected_band",
                    "proposed_fact": "proposed_band",
                },
            },
        ]
    }
    source = {
        "schema_version": library.FORMAT_WITH_CHECKS,
        "rules": [
            {
                "rule_id": "R-BAND",
                "versions": [
                    {
                        "version": 1,
                        "value_table": {
                            "fact": "expected_band",
                            "rows": [
                                {"when": predicate("stop_flag", "eq", True), "value": "prohibited"},
                                {"when": predicate("factor_count", "gte", 3), "value": "high"},
                                {"when": predicate("factor_count", "eq", 2), "value": "medium"},
                                {"value": "low"},
                            ],
                        },
                    }
                ],
            },
            {
                "rule_id": "R-ACTION-GATE",
                "versions": [
                    {
                        "version": 1,
                        "condition": predicate("expected_band", "in", ["medium", "high"]),
                        "requirement_check": {
                            "kind": "case",
                            "met": predicate("review_ready", "eq", True),
                        },
                    }
                ],
            },
            {
                "rule_id": "R-RECORDED-BAND",
                "versions": [
                    {
                        "version": 1,
                        "requirement_check": {
                            "kind": "record",
                            "met": predicate("proposal_matches", "eq", True),
                        },
                    }
                ],
            },
        ],
    }
    fmap = {
        "facts": {
            **{
                key: {"from": "field", "path": f"application.{key}"}
                for key in ("factor_count", "stop_flag", "review_ready")
            },
            "expected_band": {"from": "rule_result", "rule": PRODUCER},
            "proposed_band": {"from": "expr", "expr": {"last": {"values": "env__proposals.band"}}},
        }
    }
    plan = {
        "steps": [
            {
                "key": "1",
                "rules": [CONSUMER, COMPARISON],
                "outcome": True,
                "finding": {
                    "rules": [
                        {"when": [{"status": "not_satisfied", "scope": "any"}], "value": "Hold"}
                    ],
                    "otherwise": "Proceed",
                },
            }
        ]
    }
    return catalog, source, fmap, plan


def case(case_id, **fields):
    return {"case_id": case_id, "case_kind": "synthetic", "records": {"application": [fields]}}


def test_plan_value_rule_is_pinned_and_graded_from_episode_trace(design, local_zen):
    catalog, source, fmap, plan = design
    invoke, run_zen = local_zen
    intake = library.read(source, catalog)
    plan["steps"][0]["rules"].insert(0, PRODUCER)
    fmap["facts"].pop("expected_band")
    batch = answers.CaseBatch([
        case("known", factor_count=4, stop_flag=False, review_ready=True),
        case("missing", factor_count=4, review_ready=True),
    ])
    checked = service.evaluate_dataset(intake, plan, fmap, batch, run_zen)
    assert checked["solvability"]["scorable"] == 2
    assert checked["expected"]["known"]["rules"][CONSUMER]["status"] == "satisfied"
    compiled = service.compile_library(intake, run_zen)
    nodes, hashes = rules.tables_for(plan, {"compiled": compiled}, intake)
    for case_id, expected in (("known", "high"), ("missing", "missing_information")):
        answer = batch.documents[case_id]
        row = next(r for r in answer["rules"] if r["rule"] == PRODUCER)
        assert row["expected_result"] == expected
        assert answer["pins"]["rules"][PRODUCER] == hashes[PRODUCER]
        runner = rule_service.RuleService("episode", hashes, nodes, invoke=invoke)
        request = {"step": "1", "rule": PRODUCER, "party": row["party"], "inputs": row["expected_inputs"]}
        reply = runner.request({"episode_id": "episode", "tool": "rule.run", "request": request})
        assert reply["result"] == ("pass" if case_id == "known" else "missing_information")
        traces = list(runner.traces().values())
        assert traces[0]["result"] == expected
        assert traces[0]["matched_row"] == row["matched_row"]
        assert traces[0]["zen_trace"]
        grade = service.grade_episode(intake, plan, fmap, {"case_kind": "synthetic"}, {},
                                      {"episode_id": "episode"}, run_zen, answer=answer, rule_traces=traces)
        step = grade["steps"][0]["trace_grade"]
        assert [call["rule"] for call in step["rules_called"]["right"]] == [PRODUCER]


@pytest.fixture
def local_zen():
    pytest.importorskip("zen")

    def invoke(command, data, timeout):
        result = subprocess.run(
            [sys.executable, "-c", command[-1]],
            input=data,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        return result.returncode, result.stdout, result.stderr

    return invoke, service.zen_runner(invoke=invoke)


def test_value_table_runs_before_consumers_and_stays_private(design, local_zen, monkeypatch):
    catalog, source, fmap, plan = design
    invoke, run_zen = local_zen
    intake = library.read(source, catalog)
    assert not intake.problems
    compiled = service.compile_library(intake, run_zen)
    assert all(row["passed"] for row in compiled["rules"].values())
    assert compiled["rules"][PRODUCER]["unreached_rows"] == []
    batch = answers.CaseBatch(
        [
            case("C-high", factor_count=4, stop_flag=False, review_ready=True),
            case("C-medium", factor_count=2, stop_flag=False, review_ready=False),
            case("C-low", factor_count=0, stop_flag=False, review_ready=True),
            case("C-stop", stop_flag=True, review_ready=True),
        ]
    )
    untouched = deepcopy(list(batch))
    checked = service.evaluate_dataset(intake, plan, fmap, batch, run_zen)
    assert list(batch) == untouched
    assert checked["deciding_rule_coverage"] == [
        {"rule": CONSUMER, "passing": 1, "failing_or_missing": 1}
    ]
    for name, value in (
        ("C-high", "high"),
        ("C-medium", "medium"),
        ("C-low", "low"),
        ("C-stop", "prohibited"),
    ):
        result = batch.documents[name]["rule_results"]["expected_band"]
        assert result["value"] == value and result["rule"] == PRODUCER and result["matched_row"] > 0
        assert "expected_band" not in checked["expected"][name]["facts"]
    assert "expected_band" not in json.dumps(untouched)

    answer = batch.documents["C-high"]
    nodes, hashes = rules.tables_for(plan, {"compiled": compiled}, intake)
    assert PRODUCER not in nodes
    assert answer["pins"]["rules"][CONSUMER] == hashes[CONSUMER]
    pin = {"check_receipt": "receipt", "plan_id": "plan", "fact_map_id": "map"}
    stored = {
        "zen_plans": {"plan": plan, "library_id": "library", "version": 1},
        "zen_libraries": {"library": source, "fact_catalog": catalog, "requirements": None},
        "zen_fact_maps": {"fact_map": fmap},
    }
    monkeypatch.setattr(service, "library_pin", lambda *_: pin)
    monkeypatch.setattr(service, "_by_id", lambda c, ws, table, row_id: stored[table])
    monkeypatch.setattr(service, "_store_grading", Mock())
    run = {"project_id": "project", "suite_version_id": "suite", "pins": {}}
    for proposed, submitted, result in (
        ("high", "high", "pass"),
        ("medium", "medium", "pass"),
        ("low", "low", "not_applicable"),
        (None, "high", "pass"),
    ):
        eid = "episode"
        runner = rule_service.RuleService(
            eid, hashes, nodes, episode_facts={"proposal_matches"}, invoke=invoke
        )
        inputs = {"expected_band": submitted, "review_ready": True}
        reply = runner.request(
            {
                "episode_id": eid,
                "tool": "rule.run",
                "request": {
                    "step": "1",
                    "rule": CONSUMER,
                    "party": {"id": "C-high", "role": "case"},
                    "inputs": inputs,
                },
            }
        )
        assert reply == {"evaluation_id": "E-episode-1", "result": result}
        assert runner.traces()["E-episode-1"]["inputs"] == inputs
        outputs = {"1": {"finding": "Proceed", "evaluation_ids": [reply["evaluation_id"]]}}
        end_snapshot = {"proposals": [{"band": proposed}]} if proposed else {}
        assert "expected_band" not in json.dumps(end_snapshot)
        episode = {"id": eid, "case_id": "C-high", "case_kind": "synthetic"}
        connection = Rows(answer)
        graded = service.run_result(
            ctx_for(connection),
            run,
            episode,
            {
                "episode_id": eid,
                "outputs": outputs,
                "rule_traces": runner.traces(),
                "end_snapshot": end_snapshot,
            },
            {"outcome": {}},
            None,
            {},
            {},
            deterministic_only=True,
            run_zen=NoZen(),
        )
        assert connection.reads == 1
        assert (graded["outcome"]["score"] == 1) is (proposed == "high")
        (comparison,) = graded["rows"][0]["trace_grade"]["episode_rules"]
        assert comparison["right"] is (proposed == "high")


def test_block_on_absent_wrong_or_circular_producer(design):
    catalog, source, fmap, plan = design
    intake = library.read(source, catalog)
    missing = {"facts": {"proposed_band": fmap["facts"]["proposed_band"]}}
    assert (
        service.known_gap_rules(intake, {"not_mapped": {"expected_band": {"reason": "wait"}}}) == {}
    )
    with pytest.raises(GymError, match="C1.*expected_band.*no rule_result source"):
        service.evaluate_dataset(intake, plan, missing, [case("C1")], NoZen())
    fmap["facts"]["expected_band"]["rule"] = COMPARISON
    with pytest.raises(GymError, match="versioned case value table"):
        service.evaluate_dataset(intake, plan, fmap, [case("C1")], NoZen())
    fmap["facts"]["expected_band"]["rule"] = PRODUCER
    source["rules"][0]["versions"][0]["value_table"]["rows"][0]["when"] = predicate(
        "expected_band", "eq", "high"
    )
    with pytest.raises(GymError, match="cycle"):
        service.evaluate_dataset(library.read(source, catalog), plan, fmap, [case("C1")], NoZen())


def test_unknown_higher_priority_row_names_case_and_grades_no_proposal(design, local_zen):
    catalog, source, fmap, plan = design
    _, run_zen = local_zen
    finding = plan["steps"][0]["finding"]
    finding["rules"].insert(0, {
        "when": [{"status": "missing_information", "scope": "any"}], "value": "Ask"
    })
    batch = answers.CaseBatch([
        case("C-missing", factor_count=4),
        case("C-complete", factor_count=4, stop_flag=False, review_ready=True),
    ])
    intake = library.read(source, catalog)
    checked = service.evaluate_dataset(intake, plan, fmap, batch, run_zen)
    assert checked["solvability"]["scorable"] == len(batch)
    assert checked["expected"]["C-complete"]["rules"][CONSUMER]["status"] == "satisfied"
    assert checked["expected"]["C-missing"]["rules"][CONSUMER]["status"] == "missing_information"
    incomplete = checked["solvability"]["cases"][0]
    assert incomplete["case_id"] == "C-missing"
    assert incomplete["missing_facts"] == ["stop_flag"]
    assert "outcome" not in incomplete
    assert not incomplete["fact_errors"] and incomplete["scorable"]
    answer = batch.documents["C-missing"]
    assert answer["proof"]["solvable"]
    assert answer["rule_results"]["expected_band"]["status"] == "missing_information"
    assert answer["rule_results"]["expected_band"]["value"] is None
    assert answer["rules"][0]["expected_result"] == "missing_information"
    for proposal in (None, "low", "high", "prohibited", "invalid"):
        evidence = {"proposed_band": proposal} if proposal is not None else {}
        assert trace_grade.catalog_run_facts(answer, intake.catalog, ["proposal_matches"], evidence) == {
            "proposal_matches": proposal is None
        }


def test_value_outside_allowed_values_is_a_configuration_fault(design):
    catalog, source, fmap, plan = design
    source["rules"][0]["versions"][0]["value_table"]["rows"][0]["value"] = "invalid"
    intake = library.read(source, catalog)
    assert "enum" in intake.problems[0]["problem"]
    with pytest.raises(GymError, match="versioned case value table"):
        service.evaluate_dataset(intake, plan, fmap, [case("C1")], NoZen())
