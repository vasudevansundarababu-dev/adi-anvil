import json
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.governed_worker import execute
from anvil.rlgym.v3.observed_checks import RecordedChecks


@pytest.mark.parametrize("with_check", [False, True])
def test_req_p1_req_i7_worker_uses_bound_action_map_and_only_calls_mock_provider(with_check):
    spec = {"name": "synthetic test"}
    env = {
        "environment_version_id": "fixture@1",
        "spec_sha256": jcs_sha256(spec),
        "tool_catalog_sha256": "a" * 64,
        "dataset_sha256": "b" * 64,
        "qualification_sha256": "c" * 64,
    }
    binding = {
        "template": {"key": "fixture", "version": 1, "bundle_sha256": "d" * 64},
        "project": {"id": "fixture", "values_revision": 1, "values_sha256": "e" * 64},
        "environment": {
            "version": "fixture@1",
            "image_digest": "sha256:" + "f" * 64,
            "seed_snapshot_sha256": env["dataset_sha256"],
        },
        "dataset": {"alias": "fixture", "version": 1, "sha256": "f" * 64},
        "evaluator_versions": {"state": 1},
        "harness_version": 1,
        "model": {"system_id": "mocked", "version": 1},
        "memory_snapshot": None,
        "held_out_set_sha256": "a" * 64,
        "attempt": 1,
    }
    actions = {
        "capture": {
            "effect_class": "CASE_ACTION",
            "fields": [],
            "requires": [],
            "adds": ["route-complete"],
            "deletes": [],
        }
    }
    artifact = {
        "domains": {"case": {"actions": actions}},
        "environment_action_bindings": {
            **env,
            "status": "verified",
            "gaps": [],
            "synthetic_control": False,
            "virtual_action_ids": {"case": []},
            "by_type": {
                "case": {
                    "capture": {
                        "operation_id": "opaque-operation",
                        "effect_class": "CASE_ACTION",
                        "arguments": {"case_id": "TEST"},
                        "result_paths": {},
                    }
                }
            },
        },
    }
    parts = {
        "environment_spec": {"body": spec, "sha256": env["spec_sha256"]},
        "case": {"sha256": "b" * 64},
    }
    sent = {key: part["sha256"] for key, part in parts.items()}
    reset = {"episode_id": "episode", "reset_generation": 5}
    session = Mock()
    session.request.side_effect = [
        {"ok": True, **reset, "content": {f"{key}_sha256": value for key, value in sent.items()}},
        {"ok": True, "output": {"status": "accepted"}, "studio_trace_identity": reset},
        {"ok": True, "collections": {"case_review": []}, "studio_sealed": {"generation": 5}},
    ]
    plan = {
        "plan_id": "case-plan",
        "version": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "based_on": [],
        "required": [],
        "not_applicable": [],
        "steps": [
            {
                "step_id": "finish",
                "action": "capture",
                "means": {"kind": "none"},
                "skill": "ok",
                "depends_on": [],
                "on_result": {},
            }
        ],
        "decision_rule": "Proceed",
        "gaps": [],
        "confidence": 1,
    }
    check = {
        "check_id": "quality",
        "value": "actor-observed",
        "facts_used": [],
        "clauses": [],
        "confidence": 1,
    }
    if with_check:
        actions["check:quality"] = {
            "effect_class": "CHECK",
            "target_type": "check",
            "target": "quality",
            "fields": [],
            "requires": [],
            "adds": ["check-recorded"],
            "deletes": [],
        }
        actions["capture"]["requires"] = ["check-recorded"]
        artifact["environment_action_bindings"]["virtual_action_ids"]["case"] = ["check:quality"]
        plan["steps"].insert(0, {**plan["steps"][0], "step_id": "check", "action": "check:quality"})
        session.request.side_effect = [
            {
                "ok": True,
                **reset,
                "content": {f"{key}_sha256": value for key, value in sent.items()},
            },
            {
                "ok": True,
                "output": {"status": "accepted"},
                "studio_trace_identity": reset,
                "sequence": 1,
            },
            {
                "ok": True,
                "collections": {"case_review": []},
                "studio_sealed": {"generation": 5},
                "studio_evidence": {
                    "call_log": [
                        {
                            "sequence": 1,
                            "operation_id": "opaque-operation",
                            "arguments_sha256": jcs_sha256({"case_id": "TEST"}),
                            "output_sha256": jcs_sha256({"status": "accepted"}),
                        }
                    ]
                },
            },
        ]
    replies = deque(
        [
            {"tool": "capture", "args": {}},
            {"tool": "submit_plan", "args": plan},
            {"tool": "capture", "args": {}},
            {
                "final": {
                    "disposition": {
                        "decision": "done",
                        "routes": ["complete"],
                        "rationale": "Observed result",
                        "clauses": [],
                    },
                    "check_results": [],
                    "self_checks": [],
                }
            },
        ]
    )
    if with_check:
        replies.insert(2, {"tool": "submit_check", "args": check})

    def provider(messages):
        assert "hidden-truth" not in json.dumps(messages)
        assert (
            "Record a check result and its supporting references" in messages[0]["content"]
        ) is with_check
        return SimpleNamespace(text=json.dumps(replies.popleft()))

    result = execute(
        session,
        provider,
        binding=binding,
        artifact=artifact,
        artifact_sha256=jcs_sha256(artifact),
        environment_pins=env,
        case_id="TEST",
        case_type="case",
        prepared=(parts, sent),
        case_sha256=sent["case"],
        planning_problem={"initial_facts": [], "goal_routes": ["complete"]},
        actor_assignment="Investigate this case.",
        max_tool_calls=5,
        recorded_checks=RecordedChecks("TEST", "attempt", artifact["domains"]["case"])
        if with_check
        else None,
    )
    assert not replies
    assert session.request.call_count == 3
    assert session.request.call_args_list[1].args == (
        {"op": "call", "tool": "opaque-operation", "args": {"case_id": "TEST"}},
    )
    assert result["trace_v1"]["plans"] == [plan]
    assert result["trace_v1"]["calls"][0]["effect"] == "CASE_ACTION"
    assert any("before calling" in row for row in result["trace_v1"]["harness_events"])
    if with_check:
        assert result["trace_v1"]["check_results"] == [check]
        execution = result["recorded_checks"].execution(
            result["trace_v1"], {}, {"initial_facts": [], "goal_routes": ["complete"]}
        )
        assert list(event["effect"] for event in execution.events) == ["CHECK", "CASE_ACTION"]
        assert execution.plan_offsets == (0,)
