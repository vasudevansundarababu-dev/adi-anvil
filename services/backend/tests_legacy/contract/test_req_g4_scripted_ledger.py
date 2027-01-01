from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.live import approvals
from anvil.rlgym.live.scripted_ledger import PILOT_PRICE_CARDS, ScriptedTurn


def _turn(**changes):
    return ScriptedTurn(
        **{
            "number": 1,
            "turn_count": 1,
            "tokens_in": 100_001,
            "tokens_out": 3,
            "latency_ms": 75,
            "transcript_sha256": "a" * 64,
            "tokenizer_sha256": "b" * 64,
            "price": PILOT_PRICE_CARDS["claude-haiku-5.5-live@12"],
            "tokenizer_name": "unit-test-meter",
            "approximate_tokenizer": True,
            **changes,
        }
    )


def test_req_g4_scripted_and_live_ingestion_share_record_without_settling(monkeypatch):
    settle = Mock()
    monkeypatch.setattr(approvals, "settle", settle)
    connection = Mock()
    connection.execute.return_value.rowcount = 1
    approvals.record(
        connection,
        "ws",
        None,
        "agent",
        "ok",
        run_id="run-1000",
        episode_id="ep-1",
        scripted_turn=_turn(),
    )
    settle.assert_not_called()
    sql, values = connection.execute.call_args.args
    assert "systems.scripted_provider_turns" in sql
    assert "ordinary_qualified" in sql and "synthetic_control" in sql
    assert Decimal("0.050008") in values
    assert date.fromisoformat("2026-12-08") in values
    assert "a" * 64 in values and "b" * 64 in values
    assert 75 in values


@pytest.mark.parametrize(
    "change",
    [
        {"reservation": "held"},
        {"cost": Decimal("1")},
        {"run_id": None},
        {"episode_id": None},
        {"episode_try": 1},
    ],
)
def test_req_g4_scripted_cannot_write_or_settle_any_charge_context(change):
    connection = Mock()
    options = {"run_id": "run-1000", "episode_id": "ep-1", **change}
    with pytest.raises(GymError):
        approvals.record(
            connection,
            "ws",
            None,
            "agent",
            "ok",
            scripted_turn=_turn(),
            **options,
        )
    connection.execute.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"tokens_in": -1},
        {"tokens_out": True},
        {"latency_ms": -1},
        {"number": 2},
        {"turn_count": 0},
        {"transcript_sha256": "unsealed"},
        {"tokenizer_sha256": ""},
    ],
)
def test_req_g4_scripted_turn_requires_counted_and_pinned_evidence(changes):
    with pytest.raises(GymError):
        _turn(**changes)
