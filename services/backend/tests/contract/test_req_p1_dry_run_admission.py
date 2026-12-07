from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from anvil.rlgym.v3 import dry_run


def test_req_p1_scripted_dry_run_cannot_accept_a_budget_or_enter_live_execution(monkeypatch):
    connection = Mock()
    connection.info = SimpleNamespace(dbname="gym_m2_fixture", host="127.0.0.1")
    context = SimpleNamespace(c=connection, ws=uuid4())
    command = {"dry_run": True, "activation_id": str(uuid4())}
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "true")
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    assert not dry_run.admission(context, command)["passed"]
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    assert not dry_run.admission(context, {**command, "budget_usd": 54})["passed"]
    connection.execute.assert_not_called()
    connection.execute.return_value.fetchone.return_value = {
        "receipt": {"state": "active"},
        "envelope": {"readable_tables_ref": "/tables/frozen"},
        "artifacts": {"frozen": {"dry_run": {"synthetic_control": True}}},
        "bundle_sha256": "e" * 64,
    }
    assert dry_run.admission(context, command)["passed"]
    assert connection.execute.call_args.args[1] == (context.ws, command["activation_id"])
