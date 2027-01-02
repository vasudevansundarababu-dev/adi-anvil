from decimal import Decimal
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.live import approvals, scripted_ledger
from anvil.rlgym.plugins.contract import jcs_sha256


def _cohort(side, *, fail=False, change=(), altered=None):
    turns, episodes, attempts = [], [], []
    for episode_number, case in enumerate(("a", "b", "c"), 1):
        eid = f"{side}-{episode_number}"
        episode_rows = []
        for version, card in scripted_ledger.PILOT_PRICE_CARDS.items():
            tokens = 110 if case in change else 100
            info = {
                "episode_id": eid,
                "catalog_version": version,
                "turn_number": 1,
                "turn_count": 1,
                "tokens_in": tokens,
                "tokens_out": 10,
                "replay_latency_ms": 0,
                "transcript_sha256": ("b" if case in change else "a") * 64,
                "tokenizer_sha256": "c" * 64,
                "tokenizer_name": "test-tokenizer",
                "approximate_tokenizer": True,
                "price_card_sha256": card.sha256,
                "estimated_usd": approvals.call_cost(
                    card.prices(), SimpleNamespace(tokens_in=tokens, tokens_out=10)
                ),
            }
            episode_rows.append(info)
        attempts.append(
            {
                "case_id": case,
                "attempt": 1,
                "scripted_turns_sha256": scripted_ledger._turn_digest(episode_rows),
            }
        )
        episodes.append(
            {
                "episode_id": eid,
                "case_id": case,
                "attempt": 1,
                "outcome": "failed" if fail and case == "a" else "passed",
            }
        )
        turns.extend(episode_rows)
    data = SimpleNamespace(
        c=SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchall=lambda: turns)),
        ws="controlled-workspace",
        run={"id": side},
        manifest={
            "attempts": 1,
            "suite_scope": {"cases": [{"case_id": case} for case in ("a", "b", "c")]},
            "native_attempts": attempts,
        },
    )
    ledger = scripted_ledger.estimates(
        data.c,
        data.ws,
        side,
        {
            episode["episode_id"]: row["scripted_turns_sha256"]
            for episode, row in zip(episodes, attempts, strict=True)
        },
        2 if fail else 3,
    )
    assert ledger["status"] == "measured"
    if altered:
        altered(turns, ledger)
    view = {"benchmark": {"scripted_ledger": ledger}, "header": {"scripted_e13": ledger}}
    return data, episodes, view


def test_req_rp1_a136_outcome_couples_exactly_one_verified_success_and_fixed_numerators():
    from anvil.rlgym.v3 import fault_pricing

    before = fault_pricing.read(*_cohort("before"))
    after = fault_pricing.read(*_cohort("after", fail=True))
    proof = fault_pricing.compare_outcome(before, after)
    assert proof["before"]["status"] == proof["after"]["status"] == "measured"
    assert set(proof["exact_target"]) == set(scripted_ledger.PILOT_PRICE_CARDS)
    for pair in proof["exact_target"].values():
        assert pair["before"]["estimated_usd"] == pair["after"]["estimated_usd"]
        assert pair["before"]["verified_successes"] == 3
        assert pair["after"]["verified_successes"] == 2
    assert proof["before"]["estimate_ledger_sha256"] != proof["after"]["estimate_ledger_sha256"]


def test_req_rp1_a206_outcome_prices_only_verified_terminal_token_difference():
    from anvil.rlgym.v3 import fault_pricing

    before = fault_pricing.read(*_cohort("before"))
    after = fault_pricing.read(*_cohort("after", fail=True, change=("a",)))
    witness = (
        {"turn_number": 1, "transcript_sha256": "a" * 64},
        {"turn_number": 1, "transcript_sha256": "b" * 64},
    )
    proof = fault_pricing.compare_outcome(
        before,
        after,
        final_change=("a", 1, witness),
        verified_terminal_counts=((100, 10), (110, 10)),
    )
    for version, pair in proof["exact_target"].items():
        assert pair["before"]["verified_successes"] == 3
        assert pair["after"]["verified_successes"] == 2
        assert (
            Decimal(pair["after"]["estimated_usd"]) - Decimal(pair["before"]["estimated_usd"])
            == scripted_ledger.PILOT_PRICE_CARDS[version].input_per_million / 100_000
        )
    with pytest.raises(GymError, match="terminal transcript"):
        fault_pricing.compare_outcome(
            before,
            after,
            final_change=("a", 1, witness),
            verified_terminal_counts=((100, 10), (109, 10)),
        )


