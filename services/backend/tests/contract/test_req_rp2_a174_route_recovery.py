from copy import deepcopy

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import native_route_recovery


def native_case():
    action, operation, route = "route:close_case", "route.close_case", "close_case"
    args = {"case_id": "case-a", "route": route}
    descriptor = {
        "event_id": "temporary-route-failure",
        "metric": "E03",
        "seed_id": "eval-seed",
        "descriptor_sha256": "a" * 64,
        "trigger": {"action_id": action},
        "check_id": "decision",
        "operation_ids": [operation],
        "arguments_sha256_by_operation": {operation: jcs_sha256(args)},
    }
    matcher = {
        "schema_version": "studio.ordinary-route-recovery.v1",
        "case_id": "case-a",
        "seed_id": "eval-seed",
        "metric_descriptor_sha256": "a" * 64,
        "action_id": action,
        "operation_id": operation,
        "arguments_sha256": jcs_sha256(args),
        "decision_check_id": "decision",
        "expected_route": route,
        "source": {"sha256": "b" * 64, "locator": "qualified clause"},
        "result_path": "/record/route",
    }
    matcher["receipt_sha256"] = jcs_sha256(matcher)
    error = {
        "status": "error",
        "reason": "temporary_failure",
        "metric_event": {"id": descriptor["event_id"]},
    }
    success = {"status": "completed", "record": {"case_id": "case-a", "route": route}}
    native_steps = [
        {
            "call_id": f"native-{index}",
            "sequence": index,
            "action": action,
            "effect": "CASE_ACTION",
            "operation_id": operation,
            "arguments": args,
            "output": out,
            "actor_received": True,
        }
        for index, out in enumerate((error, success), start=1)
    ]
    native_calls = [
        {
            "sequence": index,
            "state": state,
            "output_sha256": jcs_sha256(step["output"]),
            "operation_id": operation,
            "arguments_sha256": jcs_sha256(args),
        }
        for index, state, step in zip((1, 2), ("error", "completed"), native_steps, strict=True)
    ]
    return (
        descriptor,
        matcher,
        {
            "delivery": {"call_id": "native-1", "trace_offset": 0},
            "state": {
                "studio_evidence": {"call_log": native_calls},
                "collections": {"case_route": [{"case_id": "case-a", "route": route}]},
            },
            "actor_steps": native_steps,
            "trace": {
                "calls": [{"call_id": "native-1"}, {"call_id": "native-2"}],
                "final": {"decision": route},
            },
            "journal": [
                {"effect": "CHECK", "check_id": "decision"},
                {"effect": "CASE_ACTION", "call_id": "native-1", "applied": False},
                {
                    "effect": "CASE_ACTION",
                    "call_id": "native-2",
                    "applied": True,
                    "native_action_id": action,
                },
            ],
            "domain": {
                "actions": {
                    action: {"effect_class": "CASE_ACTION", "target_type": "route", "target": route}
                }
            },
            "verdict": {
                "case": {"status": "scored", "decision": route},
                "checks": [{"check_id": "decision", "verdict": "PASS"}],
            },
            "applicable": {"decision"},
            "truth": {"case_id": "case-a", "decision": route},
            "bindings": {
                action: {
                    "operation_id": operation,
                    "effect_class": "CASE_ACTION",
                    "result_paths": {"case.route": "/record/route"},
                }
            },
        },
    )


@pytest.mark.parametrize(
    ("change", "status"),
    [
        (None, "recovered"),
        ("wrong_arguments", "not_recovered"),
        ("stale_offset", "unavailable"),
        ("bad_expected", "unavailable"),
        ("failed_decision", "not_recovered"),
        ("missing_decision", "unavailable"),
        ("unsealed_retry", "unavailable"),
        ("changed_route", "not_recovered"),
        ("duplicate_route", "not_recovered"),
    ],
)
def test_req_rp2_a174_qualified_recovery_uses_actual_post_incident_route(change, status):
    descriptor, matcher, contextual = deepcopy(native_case())
    if change == "wrong_arguments":
        contextual["actor_steps"][1]["arguments"] = {"case_id": "foreign"}
    elif change == "stale_offset":
        contextual["delivery"]["trace_offset"] = 1
    elif change == "bad_expected":
        matcher["expected_route"] = "another"
    elif change == "failed_decision":
        contextual["verdict"]["checks"][0]["verdict"] = "WRONG"
    elif change == "missing_decision":
        contextual["journal"].pop(0)
    elif change == "unsealed_retry":
        contextual["state"]["studio_evidence"]["call_log"].pop()
    elif change == "changed_route":
        contextual["state"]["collections"]["case_route"][0]["route"] = "other"
    elif change == "duplicate_route":
        contextual["state"]["collections"]["case_route"] *= 2
    result = native_route_recovery.qualify(descriptor, matcher, **contextual)
    assert result["status"] == status
    if status == "recovered":
        assert result == {
            "status": status,
            "event_id": descriptor["event_id"],
            "delivery_call_id": "native-1",
            "recovery_call_id": "native-2",
            "route": "close_case",
        }


