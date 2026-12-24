from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from test_req_v4_rule_bank import decision

from anvil.rlgym.catalog import dataset_proof, query_replay, rule_bank
from anvil.rlgym.common import GymError


def fixtures():
    def collection(name, key, *fields):
        return {"name": name, "primary_key": [key],
                "fields": [{"name": field, "type": "string"} for field in (key, *fields)]}

    query = {"tool_id": "data.query", "operation_id": "data.query", "effect": "write", "query_projections": [
        {"collection": "application", "source": "public.application",
         "columns": {"application_id": "id", "submitted_at": "submitted_on"}},
        {"collection": "party", "source": "public.party", "columns": {"party_id": "id", "birth_date": "dob"}},
        {"collection": "relationship", "source": "public.relationship",
         "columns": {"relationship_id": "id", "from_party": "minor", "to_party": "parent"}},
        {"collection": "form", "source": "public.form",
         "columns": {"application_id": "account_id", "registration_type": "registration_type"}},
    ]}
    spec = {"input": {"record_type": "case"}, "operations": [query], "schema": {"collections": [
        collection("case", "case_id"),
        collection("application", "application_id", "submitted_at"),
        collection("party", "party_id", "birth_date"),
        collection("relationship", "relationship_id", "from_party", "to_party"),
        collection("form", "application_id", "registration_type"),
    ]}}
    raw = {
        "public.application": [{"id": "app-1", "submitted_on": "2026-10-12"}],
        "public.party": [{"id": "minor-1", "dob": "2009-10-11"}, {"id": "adult-1", "dob": "1988-01-01"}],
        "public.relationship": [{"id": "rel-1", "minor": "minor-1", "parent": "adult-1"}],
        "public.form": [{"account_id": "app-1", "registration_type": "teen_joint", "private_note": "refused"}],
    }
    scope = sorted(f"{table}.{column}" for table, items in raw.items() for column in items[0] if column != "private_note")
    block = {"read_scope": scope, "case": {"body": {
        "subject": {"collection": "case", "id_field": "case_id", "id": "case-1"},
        "collections": {"case": [{"case_id": "case-1"}]},
    }}}
    return spec, raw, block


@pytest.mark.parametrize("replayed_registration", ["teen_joint", "individual"])
def test_typed_query_evidence_compares_registration_and_age(replayed_registration):
    spec, raw, block = fixtures()
    projections = query_replay.projections(spec, block["read_scope"])
    source = {projection.collection: projection.records(raw[projection.source]) for projection in projections}
    actions = {projection.arguments()["sql"]: projection for projection in projections}

    def call(method, path, request):
        assert (method, path, request["reset_generation"]) == ("POST", "/step", 7)
        assert request["action"]["operation_id"] == "data.query"
        projection = actions[request["action"]["arguments"]["sql"]]
        rows = [{**row, **({"registration_type": replayed_registration} if projection.collection == "form" else {})}
                for row in raw[projection.source]]
        output = {"status": "completed", "truncated": False, "columns": list(projection.columns),
                  "row_count": len(rows), "rows": [[row[column] for column in projection.columns.values()] for row in rows]}
        return {"status": 200, "body": {"observation": {"state": "completed", "output": output}}}

    shape = rule_bank.fact_shape("fixture@1", spec, registered_model="fixture@1")
    expressions = {
        "registration": 'form[0].registration_type == "teen_joint"',
        "submission_age": 'some(party, date(#.birth_date) > date(application[0].submitted_at) - duration("18y"))',
        "minor_age": ('some(party, #.party_id == relationship[0].from_party and '
                      'date(#.birth_date) > date(application[0].submitted_at) - duration("18y"))'),
    }
    approved = {}
    for name, expression in expressions.items():
        jdm = decision(expression=expression)
        fields, missing = rule_bank.bindings(jdm, shape)
        assert fields and not missing
        approved[name] = ({"id": name}, jdm, {}, fields, shape)

    def evaluate(engine, jdm, cases):
        # Preserve the proof pipeline and vary the reference result only for the registration decision.
        first_node = next(node for node in jdm["nodes"] if node["type"] == "expressionNode")
        expression = first_node["content"]["expressions"][0]["value"]
        results = []
        for facts in cases:
            if expression == expressions["registration"]:
                passed = facts["form"][0]["registration_type"] == "teen_joint"
            else:
                submitted = facts["application"][0]["submitted_at"]
                minor = next(row for row in facts["party"] if row["party_id"] == facts["relationship"][0]["from_party"])
                passed = int(submitted[:4]) - int(minor["birth_date"][:4]) == 17
            results.append({"result": {"met": passed}, "trace": [{"row": 0}]})
        return {"results": results}

    with (
        patch.object(dataset_proof, "reference_environment", return_value=nullcontext(SimpleNamespace(call=call))),
        patch.object(dataset_proof.openenv, "_content_reset", return_value=(True, {"generation": 7})),
        patch.object(dataset_proof.rule_studio_zen, "run", side_effect=evaluate),
    ):
        (proof,) = dataset_proof.prove_cases(
            {"image_digest": "fixture"}, spec, [("case-1", "kind", block, {})],
            approved, {}, {name: ["kind"] for name in approved}, source_records={"case-1": source},
        )
    if replayed_registration == "teen_joint":
        assert proof.get("proof_sha256"), proof
        assert all(answer["answer"]["met"] for answer in proof["answers"].values())
    else:
        assert list(proof["failures"]) == ["registration"]
        assert "proof_sha256" not in proof


def test_query_projection_requires_scope_for_the_key_and_validates_shape():
    spec, _, block = fixtures()
    form = spec["operations"][0]["query_projections"][-1]
    form["columns"]["private_note"] = "private_note"
    spec["schema"]["collections"][-1]["fields"].append({"name": "private_note", "type": "string"})
    projections = query_replay.projections(spec, block["read_scope"])
    projection = projections[-1]
    assert "private_note" not in projection.arguments()["sql"]
    assert "form" not in {
        projection.collection for projection in query_replay.projections(
            spec, set(block["read_scope"]) - {"public.form.account_id"},
        )
    }
    with pytest.raises(GymError, match="incomplete evidence"):
        projection.replay_records({"columns": list(projection.columns), "truncated": True})