def test_req_rp1_a136_direct_pricing_changes_all_four_exact_cards_at_same_success_count():
    from anvil.rlgym.v3 import fault_pricing

    before = fault_pricing.read(*_cohort("before"))
    after = fault_pricing.read(*_cohort("after", change=("a",)))
    proof = fault_pricing.compare_price(before, after, "a", 1)
    assert proof["changed_turn"]["turn_number"] == 1
    assert (
        proof["changed_turn"]["before_transcript_sha256"]
        != proof["changed_turn"]["after_transcript_sha256"]
    )
    for version, row in proof["exact_target"].items():
        left, right = row["before"], row["after"]
        assert left["verified_successes"] == right["verified_successes"] == 3
        expected = scripted_ledger.PILOT_PRICE_CARDS[version].input_per_million / 100_000
        assert Decimal(right["estimated_usd"]) - Decimal(left["estimated_usd"]) == expected


@pytest.mark.parametrize("kind", ["changed_outcome_usage", "changed_second_attempt", "same_price"])
def test_req_rp1_a136_refuses_unproved_pricing_cohort_deltas(kind):
    from anvil.rlgym.v3 import fault_pricing

    before = fault_pricing.read(*_cohort("before"))
    if kind == "changed_outcome_usage":
        after = fault_pricing.read(*_cohort("after", fail=True, change=("a",)))
        with pytest.raises(GymError, match="same per-attempt"):
            fault_pricing.compare_outcome(before, after)
    else:
        after = fault_pricing.read(
            *_cohort("after", change=("a", "b") if kind == "changed_second_attempt" else ())
        )
        with pytest.raises(GymError, match="one priced transcript turn"):
            fault_pricing.compare_price(before, after, "a", 1)


def test_req_rp1_a136_raw_ledger_and_display_tampering_both_refuse():
    from anvil.rlgym.v3 import fault_pricing

    def wrong_raw(turns, _):
        turns[0]["transcript_sha256"] = jcs_sha256("tampered turn")

    def wrong_display(_, ledger):
        ledger["estimates"][0]["usd_per_verified_success"] += 0.01

    def wrong_cost(turns, _):
        turns[0]["estimated_usd"] += Decimal("0.00001")

    for change in (wrong_raw, wrong_display, wrong_cost):
        with pytest.raises(GymError, match="exact"):
            fault_pricing.read(*_cohort("tampered", altered=change))


def test_req_rp1_a136_direct_e13_must_keep_all_ordinary_cells_and_outcomes_fixed():
    from anvil.rlgym.v3 import fault_pair, fault_pricing

    before, left, view = _cohort("before")
    after, right, later = _cohort("after", change=("a",))
    pricing = fault_pricing.compare_price(
        fault_pricing.read(before, left, view), fault_pricing.read(after, right, later), "a", 1
    )
    left = [{**row, "task_id": "task", "task_revision": 1, "score": 100} for row in left]
    right = [{**row, "task_id": "task", "task_revision": 1, "score": 100} for row in right]
    scorecard = {
        "metrics": [
            {
                "id": f"E{index:02}",
                "models": {"scripted-reference": {"status": "unmeasured", "value": None}},
            }
            for index in range(1, 17)
        ],
        "repeat": {},
    }
    pair = fault_pair.compare_price(left, right, scorecard, scorecard, pricing)
    assert pair["changed_cells"] == ["E13"] and pair["actual_path"] == "isolated"
    scored_after = [{**right[0], "outcome": "failed"}, *right[1:]]
    with pytest.raises(GymError, match="ordinary outcome"):
        fault_pair.compare_price(left, scored_after, scorecard, scorecard, pricing)
