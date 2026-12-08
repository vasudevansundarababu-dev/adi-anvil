from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.live import approvals, gateway
from anvil.rlgym.runs.service import _live_line


def test_req_i6_same_admin_approval_preserves_live_flag_and_budget_limits(monkeypatch):
    approval = {
        "id": "approved-fixture",
        "approved_by": "admin",
        "per_run_cap_usd": 4,
        "total_cap_usd": 20,
        "price_in_per_mtok_usd": 1,
        "price_out_per_mtok_usd": 2,
    }
    ctx = SimpleNamespace(c=None, ws="fixture", actor=SimpleNamespace(id="admin"))
    model = {"provider": "openai", "model_id": "fixture-model", "params": {}, "serving": {}}
    monkeypatch.setattr(gateway, "key_source", lambda _: (True, "fixture"))
    monkeypatch.setattr(approvals, "find", lambda *_: approval)
    monkeypatch.setattr(approvals, "spent", lambda *_: 0)
    monkeypatch.setattr(gateway, "live_enabled", lambda: False)
    assert _live_line(ctx, model)[0] is None
    monkeypatch.setattr(gateway, "live_enabled", lambda: True)
    assert _live_line(ctx, model)[0]["approval_id"] == approval["id"]
    assert (
        approvals.require_for(None, "fixture", "openai", "fixture-model", "agent", estimate_usd=4)
        == approval
    )
    with pytest.raises(GymError, match="above the per-run cap"):
        approvals.require_for(None, "fixture", "openai", "fixture-model", "agent", estimate_usd=5)
