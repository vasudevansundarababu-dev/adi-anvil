"""A default suite plan is lowered to the bound version's case count only when its catalog states that count as a
number. Studio's shared-engine summary states `total`, not `cases`: the UC2–UC4 rehearsal's first export bound to one
answered 500 (1 Dec 2026), because the size was checked with `.get("cases", 0)` and then read as `catalog["cases"]`."""

import pytest

from anvil.rlgym.suites import service as suites

PLAN = {**suites.DEFAULT_PLAN, "sample_size": 40, "missing_policy": "block"}


@pytest.mark.parametrize(
    "catalog",
    [
        None,
        {},
        {
            "total": 0,
            "edge_cases": {"india_case": 3},
            "completeness": {},
            "application_type": {},
        },  # Studio's summary
        {"cases": "12"},
        {"cases": True},
        {"cases": 400},
        {"cases": 40},
    ],
)
def test_a_catalog_without_a_smaller_numeric_count_leaves_the_plan_as_it_is(catalog):
    assert suites.sized_to_catalog(PLAN, catalog) == PLAN


def test_a_smaller_catalog_lowers_the_sample_and_uses_what_exists():
    assert suites.sized_to_catalog(PLAN, {"cases": 12, "dimensions": {}}) == {
        **PLAN,
        "sample_size": 12,
        "missing_policy": "use_available",
    }
