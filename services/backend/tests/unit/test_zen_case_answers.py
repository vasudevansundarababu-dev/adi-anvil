"""Stage A uses made-up records and the pinned ZEN Python binding."""

import copy
import json
from types import SimpleNamespace

import pytest
from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS, case

from anvil.rlgym.catalog.grading_link_models import verified
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import answers, compiler, library, service


def test_stage_a_routes_requirement_free_versions_without_excusing_invalid_requirements():
    source = copy.deepcopy(LIBRARY)
    source["rules"] += [
        {"rule_id": "R-GUIDE", "versions": [
            {"version": 1, "text": "Consider the documented context."},
            {"version": 2, "requirement_check": {"kind": "case", "met": {}}},
        ]},
    ]
    intake = library.read(source, CATALOG, REQUIREMENTS)
    plan = {"steps": [{"key": "end", "outcome": True, "finding": {"otherwise": "Ready"},
                       "rules": ["R-GUIDE@1", "R-GUIDE@2", "R-FLAG@1"]}]}
    batch = answers.CaseBatch([case("sample", screening=True)])

    def finding_only(jdm, inputs):
        assert {n["id"] for n in jdm["nodes"] if n["type"] == "decisionTableNode"} == {"f_end"}
        return [{"result": {"f_end": "Ready"}} for _ in inputs]

    service.evaluate_dataset(intake, plan, FACT_MAP, batch, finding_only)
    answer = batch.documents["sample"]
    assert answer["proof"]["reasons"] == ["end: R-GUIDE@2 has no compiled evaluation."]
    assert [row["rule"] for row in answer["guidance_rules"]] == ["R-GUIDE@1", "R-FLAG@1"]
    assert [row["rule"] for row in answer["rules"]] == ["R-FLAG@1"]
    assert answer["missing_items"] == []


@pytest.mark.parametrize("mapped", [False, True])
@pytest.mark.parametrize("linked", [False, True])
def test_dataset_check_keeps_each_party_and_their_missing_items_private(mapped, linked):
    zen = pytest.importorskip("zen")
    engine = zen.ZenEngine()

    # Use the pinned Python binding directly to exercise the production decision models.
    def run(jdm, inputs):
        evaluated = engine.create_decision(jdm)
        results = []
        for row in inputs:
            reply = evaluated.evaluate(row, {"trace": True})
            trace = [
                {"id": node["id"], "row": node["traceData"]["index"] + 1}
                for node in reply["trace"].values()
                if isinstance(node.get("traceData"), dict) and "index" in node["traceData"]
            ]
            results.append({"result": reply["result"], "trace": trace})
        return results

    source = copy.deepcopy(LIBRARY)
    source["rules"][0]["subject"] = "party"
    intake = library.read(source, CATALOG, REQUIREMENTS)
    plan = copy.deepcopy(PLAN)
    plan["steps"][1]["rules"].append("R-ID-NUMBER@1")
    if mapped:
        plan["action_mapping"] = [{
            "trigger": "decision", "value": "Ask", "tools": ["case.request", "case.message"],
            "supports": ["R-ID-NUMBER@1"],
        }]
    fmap = {
        **FACT_MAP,
        "party_collection": "people",
        "facts": {
            **FACT_MAP["facts"],
            "guardian_present": {"from": "setup", "value": False},
        },
    }
    sample = case("example", guardian=False, screening=True)
    sample["records"]["people"] = [
        {"party_id": "p1", "role": "applicant", "born_on": "1990-01-01", "tax_id": "123"},
        {"party_id": "p2", "role": "joint_owner", "born_on": "1990-01-01"},
    ]
    model = None
    if linked:
        model = {"model_id": "fixture", "version": 2, "entities": [
            {"schema": "public", "table": "people", "primary_key": "party_id"},
            {"schema": "public", "table": "identifier", "primary_key": "party_id", "foreign_keys": [
                {"columns": ["party_id"], "table": "public.people", "target_columns": ["party_id"]},
            ]},
        ]}
        model = verified("fixture@2", jcs_sha256(model), model)
        sample["records"]["public.people"] = sample["records"].pop("people")
        sample["records"]["public.identifier"] = [
            {"party_id": "p1", "tax_id": sample["records"]["public.people"][0].pop("tax_id")},
        ]
        fmap["facts"]["id_number"] = {**fmap["facts"]["id_number"], "path": "people.identifier.tax_id"}
    batch = answers.CaseBatch([sample], link_model=model)
    receipt = service.evaluate_dataset(intake, plan, fmap, batch, run)
    assert "answer_evaluation" not in json.dumps(receipt)

    document = batch.documents["example"]
    assert document["pins"].get("link_model") == (model.pin if linked else None)
    assert document["schema"] == "adi.case-answer.v1"
    assert document["decision"] == "Ask"
    assert document["proof"] == {"solvable": True, "reasons": []}
    assert document["decision_rests_on"]
    assert {row["action"] for row in document["required_actions"]} == {
        "case.request" if mapped else "case.refer"
    }
    assert all(row["rests_on"] for row in document["required_actions"])
    assert document["guidance_rules"] == [
        {
            "step": "2",
            "rule": "R-FLAG@1",
            "party": {"id": "example", "role": "case"},
            "applies": True,
        }
    ]
    id_rows = [row for row in document["rules"] if row["rule"] == "R-ID-NUMBER@1"]
    if mapped:
        assert document["required_actions"] == [{
            "action": "case.request", "rests_on": [row["answer_evaluation"] for row in id_rows],
        }]
    assert [
        (
            row["step"],
            row["party"]["id"],
            row["expected_inputs"]["id_number"],
            row["expected_result"],
        )
        for row in id_rows
    ] == [
        ("1", "p1", "123", "pass"),
        ("1", "p2", None, "fail"),
        ("2", "p1", "123", "pass"),
        ("2", "p2", None, "fail"),
    ]
    assert all(isinstance(row["matched_row"], int) for row in id_rows)
    assert document["missing_items"] == [
        {
            "step": step,
            "rule": "R-ID-NUMBER@1",
            "party": {"id": "p2", "role": "joint_owner"},
            "id": "id_number",
            "label": "id_number",
        }
        for step in ("1", "2")
    ]
    assert (
        next(
            row["expected_inputs"]["guardian_present"]
            for row in document["rules"]
            if row["rule"] == "R-GUARDIAN@1"
        )
        is False
    )
    table = compiler.table(intake.rules[0], intake.many)[0]
    assert document["pins"]["rules"]["R-ID-NUMBER@1"] == jcs_sha256(compiler.jdm([table]))

    if linked:
        sample["records"]["public.identifier"].append({"party_id": "p2", "tax_id": "456"})
    else:
        sample["records"]["people"][1]["tax_id"] = "456"
    ready = answers.CaseBatch([sample], link_model=model)
    service.evaluate_dataset(intake, plan, fmap, ready, run)
    assert ready.documents["example"]["missing_items"] == []

    # The rule does not read the role. Resolve it on each party's own view.
    collection = "public.people" if linked else "people"
    del fmap["party_collection"]
    fmap["party"] = {"collection": "people", "key": "party_id"}
    fmap["facts"]["party_role"] = {"from": "field", "path": "people.mapped_role", "party": True}
    intake.catalog["party_role"] = {"type": "string", "availability": "case_data"}
    for person, role in zip(sample["records"][collection], ("primary", "joint"), strict=True):
        person["mapped_role"] = role
        del person["role"]
    resolved = answers.CaseBatch([sample], link_model=model)
    service.evaluate_dataset(intake, plan, fmap, resolved, run)
    document = resolved.documents["example"]
    assert document["proof"]["solvable"]
    assert [
        row["party"] for row in document["rules"]
        if row["step"] == "1" and row["rule"] == "R-ID-NUMBER@1"
    ] == [{"id": "p1", "role": "applicant"}, {"id": "p2", "role": "joint_owner"}]

    del sample["records"][collection][1]["mapped_role"]
    incomplete = answers.CaseBatch([sample], link_model=model)
    service.evaluate_dataset(intake, plan, fmap, incomplete, run)
    assert incomplete.documents["example"]["proof"] == {
        "solvable": False,
        "reasons": [
            "1: R-ID-NUMBER@1 has a party with no valid identity or role.",
            "2: R-ID-NUMBER@1 has a party with no valid identity or role.",
        ],
    }


