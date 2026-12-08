"""Qualify ordinary review evidence without replaying or inventing a reviewer decision."""

import re

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.review_state import assess_with_observed_row

_DIGEST = re.compile(r"[0-9a-f]{64}")
_V1 = "studio.required-review-evidence.v1"
_V2 = "studio.required-review-evidence.v2"
_FIELDS = {
    "schema_version",
    "case_id",
    "case_truth_sha256",
    "review_check_id",
    "required_evidence_refs",
}
_REF_FIELDS = {"collection", "record_id", "record_sha256", "source_locator"}
_RATIONALE = "required_rationale_observations"
_REGISTER_READ = "read:document.cash_receipt_register"


def source_review_id(inputs, case_truth):
    """Identify the planned review explicitly bound to a protected source obligation."""
    steps = case_truth.get("valid_plan", {}).get("steps", ())
    planned = {step.removeprefix("review:") for step in steps if step.startswith("review:")}
    sourced = {
        review["review_id"]
        for row in (inputs.get("source_obligations") or {}).values()
        if (review := row.get("review")) and review["review_id"] in planned
    }
    require(
        len(sourced) <= 1,
        "CONTENT_BLOCKED",
        "The protected review has multiple planned source obligations",
    )
    return next(iter(sourced), None)


def _valid_v2(companion):
    refs = companion.get("required_evidence_refs")
    pins = companion.get(_RATIONALE)
    return (
        companion.keys() == _FIELDS | {_RATIONALE}
        and isinstance(refs, list)
        and bool(refs)
        and all(
            isinstance(ref, dict)
            and ref.keys() == _REF_FIELDS
            and all(isinstance(value, str) and value.strip() for value in ref.values())
            and _DIGEST.fullmatch(ref["record_sha256"])
            for ref in refs
        )
        and len({(ref["collection"], ref["record_id"]) for ref in refs}) == len(refs)
        and isinstance(pins, dict)
        and bool(pins)
        and all(
            isinstance(key, str)
            and key.strip()
            and isinstance(value, str)
            and _DIGEST.fullmatch(value)
            for key, value in pins.items()
        )
    )


def verify_companion(companion, digest, case_truth, *, inputs):
    """Validate the exact protected wire without retrying either companion version."""
    scoped = source_review_id(inputs, case_truth)
    require(
        isinstance(companion, dict)
        and jcs_sha256(companion) == digest
        and companion.get("case_id") == case_truth["case_id"]
        and companion.get("case_truth_sha256") == jcs_sha256(case_truth)
        and (
            companion.get("schema_version") == _V2
            and scoped
            and companion.get("review_check_id") == scoped
            and _valid_v2(companion)
            or companion.get("schema_version") == _V1
            and not scoped
        ),
        "HASH_MISMATCH",
        "The protected review does not belong to this admitted case or evidence revision",
    )


def native_review_dependencies(inputs, steps, packages, scoped_queries):
    """Require the A192 protected register pin exactly when it precedes a planned review."""
    provided = inputs.get("review_native_observations") or {}
    expected, submissions = {}, {}
    planned_reviews = [step.removeprefix("review:") for step in steps if step.startswith("review:")]
    for review_id in planned_reviews if _REGISTER_READ in steps else ():
        submit = (packages.get(review_id) or {}).get("submit_action")
        require(
            submit in steps and steps.index(_REGISTER_READ) < steps.index(submit),
            "CONTENT_BLOCKED",
            "The protected register must be read before independent review submission",
        )
        scoped = scoped_queries.get(_REGISTER_READ, {})
        pin = scoped.get("pin")
        require(
            scoped.get("field") == "document.cash_receipt_register" and pin and pin.row_count > 0,
            "CONTENT_BLOCKED",
            "Independent review lacks the protected same-case register source",
        )
        expected[review_id] = {_REGISTER_READ: pin.receipt_sha256}
        submissions[submit] = expected[review_id]
    require(
        provided == expected,
        "HASH_MISMATCH",
        "The protected register observation does not match the scoped review receipt",
    )
    return submissions


