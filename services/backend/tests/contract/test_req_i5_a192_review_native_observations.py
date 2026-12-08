"""A protected native register observation must precede independent review."""

from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.v3 import ordinary_review
from anvil.rlgym.v3.case_manifest import GozenInputs

READ = "read:document.cash_receipt_register"
SUBMIT = "submit:independent-review"
REVIEW = "independent-review"
DIGEST = "a" * 64


def context():
    inputs = {"review_native_observations": {REVIEW: {READ: DIGEST}}}
    _, actions, scoped = query_review_plan("document.cash_receipt_register")
    packages = {REVIEW: {"submit_action": SUBMIT}}
    return inputs, list(actions), packages, scoped, actions


def test_req_i5_a192_exact_register_observation_and_readback():
    inputs, steps, packages, scoped, actions = context()
    model = GozenInputs(row_type="aml", project={}, facts={}, available={}, **inputs)
    assert model.review_native_observations == inputs["review_native_observations"]
    required = ordinary_review.native_review_dependencies(
        inputs, steps, packages, scoped, actions=actions
    )
    assert required == {SUBMIT: {READ: DIGEST}}
    ordinary_review.require_native_review_observations(required[SUBMIT], {READ: DIGEST})


@pytest.mark.parametrize("changed", ["digest", "absent", "empty", "later", "unrelated", "package"])
def test_req_i5_a192_rejects_invalid_protected_review_dependencies(changed):
    inputs, steps, packages, scoped, actions = context()
    if changed == "digest":
        inputs["review_native_observations"][REVIEW][READ] = "1" * 64
    elif changed == "absent":
        inputs.clear()
    elif changed == "empty":
        scoped.clear()
    elif changed == "later":
        before = actions[SUBMIT]
        before["requires"] = []
        actions[f"review:{REVIEW}"]["requires"].append("request-input")
        steps.remove(SUBMIT)
        steps.insert(0, SUBMIT)
    elif changed == "package":
        packages.clear()
    else:
        inputs["review_native_observations"][REVIEW]["unrelated"] = DIGEST
    with pytest.raises(GymError):
        ordinary_review.native_review_dependencies(inputs, steps, packages, scoped, actions=actions)


@pytest.mark.parametrize("observed", [{}, {READ: "2" * 64}])
def test_req_i5_a192_unverified_runtime_observation_blocks_submission(observed):
    with pytest.raises(GymError, match="verified native scoped query"):
        ordinary_review.require_native_review_observations({READ: DIGEST}, observed)


def test_req_i5_a192_other_review_paths_keep_their_prior_contract():
    assert ordinary_review.native_review_dependencies({}, [], {}, {}, actions={}) == {}


def query_review_plan(field):
    read = f"read:{field}"
    review = f"review:{REVIEW}"
    alternate = "read:document.unrelated_test_observation"
    actions = {
        read: {
            "effect_class": "READ",
            "fields": [field],
            "adds": ["request-input"],
            "requires": [],
            "deletes": [],
        },
        alternate: {
            "effect_class": "READ",
            "fields": ["document.unrelated_test_observation"],
            "adds": [],
            "requires": [],
            "deletes": [],
        },
        SUBMIT: {
            "effect_class": "WRITE",
            "adds": ["request-sent"],
            "requires": ["request-input"],
            "deletes": [],
        },
        review: {
            "effect_class": "HUMAN_REVIEW",
            "target_type": "review",
            "target": REVIEW,
            "requires": ["request-sent"],
            "adds": [],
            "deletes": [],
        },
    }
    queries = {
        read: {"field": field, "pin": SimpleNamespace(receipt_sha256=DIGEST, row_count=1)},
        alternate: {
            "field": actions[alternate]["fields"][0],
            "pin": SimpleNamespace(receipt_sha256="b" * 64, row_count=1),
        },
    }
    return read, actions, queries


def test_req_i5_a195_only_review_dependencies_require_a_native_receipt():
    read, actions, queries = query_review_plan("document.dated_customer_profile")
    protected = {"review_native_observations": {REVIEW: {read: DIGEST}}}
    observed = ordinary_review.native_review_dependencies(
        protected, list(actions), {REVIEW: {"submit_action": SUBMIT}}, queries, actions=actions
    )
    assert observed == {SUBMIT: {read: DIGEST}}


def test_req_i5_a195_verified_empty_result_still_requires_the_observed_receipt():
    read, actions, queries = query_review_plan("document.dated_customer_profile")
    queries[read]["pin"].row_count = 0
    protected = {"review_native_observations": {REVIEW: {read: DIGEST}}}
    required = ordinary_review.native_review_dependencies(
        protected, list(actions), {REVIEW: {"submit_action": SUBMIT}}, queries, actions=actions
    )
    with pytest.raises(GymError, match="verified native scoped query"):
        ordinary_review.require_native_review_observations(required[SUBMIT], {})


@pytest.mark.parametrize("family", ["aml-uc1", "aml-uc2", "aml-uc3", "aml-uc4", "kyc-k1", "kyc-k2"])
def test_req_i5_a195_refuses_mismatched_native_review_receipt_for_each_family(family):
    read, actions, queries = query_review_plan(f"document.{family}_test_observation")
    protected = {"review_native_observations": {REVIEW: {read: "c" * 64}}}
    with pytest.raises(GymError, match="scoped review receipt"):
        ordinary_review.native_review_dependencies(
            protected, list(actions), {REVIEW: {"submit_action": SUBMIT}}, queries, actions=actions
        )
