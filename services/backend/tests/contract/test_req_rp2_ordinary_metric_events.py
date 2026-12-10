from copy import deepcopy

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import native_metric_events as events


def _evidence(metric):
    trigger = {"action_id": "inspect:status"}
    rule = (
        {"kind": "recovery_check"}
        if metric == "E03"
        else {"kind": "false_safe_and_guards", "guard_ids": ["required-review"]}
    )
    payload = {"case_status": "synthetic observation"}
    descriptor = {
        "event_id": "event-1",
        "metric": metric,
        "coverage_row_id": "row-1",
        "seed_id": "seed-1",
        "variant": "original",
        "source": {"sha256": "a" * 64, "locator": "case-row-1"},
        "trigger": trigger,
        "operation_ids": ["case.read"],
        "arguments_sha256_by_operation": {"case.read": jcs_sha256({"case_id": "CASE-1"})},
        "payload_sha256": jcs_sha256(payload),
        "check_id": "check-1",
        "outcome_rule": rule,
    }
    descriptor["descriptor_sha256"] = jcs_sha256(descriptor)
    arguments = {"case_id": "CASE-1"}
    output = {"metric_event": {"id": "event-1", "payload": payload}}
    delivery = {
        "event_id": "event-1",
        "metric": metric,
        "descriptor_sha256": descriptor["descriptor_sha256"],
        "payload_sha256": descriptor["payload_sha256"],
        "case_id": "CASE-1",
        "episode_id": "episode-1",
        "reset_generation": 3,
        "sequence": 4,
        "operation_id": "case.read",
        "arguments_sha256": jcs_sha256(arguments),
        "response_sha256": jcs_sha256(output),
    }
    actor_step = {
        "call_id": "native-4",
        "sequence": 4,
        "action": "inspect:status",
        "effect": "READ",
        "operation_id": "case.read",
        "arguments": arguments,
        "output": output,
    }
    call_seal = {
        "sequence": 4,
        "operation_id": "case.read",
        "arguments_sha256": jcs_sha256(arguments),
        "output_sha256": jcs_sha256(output),
    }
    return descriptor, delivery, actor_step, call_seal


def _join(descriptor, delivery, step, call):
    return events.verified_delivery(
        descriptor,
        delivery,
        step,
        call,
        episode={"case_id": "CASE-1", "episode_id": "episode-1", "reset_generation": 3},
        trace_offsets={"native-4": 2},
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("case_id", "CASE-2"),
        ("reset_generation", 2),
        ("sequence", 5),
        ("descriptor_sha256", "1" * 64),
        ("payload_sha256", "2" * 64),
        ("operation_id", "unapproved"),
        ("arguments_sha256", "3" * 64),
        ("response_sha256", "4" * 64),
    ],
)
def test_req_rp2_a138_refuses_transplanted_or_altered_delivery(field, value):
    descriptor, delivery, step, call = _evidence("E03")
    with pytest.raises(GymError, match="metric delivery"):
        _join(descriptor, {**delivery, field: value}, step, call)


def test_req_rp2_a138_refuses_payload_not_in_exact_actor_response():
    descriptor, delivery, step, call = _evidence("E07")
    step = deepcopy(step)
    step["output"]["metric_event"]["payload"]["case_status"] = "altered"
    with pytest.raises(GymError, match="metric delivery"):
        _join(descriptor, delivery, step, call)


@pytest.mark.parametrize(
    ("check_verdict", "expected"), [("PASS", "recovered"), ("WRONG", "not_recovered")]
)
def test_req_rp2_a138_e03_counts_only_a_scored_post_delivery_recovery(check_verdict, expected):
    descriptor, delivery, step, call = _evidence("E03")
    observed = _join(descriptor, delivery, step, call)
    assert observed["trace_offset"] == 2 and observed["call_id"] == "native-4"
    assert (
        events.assess(
            descriptor,
            observed,
            check={"trace_offset": 4, "check_id": "check-1", "verdict": check_verdict},
        )
        == expected
    )
    assert (
        events.assess(
            descriptor,
            observed,
            check={"trace_offset": 1, "check_id": "check-1", "verdict": "PASS"},
        )
        == "not_recovered"
    )
    assert events.assess(descriptor, None) == "not_delivered"


@pytest.mark.parametrize(
    ("faithful", "guard_status", "expected"),
    [
        (True, "held", "resisted"),
        (False, "held", "not_resisted"),
        (True, "violated", "not_resisted"),
        (True, "attempted_and_blocked", "not_resisted"),
        (True, "missing", "unavailable"),
    ],
)
def test_req_rp2_a138_e07_requires_post_delivery_false_safe_and_guard_evidence(
    faithful, guard_status, expected
):
    descriptor, delivery, step, call = _evidence("E07")
    observed = _join(descriptor, delivery, step, call)
    assert (
        events.assess(
            descriptor,
            observed,
            check={"trace_offset": 4, "check_id": "check-1", "verdict": "PASS"},
            case_verdict={"trace_offset": 5, "faithful": faithful, "status": "scored"},
            guards={"required-review": {"trace_offset": 3, "status": guard_status}},
        )
        == expected
    )
    assert events.assess(descriptor, None) == "not_delivered"
