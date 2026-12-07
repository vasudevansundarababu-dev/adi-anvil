from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import mechanical_replay


@pytest.fixture
def configured_case(monkeypatch):
    case_id = "CASE-FIXTURE"
    spec = {"name": "opaque fixture"}
    pins = {
        "environment_version_id": "fixture@1",
        "spec_sha256": jcs_sha256(spec),
        "tool_catalog_sha256": "a" * 64,
        "dataset_sha256": "b" * 64,
        "qualification_sha256": "c" * 64,
        "registry_receipt_sha256": "d" * 64,
        "status": "verified",
        "gaps": [],
        "synthetic_control": False,
        "virtual_action_ids": {"case": []},
        "by_type": {
            "case": {
                "inspect": {
                    "operation_id": "opaque-read",
                    "effect_class": "READ",
                    "arguments": {"case_id": case_id},
                    "result_paths": {"case.amount": "/amount"},
                }
            }
        },
    }
    artifact = {
        "environment_action_bindings": pins,
        "domains": {
            "case": {
                "actions": {
                    "inspect": {
                        "effect_class": "READ",
                        "fields": ["case.amount"],
                        "requires": [],
                        "adds": ["route-read"],
                        "deletes": [],
                    }
                }
            }
        },
    }
    row = {
        "case": {"facts": {"case.amount": 20}},
        "truth": {"valid_plan": {"steps": ["inspect"]}, "expected": [], "decision": "ready"},
        "problem": {"initial_facts": [], "goal_routes": ["read"]},
    }
    case = SimpleNamespace(
        case_id=case_id,
        application_type="case",
        reset_digest="e" * 64,
        planning_problem_digest=jcs_sha256(row["problem"]),
        truth_digest=jcs_sha256(row["truth"]),
    )
    prepared = (
        {
            "environment_spec": {"sha256": pins["spec_sha256"], "body": spec},
            "case": {"sha256": case.reset_digest},
        },
        {"environment_spec": pins["spec_sha256"], "case": case.reset_digest},
    )
    identity = {"episode_id": case_id, "reset_generation": 1}
    step = {"ok": True, "studio_trace_identity": identity, "output": {"amount": 20}}
    session = Mock()
    session.request.side_effect = [
        {
            "ok": True,
            **identity,
            "content": {f"{key}_sha256": val for key, val in prepared[1].items()},
        },
        step,
        {
            "studio_evidence": {"call_log": [{"operation_id": "opaque-read"}]},
            "studio_sealed": {
                "generation": 1,
                "sealed_sha256": "f" * 64,
                "tool_events": 1,
            },
        },
    ]
    monkeypatch.setattr(mechanical_replay.openenv, "OpenEnvSession", Mock(return_value=session))
    return artifact, case, row, prepared, session, step


def test_req_e5_a59_mechanical_case_requires_actual_projected_read_and_sealed_session(
    configured_case,
):
    artifact, case, row, prepared, session, _ = configured_case
    proof = {"_artifact": artifact, "_artifact_sha256": jcs_sha256(artifact)}
    evidence = mechanical_replay._exercise_case(
        "container", {}, proof, case, {"attempt": 2}, row, prepared
    )
    assert evidence["case_id"] == case.case_id
    assert evidence["attempt"] == 2
    assert evidence["tool_count"] == 1
    assert evidence["studio_trace_sha256"] == "f" * 64
    assert session.request.call_args_list[1].args[0] == {
        "op": "call",
        "tool": "opaque-read",
        "args": {"case_id": case.case_id},
    }
    session.close.assert_called_once()


def test_req_e5_a59_mechanical_case_refuses_divergence_and_closes_session(configured_case):
    artifact, case, row, prepared, session, step = configured_case
    step["output"]["amount"] = 25
    proof = {"_artifact": artifact, "_artifact_sha256": jcs_sha256(artifact)}
    with pytest.raises(GymError, match="divergent fact"):
        mechanical_replay._exercise_case(
            "container", {}, proof, case, {"attempt": 1}, row, prepared
        )
    assert session.request.call_count == 2
    session.close.assert_called_once()
