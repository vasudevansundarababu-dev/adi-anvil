from dataclasses import replace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.live import replay_meter
from anvil.rlgym.v3 import fault_pricing, final_submission


def test_req_rp1_a136_terminal_claim_changes_one_metered_turn_without_changing_native_route():
    clock = {"opened": "2026-01-01T00:00:00+00:00"}
    commands = [{"name": "route.close_case", "arguments": {}, "sequence": 1, "result": {}}]
    seals = [{"sequence": 1, "clock_now": "2026-01-01T00:01:00+00:00"}]
    before = final_submission.capture("close_case", ["close_case"])
    after = final_submission.capture("request_information", ["close_case"])
    assert before["routes"] == after["routes"] == ["close_case"]
    left = replay_meter.count_turns("case", commands, seals, clock, final=before)
    right = replay_meter.count_turns("case", commands, seals, clock, final=after)
    assert len(left) == len(right) == 8
    assert left[:4] == right[:4]
    for one, other in zip(left[4:], right[4:], strict=True):
        assert one.number == other.number == 2
        assert one.latency_ms == other.latency_ms == 0
        assert one.tokens_out == other.tokens_out == 30
        assert one.transcript_sha256 != other.transcript_sha256
        assert replace(one, transcript_sha256=other.transcript_sha256) == other


def test_req_rp1_a136_terminal_claim_matches_only_selected_case_and_attempt():
    control = final_submission.Control("case", 2, "close_case", "request_information")
    assert control.decision_for("other", 2, ("close_case",), perturbed=True) is None
    assert control.decision_for("case", 1, ("close_case",), perturbed=True) is None
    assert control.decision_for("case", 2, ("close_case",), perturbed=False) == "close_case"
    assert control.decision_for("case", 2, ("close_case",), perturbed=True) == "request_information"
    with pytest.raises(GymError, match="observed route"):
        control.decision_for("case", 2, ("different",), perturbed=True)


@pytest.mark.parametrize(("target", "expected"), [("E01", 1), ("E02", 4), ("E10", 1)])
def test_req_rp1_a136_issuer_selects_only_a_passing_verified_attempt(target, expected):
    from types import SimpleNamespace

    from anvil.rlgym.v3.fault_diagnostics import _outcome_control

    rows = [
        {"task_id": "t", "task_revision": 1, "case_id": case, "attempt": n, "outcome": "passed"}
        for case in ("a", "b")
        for n in range(1, 5)
    ]
    native = {
        ("t", 1, case, n): {
            "case": {"case_pass": True},
            "trace": {"final": final_submission.capture(route, [route])},
        }
        for case, route in (("a", "request"), ("b", "retain"))
        for n in range(1, 5)
    }
    reference = SimpleNamespace(
        manifest={
            "attempts": 4,
            "suite_scope": {
                "cases": [{"case_id": case, "variant": "original"} for case in ("a", "b")]
            },
            "enterprise_metrics": {"cases": [{"case_id": case, "depth": 3} for case in ("a", "b")]},
        }
    )
    control = _outcome_control(target, reference, rows, native)
    assert control == final_submission.Control("a", expected, "request", "retain")
    if target == "E02":
        rows[2]["outcome"] = "failed"
        assert _outcome_control(target, reference, rows, native).case_id == "b"


def test_req_rp1_a136_pricing_requires_exact_final_witness_and_all_other_usage_equal():
    from decimal import Decimal

    from anvil.rlgym.live.scripted_ledger import PILOT_PRICE_CARDS

    old, new = "a" * 64, "b" * 64
    before_turns = {
        (case, 1, model, 1): {
            "turn_count": 1,
            "turn_number": 1,
            "tokens_out": 30,
            "replay_latency_ms": 0,
            "transcript_sha256": old,
        }
        for case in ("selected", "other")
        for model in PILOT_PRICE_CARDS
    }
    after_turns = {
        slot: {**item, "transcript_sha256": new} if slot[0] == "selected" else item
        for slot, item in before_turns.items()
    }
    witness = tuple({"turn_number": 1, "transcript_sha256": value} for value in (old, new))
    totals = dict.fromkeys(PILOT_PRICE_CARDS, Decimal(".01"))
    before = fault_pricing.Pricing(
        {}, {("selected", 1): old, ("other", 1): old}, before_turns, totals, 2
    )
    after = fault_pricing.Pricing(
        {}, {("selected", 1): new, ("other", 1): old}, after_turns, totals, 1
    )
    amounts = fault_pricing.compare_outcome(before, after, final_change=("selected", 1, witness))
    assert all(
        row["before"]["usd_per_verified_success"] == "1/200"
        for row in amounts["exact_target"].values()
    )
    assert all(
        row["after"]["usd_per_verified_success"] == "1/100"
        for row in amounts["exact_target"].values()
    )
    illegal = next(slot for slot in after_turns if slot[0] == "other")
    with pytest.raises(GymError, match="terminal transcript digest"):
        fault_pricing.compare_outcome(
            before,
            replace(
                after, turns={**after_turns, illegal: {**after_turns[illegal], "tokens_out": 31}}
            ),
            final_change=("selected", 1, witness),
        )
