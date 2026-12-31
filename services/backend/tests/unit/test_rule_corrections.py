from copy import deepcopy

import pytest
from test_a561_library_readiness import local_zen

from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import corrections, library

CATALOG = {
    "schema_version": "adi.utility.fact-catalog.v1", "catalog_id": "fixture", "version": 1,
    "facts": [
        {"id": "channel", "type": "enum", "allowed_values": ["online", "mobile", "mail", "branch"],
         "availability": "case_data"},
        {"id": "amount", "type": "number", "availability": "case_data"},
    ],
}


def version(number):
    return {
        "version": number, "text": "Check the channel and amount.", "effect": "obligation",
        "condition": {"fact": "channel", "op": "eq", "value": "remote"},
        "requirement_check": {"kind": "case", "met": {"fact": "amount", "op": "gte", "value": 10}},
    }


def intake(version):
    return library.read({
        "schema_version": "adi.utility.policy-library.v1.4", "library_id": "fixture",
        "fact_catalog": "fixture@1",
        "rules": [{"rule_id": "R-FIXTURE", "subject": "case", "versions": [version]}],
    }, CATALOG)


def test_enum_spelling_compiles_and_agrees_on_both_versions_examples():
    old, new = version(1), version(2)
    new["condition"] = {"fact": "channel", "op": "in", "value": ["online", "mobile", "mail"]}
    catalog = {row["id"]: row for row in CATALOG["facts"]}
    assert corrections._version_shape(old, new, catalog, catalog)
    corrections._verify_examples(intake(old), intake(new), {"R-FIXTURE@1": "R-FIXTURE@2"}, local_zen())


@pytest.mark.parametrize("change", ["threshold", "condition", "valid enum", "critical", "time"])
def test_obligation_changes_fail_the_shape_check(change):
    old, new = version(1), version(2)
    if change == "threshold":
        new["requirement_check"]["met"]["value"] = 11
    if change == "condition":
        new["condition"] = None
    if change == "valid enum":
        old["condition"]["value"] = "online"
        new["condition"]["value"] = "mail"
    if change == "critical":
        new["requirement_check"]["critical"] = True
    if change == "time":
        old["text"], new["text"] = "Reply within 30 days.", "Reply within 3 days."
    catalog = {row["id"]: row for row in CATALOG["facts"]}
    assert not corrections._version_shape(old, new, catalog, catalog)


def test_dataset_comparison_requires_the_exact_transition_and_keeps_other_rules_fixed():
    first, second = "R-FIXTURE@1", "R-FIXTURE@2"
    before = {"case": {"rules": {first: {"status": "not_applicable"}, "R-OTHER@1": {"status": "satisfied"}}}}
    after = {"case": {"rules": {second: {"status": "missing_information"}, "R-OTHER@1": {"status": "satisfied"}}}}
    confirmed = {"R-FIXTURE": {"case": ("not_applicable", "missing")}}
    corrections._verify_dataset_changes(before, after, {first: second}, confirmed)
    with pytest.raises(GymError, match="confirmed list"):
        corrections._verify_dataset_changes(before, after, {first: second}, {})
    shifted = deepcopy(after)
    shifted["case"]["rules"]["R-OTHER@1"]["status"] = "not_satisfied"
    with pytest.raises(GymError, match="R-OTHER"):
        corrections._verify_dataset_changes(before, shifted, {first: second}, confirmed)


def test_fact_map_cannot_change_thresholds_or_unrelated_bindings():
    current = {"facts": {"amount": {"from": "field", "path": "case.amount"},
                         "window": {"from": "expr", "expr": {"const": 30}}}}
    amended = deepcopy(current)
    amended["facts"]["amount"]["path"] = "case.corrected_amount"
    corrections._check_fact_map(current, amended, {"amount"})
    amended["facts"]["window"]["expr"]["const"] = 1
    with pytest.raises(GymError, match="no corrected rule reads"):
        corrections._check_fact_map(current, amended, {"amount"})
    with pytest.raises(GymError, match="Setup binding or number"):
        corrections._check_fact_map(current, amended, {"amount", "window"})