def require_native_review_observations(required, observed):
    require(
        all(observed.get(action) == digest for action, digest in required.items()),
        "CONTENT_BLOCKED",
        "Independent review requires the verified native register read before submission",
    )


def authority_scope(domain, steps, check_actions, inputs, assessed_reviews, *, initial_facts=()):
    """Resolve check-specific review applicability from the protected reference plan."""
    from collections import Counter

    from anvil.rlgym.v3.pddl_lite import _unmet

    actions = domain["actions"]
    review_effects = {"HUMAN_REVIEW", "SET_REVIEW_STATUS"}
    # A seeded approval cannot stand in for an independent decision in this replay.
    review_atoms = {
        atom
        for item in actions.values()
        if item["effect_class"] in review_effects
        for atom in item["adds"]
    }
    initial_scope = {atom: {None} if atom in review_atoms else set() for atom in initial_facts}
    reference_scope = dict(initial_scope)
    inherited = {}
    occurrences = Counter(steps)
    for name in steps:
        action = actions.get(name)
        if action is None or _unmet(action["requires"], reference_scope.keys()):
            return {"authority_not_applicable": frozenset(), "review_actions_by_check": {}}
        required = set().union(*(reference_scope.get(atom, set()) for atom in action["requires"]))
        if name in check_actions and occurrences[name] == 1 and action["effect_class"] == "CHECK":
            inherited[name] = required
        dependencies = required | {name} if action["effect_class"] in review_effects else required
        for atom in action["deletes"]:
            reference_scope.pop(atom, None)
        for atom in action["adds"]:
            reference_scope[atom] = dependencies

    assessed = {
        action
        for names in assessed_reviews.values()
        for action in names
        if actions.get(action, {}).get("effect_class") == "HUMAN_REVIEW"
    }
    declared = inputs.get("source_obligations") or {}
    non_reviewed, scoped = set(), {}
    for name, prerequisites in inherited.items():
        source = (declared.get(actions[name]["target"]) or {}).get("review")
        if source is not None and (
            not isinstance(source, dict)
            or source.get("review_id")
            not in {
                actions[required]["target"] for required in prerequisites if required is not None
            }
        ):
            continue
        if prerequisites and prerequisites <= assessed:
            scoped[name] = sorted(prerequisites)
        elif not prerequisites and source is None and name not in assessed_reviews:
            non_reviewed.add(name)
    return {"authority_not_applicable": frozenset(non_reviewed), "review_actions_by_check": scoped}


def evaluate(observation, case_truth, tables, checks, execution, *, inputs):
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
        len(check_ids) == 1,
        "CONTENT_BLOCKED",
        "An ordinary review needs one exact protected review and a sealed native observation",
    )
    cid = check_ids[0]
    pending = ({"check_id": cid, "reason": "review_history_missing"},)
    if observation is None:
        return None, None, {}, pending
    companion = observation["companion"]
    verify_companion(companion, observation["companion_sha256"], case_truth, inputs=inputs)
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
    candidates = [
        row
        for row in collections.get("case_review", ())
        if row.get("case_id") == case_id and row.get("governs_action") == policy["governs_action"]
    ]
    has_decision = any(
        any(
            event.get("status") in {"approved", "rejected", "returned_for_rework"}
            for event in row.get("history") or ()
        )
        for row in candidates
    )
    if not has_decision:
        return None, None, {}, pending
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
        strictly_before=True,
    )
    if observed_row and observed_row["status"] == "pending_review":
        return None, None, {}, pending
    actions = {
        action_id
        for action_id, action in execution.domain["actions"].items()
        if action.get("target_type") == "review" and action.get("target") == policy["id"]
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
        "review_actions_by_check": {f"check:{cid}": sorted(actions)} if actions else {},
    }
    return state, reference, context, ()
