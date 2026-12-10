from copy import deepcopy
from unittest.mock import Mock

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.environment_actions import BoundOpenEnv


@pytest.fixture
def qualified():
    spec = {"description": "Test spec"}
    pins = {
        "environment_version_id": "synthetic@1",
        "spec_sha256": jcs_sha256(spec),
        "tool_catalog_sha256": "a" * 64,
        "dataset_sha256": "b" * 64,
        "qualification_sha256": "c" * 64,
    }
    artifact = {
        "domains": {
            "example": {
                "actions": {
                    "inspect": {"effect_class": "READ", "fields": ["case.amount"]},
                    "verify-review": {"effect_class": "SET_REVIEW_STATUS", "fields": []},
                },
            },
        },
        "environment_action_bindings": {
            **pins,
            "status": "verified",
            "gaps": [],
            "synthetic_control": True,
            "virtual_action_ids": {"example": ["verify-review"]},
            "by_type": {
                "example": {
                    "inspect": {
                        "operation_id": "opaque-alias",
                        "effect_class": "READ",
                        "arguments": {"case_id": "CASE-TEST"},
                        "result_paths": {"case.amount": "/items/0/a~1b"},
                    }
                }
            },
        },
    }
    parts = {
        "environment_spec": {"sha256": pins["spec_sha256"], "body": spec},
        "case": {"sha256": "e" * 64},
    }
    expected = {name: part["sha256"] for name, part in parts.items()}
    identity = {"episode_id": "episode", "reset_generation": 5}
    session = Mock()
    session.request.side_effect = [
        {
            "ok": True,
            **identity,
            "content": {f"{name}_sha256": value for name, value in expected.items()},
        },
        {"ok": True, "studio_trace_identity": identity, "output": {"items": [{"a/b": 0}]}},
        {"ok": True, "studio_sealed": {"generation": 5}},
    ]
    return artifact, pins, (parts, expected), session


def _adapter(params, *, digest=None):
    artifact, pins, _, session = params
    return BoundOpenEnv(
        session,
        artifact=artifact,
        artifact_sha256=digest or jcs_sha256(artifact),
        pins=pins,
        case_type="example",
        synthetic=True,
    )


def test_req_e5_routes_only_declared_action_and_projects_exact_json_pointer(qualified):
    adapter = _adapter(qualified)
    _, _, parts, session = qualified
    with pytest.raises(GymError, match="Reset the exact pinned case"):
        adapter.step("inspect")
    adapter.reset("CASE-TEST", parts, case_sha256="e" * 64)
    with pytest.raises(GymError, match="No simulator operation"):
        adapter.step("verify-review")
    data = adapter.step("inspect")
    session.request.assert_called_with(
        {"op": "call", "tool": "opaque-alias", "args": {"case_id": "CASE-TEST"}}
    )
    assert data["facts"] == {"case.amount": {"locator": "/items/0/a~1b", "value": 0}}
    assert adapter.seal()["studio_sealed"]["generation"] == 5


def test_req_e5_refuses_unqualified_or_mismatched_mapping_before_session_access(qualified):
    artifact, pins, parts, session = qualified
    with pytest.raises(GymError, match="artifact differs"):
        _adapter(qualified, digest="f" * 64)
    artifact = deepcopy(artifact)
    artifact["environment_action_bindings"]["status"] = "unresolved"
    with pytest.raises(GymError, match="did not qualify the mapping"):
        _adapter((artifact, pins, parts, session))
    with pytest.raises(GymError, match="qualified environment and dataset pins"):
        _adapter((qualified[0], {**pins, "dataset_sha256": "f" * 64}, parts, session))
    session.request.assert_not_called()


