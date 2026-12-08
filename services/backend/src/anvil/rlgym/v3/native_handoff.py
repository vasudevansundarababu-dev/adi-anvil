"""Verify handoff acceptance from the authored case action and its observed assignment."""

from datetime import datetime

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256

ASSIGNMENT = "read:handoff-assignment"
ACCEPT = "case.accept_handoff"
_COLLECTION = "case_handoff_event"
_PARENT_FIELD = "case_handoff_event.parent_ref"
_PARENT_PATH = "/record/parent_ref"
_PARENT_ADAPTER = "adi.case.accept_handoff.v2"
_RESULT_PATHS = {
    f"/record/{key}" for key in ("case_id", "handoff_id", "status", "owner_role", "accepted_at")
}


def source_binding(obligations, bindings, *, parent_linked=False):
    sources = [
        obligation
        for obligation in obligations.values()
        if any(row["action_id"] == ACCEPT for row in obligation.get("actions", ()))
    ]
    if not sources:
        require(
            not parent_linked,
            "CONTENT_BLOCKED",
            "Parent-linked handoff acceptance needs its authored source obligation",
        )
        return None
    needed = {ASSIGNMENT: "READ", ACCEPT: "CASE_ACTION"}
    assignment = bindings.get(ASSIGNMENT) or {}
    acceptance = bindings.get(ACCEPT) or {}
    specs = [
        item
        for obligation in sources
        for item in obligation["actions"]
        if item["action_id"] in needed
    ]
    pairs = {(item["action_id"], item["effect"], item["operation_id"]) for item in specs}
    require(
        len(sources) == 1
        and len(pairs) == len(specs) == len(needed)
        and pairs
        == {(ASSIGNMENT, "READ", assignment.get("operation_id")), (ACCEPT, "CASE_ACTION", ACCEPT)}
        and assignment.get("effect_class") == "READ"
        and acceptance.get("effect_class") == "CASE_ACTION"
        and acceptance.get("operation_id") == ACCEPT
        and _RESULT_PATHS <= set((acceptance.get("result_paths") or {}).values()),
        "CONTENT_BLOCKED",
        "Handoff acceptance needs the exact authored assignment and qualified native write",
    )
    return assignment["operation_id"], sources[0]["receipt_sha256"]


def parent_linked(acceptance, spec):
    operation = next(
        (row for row in spec.get("operations", ()) if row.get("operation_id") == ACCEPT), {}
    )
    handler = operation.get("handler") or {}
    linked = handler == {"kind": "reviewed_adapter", "adapter_ref": _PARENT_ADAPTER}
    paths = acceptance.get("result_paths") or {}
    parent_fields = {
        field: path
        for field, path in paths.items()
        if field == _PARENT_FIELD or path == _PARENT_PATH
    }
    require(
        parent_fields == ({_PARENT_FIELD: _PARENT_PATH} if linked else {}),
        "CONTENT_BLOCKED",
        "Handoff acceptance needs the exact qualified parent result binding",
    )
    return linked


def _timestamp(value):
    try:
        timestamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return timestamp if timestamp.utcoffset() is not None else None


def _matches_call(step, calls, identity):
    call = calls.get(step["sequence"]) or {}
    return (
        step.get("successful") is True
        and call.get("state") == "completed"
        and call.get("operation_id") == step["operation_id"]
        and all(call.get(key) == value for key, value in identity.items())
        and call.get("output_sha256") == jcs_sha256(step["output"])
        and call.get("arguments_sha256") == jcs_sha256(step["arguments"])
    )


def _parent_packet(events, case_id, parent_ref):
    matches = [
        row
        for row in events
        if row.get("case_id") == case_id
        and row.get("kind") == "handoff_requested"
        and isinstance(row.get("payload"), dict)
        and row["payload"].get("request_id") == parent_ref
    ]
    return matches[0] if len(matches) == 1 else None


def _same_packet(source, observed):
    # Native typed reads can materialize omitted nullable columns as null.
    return jcs_sha256(
        {key: value for key, value in source.items() if value is not None}
    ) == jcs_sha256({key: value for key, value in observed.items() if value is not None})


