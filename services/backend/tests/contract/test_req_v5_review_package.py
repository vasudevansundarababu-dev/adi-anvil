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
    assert package["attachments"]["leg-one"]["record_sha256"] == jcs_sha256(rows[0])
    assert package["evidence_refs"] == ["decoy", "leg-one", "leg-two"]
    assert package["source_locators"] == ["INVEST-LINK step 2"]
    assert json.loads(package["rationale"]) == {
        "clauses": ["INVEST-LINK"],
        "rule_ids": ["rule-1"],
        "facts": {"movement": [{"id": "movement-1", "members": ["leg-one", "leg-two"]}]},
    }
    with pytest.raises(GymError, match="not observed"):
        build(authority, {}, "case", "review")
    with pytest.raises(GymError, match="no authored review rules"):
        build(authority, actor, "case", "unknown")
