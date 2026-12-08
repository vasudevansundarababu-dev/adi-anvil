import json

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.review_package import build


def test_req_v5_a70_gold_review_uses_only_observed_records_and_the_planned_rule():
    rows = [
        {"id": "leg-one", "movement_id": "movement-1", "direction": "in"},
        {"id": "leg-two", "movement_id": "movement-1", "direction": "out"},
        {"id": "decoy", "movement_id": "movement-2", "direction": "in"},
    ]
    actor = {"read:movement": {"records": rows, "ignored": "illustrative actor label"}}
    authority = {
        "reads": {
            "read:movement": {
                "records_path": "/records",
                "record_id_field": "id",
                "collection": "activity_records",
                "source_locator": "INVEST-LINK step 2",
            }
        },
        "rationale": {
            "clauses": ["INVEST-LINK"],
            "rule_ids_by_route": {"review": ["rule-1"], "close": ["different-rule"]},
            "facts": {
                "movement": {
                    "read_action": "read:movement",
                    "result_path": "/records",
                    "transform": "linked_membership",
                }
            },
        },
    }
    package = build(authority, actor, "case", "review")
    assert package["attachments"]["activity_records", "leg-one"]["record_sha256"] == jcs_sha256(
        rows[0]
    )
    assert package["evidence_refs"] == ["decoy", "leg-one", "leg-two"]
    assert package["source_locators"] == ["INVEST-LINK step 2"]
    assert json.loads(package["rationale"]) == {
        "clauses": ["INVEST-LINK"],
        "rule_ids": ["rule-1"],
        "facts": {"movement": [{"id": "movement-1", "members": ["leg-one", "leg-two"]}]},
    }
    authority["reads"]["read:related"] = {
        **authority["reads"]["read:movement"],
        "collection": "related_records",
    }
    actor["read:related"] = {"records": [{"id": "leg-one", "kind": "evidence"}]}
    repeated = build(authority, actor, "case", "review")
    assert repeated["evidence_refs"] == [
        "decoy",
        {"collection": "activity_records", "record_id": "leg-one"},
        {"collection": "related_records", "record_id": "leg-one"},
        "leg-two",
    ]
    assert repeated["attachments"]["related_records", "leg-one"]["record_sha256"] == jcs_sha256(
        actor["read:related"]["records"][0]
    )
    assert len(repeated["attachments"]) == 4
    with pytest.raises(GymError, match="not observed"):
        build(authority, {}, "case", "review")
    with pytest.raises(GymError, match="no authored review rules"):
        build(authority, actor, "case", "unknown")


@pytest.fixture
def typed_review():
    logical = "read:evidence.records"
    records = [{"id": "D1", "case_id": "CASE-1", "sections": {"identity": "observed"}}]
    metadata = {
        "reads": {
            logical: {
                "records_path": "/records",
                "record_id_field": "id",
                "collection": "evidence",
                "source_locator": "Review step 2",
            }
        },
        "rationale": {
            "clauses": ["Review step 2"],
            "rule_ids": ["R-1"],
            "facts": {"evidence": {"read_action": logical, "result_field": "evidence.sections"}},
        },
    }
    output = {logical: {"records": records}}
    facts = {
        logical: {
            "evidence.sections": {
                "locator": "/records/0/sections",
                "value": records[0]["sections"],
            },
        },
    }
    return logical, metadata, output, facts


def test_req_v5_a161_review_consumes_exact_runtime_fact_pointer(typed_review):
    _, metadata, output, facts = typed_review
    package = build(metadata, output, "CASE-1", "review", observed_facts=facts)
    assert json.loads(package["rationale"])["facts"] == {"evidence": {"identity": "observed"}}
    assert package["evidence_refs"] == ["D1"]


@pytest.mark.parametrize(
    "invalid", ["missing", "both", "static_for_typed", "stale", "other_read", "wrong_type"]
)
def test_req_v5_a161_review_refuses_unverified_runtime_fact(typed_review, invalid):
    logical, metadata, output, facts = typed_review
    selector = metadata["rationale"]["facts"]["evidence"]
    if invalid == "missing":
        facts = {}
    if invalid == "both":
        selector["result_path"] = "/records/0/sections"
    if invalid == "static_for_typed":
        selector.pop("result_field")
        selector["result_path"] = "/records/0/sections"
    if invalid == "stale":
        facts[logical]["evidence.sections"]["value"] = {"identity": "stale"}
    if invalid == "other_read":
        facts["different-action"] = facts.pop(logical)
    if invalid == "wrong_type":
        output[logical]["records"][0]["sections"] = {"identity": False}
        facts[logical]["evidence.sections"]["value"] = {"identity": 0}
    with pytest.raises(GymError, match="actor observation"):
        build(metadata, output, "CASE-1", "review", observed_facts=facts)
