from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.v3 import fault_diagnostics


@pytest.mark.parametrize(
    ("kind", "profile", "target", "provider_mode", "code"),
    [
        ("service", "admin", "E13", "false", "FORBIDDEN"),
        ("person", "reviewer", "E13", "false", "FORBIDDEN"),
        ("person", "admin", "E03", "false", "CONTENT_BLOCKED"),
        ("person", "admin", "E01", "true", "ADMISSION_REFUSED"),
        ("person", "admin", "E02", "true", "ADMISSION_REFUSED"),
        ("person", "admin", "E13", "true", "ADMISSION_REFUSED"),
    ],
)
def test_req_rp1_a136_diagnostic_guard_refuses_before_any_db_or_replay(
    monkeypatch, kind, profile, target, provider_mode, code
):
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", provider_mode)
    ctx = SimpleNamespace(actor=Actor("actor", kind, "Actor", profile), c=Mock())
    with pytest.raises(GymError) as error:
        fault_diagnostics.issue(ctx, "run-0001", target)
    assert error.value.code == code
    assert not ctx.c.mock_calls
