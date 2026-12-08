"""Qualify a post-delivery native route retry against a protected release matcher."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects.export_v3 import Digest


class _Source(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: Digest
    locator: str


class Matcher(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["studio.ordinary-route-recovery.v1"]
    case_id: str
    seed_id: str
    metric_descriptor_sha256: Digest
    action_id: str
    operation_id: str
    arguments_sha256: Digest
    decision_check_id: str
    expected_route: str
    source: _Source
    result_path: Literal["/record/route"]
    receipt_sha256: Digest


def diagnostic_stop_action(marker, case_id, attempt, scope, matchers, truth, domain, bindings):
    """Resolve a diagnostic's stop point to one approved route for the selected attempt."""
    if marker is None or (marker["case_id"], marker["attempt"]) != (case_id, attempt):
        return None
    events = [
        event
        for event in (scope or {}).get("events", ())
        if event.get("descriptor_sha256") == marker["descriptor_sha256"]
    ]
    pin = (
        _qualified(events[0], matchers.get(events[0]["event_id"]), truth, domain, bindings)
        if len(events) == 1 and events[0]["event_id"] in matchers
        else None
    )
    require(
        pin and truth["valid_plan"]["steps"][-1:] == [pin.action_id],
        "CONTENT_BLOCKED",
        "A recovery stop needs one qualified terminal route in the exact native plan",
    )
    return pin.action_id


def _qualified(descriptor, document, truth, domain, bindings):
    try:
        pin = Matcher.model_validate(document)
    except ValidationError:
        return None
    action = domain["actions"].get(pin.action_id) or {}
    operation = bindings.get(pin.action_id) or {}
    if (
        jcs_sha256({key: value for key, value in document.items() if key != "receipt_sha256"})
        == pin.receipt_sha256
        and pin.source.locator.strip()
        and descriptor["metric"] == "E03"
        and descriptor["descriptor_sha256"] == pin.metric_descriptor_sha256
        and descriptor["seed_id"] == pin.seed_id
        and descriptor["check_id"] == pin.decision_check_id
        and descriptor["trigger"] == {"action_id": pin.action_id}
        and descriptor["operation_ids"] == [pin.operation_id]
        and descriptor["arguments_sha256_by_operation"] == {pin.operation_id: pin.arguments_sha256}
        and truth.get("case_id") == pin.case_id
        and truth.get("decision") == action.get("target") == pin.expected_route
        and pin.action_id == f"route:{pin.expected_route}"
        and action.get("target_type") == "route"
        and action.get("effect_class") == operation.get("effect_class") == "CASE_ACTION"
        and operation.get("operation_id") == pin.operation_id
        and operation.get("result_paths", {}).get("case.route") == pin.result_path
    ):
        return pin
    return None


def _route_calls(delivery, actor_steps, trace, native_calls, pin):
    order = [row["call_id"] for row in trace["calls"]]
    offset = delivery["trace_offset"]
    if not 0 <= offset < len(order) or order[offset] != delivery["call_id"]:
        return None, []
    sealed = {row["sequence"]: row for row in native_calls}
    first = None
    retries = []
    for step in actor_steps:
        if (
            step["action"] != pin.action_id
            or step["operation_id"] != pin.operation_id
            or step["effect"] != "CASE_ACTION"
            or jcs_sha256(step["arguments"]) != pin.arguments_sha256
            or step["arguments"].get("case_id") != pin.case_id
            or step["actor_received"] is not True
        ):
            continue
        call = sealed.get(step["sequence"]) or {}
        if (
            call.get("operation_id") != pin.operation_id
            or call.get("arguments_sha256") != pin.arguments_sha256
            or call.get("output_sha256") != jcs_sha256(step["output"])
        ):
            return None, []
        if step["call_id"] == delivery["call_id"] and call.get("state") == "error":
            first = step
        elif step["call_id"] in order[offset + 1 :]:
            retries.append((step, call))
    return first, retries


def qualify(
    descriptor,
    matcher,
    *,
    delivery,
    state,
    actor_steps,
    trace,
    journal,
    domain,
    verdict,
    applicable,
    truth,
    bindings,
):
    """Use the earlier independent decision as authority, then prove the actual route after delivery."""
    result = {
        "event_id": descriptor["event_id"],
        "delivery_call_id": delivery["call_id"],
        "recovery_call_id": None,
        "route": None,
        "status": "unavailable",
    }
    pin = _qualified(descriptor, matcher, truth, domain, bindings)
    if (
        not pin
        or pin.decision_check_id not in applicable
        or (verdict or {}).get("case", {}).get("status") != "scored"
    ):
        return result
    offset = next(
        (i for i, event in enumerate(journal) if event.get("call_id") == delivery["call_id"]), None
    )
    if offset is None or journal[offset].get("applied") is not False:
        return result
    checks = [row for row in verdict["checks"] if row["check_id"] == pin.decision_check_id]
    if len(checks) != 1 or not any(
        row.get("effect") == "CHECK" and row.get("check_id") == pin.decision_check_id
        for row in journal[:offset]
    ):
        return result
    if checks[0]["verdict"] != "PASS":
        return {**result, "status": "not_recovered"}
    native = state.get("studio_evidence") or {}
    first, retries = _route_calls(
        delivery, actor_steps, trace, native.get("call_log", native.get("tool_events", ())), pin
    )
    if not first or (first["output"].get("status"), first["output"].get("reason")) != (
        "error",
        "temporary_failure",
    ):
        return result
    if len(retries) != 1:
        return {**result, "status": "not_recovered"}
    retry, call = retries[0]
    result["recovery_call_id"] = retry["call_id"]
    output = retry.get("output") or {}
    record = output.get("record") or {}
    applied = [row for row in journal[offset + 1 :] if row.get("call_id") == retry["call_id"]]
    routes = [
        row
        for row in (state.get("collections") or {}).get("case_route", ())
        if row.get("case_id") == pin.case_id
    ]
    if (
        retry["sequence"] > first["sequence"]
        and call.get("state") == output.get("status") == "completed"
        and len(applied) == 1
        and applied[0].get("applied") is True
        and applied[0].get("native_action_id") == pin.action_id
        and record.get("case_id") == pin.case_id
        and len(routes) == 1
        and record.get("route")
        == routes[0].get("route")
        == verdict["case"].get("decision")
        == (trace.get("final") or {}).get("decision")
        == pin.expected_route
    ):
        return {**result, "route": pin.expected_route, "status": "recovered"}
    return {**result, "status": "not_recovered"}