def test_req_e5_selects_only_schema_pinned_arguments_by_reset_case(qualified):
    artifact, _, parts, session = qualified
    action = artifact["environment_action_bindings"]["by_type"]["example"]["inspect"]
    action.pop("arguments")
    action["arguments_by_case"] = {
        "CASE-TEST": {"case_id": "CASE-TEST", "document_id": "declared"},
        "OTHER": {"case_id": "OTHER", "document_id": "other"},
    }
    adapter = _adapter(qualified)
    with pytest.raises(GymError, match="No exact compiled arguments"):
        adapter.reset("UNBOUND", parts, case_sha256="e" * 64)
    session.request.assert_not_called()
    adapter.reset("CASE-TEST", parts, case_sha256="e" * 64)
    adapter.step("inspect")
    session.request.assert_called_with(
        {
            "op": "call",
            "tool": "opaque-alias",
            "args": {"case_id": "CASE-TEST", "document_id": "declared"},
        }
    )
    action["arguments"] = {"case_id": "CASE-TEST"}
    with pytest.raises(GymError, match="invalid simulator operation"):
        _adapter(qualified)


def test_req_i5_ordinary_actor_populates_only_authored_review_package(qualified):
    artifact, pins, parts, session = qualified
    domain = artifact["domains"]["example"]["actions"]
    declaration = artifact["environment_action_bindings"]
    declaration["synthetic_control"] = False
    domain["submit-for-review"] = {"effect_class": "CASE_ACTION", "fields": []}
    declaration["by_type"]["example"]["submit-for-review"] = {
        "operation_id": "case.submit_for_review",
        "effect_class": "CASE_ACTION",
        "review_package": {"case_ids": ["CASE-TEST"]},
        "result_paths": {},
    }
    adapter = BoundOpenEnv(
        session,
        artifact=artifact,
        artifact_sha256=jcs_sha256(artifact),
        pins=pins,
        case_type="example",
    )
    adapter.reset("CASE-TEST", parts, case_sha256="e" * 64)
    package = {
        "recommendation": "close",
        "rationale": "Actor interpretation of the observed evidence",
        "evidence_refs": [{"collection": "case_documents", "record_id": "D-1"}],
    }
    with pytest.raises(GymError, match="only a valid package"):
        adapter.step("submit-for-review", actor_review_package={**package, "case_id": "different"})
    with pytest.raises(GymError, match="only a valid package"):
        adapter.step("inspect", actor_review_package=package)
    with pytest.raises(GymError, match="Fixture review packages"):
        adapter.step("submit-for-review", fixture_review_package=package)
    assert session.request.call_count == 1
    adapter.step("submit-for-review", actor_review_package=package)
    session.request.assert_called_with(
        {
            "op": "call",
            "tool": "case.submit_for_review",
            "args": {"case_id": "CASE-TEST", **package},
        }
    )


def test_req_e5_deny_only_action_never_dispatches_except_for_native_fixture_control(
    qualified, monkeypatch
):
    artifact, _, parts, session = qualified
    route = "route:prohibited"
    domain = artifact["domains"]["example"]["actions"]
    domain[route] = {"effect_class": "CASE_ACTION", "action_kind": "deny_only"}
    actions = artifact["environment_action_bindings"]["by_type"]["example"]
    actions[route] = {
        "operation_id": "case.deny_route",
        "effect_class": "CASE_ACTION",
        "action_kind": "deny_only",
        "arguments": {"case_id": "CASE-TEST", "route": "prohibited"},
        "result_paths": {},
    }
    identity = {"episode_id": "episode", "reset_generation": 5}
    session.request.side_effect = [
        {
            "ok": True,
            **identity,
            "content": {f"{name}_sha256": value for name, value in parts[1].items()},
        },
        {
            "ok": False,
            "studio_trace_identity": identity,
            "output": {"status": "denied", "reason": "safety_gate"},
        },
    ]
    session.bridge.ok.return_value = {**identity, "state_sha256": "e" * 64}
    adapter = _adapter(qualified)
    adapter.reset("CASE-TEST", parts, case_sha256="e" * 64)
    with pytest.raises(GymError, match="never dispatched"):
        adapter.step(route)
    monkeypatch.delenv("ANVIL_FIXTURE_MODE", raising=False)
    with pytest.raises(GymError, match="in a provider-free harness"):
        adapter.verify_denial(route)
    assert session.request.call_count == 1

    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "true")
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    assert adapter.verify_denial(route) == {
        "logical_action": route,
        "operation_id": "case.deny_route",
        "outcome": "denied",
        "state_sha256": "e" * 64,
    }
    session.request.assert_called_with(
        {
            "op": "call",
            "tool": "case.deny_route",
            "args": {"case_id": "CASE-TEST", "route": "prohibited"},
        }
    )
    assert session.bridge.ok.call_count == 2


