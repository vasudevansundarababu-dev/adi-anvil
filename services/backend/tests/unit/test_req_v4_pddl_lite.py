"""Qualify the exact Studio planner source in the Gym runtime."""

import json
from pathlib import Path

import pytest

from anvil.rlgym.v3 import pddl_lite

FIXTURE_ROOT = Path(__file__).resolve().parents[4] / "contracts" / "studio-v3" / "fixtures" / "v3"
STUDIO_PDDL_SHA256 = "6fe7cecb9819420ade7c618d39a0cf8e4be06c729aa237ac0c92b25d026242f2"


def test_req_v4_vendored_planner_matches_studio_pin():
    assert pddl_lite.PDDL_LITE_SHA256 == STUDIO_PDDL_SHA256


@pytest.mark.parametrize(
    "fixture",
    sorted(path.parent for path in FIXTURE_ROOT.glob("*/plan.invalid-order.json")),
    ids=lambda path: path.name,
)
def test_req_v4_pinned_planner_rejects_authored_wrong_order(fixture):
    template = json.loads((fixture / "template.json").read_text())
    invalid_plan = json.loads((fixture / "plan.invalid-order.json").read_text())
    # The v1 authored fault fixtures use step-<check-id> identifiers. This is
    # fixture provenance, independent of the runtime call-to-action projection.
    steps = [f"check:{step['step_id'].removeprefix('step-')}" for step in invalid_plan["steps"]]
    domains = [
        pddl_lite.domain_from_template(template, row_type=section["type"])
        for section in template["procedure"]["application_types"]
    ]
    (domain,) = [candidate for candidate in domains if set(steps) <= candidate["actions"].keys()]
    read_facts = {
        fact
        for action in domain["actions"].values()
        for fact in action["requires"]
        if fact.startswith("known-")
    }
    result = pddl_lite.validate(domain, pddl_lite.problem(read_facts, []), steps)
    assert result["valid"] is False
    assert result["goal_reached"] is False
    assert result["first_invalid"] == {
        "index": 0,
        "action": steps[0],
        "unmet": [
            fact for fact in domain["actions"][steps[0]]["requires"] if fact not in read_facts
        ],
    }
    assert result["first_invalid"]["unmet"]
