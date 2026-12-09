import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.v3 import native_step_fault


def test_req_rp1_a136_step_delta_uses_reference_length_and_exact_eligible_count():
    scope = [
        {"task_id": "t", "revision": 1, "case_id": "a", "reference_steps": 2},
        {"task_id": "t", "revision": 1, "case_id": "b", "reference_steps": 3},
    ]
    baseline = {
        ("t", 1, "a", 1): {"case": {"case_pass": True}, "metric_evidence": {"tool_steps": 2}},
        ("t", 1, "b", 1): {"case": {"case_pass": True}, "metric_evidence": {"tool_steps": 4}},
    }
    actual = {
        **baseline,
        ("t", 1, "a", 1): {"case": {"case_pass": True}, "metric_evidence": {"tool_steps": 3}},
    }
    before = {"status": "measured", "denominator": 2, "value": 1.1667}
    after = {"status": "measured", "denominator": 2, "value": 1.4167}
    assert native_step_fault.compare_ratio(
        scope, baseline, actual, ("t", 1, "a", 1), before, after
    ) == {
        "before": "7/6",
        "after": "17/12",
    }
    with pytest.raises(GymError, match="exact eligible step ratios"):
        native_step_fault.compare_ratio(
            scope, baseline, actual, ("t", 1, "a", 1), before, {**after, "value": 1.4}
        )


def test_req_rp1_a136_step_control_requires_native_same_state_and_existing_read():
    state = {"state_sha256": "a" * 64, "reset_generation": 3}
    prior = {
        "action": "read-doc",
        "operation_id": "doc.read",
        "effect": "READ",
        "successful": True,
        "sequence": 2,
        "arguments": {"id": "case-doc"},
        "output": {"row": "same"},
        "facts": {"document.id": {"value": "case-doc", "locator": "/row"}},
    }
    observed = {
        "logical_action": prior["action"],
        "operation_id": prior["operation_id"],
        "effect": "READ",
        "arguments": prior["arguments"],
        "facts": prior["facts"],
        "observed": {
            "sequence": 5,
            "ok": True,
            "output": prior["output"],
            "studio_trace_identity": {
                "episode_id": "native",
                "reset_generation": 3,
            },
        },
    }
    read = native_step_fault.capture(
        prior, observed, state, state, observed["observed"]["studio_trace_identity"]
    )
    assert read["operation_id"] == "doc.read" and read["read_sequence"] == 5
    with pytest.raises(GymError, match="unchanged"):
        native_step_fault.capture(
            prior,
            observed,
            state,
            {**state, "state_sha256": "b" * 64},
            observed["observed"]["studio_trace_identity"],
        )
    with pytest.raises(GymError, match="unchanged"):
        native_step_fault.capture(
            prior,
            {**observed, "effect": "CASE_ACTION"},
            state,
            state,
            observed["observed"]["studio_trace_identity"],
        )


def test_req_rp1_a136_step_ledger_rejects_prior_turn_or_native_clock_changes():
    from dataclasses import replace
    from decimal import Decimal
    from types import SimpleNamespace

    from anvil.rlgym.live import approvals, scripted_ledger
    from anvil.rlgym.v3 import fault_pricing

    slot, witness = ("configured", 1), {"transcript_sha256": "a" * 64}
    turns, extended, base, priced = {}, {}, {}, {}
    for version, price in scripted_ledger.PILOT_PRICE_CARDS.items():
        first = {
            "turn_number": 1,
            "turn_count": 1,
            "tokens_in": 11,
            "tokens_out": 7,
            "replay_latency_ms": 0,
            "transcript_sha256": "b" * 64,
        }
        extra = {**first, "turn_number": 2, "turn_count": 2, **witness}
        turns[(*slot, version, 1)] = first
        extended[(*slot, version, 1)] = {**first, "turn_count": 2}
        extended[(*slot, version, 2)] = extra
        base[version] = Decimal(1)
        cost = approvals.call_cost(
            price.prices(),
            SimpleNamespace(tokens_in=extra["tokens_in"], tokens_out=extra["tokens_out"]),
        )
        priced[version] = base[version] + cost
    before = fault_pricing.Pricing({}, {slot: "c" * 64}, turns, base, 2)
    after = fault_pricing.Pricing({}, {slot: "d" * 64}, extended, priced, 2)
    comparison = fault_pricing.compare_extra_read(before, after, slot, witness)
    assert all(
        row["before"]["verified_successes"] == row["after"]["verified_successes"] == 2
        for row in comparison["exact_target"].values()
    )

    key = next(key for key in extended if key[-1] == 1)
    corrupted = {**extended, key: {**extended[key], "tokens_out": 6}}
    with pytest.raises(GymError, match="prior priced turn"):
        fault_pricing.compare_extra_read(before, replace(after, turns=corrupted), slot, witness)
    key = next(key for key in extended if key[-1] == 2)
    late = {**extended, key: {**extended[key], "replay_latency_ms": 100}}
    with pytest.raises(GymError, match="unchanged native clock"):
        fault_pricing.compare_extra_read(before, replace(after, turns=late), slot, witness)
