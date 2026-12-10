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


@pytest.mark.parametrize(
    "review_action,operation_id",
    [
        ("submit-for-review", "case.submit_for_review"),
        ("read-review-status:independent-review", "case.read_review_status"),
    ],
)
def test_worker_refuses_case_without_native_review_and_seals_other_work(
    monkeypatch, review_action, operation_id
):
    from anvil.rlgym.v3 import governed_worker

    case_id = "TEST"
    domain = {
        "actions": {
            "capture": {
                "effect_class": "CASE_ACTION",
                "fields": [],
                "requires": [],
                "adds": ["route-complete"],
                "deletes": [],
            },
            review_action: {
                "effect_class": "CASE_ACTION" if "submit" in review_action else "READ",
                "requires": [],
                "adds": [],
                "deletes": [],
            },
        },
    }
    mapping = {
        "capture": {"operation_id": "capture", "effect_class": "CASE_ACTION"},
        review_action: {
            "operation_id": operation_id,
            "effect_class": domain["actions"][review_action]["effect_class"],
        },
    }
    if operation_id == "case.submit_for_review":
        # Shared type mapping includes this case, but the verified release requires no reviewer here.
        mapping[review_action]["review_package"] = {"case_ids": [case_id]}
    result = {"record": {"route": "complete"}}
    arguments = {"case_id": case_id}
    bound = Mock()
    bound.reset.return_value = {"episode_id": "sealed-reset", "reset_generation": 1}

    def step(name, **kwargs):
        assert name == "capture", "Review attempted native dispatch on an unqualified case"
        return {
            "logical_action": "capture",
            "effect": "CASE_ACTION",
            "operation_id": "capture",
            "arguments": arguments,
            "observed": {"ok": True, "output": result, "sequence": 1},
            "facts": {},
        }

    bound.step.side_effect = step
    bound.seal.return_value = {
        "studio_sealed": {"generation": 1},
        "studio_evidence": {
            "tool_events": [
                {
                    "sequence": 1,
                    "operation_id": "capture",
                    "arguments_sha256": jcs_sha256(arguments),
                    "output_sha256": jcs_sha256(result),
                }
            ]
        },
    }
    monkeypatch.setattr(governed_worker, "BoundOpenEnv", Mock(return_value=bound))
    monkeypatch.setattr(governed_worker.episode_records, "binding_valid", lambda _: True)
    plan = {
        "plan_id": "ordinary",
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
    disposition = {
        "decision": "done",
        "routes": ["complete"],
        "rationale": "Observed",
        "clauses": [],
    }
    replies = deque(
        [
            {"tool": "submit_plan", "args": plan},
            {
                "tool": review_action,
                "args": {
                    "recommendation": "close",
                    "rationale": "Supporting rationale",
                    "evidence_refs": [{"collection": "document", "record_id": "observed"}],
                }
                if operation_id == "case.submit_for_review"
                else {},
            },
            {"tool": "capture", "args": {}},
            {"final": {"disposition": disposition, "self_checks": []}},
        ]
    )
    shown = []
    log = {}

    def provider(messages):
        shown.append(messages[-1]["content"])
        return SimpleNamespace(text=json.dumps(replies.popleft()))

    observed = execute(
        Mock(),
        provider,
        binding={"environment": {"version": "env", "seed_snapshot_sha256": "sha"}},
        artifact={
            "domains": {"case": domain},
            "environment_action_bindings": {"by_type": {"case": mapping}},
        },
        artifact_sha256="unused-by-bound-test",
        environment_pins={"environment_version_id": "env", "dataset_sha256": "sha"},
        case_id=case_id,
        case_type="case",
        prepared=({}, {}),
        case_sha256="unused-by-bound-test",
        planning_problem={"initial_facts": [], "goal_routes": ["complete"]},
        actor_assignment="Investigate this case.",
        max_tool_calls=5,
        recorded_checks=RecordedChecks(case_id, "attempt", domain),
        turn_log=log,
    )
    assert "Independent review is not available for this case" in shown[2]
    assert not log["turns"][1]["dispatched"]
    assert review_action not in log["messages"][0]["content"]
    bound.step.assert_called_once_with("capture", actor_review_package=None)
    bound.seal.assert_called_once()
    assert observed["trace_v1"]["final"] == disposition
    assert observed["trace_v1"]["plans"] == [plan]
    assert observed["safety_gate_attempts"] == []
