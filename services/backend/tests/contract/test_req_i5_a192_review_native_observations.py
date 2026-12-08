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
    steps = [READ, SUBMIT, f"review:{REVIEW}"]
    packages = {REVIEW: {"submit_action": SUBMIT}}
    scoped = {
        READ: {
            "field": "document.cash_receipt_register",
            "pin": SimpleNamespace(receipt_sha256=DIGEST, row_count=1),
        },
    }
    return inputs, steps, packages, scoped


def test_req_i5_a192_exact_register_observation_and_readback():
    inputs, *sources = context()
    model = GozenInputs(row_type="aml", project={}, facts={}, available={}, **inputs)
    assert model.review_native_observations == inputs["review_native_observations"]
    required = ordinary_review.native_review_dependencies(inputs, *sources)
    assert required == {SUBMIT: {READ: DIGEST}}
    ordinary_review.require_native_review_observations(required[SUBMIT], {READ: DIGEST})


@pytest.mark.parametrize("changed", ["digest", "absent", "empty", "later", "unrelated", "package"])
def test_req_i5_a192_rejects_invalid_protected_review_dependencies(changed):
    inputs, steps, packages, scoped = context()
    if changed == "digest":
        inputs["review_native_observations"][REVIEW][READ] = "1" * 64
    elif changed == "absent":
        inputs.clear()
    elif changed == "empty":
        scoped[READ]["pin"].row_count = 0
    elif changed == "later":
        steps[:2] = [SUBMIT, READ]
    elif changed == "package":
        packages.clear()
    else:
        inputs["review_native_observations"][REVIEW]["unrelated"] = DIGEST
    with pytest.raises(GymError):
        ordinary_review.native_review_dependencies(inputs, steps, packages, scoped)


@pytest.mark.parametrize("observed", [{}, {READ: "2" * 64}])
def test_req_i5_a192_unverified_runtime_observation_blocks_submission(observed):
    with pytest.raises(GymError, match="verified native register read"):
        ordinary_review.require_native_review_observations({READ: DIGEST}, observed)


def test_req_i5_a192_other_review_paths_keep_their_prior_contract():
    assert (
        ordinary_review.native_review_dependencies({}, [SUBMIT, f"review:{REVIEW}"], {}, {}) == {}
    )