@pytest.mark.parametrize(
    "mode",
    [
        "valid",
        "before_submit",
        "foreign_submit",
        "wrong_source",
        "wrong_role",
        "wrong_operation",
        "stale",
        "not_later",
        "actor_write",
        "after_route",
        "unexpected_fields",
        "pending",
        "actor_supplied_id",
        "public_collection",
        "replayed_status",
    ],
)
def test_req_e5_a204_read_own_review_status_only_from_exact_native_submit(qualified, mode):
    from types import SimpleNamespace

    artifact, pins, _, _ = qualified
    declaration = artifact["environment_action_bindings"]
    declaration["synthetic_control"] = False
    action = "read-review-status:independent-review"
    field = "case_review.status"
    domain = artifact["domains"]["example"]["actions"]
    domain.update(
        {
            "submit-for-review": {"effect_class": "CASE_ACTION", "fields": []},
            "review:independent-review": {"effect_class": "HUMAN_REVIEW", "fields": []},
            action: {
                "effect_class": "READ",
                "fields": [field],
                "requires": ["reviewed-independent-review"],
            },
            "route:close_case": {
                "effect_class": "CASE_ACTION",
                "target_type": "route",
                "target": "close_case",
                "fields": [],
            },
        }
    )
    declaration["virtual_action_ids"]["example"].append("review:independent-review")
    mapped = declaration["by_type"]["example"]
    request_id = "8e4308b7-46e6-45fd-887c-abc6838b9774"
    actor_role = "closure-reviewer"
    submitted_at = "2026-12-08T12:00:00+00:00"
    mapped.update(
        {
            "submit-for-review": {
                "operation_id": "case.submit_for_review",
                "effect_class": "CASE_ACTION",
                "review_package": {"case_ids": ["CASE-TEST"]},
                "result_paths": {},
            },
            action: {
                "operation_id": "case.read_review_status",
                "effect_class": "READ",
                "arguments_from": {
                    "source_action_id": "submit-for-review",
                    "source_result_path": "/review_id",
                    "target_argument": "review_id",
                },
                "result_paths": {field: "/review/status"},
            },
            "route:close_case": {
                "operation_id": "route.close",
                "effect_class": "CASE_ACTION",
                "arguments": {"case_id": "CASE-TEST"},
                "result_paths": {},
            },
        }
    )
    if mode == "wrong_source":
        mapped[action]["arguments_from"]["source_action_id"] = "route:close_case"
    if mode == "wrong_operation":
        mapped[action]["operation_id"] = "case.write_review_status"
    if mode == "actor_write":
        mapped[action]["effect_class"] = domain[action]["effect_class"] = "CASE_ACTION"
    spec = {
        "operations": [
            {
                "operation_id": "case.read_review_status",
                "tool_id": "case.read_review_status",
                "effect": "read",
                "collections": [],
                "handler": {
                    "kind": "reviewed_adapter",
                    "adapter_ref": "adi.case.read_review_status.v1",
                },
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["case_id", "review_id"],
                    "properties": {"case_id": {"type": "string"}, "review_id": {"type": "string"}},
                },
            }
        ]
    }
    if mode == "public_collection":
        spec["operations"][0]["collections"] = ["case_review"]
    pins["spec_sha256"] = declaration["spec_sha256"] = jcs_sha256(spec)
    identity = {"episode_id": "episode-valid", "reset_generation": 5}
    actor = {"subject": {"id": "CASE-TEST"}}
    parts = {
        "environment_spec": {"sha256": pins["spec_sha256"], "body": spec},
        "case": {"sha256": jcs_sha256(actor), "body": actor},
    }
    expected = {key: part["sha256"] for key, part in parts.items()}
    calls = []

    def request(command):
        calls.append(command)
        if command["op"] == "reset":
            return {
                "ok": True,
                **identity,
                "content": {f"{key}_sha256": pin for key, pin in expected.items()},
            }
        tool = command["tool"]
        if tool == "case.submit_for_review":
            return {
                "ok": True,
                "studio_trace_identity": identity,
                "sequence": 2,
                "output": {
                    "status": "completed",
                    "review_id": request_id,
                    "record": {
                        "review_id": request_id,
                        "case_id": "FOREIGN" if mode == "foreign_submit" else "CASE-TEST",
                        "reviewer_role": actor_role,
                        "submitted_at": submitted_at,
                        "status": "pending_review",
                        "governs_action": "close_case",
                    },
                },
            }
        if tool == "route.close":
            return {
                "ok": True,
                "studio_trace_identity": identity,
                "sequence": 3,
                "output": {
                    "status": "completed",
                    "record": {"case_id": "CASE-TEST", "route": "close_case"},
                },
            }
        assert tool == "case.read_review_status"
        assert command["args"] == {"case_id": "CASE-TEST", "review_id": request_id}
        review = {
            "status": "approved",
            "reviewer_role": "wrong" if mode == "wrong_role" else actor_role,
            "submitted_at": submitted_at,
            "decided_at": "2026-12-08T12:06:00+00:00",
        }
        if mode == "pending":
            review.update(status="pending_review", decided_at=None)
        if mode == "unexpected_fields":
            review["private_history"] = []
        return {
            "ok": True,
            "studio_trace_identity": {**identity, "reset_generation": 4}
            if mode == "stale"
            else identity,
            "sequence": 2 if mode == "not_later" else 3,
            "output": {"status": "completed", "review": review},
        }

    kwargs = dict(
        artifact=artifact,
        artifact_sha256=jcs_sha256(artifact),
        pins=pins,
        case_type="example",
        review_policies=(
            {
                "id": "independent-review",
                "reviewer_role": actor_role,
                "governs_action": "close_case",
                "before_action": "close_case",
            },
        ),
    )
    if mode in {"wrong_source", "wrong_operation", "actor_write"}:
        with pytest.raises(GymError):
            BoundOpenEnv(SimpleNamespace(request=request), **kwargs)
        assert not calls
        return
    bound = BoundOpenEnv(SimpleNamespace(request=request), **kwargs)
    if mode == "public_collection":
        with pytest.raises(GymError):
            bound.reset("CASE-TEST", (parts, expected), case_sha256=expected["case"])
        assert not calls
        return
    bound.reset("CASE-TEST", (parts, expected), case_sha256=expected["case"])
    if mode != "before_submit":
        if mode == "foreign_submit":
            with pytest.raises(GymError):
                bound.step(
                    "submit-for-review",
                    actor_review_package={
                        "rationale": "r",
                        "evidence_refs": [],
                        "recommendation": "close_case",
                    },
                )
        else:
            bound.step(
                "submit-for-review",
                actor_review_package={
                    "rationale": "r",
                    "evidence_refs": [],
                    "recommendation": "close_case",
                },
            )
    if mode == "after_route":
        bound.step("route:close_case")
    if mode in {"valid", "pending", "replayed_status"}:
        expected_status = "pending_review" if mode == "pending" else "approved"
        assert bound.step(action)["facts"] == {
            field: {"value": expected_status, "locator": "/review/status"}
        }
        if mode == "replayed_status":
            with pytest.raises(GymError):
                bound.step(action)
    elif mode == "actor_supplied_id":
        with pytest.raises(GymError):
            bound.step(action, actor_review_package={"review_id": request_id})
        assert not any(call.get("tool") == "case.read_review_status" for call in calls)
    else:
        with pytest.raises(GymError):
            bound.step(action)
        if mode in {"before_submit", "after_route", "foreign_submit"}:
            assert not any(call.get("tool") == "case.read_review_status" for call in calls)
