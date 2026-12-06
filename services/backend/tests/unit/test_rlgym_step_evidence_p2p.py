"""Step 3 reporting controls using neutral local-booking fixtures."""

from anvil.rlgym.results.step_evidence import _p2p_trigger

RULE = {
    "checks": ["credit_count", "distinct_senders", "ratio_to_average"],
    "window_start": "local midnight",
    "window_hours": 24,
    "compare_before_rounding": True,
    "rail": "p2p",
    "min_count": 2,
    "min_distinct_verified_senders": 2,
    "min_ratio": 10,
    "baseline_days": 30,
}
START, DAY = "2026-01-02", "2026-02-01"


def tx(name, day=DAY, **overrides):
    return {
        "transaction_id": name,
        "booking_date": day,
        "status": "BOOK",
        "credit_debit": "CRDT",
        "rail": "p2p",
        "duplicate_of": None,
        "reversal_of": None,
        "source_ref": None,
        "counterparty_verified": True,
        "counterparty_account": name,
        "amount": "10.00",
        "currency": "USD",
        **overrides,
    }


def test_excludes_replay_and_fully_reversed_credit_keeps_partially_reversed_credit():
    rows = [
        tx("history", START),
        tx("a"),
        tx("b"),
        tx("c"),
        tx("duplicate", duplicate_of="c"),
        tx("part", credit_debit="DBIT", reversal_of="b", amount="5.00"),
        tx("full", credit_debit="DBIT", reversal_of="c"),
    ]
    assert _p2p_trigger(rows, RULE, START, DAY) == {
        "trigger_verification": "met",
        "trigger_checks": [{"id": key, "met": True} for key in RULE["checks"]],
    }
    # One verified sender with two posted credits cannot satisfy a two-sender threshold.
    rows[2]["counterparty_account"] = rows[1]["counterparty_account"]
    report = _p2p_trigger(rows, RULE, START, DAY)
    assert report["trigger_verification"] == "not_met"
    assert report["trigger_checks"][1] == {"id": "distinct_senders", "met": False}


def test_covered_zero_and_unresolved_reversal_are_distinct():
    rows = [tx("a"), tx("b")]
    report = _p2p_trigger(rows, RULE, START, DAY)
    assert report["trigger_verification"] == "unable_to_verify"
    assert report["trigger_checks"][2] == {"id": "ratio_to_average", "met": None}
    assert (
        _p2p_trigger(
            [*rows, tx("unknown", credit_debit="DBIT", reversal_of="unseen")], RULE, START, DAY
        )
        is None
    )
