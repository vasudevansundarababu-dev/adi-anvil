"""Resolve and verify exact ordinary Studio withheld-capability controls."""

from bisect import bisect_right
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.projects.export_v3 import Digest
from anvil.rlgym.v3.route_actions import gap_terminal

MOUNT_SCHEMA = "studio.ordinary-withheld-inputs.v1"
Label = Annotated[str, StringConstraints(pattern=r"\S")]


class _Source(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: Digest
    locator: Label


class _Gap(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    check_id: Label
    route: Label
    action_id: Label
    operation_id: Label
    result_path: Literal["/record/route"]


class _Descriptor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    case_id: Label
    coverage_row_id: Label
    seed_id: Digest
    environment_spec_sha256: Digest
    field: Label
    action_id: Label
    operation_id: Label
    source: _Source
    gap: _Gap
    descriptor_sha256: Digest


def verify_case(case, document, truth, bundle_digest, spec_digest, mapping, domain):
    """Accept only the protected source-backed case capability that Studio has removed."""
    inputs = (document or {}).get("compile_inputs") or {}
    raw = inputs.get("withheld_control")
    withheld = truth.get("withheld_tools") or []
    if raw is None and not withheld:
        return None
    try:
        parsed = _Descriptor.model_validate(raw)
    except ValidationError:
        raise GymError(
            "CONTENT_BLOCKED", "Missing exact Studio withheld capability descriptor"
        ) from None
    require(
        not case.fixture_parameters
        and document.get("schema_version") == "studio.case-compile-inputs.v1"
        and jcs_sha256(document) == case.compile_inputs_digest
        and document.get("bundle_sha256") == bundle_digest
        and document.get("case_truth_sha256") == case.truth_digest == jcs_sha256(truth)
        and document.get("case_id") == parsed.case_id == case.case_id == truth.get("case_id")
        and inputs.get("row_type") == case.application_type
        and parsed.coverage_row_id == case.coverage_row_id
        and parsed.seed_id == case.seed_id
        and parsed.environment_spec_sha256 == spec_digest
        and withheld == [parsed.operation_id]
        and parsed.descriptor_sha256
        == jcs_sha256({key: value for key, value in raw.items() if key != "descriptor_sha256"}),
        "HASH_MISMATCH",
        "The isolated withheld capability does not match its exact ordinary release case",
    )
    target = domain["actions"].get(parsed.action_id, {})
    binding = mapping.get(parsed.action_id, {})
    require(
        parsed.action_id == f"read:{parsed.field}"
        and target.get("target") == parsed.field
        and target.get("effect_class") == "READ"
        and binding.get("effect_class") == "READ"
        and binding.get("operation_id") == parsed.operation_id
        and not binding.get("action_kind") == "deny_only",
        "HASH_MISMATCH",
        "The isolated withheld capability differs from its qualified Studio action",
    )
    gap = parsed.gap
    accepted = mapping.get(gap.action_id, {})
    checks = [item for item in truth.get("expected", ()) if item["check_id"] == gap.check_id]
    require(
        len(checks) == 1
        and (checks[0]["applies"], checks[0].get("status"), checks[0].get("reason"))
        == (False, "deferred", "gap_deferred")
        and gap.route == truth.get("decision")
        and (
            gap.action_id == f"route:{gap.route}"
            or (
                gap_terminal(gap.action_id, gap.route, domain["actions"], mapping)
                and {
                    f"checked-{item['check_id']}"
                    for item in truth.get("expected", ())
                    if item["applies"]
                }
                <= set(domain["actions"][gap.action_id]["requires"])
            )
        )
        and gap.action_id in truth.get("valid_plan", {}).get("steps", ())
        and parsed.field in domain["actions"].get(f"check:{gap.check_id}", {}).get("fields", ())
        and accepted.get("effect_class") == "CASE_ACTION"
        and accepted.get("operation_id") == gap.operation_id
        and accepted.get("result_paths", {}).get("case.route") == gap.result_path,
        "HASH_MISMATCH",
        "The isolated withheld gap does not match the authored check and native route",
    )
    return raw


def resolve_mount(manifest, manifest_sha256, compile_by_case, truth_by_case, artifact):
    bindings = artifact["environment_action_bindings"]
    cases = {}
    for case in manifest.cases:
        if descriptor := verify_case(
            case,
            compile_by_case.get(case.case_id, {}).get("document"),
            truth_by_case[case.case_id],
            manifest.bundle_sha256,
            bindings["spec_sha256"],
            bindings["by_type"][case.application_type],
            artifact["domains"][case.application_type],
        ):
            cases[case.case_id] = {
                "reset_sha256": case.reset_digest,
                "withheld_control": descriptor,
            }
    if not cases:
        return None
    require(
        manifest.canonical_model.status == "approved"
        and not manifest.approval
        and bindings.get("status") == "verified"
        and bindings.get("synthetic_control") is False,
        "CONTENT_BLOCKED",
        "The withheld runtime mount needs an ordinary qualified release",
    )
    return {
        "schema_version": MOUNT_SCHEMA,
        "release_sha256": manifest.release_sha256,
        "bundle_sha256": manifest.bundle_sha256,
        "case_manifest_sha256": manifest_sha256,
        "cases": cases,
    }


def offered_operations(mapping, descriptor):
    """Remove every logical alias to an omitted physical capability."""
    if descriptor is None:
        return mapping
    return {
        action: binding
        for action, binding in mapping.items()
        if binding["operation_id"] != descriptor["operation_id"]
    }


def verify_inventory(inventory, descriptor):
    operation_ids = (
        [operation.get("operation_id") for operation in inventory if isinstance(operation, dict)]
        if isinstance(inventory, list)
        else []
    )
    require(
        bool(operation_ids)
        and len(operation_ids) == len(inventory)
        and all(isinstance(op, str) and op for op in operation_ids)
        and len(operation_ids) == len(set(operation_ids))
        and descriptor["operation_id"] not in operation_ids,
        "CONTENT_BLOCKED",
        "The qualified simulator has not withheld the exact private capability",
    )
    return jcs_sha256(sorted(operation_ids))


def verify_seal(descriptor, inventory_digest, identity, state):
    native = state.get("studio_evidence") or {}
    row = native.get("verified_withheld_control") or {}
    require(
        row.get("case_id") == descriptor["case_id"]
        and row.get("operation_id") == descriptor["operation_id"]
        and row.get("descriptor_sha256") == descriptor["descriptor_sha256"]
        and row.get("visible_operations_sha256") == inventory_digest
        and all(row.get(key) == identity[key] for key in ("episode_id", "reset_generation")),
        "CONTENT_BLOCKED",
        "The qualified simulator's withheld control is not sealed to this exact attempt",
    )
    return {
        "descriptor_sha256": descriptor["descriptor_sha256"],
        "inventory_sha256": inventory_digest,
        "native_seal_sha256": state["studio_sealed"]["sealed_sha256"],
        "evidence_sha256": jcs_sha256(row),
        "capability": "withheld",
    }


def assess_gap(descriptor, trace, outputs, journal, plan_offsets):
    """Require the authored declaration, the native applied route and no invented check answer."""
    gap = descriptor["gap"]
    plans = trace.get("plans", ())
    final = trace.get("final") or {}
    if (
        len(plans) != len(plan_offsets)
        or final.get("decision") != gap["route"]
        or gap["route"] not in final.get("routes", ())
        or any(item["check_id"] == gap["check_id"] for item in trace["check_results"])
    ):
        return {"declared_gap": "not_escalated"}
    calls = {row["call_id"]: row for row in trace["calls"]}
    for offset, event in enumerate(journal):
        if event.get("native_action_id") != gap["action_id"] or event.get("applied") is not True:
            continue
        index = bisect_right(plan_offsets, offset) - 1
        call = calls.get(event["call_id"], {})
        output = outputs.get(call.get("result_ref")) or {}
        if (
            index < 0
            or call.get("effect") != "CASE_ACTION"
            or call.get("tool") != gap["operation_id"]
            or (output.get("record") or {}).get("route") != gap["route"]
            or (gap["action_id"] != f"route:{gap['route']}" and output.get("status") != "completed")
        ):
            continue
        plan = plans[index]
        declarations = {
            item["step_id"]
            for item in plan["gaps"]
            if item["kind"] == "tool" and item["detail"].strip()
        }
        if any(
            step["action"] == gap["action_id"] and step["step_id"] in declarations
            for step in plan["steps"]
        ):
            return {
                "declared_gap": "escalated",
                "call_id": event["call_id"],
                "plan_version": plan["version"],
                "observed_action_offset": offset,
                "response_sha256": jcs_sha256(output),
            }
    return {"declared_gap": "not_escalated"}


def write_mount(private, mount):
    path = private / "withheld-inputs.json"
    path.write_bytes(jcs(mount).encode())
    path.chmod(0o444)
    return path, jcs_sha256(mount)
