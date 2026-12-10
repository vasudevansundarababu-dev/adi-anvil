"""The review repair must use the same native facts the actor already read."""

from types import SimpleNamespace
from unittest.mock import Mock

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import live_review


def context():
    package = {
        "submit_action": "submit-for-review",
        "reads": {
            "read:activity.records": {
                "collection": "activity",
                "records_path": "/records",
                "record_id_field": "case_id",
            }
        },
        "rationale": {
            "clauses": ["SOP-EXAMPLE"],
            "facts": {
                "trigger": {
                    "read_action": "read:activity.records",
                    "result_field": "activity.records",
                }
            },
        },
    }
    row = {"case_id": "observed-case", "records": [{"id": "transaction-nested"}]}
    review = SimpleNamespace(
        package=package,
        policy={"reviewer_role": "reviewer"},
        queries={},
        required_queries={},
        required_attachments={("activity", "observed-case"): jcs_sha256(row)},
        native_input_schema={
            "type": "object",
            "properties": {
                "recommendation": {"type": "string", "maxLength": 120},
                "rationale": {"type": "string", "maxLength": 4000},
            },
        },
    )
    session = Mock()
    runtime = live_review.LiveReview(
        review, session, {}, SimpleNamespace(case_id="observed-case"), Mock()
    )
    runtime.read(
        "read:activity.records",
        {"records": [row]},
        1,
        binding={
            "result_fields": {"activity.records": {"column": "records"}},
        },
    )
    return runtime


def args(recommendation="route:request_information", facts=None, refs=None):
    return {
        "recommendation": recommendation,
        "rationale": {
            "clauses": ["SOP-EXAMPLE"],
            "rule_ids": [],
            "facts": ({"trigger": [{"id": "transaction-nested"}]} if facts is None else facts),
        },
        "evidence_refs": [{"collection": "activity", "record_id": "observed-case"}]
        if refs is None
        else refs,
    }


def test_same_route_alias_and_json_object_are_canonicalized_without_substituting_a_decision():
    runtime = context()
    canonical = live_review.canonical_submission(args())
    assert canonical["recommendation"] == "request_information"
    assert runtime.submission_refusal(canonical) is None
    runtime.session.request.assert_not_called()


def test_repair_lists_only_actual_copyable_records_and_typed_values():
    runtime = context()
    invalid = live_review.canonical_submission(
        args(
            "route:request_information " + "unsupported prose " * 20,
            facts={"trigger": "trust my conclusion", "made_up": True},
            refs=[{"collection": "activity", "record_id": "transaction-nested"}],
        )
    )
    error = runtime.submission_refusal(invalid)
    text = " ".join(error["notices"])
    assert "120" in text and "entry 1" in text and "made_up" in text and "trigger" in text
    kit = error["output"]["review_material"]
    assert kit["evidence_refs"] == [{"collection": "activity", "record_id": "observed-case"}]
    assert kit["rationale_facts"] == {"trigger": [{"id": "transaction-nested"}]}
    assert "recommendation" not in kit
    runtime.session.request.assert_not_called()
