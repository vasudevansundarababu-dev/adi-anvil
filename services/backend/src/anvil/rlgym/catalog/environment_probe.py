"""Construct a disposable reset from the compiled canonical model schema."""

from uuid import uuid4

from jsonschema import Draft202012Validator

from anvil.rlgym.catalog.registry import PROBE_SPEC
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256

_BANK_ENGINE = "adi-bank-environment"
_BANK_WRITE_UNAVAILABLE = (
    "Not applicable: the selected writes need the isolated bank or its episode context. "
    "They are exercised against the restored tenant at episode start."
)


def _record_target(operation, definitions, case_key):
    # The bank compiler derives collections from the dispatch binding. Only a
    # case-owned record route can write to the probe's in-memory store.
    for name in operation.get("collections", []):
        if any(field["name"] == case_key for field in definitions[name]["fields"]):
            return name
    return None


def _value(field):
    if "const" in field:
        return field["const"]
    if field.get("enum"):
        return field["enum"][0]
    kind = field.get("type", "string")
    if isinstance(kind, list):
        kind = next(item for item in kind if item != "null")
    if kind == "date" or field.get("format") == "date":
        return "2026-06-10"
    if kind in ("datetime", "timestamp") or field.get("format") == "date-time":
        return "2026-06-10T15:00:00"
    if kind in ("integer", "number", "int", "decimal"):
        return field.get("minimum", 1)
    if kind in ("boolean", "bool"):
        return True
    if kind == "array":
        return [_value(field.get("items") or {}) for _ in range(field.get("minItems", 0))]
    if kind == "object":
        return {name: _value(field["properties"][name]) for name in field.get("required", [])}
    if kind in ("json", "list"):
        return []
    if kind in ("string", "text", "enum"):
        if "pattern" in field:
            validator = Draft202012Validator(field)
            for candidate in ("2026-06-10", "2026-06-10T15:01:00", "probe"):
                if validator.is_valid(candidate):
                    return candidate
            raise GymError("VALIDATION_FAILED", "Unsupported probe string pattern")
        return "probe" + "x" * max(0, field.get("minLength", 0) - 5)
    raise GymError("VALIDATION_FAILED", f"Unsupported probe field type {kind}")


def _part(identifier, version, body):
    return {"id": identifier, "version": str(version), "body": body, "sha256": jcs_sha256(body)}


def _row(definition):
    return {
        field["name"]: _value(field)
        for field in definition["fields"]
        if not field.get("nullable", False)
    }


def _arguments(schema, scope):
    properties = schema.get("properties", {})

    def value(name):
        field = properties[name]
        if name in scope and Draft202012Validator(field).is_valid(scope[name]):
            return scope[name]
        return _value(field)

    arguments = {name: value(name) for name in schema.get("required", [])}
    for rule in schema.get("allOf", []):
        if "if" in rule and Draft202012Validator(rule["if"]).is_valid(arguments):
            arguments.update(
                {name: value(name) for name in rule.get("then", {}).get("required", [])}
            )
    alternatives = schema.get("anyOf") or schema.get("oneOf") or []
    if alternatives and not any(
        Draft202012Validator(rule).is_valid(arguments) for rule in alternatives
    ):
        arguments.update({name: value(name) for name in alternatives[0].get("required", [])})
    for name in properties:
        if len(arguments) >= schema.get("minProperties", 0):
            break
        if name not in arguments:
            arguments[name] = value(name)
    require(
        Draft202012Validator(schema).is_valid(arguments),
        "VALIDATION_FAILED",
        "Could not generate inputs matching the operation contract",
    )
    return arguments


