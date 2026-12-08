"""Qualify ordinary review evidence without replaying or inventing a reviewer decision."""

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.review_state import assess_with_observed_row


def evaluate(observation, case_truth, tables, checks, execution, assessment):
    case_id = case_truth["case_id"]
    expected = {
        item["check_id"]: item["value"]
        for item in case_truth["expected"]
        if item["applies"] and item.get("status") not in {"deferred", "not_applicable"}
    }
    check_ids = [
        check["id"]
        for check in checks
        if check["result_type"] == "human_review" and check["id"] in expected
    ]
    require(
        isinstance(observation, dict) and len(check_ids) == 1,
        "CONTENT_BLOCKED",
        "An ordinary review needs one exact protected review and a sealed native observation",
    )
    companion = observation["companion"]
    require(
        jcs_sha256(companion) == observation["companion_sha256"]
        and companion.get("schema_version") == "studio.required-review-evidence.v1"
        and companion.get("case_id") == case_id
        and companion.get("case_truth_sha256") == jcs_sha256(case_truth),
        "HASH_MISMATCH",
        "The protected review does not belong to this admitted case",
    )
    declarations = [
        row
        for row in tables.get("human_reviews", ())
        if row["id"] == companion.get("review_check_id")
    ]
    required = {
        (ref["collection"], ref["record_id"]): ref["record_sha256"]
        for ref in companion["required_evidence_refs"]
    }
    require(
        len(declarations) == 1
        and required
        and len(required) == len(companion["required_evidence_refs"]),
        "CONTENT_BLOCKED",
        "The protected review lacks an exact authority policy or decisive evidence",
    )
    policy = declarations[0]
    collections = observation["collections"]
    routes = [
        {**event, "kind": event["route"]}
        for event in collections.get("case_route", ())
        if event.get("case_id") == case_id
    ]
    verified = {
        review_id: {ref for ref, digest in refs.items() if required.get(ref, digest) == digest}
        for review_id, refs in observation["attachments_at_submission"].items()
    }
    result, observed_row = assess_with_observed_row(
        {**collections, "case_event": [*collections.get("case_event", ()), *routes]},
        case_id,
        policy,
        verified,
        required_evidence_refs=set(required),
    )
    cid = check_ids[0]
    actions = {
        action_id
        for action_id, action in execution.domain["actions"].items()
        if action.get("target_type") == "review" and action.get("target") == policy["id"]
    }
    independent_calls = {
        event["call_id"]
        for action_id, event in zip(assessment["actions"], execution.events, strict=True)
        if action_id in actions and event["effect"] == "SET_REVIEW_STATUS"
    }
    # The independent authority assessment identifies the actual review used for grading.
    state = {"case_review": [observed_row] if observed_row is not None else []}
    reference = {
        cid: {
            "state": [
                {
                    "collection": "case_review",
                    "match": {"case_id": case_id, "governs_action": policy["governs_action"]},
                    "fields": {"status": expected[cid], "reviewer_role": policy["reviewer_role"]},
                }
            ]
        }
    }
    context = {
        "review_assessments": {cid: result},
        "independent_review_calls": independent_calls,
        "review_actions_by_check": {f"check:{cid}": sorted(actions)} if actions else {},
    }
    return state, reference, context
