"""Unit tests never reach a database. E-017's pacing slots and the Runner settings are database reads in real runs;
here they are stubbed: every slot is free, and the settings are the defaults. The real behaviour (row locks, the shared
slot, concurrent lanes) is tested against a disposable PostgreSQL in tests/e017/."""

import pytest


@pytest.fixture(autouse=True)
def _no_database_for_pacing(monkeypatch):
    from anvil.rlgym.live import pacing
    from anvil.rlgym.runs import lanes

    monkeypatch.setattr(pacing, "claim", lambda key, rpm: 0.0)
    monkeypatch.setattr(pacing, "hold", lambda key, seconds: None)
    monkeypatch.setattr(
        lanes, "settings", lambda c, ws: {"max_lanes": lanes.DEFAULT_MAX_LANES, "provider_rpm": {}}
    )
