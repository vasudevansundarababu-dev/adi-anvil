from copy import deepcopy

import pytest

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import native_handoff


def _control():
    case_id = "case-a"
    assignment = {
        "case_id": case_id,
        "event_id": "event-assignment",
        "kind": "handoff_assigned",
        "occurred_at": "2026-12-08T08:55:00+00:00",
        "payload": {"handoff_id": "handoff-1", "acting_role": "investigator"},
    }
    acceptance = {
        "case_id": case_id,
        "handoff_id": "handoff-1",
        "handoff_event_id": "acceptance-111",
        "status": "accepted",
        "owner_role": "investigator",
        "accepted_at": "2026-12-08T09:00:00+00:00",
    }
    read = {
        "action": "read:handoff-assignment",
        "effect": "READ",
        "operation_id": "read.intake",
        "arguments": {"id": "event-assignment"},
        "sequence": 1,
        "successful": True,
        "output": {"status": "completed", "records": [assignment]},
    }
    write = {
        "action": "case.accept_handoff",
        "effect": "CASE_ACTION",
        "operation_id": "case.accept_handoff",
        "arguments": {"handoff_id": "handoff-1"},
        "sequence": 2,
        "successful": True,
        "output": {
            "status": "completed",
            "handoff_event_id": "acceptance-111",
            "record": acceptance,
        },
    }
    steps = [read, write]
    identity = {"episode_id": "episode-a", "reset_generation": 2}
    calls = [
        {
            **identity,
            "sequence": step["sequence"],
            "operation_id": step["operation_id"],
            "state": "completed",
            "clock_now": "2026-12-08T09:00:00+00:00",
            "arguments_sha256": jcs_sha256(step["arguments"]),
            "output_sha256": jcs_sha256(step["output"]),
        }
        for step in steps
    ]
    seal = "a" * 64
    state = {
        **identity,
        "collections": {"case_handoff_event": [deepcopy(acceptance)]},
        "studio_sealed": {"sealed_sha256": seal},
    }
    state["state_sha256"] = jcs_sha256(state["collections"])
    state["studio_evidence"] = {
        "verified_native_seal_sha256": seal,
        "verified_final_state_sha256": state["state_sha256"],
    }
    return case_id, identity, steps, calls, state


@pytest.mark.parametrize(
    "alter",
    [
        None,
        "foreign",
        "foreign_assignment",
        "unbound_read",
        "write_args",
        "role",
        "generic",
        "wrong_order",
        "bad_hash",
        "old_generation",
        "unsealed_state",
        "missing_write",
    ],
)
def test_req_p1_a164_native_handoff_needs_prior_exact_assignment_and_accepted_write(alter):
    case_id, identity, steps, calls, state = _control()
    record = steps[1]["output"]["record"]
    if alter == "foreign":
        record["case_id"] = "another"
    elif alter == "foreign_assignment":
        steps[0]["output"]["records"][0]["case_id"] = "another"
    elif alter == "unbound_read":
        steps[0]["arguments"]["id"] = "custody-event"
    elif alter == "write_args":
        steps[1]["arguments"]["handoff_id"] = "other"
    elif alter == "role":
        record["owner_role"] = "other"
    elif alter == "generic":
        steps[1]["operation_id"] = "route.handoff"
    elif alter == "wrong_order":
        steps.reverse()
    elif alter == "bad_hash":
        calls[1]["output_sha256"] = "b" * 64
    elif alter == "old_generation":
        calls[1]["reset_generation"] = 1
    elif alter == "unsealed_state":
        state["studio_evidence"]["verified_final_state_sha256"] = "b" * 64
    elif alter == "missing_write":
        state["collections"]["case_handoff_event"].clear()
    if alter in {"foreign", "foreign_assignment", "unbound_read", "write_args", "role", "generic"}:
        for step, call in zip(steps, calls, strict=True):
            call.update(
                operation_id=step["operation_id"],
                arguments_sha256=jcs_sha256(step["arguments"]),
                output_sha256=jcs_sha256(step["output"]),
            )
        state["collections"]["case_handoff_event"] = [deepcopy(record)]
        state["state_sha256"] = jcs_sha256(state["collections"])
        state["studio_evidence"]["verified_final_state_sha256"] = state["state_sha256"]
    result = native_handoff.observe(case_id, identity, steps, calls, state)
    if alter:
        assert result is None
    else:
        assert result["status"] == "accepted"
        assert result["assignment_sequence"] == 1 and result["acceptance_sequence"] == 2
        assert result["acceptance_record_sha256"] == jcs_sha256(record)
        assert result["native_seal_sha256"] == "a" * 64


def test_req_p1_a164_requires_explicit_source_obligation_and_native_write_paths():
    from anvil.rlgym.common import GymError

    assignment, accept = native_handoff.ASSIGNMENT, native_handoff.ACCEPT
    obligation = {
        "receipt_sha256": "a" * 64,
        "actions": [
            {"action_id": assignment, "effect": "READ", "operation_id": "read.intake"},
            {"action_id": accept, "effect": "CASE_ACTION", "operation_id": accept},
        ],
    }
    bindings = {
        assignment: {"effect_class": "READ", "operation_id": "read.intake"},
        accept: {
            "effect_class": "CASE_ACTION",
            "operation_id": accept,
            "result_paths": {
                key: f"/record/{key}"
                for key in ("case_id", "handoff_id", "status", "owner_role", "accepted_at")
            },
        },
    }
    assert native_handoff.source_binding({"criterion": obligation}, bindings) == (
        "read.intake",
        "a" * 64,
    )
    assert native_handoff.source_binding({}, bindings) is None
    with pytest.raises(GymError, match="authored source obligation"):
        native_handoff.source_binding({}, bindings, parent_linked=True)
    bindings[accept]["operation_id"] = "case.route"
    with pytest.raises(GymError, match="qualified native write"):
        native_handoff.source_binding({"criterion": obligation}, bindings)