def make(spec, version):
    """Verify the environment pin and image before computing independent probe content."""
    require(
        spec.get("schema_version") == PROBE_SPEC and jcs_sha256(spec) == version["spec_sha256"],
        "HASH_MISMATCH",
        "The environment spec differs from the registered digest",
    )
    require(
        spec["deployment"].get("image_digest") == version["image_digest"],
        "HASH_MISMATCH",
        "The environment spec names a different engine image",
    )
    root = spec["input"]["record_type"]
    definitions = {item["name"]: item for item in spec["schema"]["collections"]}
    definition = definitions[root]
    (key,) = definition["primary_key"]
    probe_id = f"probe-{uuid4().hex}"
    profile = {
        "entity": "PROBE",
        "name": "Qualification probe",
        "jurisdiction": "US",
        "time_zone": "UTC",
        "currency": "USD",
    }
    row = _row(definition)
    row[key] = probe_id
    fields = {field["name"] for field in definition["fields"]}
    # The operating entity is derived from the profile map's entity identity field.
    for mapping in (spec.get("profile_map") or {}).get("collections", {}).values():
        for name, field in mapping.get("fields", {}).items():
            if name in fields and field == "/entity":
                row[name] = profile["entity"]
    subject = {"collection": root, "id_field": key, "id": probe_id}
    collections = {root: [row]}
    operations = spec["operations"]
    writes = [item for item in operations if item["effect"] == "write"]
    bank_engine = spec["deployment"].get("engine_id") == _BANK_ENGINE
    if bank_engine:
        record_writes = ((item, _record_target(item, definitions, key)) for item in writes)
        write, write_target = next(
            ((item, target) for item, target in record_writes if target is not None),
            (None, None),
        )
    else:
        write, write_target = next(iter(writes), None), None

    targets = {}
    for operation in operations:
        transitions = operation.get("state_transitions") or []
        if not transitions:
            continue
        transition = transitions[0]
        target = transition["collection"]
        (field,) = definitions[target]["primary_key"]
        if target == root:
            targets[operation["operation_id"]] = probe_id
            if operation is write:
                row["status"] = transition["from"]
        else:
            identity = f"probe-{uuid4().hex}"
            record = _row(definitions[target])
            if any(item["name"] == key for item in definitions[target]["fields"]):
                record[key] = probe_id
            record.update({field: identity, "status": transition["from"]})
            collections.setdefault(target, []).append(record)
            targets[operation["operation_id"]] = identity
    write_scope = {}
    if write_target is not None and write_target != root:
        target_definition = definitions[write_target]
        (identity_field,) = target_definition["primary_key"]
        if identity_field in write["input_schema"].get("properties", {}):
            identifier = write["operation_id"]
            identity = targets.get(identifier)
            if identity is None:
                # A route that takes its record key can update an existing row.
                identity = f"probe-{uuid4().hex}"
                record = {**_row(target_definition), identity_field: identity, key: probe_id}
                collections.setdefault(write_target, []).append(record)
            write_scope[identity_field] = identity
    case = _part(probe_id, 1, {"subject": subject, "collections": collections})
    block = {"environment_spec": _part(version["id"], version["version"], spec), "case": case}
    sent = {"environment_spec": version["spec_sha256"], "case": case["sha256"]}
    if "profile_map" in spec:
        part = _part(probe_id, 1, profile)
        block["profiles"] = [part]
        sent["profiles"] = [part["sha256"]]
    if spec["input"].get("clock_field"):
        block["clock"] = {"now": "2026-06-10T15:00:00", "time_zone": "UTC"}
        sent["clock"] = jcs_sha256(block["clock"])
    calls = {}
    for operation in operations:
        identifier = operation["operation_id"]
        scope = {**row, **({"id": targets[identifier]} if identifier in targets else {})}
        if operation is write:
            scope.update(write_scope)
        calls[identifier] = {
            "operation_id": identifier,
            "arguments": _arguments(operation["input_schema"], scope),
        }
    probe_hash = jcs_sha256(
        {**{name: pin for name, pin in sent.items() if name != "environment_spec"}, "calls": calls}
    )
    return {
        "block": block,
        "sent": sent,
        "sha256": probe_hash,
        "write": calls[write["operation_id"]] if write else None,
        **({"write_unavailable": _BANK_WRITE_UNAVAILABLE} if writes and write is None else {}),
    }
