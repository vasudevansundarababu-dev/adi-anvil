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


def test_req_i5_a59_dry_run_requires_exact_authoring_fixture_approval(monkeypatch):
    from anvil.rlgym import integrations
    from anvil.rlgym.plugins.contract import jcs_sha256

    workspace, project, activation_id = uuid4(), uuid4(), uuid4()
    bundle = "a" * 64
    proof_digest = "b" * 64
    coverage = [{"coverage_row_id": "scope", "approval_status": "approved"}]
    marker = {
        "approver_kind": "fixture",
        "role": "fixture_admin",
        "actor_id": "isolated-fixture-admin",
    }
    tables = {
        "coverage_approvals": {"approver": marker, "rows": coverage},
        "dry_run": {"synthetic_control": True},
    }
    expected = jcs_sha256({"bundle_sha256": bundle, "rows": coverage})
    proof = {
        "schema_version": "adi.forge.g3-r-fixture-approval.v1",
        "project_id": str(project),
        "bundle_sha256": bundle,
        "coverage_rows_sha256": expected,
        "policy_library": {"revision": 1, "sha256": "c" * 64},
        "project_values": {"revision": 2, "sha256": "d" * 64},
        "supplemental_policy_library": {"revision": 1, "sha256": "e" * 64},
        "simulation": {"epoch": "2026-01-01", "policy_date_source": "fixture"},
        "source_gaps": [
            {"clause_id": "funding", "reason": "source_gap", "dependency_ref": "A64.kyc-k1.funding"}
        ],
        "approvals": [
            {
                "scope": scope,
                "approver_kind": "fixture",
                "role": "fixture_admin",
                "fixture_approver_id": "g3-r-fixture-admin",
            }
            for scope in ("coverage_approval", "procedure", "coverage_attestation")
        ],
    }
    pull = Mock(return_value=proof)
    monkeypatch.setattr(integrations, "authoring_fixture_approval", pull)
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "true")
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    c = Mock()
    c.info = SimpleNamespace(dbname="gym_m2_fixture", host="127.0.0.1")
    c.execute.return_value.fetchone.return_value = {
        "receipt": {"state": "active"},
        "bundle_sha256": bundle,
        "envelope": {"readable_tables_ref": "/tables/fixture"},
        "artifacts": {"fixture": tables},
    }
    ctx = SimpleNamespace(c=c, ws=workspace)
    command = {"dry_run": True, "activation_id": str(activation_id)}
    assert not dry_run.admission(ctx, command)["passed"]
    pull.assert_not_called()
    command["authoring_fixture"] = {"project_id": str(project), "approval_sha256": proof_digest}
    qualified = dry_run.admission(ctx, command)
    assert (
        qualified["passed"] is True
        and qualified["qualification"]["coverage_rows_sha256"] == expected
    )
    assert qualified["qualification"]["approver_kind"] == "fixture"
    pull.assert_called_once_with(project, proof_digest)
    assert qualified["qualification"]["project_values"]["revision"] == 2
    assert qualified["qualification"]["simulation"]["policy_date_source"] == "fixture"
    assert qualified["qualification"]["source_gaps"] == proof["source_gaps"]
    proof["simulation"]["epoch"] = "2026-02-30"
    invalid_date = dry_run.admission(ctx, command)
    assert not invalid_date["passed"] and "ISO calendar date" in invalid_date["items"][0]["detail"]
    proof["simulation"]["epoch"] = "2026-01-01"
    proof["coverage_rows_sha256"] = "f" * 64
    refused = dry_run.admission(ctx, command)
    assert not refused["passed"] and "approved coverage" in refused["items"][0]["detail"]
