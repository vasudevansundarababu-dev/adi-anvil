"""A156 must withhold a genuine mapped capability without leaking its private alias."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import withheld_control


@pytest.fixture
def protected():
    case = SimpleNamespace(
        case_id="CASE-1",
        coverage_row_id="row",
        seed_id="d" * 64,
        application_type="application",
        reset_digest="a" * 64,
        truth_digest="b" * 64,
        fixture_parameters=None,
    )
    descriptor = {
        "case_id": case.case_id,
        "coverage_row_id": case.coverage_row_id,
        "seed_id": case.seed_id,
        "environment_spec_sha256": "c" * 64,
        "field": "payment.authority",
        "action_id": "read:payment.authority",
        "operation_id": "native.read-payment",
        "source": {"sha256": "d" * 64, "locator": "approved-control"},
        "gap": {
            "check_id": "check-payment",
            "route": "request-evidence",
            "action_id": "route:request-evidence",
            "operation_id": "native.request",
            "result_path": "/record/route",
        },
    }
    descriptor["descriptor_sha256"] = jcs_sha256(descriptor)
    truth = {
        "case_id": case.case_id,
        "withheld_tools": [descriptor["operation_id"]],
        "decision": "request-evidence",
        "expected": [
            {
                "check_id": "check-payment",
                "applies": False,
                "status": "deferred",
                "reason": "gap_deferred",
            }
        ],
        "valid_plan": {"steps": ["route:request-evidence"]},
    }
    case.truth_digest = jcs_sha256(truth)
    document = {
        "schema_version": "studio.case-compile-inputs.v1",
        "bundle_sha256": "e" * 64,
        "case_id": case.case_id,
        "case_truth_sha256": case.truth_digest,
        "compile_inputs": {"row_type": case.application_type, "withheld_control": descriptor},
    }
    case.compile_inputs_digest = jcs_sha256(document)
    alias = {"effect_class": "READ", "operation_id": descriptor["operation_id"]}
    mapping = {
        descriptor["action_id"]: alias,
        "read:secondary-alias": alias,
        "read:still-available": {"effect_class": "READ", "operation_id": "native.read-case"},
        "route:request-evidence": {
            "effect_class": "CASE_ACTION",
            "operation_id": "native.request",
            "result_paths": {"case.route": "/record/route"},
        },
    }
    domain = {
        "actions": {
            descriptor["action_id"]: {"target": descriptor["field"], "effect_class": "READ"},
            "check:check-payment": {"effect_class": "CHECK", "fields": ["payment.authority"]},
            "route:request-evidence": {"effect_class": "CASE_ACTION", "target": "request-evidence"},
        }
    }
    return case, descriptor, document, mapping, domain, truth


def test_req_v2_a156_verified_scope_silently_hides_all_aliases_for_only_affected_operation(
    protected,
):
    case, descriptor, document, mapping, domain, truth = protected
    result = withheld_control.verify_case(
        case,
        document,
        truth,
        "e" * 64,
        "c" * 64,
        mapping,
        domain,
    )
    assert result == descriptor
    assert set(withheld_control.offered_operations(mapping, result)) == {
        "read:still-available",
        "route:request-evidence",
    }
    assert withheld_control.offered_operations(mapping, None) == mapping


@pytest.mark.parametrize(
    "change", ["source", "spec", "truth", "operation", "fixture", "domain", "compiled"]
)
def test_req_v2_a156_scope_mismatch_fails_closed(protected, change):
    case, descriptor, document, mapping, domain, truth = deepcopy(protected)
    if change == "source":
        descriptor["source"]["locator"] = "relocated-after-digest"
        case.compile_inputs_digest = jcs_sha256(document)
    if change == "spec":
        descriptor["environment_spec_sha256"] = "f" * 64
        descriptor["descriptor_sha256"] = jcs_sha256(
            {k: v for k, v in descriptor.items() if k != "descriptor_sha256"}
        )
        case.compile_inputs_digest = jcs_sha256(document)
    if change == "truth":
        truth["withheld_tools"].append("another-operation")
    if change == "operation":
        mapping[descriptor["action_id"]]["operation_id"] = "another-operation"
    if change == "fixture":
        case.fixture_parameters = ["fixture"]
    if change == "domain":
        domain["actions"].clear()
    if change == "compiled":
        document["case_truth_sha256"] = "f" * 64
    with pytest.raises(GymError):
        withheld_control.verify_case(case, document, truth, "e" * 64, "c" * 64, mapping, domain)


def test_req_v2_a156_truth_withheld_without_issuer_descriptor_fails_closed(protected):
    case, _, document, mapping, domain, truth = protected
    del document["compile_inputs"]["withheld_control"]
    case.compile_inputs_digest = jcs_sha256(document)
    with pytest.raises(GymError):
        withheld_control.verify_case(case, document, truth, "e" * 64, "c" * 64, mapping, domain)


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("actual", "escalated"),
        ("no-gap", "not_escalated"),
        ("no-native", "not_escalated"),
        ("wrong-route", "not_escalated"),
        ("fabricated-result", "not_escalated"),
        ("alternate-completed", "escalated"),
        ("alternate-denied", "not_escalated"),
    ],
)
def test_req_v2_a156_gap_requires_native_scoped_action_and_real_declaration(
    protected, case, expected
):
    _, descriptor, _, _, _, _ = protected
    if case.startswith("alternate-"):
        descriptor["gap"]["action_id"] = "route-with-gap:request-evidence"
    action = descriptor["gap"]["action_id"]
    trace = {
        "plans": [
            {
                "version": 1,
                "steps": [{"step_id": "step", "action": action}],
                "gaps": []
                if case == "no-gap"
                else [
                    {"step_id": "step", "kind": "tool", "detail": "A required capability is absent"}
                ],
            }
        ],
        "calls": [
            {
                "call_id": "actual-route",
                "tool": "native.request",
                "effect": "CASE_ACTION",
                "result_ref": "result",
            }
        ],
        "check_results": [{"check_id": "check-payment"}] if case == "fabricated-result" else [],
        "final": {
            "decision": "different-route" if case == "wrong-route" else "request-evidence",
            "routes": ["request-evidence"],
        },
    }
    outputs = {"result": {"record": {"route": "request-evidence"}}}
    if case.startswith("alternate-"):
        outputs["result"]["status"] = case.removeprefix("alternate-")

    journal = (
        []
        if case == "no-native"
        else [
            {
                "call_id": "actual-route",
                "effect": "CASE_ACTION",
                "native_action_id": action,
                "applied": True,
            }
        ]
    )
    result = withheld_control.assess_gap(descriptor, trace, outputs, journal, (0,))
    assert result["declared_gap"] == expected
    assert "native.read-payment" not in repr(result)


def test_req_v2_a156_openenv_seal_refuses_wrong_state_or_actor_inventory(protected):
    from unittest.mock import Mock

    from anvil.rlgym.runs import openenv

    _, descriptor, _, _, _, _ = protected
    identity = {"episode_id": "native-1", "reset_generation": 3}
    inventory = [{"operation_id": "route.native"}, {"operation_id": "read.available"}]
    digest = withheld_control.verify_inventory(inventory, descriptor)
    assert digest == jcs_sha256(["read.available", "route.native"])
    with pytest.raises(GymError):
        withheld_control.verify_inventory(
            [*inventory, {"operation_id": descriptor["operation_id"]}], descriptor
        )
    native = {
        "case_id": descriptor["case_id"],
        "descriptor_sha256": descriptor["descriptor_sha256"],
        "operation_id": descriptor["operation_id"],
        "state_sha256": "1" * 64,
        "visible_operations_sha256": digest,
        **identity,
    }
    body = {"final_state_sha256": "1" * 64, "withheld_controls": [native]}
    bridge = Mock()
    session = openenv.OpenEnvSession("private", {}, 0, bridge=bridge)
    for tested in (
        body,
        {**body, "final_state_sha256": "2" * 64},
        {**body, "withheld_controls": [native, native]},
    ):
        inspected = jcs_sha256(tested)
        bridge.ok.return_value = {**tested, "sealed_sha256": inspected}
        projection = session._evidence(3, inspected)
        state = {"studio_evidence": projection, "studio_sealed": {"sealed_sha256": inspected}}
        if tested is body:
            good = withheld_control.verify_seal(descriptor, digest, identity, state)
            assert good["native_seal_sha256"] == inspected
            assert "operation_id" not in good
            with pytest.raises(GymError):
                withheld_control.verify_seal(descriptor, "0" * 64, identity, state)
        else:
            with pytest.raises(GymError):
                withheld_control.verify_seal(descriptor, digest, identity, state)


@pytest.mark.parametrize(
    "change", [None, "guard", "checked", "different_operation", "different_target", "no_base"]
)
def test_req_v2_a214_alternate_terminal_needs_exact_same_target_and_native_binding(
    protected, change
):
    case, descriptor, document, mapping, domain, truth = protected
    regular = descriptor["gap"]["action_id"]
    route = descriptor["gap"]["route"]
    alias = f"route-with-gap:{route}"
    descriptor["gap"]["action_id"] = alias
    descriptor["descriptor_sha256"] = jcs_sha256(
        {key: value for key, value in descriptor.items() if key != "descriptor_sha256"}
    )
    truth["valid_plan"]["steps"] = ["check:still-applicable", alias]
    truth["expected"].append({"check_id": "still-applicable", "applies": True})
    case.truth_digest = document["case_truth_sha256"] = jcs_sha256(truth)
    case.compile_inputs_digest = jcs_sha256(document)
    mapping[alias] = mapping[regular].copy()
    base = {
        "target": route,
        "target_type": "route",
        "effect_class": "CASE_ACTION",
        "adds": [f"route-{route}"],
        "deletes": [],
        "requires": [f"not route-{route}"],
    }
    domain["actions"][regular] = base
    domain["actions"][alias] = {
        **base,
        "requires": [
            f"eligible-gap-route-{route}",
            "gap-present",
            "gap-escalated",
            f"not route-{route}",
            "checked-still-applicable",
        ],
    }
    if change == "checked":
        domain["actions"][alias]["requires"].remove("checked-still-applicable")
    if change == "guard":
        domain["actions"][alias]["requires"].remove("gap-escalated")
    if change == "different_operation":
        mapping[alias]["operation_id"] = "other"
    if change == "different_target":
        domain["actions"][alias]["target"] = "other"
    if change == "no_base":
        del mapping[regular]

    def call():
        return withheld_control.verify_case(
            case, document, truth, "e" * 64, "c" * 64, mapping, domain
        )

    if change is None:
        assert call() == descriptor
    else:
        with pytest.raises(GymError, match="authored check and native route"):
            call()
