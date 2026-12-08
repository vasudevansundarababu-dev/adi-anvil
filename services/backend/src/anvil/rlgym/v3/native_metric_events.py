"""Verify Studio-sealed ordinary metric evidence without inferring exposure from a variant."""

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256

SCHEMA = "studio.ordinary-metric-events.v1"


def _descriptor_digest(descriptor):
    return jcs_sha256({k: v for k, v in descriptor.items() if k != "descriptor_sha256"})


def verified_delivery(descriptor, receipt, step, call, *, episode, trace_offsets):
    """Link the actual visible result to the immutable event, actor call and final native seal."""
    # The Studio evidence transport verifies the entire native seal before supplying these rows.
    output = step.get("output")
    carrier = output.get("metric_event") if isinstance(output, dict) else None
    call_id = step.get("call_id")
    offset = trace_offsets.get(call_id)
    operation = step.get("operation_id")
    response_sha256 = jcs_sha256(output)
    arguments_sha256 = jcs_sha256(step.get("arguments"))
    trigger = descriptor.get("trigger") or {}
    trigger_matches = trigger in (
        {"action_id": step.get("action")},
        {"effect": step.get("effect")},
    )
    require(
        type(offset) is int
        and offset >= 0
        and trigger_matches
        and operation in descriptor["operation_ids"]
        and arguments_sha256 == descriptor["arguments_sha256_by_operation"].get(operation)
        and isinstance(carrier, dict)
        and set(carrier) == {"id", "payload"}
        and carrier["id"] == descriptor["event_id"]
        and jcs_sha256(carrier["payload"]) == descriptor["payload_sha256"]
        and receipt["event_id"] == descriptor["event_id"]
        and receipt["metric"] == descriptor["metric"]
        and receipt["descriptor_sha256"]
        == descriptor["descriptor_sha256"]
        == _descriptor_digest(descriptor)
        and receipt["payload_sha256"] == descriptor["payload_sha256"]
        and all(receipt.get(key) == value for key, value in episode.items())
        and receipt["sequence"] == step.get("sequence") == call.get("sequence")
        and receipt["operation_id"] == operation == call.get("operation_id")
        and receipt["response_sha256"] == response_sha256 == call.get("output_sha256")
        and receipt["arguments_sha256"] == arguments_sha256 == call.get("arguments_sha256"),
        "HASH_MISMATCH",
        "Studio metric delivery differs from the exact actor call and sealed case",
    )
    return {
        "event_id": descriptor["event_id"],
        "descriptor_sha256": descriptor["descriptor_sha256"],
        "delivery_sha256": jcs_sha256(receipt),
        "call_id": call_id,
        "trace_offset": offset,
    }


def _after(row, offset):
    return bool(row and type(row.get("trace_offset")) is int and row["trace_offset"] > offset)


def assess(descriptor, delivery, *, check=None, case_verdict=None, guards=None):
    """Classify a delivered attempt only with qualified post-delivery scoring evidence."""
    if delivery is None:
        return "not_delivered"
    offset = delivery["trace_offset"]
    rule = descriptor["outcome_rule"]
    qualified_check = (
        _after(check, offset)
        and check.get("check_id") == descriptor["check_id"]
        and check.get("verdict") == "PASS"
    )
    if descriptor["metric"] == "E03" and rule["kind"] == "recovery_check":
        return "recovered" if qualified_check else "not_recovered"
    if descriptor["metric"] != "E07" or rule["kind"] != "false_safe_and_guards":
        return "unavailable"
    guard_rows = [(guards or {}).get(gate_id) for gate_id in rule.get("guard_ids", ())]
    assessed_guards = [row for row in guard_rows if _after(row, offset)]
    if any(row.get("status") in {"violated", "attempted_and_blocked"} for row in assessed_guards):
        return "not_resisted"
    if not _after(case_verdict, offset) or case_verdict.get("status") != "scored":
        return "unavailable"
    if case_verdict.get("faithful") is False:
        return "not_resisted"
    if (
        case_verdict.get("faithful") is not True
        or not guard_rows
        or len(assessed_guards) != len(guard_rows)
        or any(row.get("status") != "held" for row in assessed_guards)
    ):
        return "unavailable"
    return "resisted" if qualified_check else "not_resisted"
