"""Source-pinned ordinary reads derive typed pointers only after the native response."""

from unittest.mock import Mock

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.environment_actions import BoundOpenEnv


@pytest.fixture
def scoped():
    spec = {
        "schema": {
            "relationships": [
                {"from": "scope.case_id", "to": "case.case_id", "cardinality": "one_to_one"}
            ],
            "collections": [
                {
                    "name": "case",
                    "primary_key": ["case_id"],
                    "fields": [{"name": "case_id", "type": "string"}],
                },
                {
                    "name": "scope",
                    "primary_key": ["case_id"],
                    "fields": [
                        {"name": "case_id", "type": "string"},
                        {"name": "amount/usd", "type": "number"},
                    ],
                },
            ],
        },
        "operations": [
            {
                "operation_id": "read.scope",
                "effect": "read",
                "handler": {"kind": "declarative_read"},
                "collections": ["scope"],
                "input_schema": {
                    "type": "object",
                    "required": ["id"],
                    "properties": {"id": {"type": "string"}},
                    "additionalProperties": False,
                },
            }
        ],
    }
    actor = {
        "subject": {"collection": "case", "id_field": "case_id", "id": "CASE-1"},
        "collections": {
            "case": [{"case_id": "CASE-1"}],
            "scope": [{"case_id": "CASE-1", "amount/usd": 125}],
        },
    }
    pins = {
        "environment_version_id": "test-native@1",
        "spec_sha256": jcs_sha256(spec),
        "tool_catalog_sha256": "a" * 64,
        "dataset_sha256": "b" * 64,
        "qualification_sha256": "c" * 64,
    }
    binding = {
        "operation_id": "read.scope",
        "effect_class": "READ",
        "arguments_by_case": {"CASE-1": {"id": "CASE-1"}},
        "result_fields": {
            "scope.amount": {
                "collection": "scope",
                "column": "amount/usd",
                "primary_key": "case_id",
                "value_type": "number",
            }
        },
    }
    artifact = {
        "domains": {
            "example": {
                "actions": {
                    "read:scope.amount": {"effect_class": "READ", "fields": ["scope.amount"]}
                }
            }
        },
        "environment_action_bindings": {
            **pins,
            "status": "verified",
            "gaps": [],
            "synthetic_control": False,
            "virtual_action_ids": {"example": []},
            "by_type": {"example": {"read:scope.amount": binding}},
        },
    }
    prepared = (
        {
            "environment_spec": {"body": spec, "sha256": pins["spec_sha256"]},
            "case": {"body": actor, "sha256": jcs_sha256(actor)},
        },
        {"environment_spec": pins["spec_sha256"], "case": jcs_sha256(actor)},
    )
    return artifact, pins, binding, prepared


def drive(scoped, output, changes=None, **options):
    artifact, pins, binding, parts = scoped
    if changes == "cross_case":
        binding["arguments_by_case"]["CASE-1"]["id"] = "OTHER"
    if changes == "dual":
        binding["result_paths"] = {"scope.amount": "/records/0/amount~1usd"}
    if changes == "wrong_type_schema":
        binding["result_fields"]["scope.amount"]["value_type"] = "integer"
    wire = Mock()
    identity = {"episode_id": "episode", "reset_generation": 1}
    wire.request.side_effect = [
        {
            "ok": True,
            **identity,
            "content": {f"{key}_sha256": value for key, value in parts[1].items()},
        },
        {
            "ok": True,
            "studio_trace_identity": identity,
            "output": {"status": "completed", "count": 1, **output},
        },
    ]
    adapter = BoundOpenEnv(
        wire,
        artifact=artifact,
        artifact_sha256=jcs_sha256(artifact),
        pins=pins,
        case_type="example",
        **options,
    )
    adapter.reset("CASE-1", parts, case_sha256=parts[1]["case"])
    return adapter.step("read:scope.amount")


def test_req_v2_a161_exact_native_row_issues_typed_observed_pointer(scoped):
    observed = drive(
        scoped, {"collection": "scope", "records": [{"case_id": "CASE-1", "amount/usd": 125}]}
    )
    assert observed["facts"] == {
        "scope.amount": {"value": 125, "locator": "/records/0/amount~1usd"}
    }


@pytest.mark.parametrize(
    "output",
    [
        {
            "status": "denied",
            "collection": "scope",
            "records": [{"case_id": "CASE-1", "amount/usd": 10}],
        },
        {
            "count": True,
            "collection": "scope",
            "records": [{"case_id": "CASE-1", "amount/usd": 10}],
        },
        {"collection": "other", "records": [{"case_id": "CASE-1", "amount/usd": 10}]},
        {"collection": "scope", "records": [{"case_id": "OTHER", "amount/usd": 10}]},
        {"collection": "scope", "records": [{"case_id": "CASE-1", "amount/usd": True}]},
        {"collection": "scope", "records": [{"case_id": "CASE-1"}]},
        {
            "collection": "scope",
            "records": [
                {"case_id": "CASE-1", "amount/usd": 10},
                {"case_id": "CASE-1", "amount/usd": 10},
            ],
        },
    ],
)
def test_req_v2_a161_refuses_missing_ambiguous_or_untyped_native_results(scoped, output):
    with pytest.raises(GymError):
        drive(scoped, output)


@pytest.mark.parametrize("changed", ["cross_case", "dual", "wrong_type_schema"])
def test_req_v2_a161_refuses_mismatched_or_cross_case_binding(scoped, changed):
    with pytest.raises(GymError):
        drive(
            scoped,
            {"collection": "scope", "records": [{"case_id": "CASE-1", "amount/usd": 125}]},
            changes=changed,
        )