@pytest.mark.parametrize("linked", [False, True])
def test_answer_storage_writes_the_private_table_with_all_pins(linked):
    class Connection:
        def __init__(self):
            self.saved = None

        def execute(self, query, params):
            if "JOIN catalog.dataset_versions" in query:
                return SimpleNamespace(
                    fetchone=lambda: {
                        "dataset_version_id": "dataset-1",
                        "plan_id": "plan-2",
                        "document": {
                            "bank": {
                                "release_id": "release-3",
                                "snapshot_manifest_sha256": "a" * 64,
                            },
                            "cases": [{"case_id": "sample"}],
                        },
                        "arrival": {"template": {"release_id": "release-3"}, "setup_revision": 4},
                        "library": LIBRARY,
                        "fact_catalog": CATALOG,
                    }
                )
            assert "INSERT INTO catalog.zen_case_answers" in query
            self.saved = params

    connection = Connection()
    batch = answers.CaseBatch([])
    batch.documents["sample"] = {
        "schema": answers.SCHEMA,
        "case_id": "sample",
        "pins": {"rules": {"R@1": "b" * 64}},
        "decision": "Ask",
    }
    model_pin = {"ref": "fixture@2", "sha256": "c" * 64}
    if linked:
        batch.documents["sample"]["pins"]["link_model"] = model_pin
    answers.save(SimpleNamespace(c=connection, ws="workspace"), "project", "receipt", batch)
    workspace, project, receipt, case_id, answer, digest = connection.saved
    assert (workspace, project, receipt, case_id) == ("workspace", "project", "receipt", "sample")
    assert answer.obj["pins"] == {
        "dataset_version": "dataset-1",
        "snapshot_sha256": "a" * 64,
        "template_release": "release-3",
        "rule_library": "fixture.library@1",
        "eval_plan": "plan-2",
        "setup_version": "4",
        "fact_catalog": "fixture.facts@1",
        "zen_engine": "2.1.3",
        "rules": {"R@1": "b" * 64},
        **({"link_model": model_pin} if linked else {}),
    }
    assert digest == jcs_sha256(answer.obj)