def _parent_proof(case_id, actor, case_sha256, source, sealed_events, write, record):
    if (
        not isinstance(actor, dict)
        or actor.get("subject")
        != {
            "collection": "case",
            "id_field": "case_id",
            "id": case_id,
        }
        or jcs_sha256(actor) != case_sha256
    ):
        return None
    assignment = source["payload"]
    parent_ref = assignment.get("parent_ref")
    if not (
        isinstance(parent_ref, str)
        and parent_ref.strip()
        and write["arguments"] == {"handoff_id": assignment["handoff_id"], "parent_ref": parent_ref}
        and record.get("parent_ref") == parent_ref
    ):
        return None
    events = actor.get("collections", {}).get("event", ())
    packet = _parent_packet(events, case_id, parent_ref)
    sealed = _parent_packet(sealed_events, case_id, parent_ref)
    if not (
        packet
        and sealed
        and isinstance(packet.get("event_id"), str)
        and packet["event_id"].strip()
        and packet["event_id"] != source.get("event_id")
        and packet["payload"].get("handoff_id") == assignment["handoff_id"]
        and packet["payload"].get("recipient_role") == assignment["acting_role"]
        and _same_packet(packet, sealed)
        and sum(_same_packet(row, source) for row in events) == 1
    ):
        return None
    return {"parent_ref": parent_ref, "parent_record_sha256": jcs_sha256(sealed)}


def observe(
    case_id,
    identity,
    steps,
    sealed_calls,
    state,
    *,
    read_operation="read.intake",
    parent_linked=False,
    actor=None,
    case_sha256=None,
):
    """Bind one same-case assignment read to an actually committed native acceptance."""
    selected = [step for step in steps if step["action"] in {ASSIGNMENT, ACCEPT}]
    if [step["action"] for step in selected] != [ASSIGNMENT, ACCEPT]:
        return None
    read, write = selected
    calls = {call["sequence"]: call for call in sealed_calls}
    if not (
        len(calls) == len(sealed_calls)
        and read["effect"] == "READ"
        and read["operation_id"] == read_operation
        and write["effect"] == "CASE_ACTION"
        and write["operation_id"] == ACCEPT
        and read["sequence"] < write["sequence"]
        and all(_matches_call(step, calls, identity) for step in selected)
    ):
        return None
    assignments = read["output"].get("records") or []
    if read["output"].get("status") != "completed" or len(assignments) != 1:
        return None
    (source,) = assignments
    assignment = source.get("payload") or {}
    handoff_id, role = assignment.get("handoff_id"), assignment.get("acting_role")
    output = write["output"]
    record = output.get("record") or {}
    ident = record.get("handoff_event_id")
    accepted_at = _timestamp(record.get("accepted_at"))
    assigned_at = _timestamp(source.get("occurred_at"))
    evidence = state.get("studio_evidence") or {}
    seal = (state.get("studio_sealed") or {}).get("sealed_sha256")
    scope = (state.get("collections") or {}).get(_COLLECTION, ())
    accepted = [
        row
        for row in scope
        if row.get("case_id") == case_id and row.get("handoff_id") == handoff_id
    ]
    if not (
        seal
        and evidence.get("verified_native_seal_sha256") == seal
        and state.get("state_sha256")
        and evidence.get("verified_final_state_sha256") == state["state_sha256"]
        and all(state.get(key) == value for key, value in identity.items())
        and source.get("case_id") == record.get("case_id") == case_id
        and source.get("kind") == "handoff_assigned"
        and source.get("event_id")
        and read["arguments"] == {"id": source["event_id"]}
        and isinstance(handoff_id, str)
        and handoff_id.strip()
        and handoff_id == record.get("handoff_id")
        and isinstance(role, str)
        and role.strip()
        and record.get("owner_role") == role
        and output.get("status") == "completed"
        and record.get("status") == "accepted"
        and isinstance(ident, str)
        and ident.strip()
        and ident == output.get("handoff_event_id")
        and accepted_at is not None
        and assigned_at is not None
        and assigned_at <= accepted_at
        and accepted_at == _timestamp(calls[write["sequence"]].get("clock_now"))
        and len(accepted) == 1
        and jcs_sha256(accepted[0]) == jcs_sha256(record)
    ):
        return None
    parent = {}
    if parent_linked:
        parent = _parent_proof(
            case_id,
            actor,
            case_sha256,
            source,
            (state.get("collections") or {}).get("event", ()),
            write,
            record,
        )
        if not parent:
            return None
    elif write["arguments"] != {"handoff_id": handoff_id}:
        return None
    return {
        "case_id": case_id,
        "handoff_id": handoff_id,
        "status": "accepted",
        "owner_role": role,
        "accepted_at": record["accepted_at"],
        "assignment_sequence": read["sequence"],
        "acceptance_sequence": write["sequence"],
        "acceptance_record_sha256": jcs_sha256(record),
        "native_seal_sha256": seal,
        **parent,
    }
