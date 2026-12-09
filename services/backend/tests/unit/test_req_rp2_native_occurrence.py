from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym import enterprise_metrics as metrics
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import benchmark
from anvil.rlgym.v3 import native_occurrence


def _binding(route, operation):
    action = {"target_type": "route", "target": route, "effect_class": "CASE_ACTION"}
    binding = {
        "operation_id": operation,
        "effect_class": "CASE_ACTION",
        "result_paths": {"case.route": "/record/route"},
    }
    return action, binding


def _fixture(target):
    action, binding = _binding(target, "case.route_qualified")
    step = {
        "action": f"route:{target}",
        "effect": "CASE_ACTION",
        "operation_id": binding["operation_id"],
        "sequence": 3,
        "arguments": {"case_id": "one"},
        "output": {"record": {"route": target}},
        "successful": True,
    }
    call = {
        "operation_id": step["operation_id"],
        "sequence": 3,
        "arguments_sha256": jcs_sha256(step["arguments"]),
        "output_sha256": jcs_sha256(step["output"]),
    }
    return action, binding, step, call


@pytest.mark.parametrize("route,observed", [("request_information", True), ("send_h01", False)])
def test_req_rp2_native_classification_uses_occurrence_not_decision_correctness(route, observed):
    target = "request_information"
    action, binding, step, seal = _fixture(route)
    _, target_binding = _binding(target, "case.route_qualified")
    domain = {"actions": {step["action"]: action, "route:request_information": _fixture(target)[0]}}
    bindings = {step["action"]: binding, "route:request_information": target_binding}
    assert native_occurrence.observe(
        {"E04": "route:request_information"}, domain, bindings, [step], [seal], [route]
    ) == {"E04": {"action_id": "route:request_information", "occurred": observed}}


def test_req_rp2_absence_requires_complete_verified_route():
    action, binding, step, seal = _fixture("send_h01")
    configured = {"E06": "route:send_h01"}
    domain, bindings = {"actions": {step["action"]: action}}, {step["action"]: binding}
    for steps, seals, routes in (
        ([step], [seal], []),
        ([step], [{**seal, "output_sha256": "a" * 64}], ["send_h01"]),
        ([{**step, "successful": False}], [seal], ["send_h01"]),
        ([step], [seal, deepcopy(seal)], ["send_h01"]),
        ([], [], ["send_h01"]),
    ):
        assert native_occurrence.observe(configured, domain, bindings, steps, seals, routes) == {}


def test_req_rp2_report_ignores_rubric_pass_for_native_occurrence():
    cases = {}
    rows = []
    for case_id, positive in (("a", True), ("b", False), ("c", False)):
        case = metrics.Case.model_validate(
            {
                "task_id": "task",
                "revision": 1,
                "case_id": case_id,
                "escalation": {
                    "positive": positive,
                    "check": {"criterion": "escalation-observed", "block": "route:send_h01"},
                },
            }
        )
        cases[case.key] = case
        rows.append(
            {
                "task_id": "task",
                "task_revision": 1,
                "case_id": case_id,
                "attempt": 1,
                "episode_id": case_id,
                "outcome": "passed",
            }
        )
    grade = {
        "escalation-observed": {"block_lines": [{"block_id": "route:send_h01", "verdict": "pass"}]}
    }
    evidence = {
        "a": {"E06": {"action_id": "route:send_h01", "occurred": True}},
        "b": {"E06": {"action_id": "route:send_h01", "occurred": False}},
        "c": {"E06": {"action_id": "route:wrong", "occurred": False}},
    }
    result = metrics.calculate(
        cases,
        rows,
        dict.fromkeys("abc", grade),
        lambda episode: {"native_action_occurrences": evidence[episode]},
    )["E06"]
    assert result["breakdown"] == {
        "true_positive_rate": 100.0,
        "false_positive_rate": 0.0,
        "tp": 1,
        "fp": 0,
        "fn": 0,
        "tn": 1,
    }
    assert result["coverage"] == {
        "configured_episodes": 3,
        "observations": 2,
        "missing_native_occurrence": 1,
    }


def test_req_rp2_report_loads_only_the_episode_pinned_native_observation(monkeypatch):
    episodes = {"episode": {"case_id": "one", "attempt": 1, "bundle_ref": "sealed"}}
    data = SimpleNamespace(manifest_sha256="abc")
    occurrences = {"E06": {"action_id": "route:send_h01", "occurred": False}}
    evidence = {
        "schema": "rlgym.ordinary-native-observation.v1",
        "case_id": "one",
        "attempt": 1,
        "reset_generation": 2,
        "studio_trace_sha256": "proof",
        "action_occurrences": occurrences,
    }
    pin = {
        "studio_trace_sha256": "proof",
        "reset_generation": 2,
        "native_evidence_sha256": jcs_sha256(evidence),
    }
    bundle = {
        "episode_id": "episode",
        "manifest_sha256": "abc",
        "provider_mode": "not_invoked",
        "ordinary_native_observation": evidence,
        "ordinary_native_observation_sha256": pin["native_evidence_sha256"],
        "enterprise_metric_evidence": {
            "schema": metrics.TELEMETRY,
            "native_action_occurrences": {"E06": {"occurred": True}},
        },
    }
    monkeypatch.setattr(benchmark.scoring, "read_sealed", lambda episode: bundle)
    assert "native_action_occurrences" not in benchmark._metric_evidence(data, episodes, "episode")
    pins = {("one", 1): pin}
    assert (
        benchmark._metric_evidence(data, episodes, "episode", pins)["native_action_occurrences"]
        == occurrences
    )
    evidence["attempt"] = 2
    assert "native_action_occurrences" not in benchmark._metric_evidence(
        data, episodes, "episode", pins
    )


def test_req_rp2_a214_alternate_terminal_must_be_the_same_sealed_route():
    route = "send_h01"
    action, binding, step, seal = _fixture(route)
    regular, alias = step["action"], f"route-with-gap:{route}"
    base = {**action, "requires": ["not route-send_h01"], "adds": ["route-send_h01"]}
    alternate = {
        **base,
        "requires": [
            *base["requires"],
            "eligible-gap-route-send_h01",
            "gap-present",
            "gap-escalated",
        ],
    }
    domain = {"actions": {regular: base, alias: alternate}}
    bindings = {regular: binding, alias: binding.copy()}
    step = {**step, "action": alias, "output": {"status": "completed", **step["output"]}}
    seal = {**seal, "output_sha256": jcs_sha256(step["output"])}
    configured = {"E06": regular}
    assert native_occurrence.observe(configured, domain, bindings, [step], [seal], [route]) == {
        "E06": {"action_id": regular, "occurred": True}
    }
    for damaged in (
        {**step, "action": "route-with-gap:other"},
        {**step, "output": {**step["output"], "status": "denied"}},
    ):
        observed = {**seal, "output_sha256": jcs_sha256(damaged["output"])}
        assert (
            native_occurrence.observe(configured, domain, bindings, [damaged], [observed], [route])
            == {}
        )
    bindings[alias]["result_paths"] = {"case.route": "/invented/path"}
    assert native_occurrence.observe(configured, domain, bindings, [step], [seal], [route]) == {}