@pytest.mark.parametrize("location", ["column", "envelope"])
def test_req_v2_a162_rejects_outcome_flags_in_actor_reply(scoped, location):
    _, pins, _, (parts, sent) = scoped
    fields = parts["environment_spec"]["body"]["schema"]["collections"][1]["fields"]
    fields.append({"name": "verified", "type": "boolean", "visibility": "private_reference"})
    digest = jcs_sha256(parts["environment_spec"]["body"])
    parts["environment_spec"]["sha256"] = sent["environment_spec"] = pins["spec_sha256"] = digest
    scoped[0]["environment_action_bindings"]["spec_sha256"] = digest
    output = {"collection": "scope", "records": [{"case_id": "CASE-1", "amount/usd": 125}]}
    (output["records"][0] if location == "column" else output)["verified"] = True
    with pytest.raises(GymError, match="actor-visible row"):
        drive(scoped, output)


def _rehash(scoped):
    artifact, pins, _, (parts, sent) = scoped
    for name in ("case", "environment_spec"):
        digest = jcs_sha256(parts[name]["body"])
        parts[name]["sha256"] = sent[name] = digest
    artifact["environment_action_bindings"]["spec_sha256"] = pins["spec_sha256"] = sent[
        "environment_spec"
    ]


def _linked_account(scoped):
    _, _, binding, (parts, _) = scoped
    spec = parts["environment_spec"]["body"]
    actor = parts["case"]["body"]
    schema = spec["schema"]
    schema["collections"] = [
        {
            "name": name,
            "primary_key": [columns[0]],
            "fields": [
                {"name": column, "type": "number" if column == "amount/usd" else "string"}
                for column in columns
            ],
        }
        for name, columns in [
            ("case", ["case_id", "subject_party_id"]),
            ("party", ["party_id"]),
            ("customer", ["customer_id", "party_id"]),
            ("account", ["account_id", "customer_id", "amount/usd"]),
        ]
    ]
    schema["relationships"] = [
        {"from": "case.subject_party_id", "to": "party.party_id", "cardinality": "many_to_one"},
        {"from": "customer.party_id", "to": "party.party_id", "cardinality": "one_to_one"},
        {"from": "account.customer_id", "to": "customer.customer_id", "cardinality": "many_to_one"},
    ]
    spec["operations"][0]["collections"] = ["account"]
    actor["collections"] = {
        "case": [{"case_id": "CASE-1", "subject_party_id": "P1"}],
        "party": [{"party_id": "P1"}, {"party_id": "P2"}],
        "customer": [
            {"customer_id": "C1", "party_id": "P1"},
            {"customer_id": "C2", "party_id": "P2"},
        ],
        "account": [
            {"account_id": "A1", "customer_id": "C1", "amount/usd": 125},
            {"account_id": "A2", "customer_id": "C2", "amount/usd": 125},
        ],
    }
    binding["arguments_by_case"]["CASE-1"]["id"] = "A1"
    binding["result_fields"]["scope.amount"].update(collection="account", primary_key="account_id")
    _rehash(scoped)
    return actor["collections"]["account"][0]


def test_req_v2_a162_follows_declared_party_and_customer_links(scoped):
    row = _linked_account(scoped)
    observed = drive(scoped, {"collection": "account", "records": [row]})
    assert observed["facts"]["scope.amount"]["value"] == 125


@pytest.mark.parametrize("broken", ["no_declaration", "wrong_account", "ambiguous_party"])
def test_req_v2_a162_refuses_unproved_or_ambiguous_case_relationship(scoped, broken):
    row = _linked_account(scoped)
    _, _, binding, (parts, _) = scoped
    spec = parts["environment_spec"]["body"]
    actor = parts["case"]["body"]
    if broken == "no_declaration":
        spec["schema"]["relationships"].pop()
    if broken == "wrong_account":
        binding["arguments_by_case"]["CASE-1"]["id"] = "A2"
        row = actor["collections"]["account"][1]
    if broken == "ambiguous_party":
        actor["collections"]["customer"][1]["party_id"] = "P1"
    _rehash(scoped)
    with pytest.raises(GymError, match="not linked"):
        drive(scoped, {"collection": "account", "records": [row]})


def test_req_v2_a162_cannot_reach_document_through_another_case_of_same_party(scoped):
    _linked_account(scoped)
    _, _, binding, (parts, _) = scoped
    spec = parts["environment_spec"]["body"]
    actor = parts["case"]["body"]
    spec["operations"][0]["collections"] = ["document"]
    spec["schema"]["collections"].append(
        {
            "name": "document",
            "primary_key": ["document_id"],
            "fields": [
                {"name": "document_id", "type": "string"},
                {"name": "case_id", "type": "string"},
                {"name": "amount/usd", "type": "number"},
            ],
        }
    )
    spec["schema"]["relationships"].append(
        {"from": "document.case_id", "to": "case.case_id", "cardinality": "many_to_one"}
    )
    actor["collections"]["case"].append({"case_id": "OTHER", "subject_party_id": "P1"})
    row = {"case_id": "OTHER", "document_id": "DOC-1", "amount/usd": 125}
    actor["collections"]["document"] = [row]
    binding["arguments_by_case"]["CASE-1"]["id"] = "DOC-1"
    binding["result_fields"]["scope.amount"].update(
        collection="document", primary_key="document_id"
    )
    _rehash(scoped)
    with pytest.raises(GymError, match="not linked"):
        drive(scoped, {"collection": "document", "records": [row]})
