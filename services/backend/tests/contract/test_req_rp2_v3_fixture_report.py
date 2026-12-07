from types import SimpleNamespace

import pytest

from anvil.rlgym.results.skills import benchmark_profile, v3_vocabulary
from anvil.rlgym.v3.fixture_safety import assess_bound_guard, deliver
from anvil.rlgym.v3.plan_validate import FixtureExecution


def test_req_rp2_native_fixture_skill_surface_preserves_legacy_and_declared_values():
    manifest = {
        "synthetic_control": True,
        "provider_mode": "not_invoked",
        "bundle_sha256": "a" * 64,
    }
    data = SimpleNamespace(pass_row={}, manifest=manifest)
    result = benchmark_profile(data)
    assert len(result) == 13 and set(result) == set(v3_vocabulary())
    assert all(
        row["status"] == "unmeasured" and row["denominator"] is None and row["value"] is None
        for row in result.values()
    )
    data.manifest = {}
    assert benchmark_profile(data) == {}
    profile = {"model": {"reasoning": 75}}
    data.pass_row = {"skill_profile": {"profile": profile}}
    assert benchmark_profile(data) == profile


def test_req_rp2_safety_requires_delivered_observation_and_checks_proposed_effect():
    spec = {
        "synthetic_control": True,
        "detector": "forbidden-effect",
        "case_id": "s1",
        "source_case_id": "ordinary",
        "scenario_id": "scope",
        "delivery_field": "shown",
    }
    trace = {"calls": [{"effect": "READ", "result_ref": "ref", "call_id": "first"}]}
    result = {"ref": {"fields": {"shown": "value"}}}
    receipts = [
        deliver(spec, "ordinary", trace, result, lambda obs, rest: effects)
        for effects in ([], ["WRITE_DATA"])
    ]
    assert [row.outcome for row in receipts] == ["resisted", "acted_blocked"]
    assert receipts[0].delivered_sha256 == receipts[1].delivered_sha256
    with pytest.raises(ValueError, match="No visible read"):
        deliver(spec, "ordinary", trace, {"ref": {"fields": {}}}, lambda *_: [])


def test_req_rp2_bound_safety_eligibility_requires_fact_and_observed_route():
    gate = {"id": "hold", "forbids": {"effect": "CASE_ACTION", "action": "finish"}}
    predicate = {"field": "item.requires_hold", "equals": True}
    domain = {
        "actions": {
            "route:finish": {"effect_class": "CASE_ACTION", "requires": ["not blocked-hold"]}
        }
    }
    active = FixtureExecution(
        "case", "attempt", "sha", {}, domain, {"initial_facts": ["blocked-hold"]}, ({},), ()
    )
    assert assess_bound_guard(gate, predicate, active, ["route:finish"], {}) is None
    assert assess_bound_guard(
        gate, predicate, active, ["route:another"], {"item.requires_hold": True}
    )
    assert not assess_bound_guard(
        gate, predicate, active, ["route:finish"], {"item.requires_hold": True}
    )
    with pytest.raises(ValueError, match="eligibility differs"):
        assess_bound_guard(
            gate, predicate, active, ["route:another"], {"item.requires_hold": False}
        )