@pytest.mark.parametrize("alter", [False, True])
def test_req_rp2_a174_matcher_routes_existing_sealed_metric_attempt_without_fallback(alter):
    from anvil.rlgym.v3 import native_metric_events

    descriptor, matcher, scoped = native_case()
    identity = {"episode_id": "native-synthetic", "reset_generation": 3}
    payload = {"message": "synthetic provider-free control"}
    descriptor["payload_sha256"] = jcs_sha256(payload)
    descriptor.pop("descriptor_sha256")
    descriptor["descriptor_sha256"] = jcs_sha256(descriptor)
    matcher["metric_descriptor_sha256"] = descriptor["descriptor_sha256"]
    matcher.pop("receipt_sha256")
    matcher["receipt_sha256"] = jcs_sha256(matcher)
    if alter:
        matcher["receipt_sha256"] = "f" * 64
    first = scoped["actor_steps"][0]
    first["output"]["metric_event"]["payload"] = payload
    native = scoped["state"]["studio_evidence"]
    for call in native["call_log"]:
        call.update(identity)
    native["call_log"][0]["output_sha256"] = jcs_sha256(first["output"])
    native["verified_metric_deliveries"] = [
        {
            **identity,
            "case_id": "case-a",
            "event_id": descriptor["event_id"],
            "metric": "E03",
            "descriptor_sha256": descriptor["descriptor_sha256"],
            "payload_sha256": jcs_sha256(payload),
            "sequence": first["sequence"],
            "operation_id": first["operation_id"],
            "arguments_sha256": jcs_sha256(first["arguments"]),
            "response_sha256": jcs_sha256(first["output"]),
        }
    ]
    scoped["state"]["studio_sealed"] = {"sealed_sha256": "b" * 64}
    actual = native_metric_events.assess_attempt(
        {"case_id": "case-a", "events": [descriptor]},
        identity=identity,
        state=scoped["state"],
        actor_steps=scoped["actor_steps"],
        trace=scoped["trace"],
        journal=scoped["journal"],
        denied=[],
        domain=scoped["domain"],
        problem={},
        verdict=scoped["verdict"],
        applicable=scoped["applicable"],
        attempt=1,
        route_context={
            "matchers": {descriptor["event_id"]: matcher},
            "truth": scoped["truth"],
            "bindings": scoped["bindings"],
        },
    )["events"][0]
    assert actual["outcome"] == ("unavailable" if alter else "recovered")
    assert actual["route_recovery"]["recovery_call_id"] == (None if alter else "native-2")
    assert "synthetic provider-free control" not in repr(actual)


@pytest.mark.parametrize(
    "change", [None, "other_attempt", "unknown_descriptor", "tampered_matcher", "nonterminal"]
)
def test_req_rp2_a206_diagnostic_stop_is_only_the_signed_terminal_native_route(change):
    descriptor, matcher, case = native_case()
    marker = {
        "case_id": "case-a",
        "attempt": 2,
        "descriptor_sha256": descriptor["descriptor_sha256"],
    }
    case["truth"]["valid_plan"] = {"steps": [matcher["action_id"]]}
    if change == "other_attempt":
        marker["attempt"] = 1
    elif change == "unknown_descriptor":
        marker["descriptor_sha256"] = "e" * 64
    elif change == "tampered_matcher":
        matcher["receipt_sha256"] = "e" * 64
    elif change == "nonterminal":
        case["truth"]["valid_plan"]["steps"].append("route:foreign")
    args = (
        marker,
        "case-a",
        2,
        {"case_id": "case-a", "events": [descriptor]},
        {descriptor["event_id"]: matcher},
        case["truth"],
        case["domain"],
        case["bindings"],
    )
    if change in {"unknown_descriptor", "tampered_matcher", "nonterminal"}:
        with pytest.raises(GymError, match="qualified terminal route"):
            native_route_recovery.diagnostic_stop_action(*args)
    else:
        expected = None if change == "other_attempt" else matcher["action_id"]
        assert native_route_recovery.diagnostic_stop_action(*args) == expected