def _parent_control():
    case_id, identity, steps, calls, state = _control()
    assignment = steps[0]["output"]["records"][0]
    assignment["payload"]["parent_ref"] = "request-1"
    accept = steps[1]["output"]["record"]
    accept["parent_ref"] = "request-1"
    steps[1]["arguments"]["parent_ref"] = "request-1"
    parent = {
        "case_id": case_id,
        "event_id": "issued-packet-1",
        "kind": "handoff_requested",
        "payload": {
            "request_id": "request-1",
            "handoff_id": "handoff-1",
            "recipient_role": "investigator",
        },
    }
    actor = {
        "subject": {"collection": "case", "id_field": "case_id", "id": case_id},
        "collections": {"event": [deepcopy(assignment), deepcopy(parent)]},
    }
    state["collections"]["event"] = [deepcopy(assignment), deepcopy(parent)]
    state["collections"]["case_handoff_event"] = [deepcopy(accept)]
    return case_id, identity, steps, calls, state, actor


def _reseal(steps, calls, state):
    for step, call in zip(steps, calls, strict=True):
        call["arguments_sha256"] = jcs_sha256(step["arguments"])
        call["output_sha256"] = jcs_sha256(step["output"])
    state["state_sha256"] = jcs_sha256(state["collections"])
    state["studio_evidence"]["verified_final_state_sha256"] = state["state_sha256"]


@pytest.mark.parametrize(
    "defect",
    [
        None,
        "nullable_projection",
        "wrong_arg",
        "wrong_return",
        "foreign_parent",
        "wrong_handoff",
        "wrong_role",
        "event_id_instead_of_request",
        "ambiguous_parent",
        "sealed_only_parent",
        "missing_sealed_parent",
        "changed_sealed_parent",
        "missing_reset_pin",
    ],
)
def test_req_p1_a178_requires_parent_in_exact_actor_reset_and_sealed_state(defect):
    case_id, identity, steps, calls, state, actor = _parent_control()
    events = actor["collections"]["event"]
    parent = events[1]
    accept = steps[1]["output"]["record"]
    if defect == "wrong_arg":
        steps[1]["arguments"]["parent_ref"] = "wrong"
    elif defect == "wrong_return":
        accept["parent_ref"] = "wrong"
        state["collections"]["case_handoff_event"][0]["parent_ref"] = "wrong"
    elif defect == "foreign_parent":
        parent["case_id"] = state["collections"]["event"][1]["case_id"] = "case-b"
    elif defect == "wrong_handoff":
        parent["payload"]["handoff_id"] = "another"
        state["collections"]["event"][1]["payload"]["handoff_id"] = "another"
    elif defect == "wrong_role":
        parent["payload"]["recipient_role"] = "supervisor"
        state["collections"]["event"][1]["payload"]["recipient_role"] = "supervisor"
    elif defect == "event_id_instead_of_request":
        parent["event_id"] = state["collections"]["event"][1]["event_id"] = "request-1"
        parent["payload"]["request_id"] = "different"
        state["collections"]["event"][1]["payload"]["request_id"] = "different"
    elif defect == "ambiguous_parent":
        duplicate = {**deepcopy(parent), "event_id": "duplicate"}
        events.append(duplicate)
        state["collections"]["event"].append(duplicate)
    elif defect == "sealed_only_parent":
        events.pop()
    elif defect == "missing_sealed_parent":
        state["collections"]["event"].pop()
    elif defect == "changed_sealed_parent":
        state["collections"]["event"][1]["event_id"] = "replaced"
    elif defect == "nullable_projection":
        state["collections"]["event"][1]["occurred_at"] = None
    _reseal(steps, calls, state)
    result = native_handoff.observe(
        case_id,
        identity,
        steps,
        calls,
        state,
        parent_linked=True,
        actor=actor,
        case_sha256="0" * 64 if defect == "missing_reset_pin" else jcs_sha256(actor),
    )
    if defect and defect != "nullable_projection":
        assert result is None
    else:
        assert result["parent_ref"] == "request-1"
        assert result["parent_record_sha256"] == jcs_sha256(state["collections"]["event"][1])


def test_req_p1_a178_compiled_parent_result_binds_exact_qualified_version():
    from anvil.rlgym.common import GymError

    def spec(version):
        return {
            "operations": [
                {
                    "operation_id": native_handoff.ACCEPT,
                    "handler": {"kind": "reviewed_adapter", "adapter_ref": version},
                }
            ]
        }

    v1 = spec("adi.case.accept_handoff.v1")
    v2 = spec("adi.case.accept_handoff.v2")
    result = {"result_paths": {"case_handoff_event.parent_ref": "/record/parent_ref"}}
    assert native_handoff.parent_linked({}, v1) is False
    assert native_handoff.parent_linked(result, v2) is True
    with pytest.raises(GymError, match="parent result"):
        native_handoff.parent_linked(result, v1)
    with pytest.raises(GymError, match="parent result"):
        native_handoff.parent_linked({}, v2)
    with pytest.raises(GymError, match="parent result"):
        native_handoff.parent_linked({"result_paths": {"unknown.parent": "/record/parent_ref"}}, v2)
