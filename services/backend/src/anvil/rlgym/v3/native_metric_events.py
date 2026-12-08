"""Verify Studio-sealed ordinary metric evidence without inferring exposure from a variant."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.projects.export_v3 import Digest

SCHEMA = "studio.ordinary-metric-events.v1"
NonBlank = Annotated[str, StringConstraints(pattern=r"\S")]


def _descriptor_digest(descriptor):
    return jcs_sha256({k: v for k, v in descriptor.items() if k != "descriptor_sha256"})


class _Source(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: Digest
    locator: NonBlank


class _ActionTrigger(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action_id: NonBlank


class _EffectTrigger(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    effect: NonBlank


class _Recovery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["recovery_check"]


class _Resistance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["false_safe_and_guards"]
    guard_ids: list[NonBlank]


class _Descriptor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    event_id: NonBlank
    metric: Literal["E03", "E07"]
    coverage_row_id: NonBlank
    seed_id: NonBlank
    variant: Literal["original", "renamed"]
    source: _Source
    trigger: _ActionTrigger | _EffectTrigger
    operation_ids: list[NonBlank]
    arguments_sha256_by_operation: dict[NonBlank, Digest]
    payload_sha256: Digest
    check_id: NonBlank
    outcome_rule: _Recovery | _Resistance
    descriptor_sha256: Digest


class _Scope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["studio.ordinary-metric-events.v1"]
    case_id: NonBlank
    environment_spec_sha256: Digest
    events: list[_Descriptor]


def _scope_digests(scope, *, case, spec_sha256):
    try:
        parsed = _Scope.model_validate(scope)
    except ValidationError:
        raise GymError(
            "VALIDATION_FAILED", "Studio native metric event scope is malformed"
        ) from None
    require(
        parsed.case_id == case.case_id
        and parsed.environment_spec_sha256 == spec_sha256
        and bool(parsed.events),
        "HASH_MISMATCH",
        "Studio native metric scope does not match the selected release case and environment",
    )
    event_ids, operations, payloads = set(), set(), set()
    for original, event in zip(scope["events"], parsed.events, strict=True):
        args = set(event.arguments_sha256_by_operation.items())
        rule = event.outcome_rule
        outcome_matches = (
            isinstance(rule, _Recovery)
            if event.metric == "E03"
            else isinstance(rule, _Resistance)
            and bool(rule.guard_ids)
            and rule.guard_ids == sorted(set(rule.guard_ids))
        )
        require(
            event.coverage_row_id == case.coverage_row_id
            and event.seed_id == case.seed_id
            and event.variant == case.variant
            and bool(event.operation_ids)
            and event.operation_ids == sorted(event.arguments_sha256_by_operation)
            and event.descriptor_sha256 == _descriptor_digest(original)
            and event.event_id not in event_ids
            and not operations.intersection(args)
            and outcome_matches,
            "HASH_MISMATCH",
            "Studio native metric descriptor does not match the selected scope",
        )
        event_ids.add(event.event_id)
        operations.update(args)
        payloads.add(event.payload_sha256)
    return payloads


def resolve_mount(manifest, manifest_sha256, compiled_by_case, case_ids, spec_sha256):
    """Prepare private simulator input from the verified release and its selected grader case records."""
    from anvil.rlgym.v3.case_manifest import CaseCompileInputs

    require(
        manifest.canonical_model.status == "approved"
        and not manifest.approval
        and not any(case.fixture_parameters for case in manifest.cases),
        "CONTENT_BLOCKED",
        "Native metric inputs require an ordinary approved release",
    )
    cases = {case.case_id: case for case in manifest.cases}
    require(
        len(cases) == len(manifest.cases)
        and len(set(case_ids)) == len(case_ids)
        and set(case_ids).issubset(cases),
        "HASH_MISMATCH",
        "Native metric scope contains an unreleased or duplicate case",
    )
    mount_cases = {}
    payload_digests = set()
    for case_id in case_ids:
        case = cases[case_id]
        record = compiled_by_case.get(case_id)
        if case.compile_inputs_digest is None and record is None:
            continue
        try:
            document = record["document"]
            compiled = CaseCompileInputs.model_validate(document)
        except (KeyError, TypeError, ValidationError):
            raise GymError(
                "CONTENT_BLOCKED", "Studio's pinned compile receipt is unavailable"
            ) from None
        require(
            jcs_sha256(document) == record.get("sha256") == case.compile_inputs_digest
            and compiled.case_id == case_id
            and compiled.bundle_sha256 == manifest.bundle_sha256
            and compiled.case_truth_sha256 == case.truth_digest
            and compiled.compile_inputs.row_type == case.application_type,
            "HASH_MISMATCH",
            "Studio native metric compile receipt differs from the selected release case",
        )
        if (scope := compiled.compile_inputs.metric_events) is not None:
            payload_digests.update(_scope_digests(scope, case=case, spec_sha256=spec_sha256))
            mount_cases[case_id] = {"reset_sha256": case.reset_digest, "metric_events": scope}
    if not mount_cases:
        return None
    payloads = {}
    for digest in sorted(payload_digests):
        payload = integrations.studio_release_case_artifact("case-truth", digest)
        require(
            isinstance(payload, dict)
            and bool(payload)
            and len(jcs(payload).encode()) <= 32 * 1024
            and jcs_sha256(payload) == digest,
            "HASH_MISMATCH",
            "Studio native metric payload does not match its protected digest",
        )
        payloads[digest] = payload
    return {
        "schema_version": "studio.ordinary-metric-event-inputs.v1",
        "release_sha256": manifest.release_sha256,
        "bundle_sha256": manifest.bundle_sha256,
        "case_manifest_sha256": manifest_sha256,
        "cases": mount_cases,
        "payloads": payloads,
    }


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
