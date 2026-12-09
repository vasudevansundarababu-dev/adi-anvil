"""Dispatch qualified compiled actions through Studio's OpenEnv session."""

import os
import re
from copy import deepcopy
from datetime import date, datetime
from uuid import UUID

from jsonschema import Draft202012Validator

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content
from anvil.rlgym.v3.route_actions import gap_terminal

_DIGEST = re.compile(r"[a-f0-9]{64}")
_POINTER = re.compile(r"(?:/(?:[^~/]|~[01])*)+")
_VIRTUAL = frozenset({"CHECK", "HUMAN_REVIEW", "SET_REVIEW_STATUS"})
_EXECUTABLE = frozenset({"READ", "CASE_ACTION"})
_PINS = (
    "environment_version_id",
    "spec_sha256",
    "tool_catalog_sha256",
    "dataset_sha256",
    "qualification_sha256",
)
_MISSING = object()

_FIELD_TYPES = {"string", "integer", "number", "boolean", "enum", "date", "datetime", "json"}
_PRIVATE_FIELD_VISIBILITIES = {"private_reference", "private_rubric"}
_REVIEW_STATUS = "case.read_review_status"
_REVIEW_STATUS_PREFIX = "read-review-status:"
_REVIEW_STATUS_SOURCE = {
    "source_action_id": "submit-for-review",
    "source_result_path": "/review_id",
    "target_argument": "review_id",
}
_REVIEW_STATUS_FIELDS = {"case_review.status": "/review/status"}
_REVIEW_STATES = {"pending_review", "approved", "rejected", "returned_for_rework"}
_REVIEW_UNAVAILABLE = {"status": "denied", "reason": "review_unavailable"}


REVIEW_PACKAGE_ARGUMENTS = {
    "type": "object",
    "additionalProperties": False,
    "required": ["recommendation", "rationale", "evidence_refs"],
    "properties": {
        "recommendation": {"type": "string", "minLength": 1},
        "rationale": {"type": "string", "minLength": 1},
        "evidence_refs": {
            "type": "array",
            "items": {
                "anyOf": [
                    {"type": "string", "minLength": 1},
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["collection", "record_id"],
                        "properties": {
                            name: {"type": "string", "minLength": 1}
                            for name in ("collection", "record_id")
                        },
                    },
                ]
            },
        },
    },
}


def _result_value(document, pointer):
    for segment in pointer[1:].split("/"):
        key = segment.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict):
            document = document.get(key, _MISSING)
        elif isinstance(document, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
            index = int(key)
            document = document[index] if index < len(document) else _MISSING
        else:
            return _MISSING
    return document


def _valid_results(encoding, effect, expected_fields, *, synthetic):
    if "result_fields" not in encoding:
        paths = encoding.get("result_paths")
        return (
            isinstance(paths, dict)
            and (effect != "READ" or paths.keys() == set(expected_fields))
            and all(isinstance(path, str) and _POINTER.fullmatch(path) for path in paths.values())
        )
    fields = encoding["result_fields"]
    return (
        not synthetic
        and effect == "READ"
        and "result_paths" not in encoding
        and isinstance(fields, dict)
        and fields.keys() == set(expected_fields)
        and bool(fields)
        and all(
            isinstance(row, dict)
            and row.keys() == {"collection", "column", "primary_key", "value_type"}
            and all(isinstance(value, str) and value.strip() for value in row.values())
            and row["value_type"] in _FIELD_TYPES
            for row in fields.values()
        )
    )


def _public_fields(fields):
    return {
        row["name"]: row
        for row in fields
        if row.get("visibility") not in _PRIVATE_FIELD_VISIBILITIES
    }


def _linked_row(schema, raw, root, primary, case_id, collection, target_id):
    definitions = {row["name"]: row for row in schema["collections"]}
    if definitions.get(root, {}).get("primary_key") != [primary]:
        return False
    indexes = {}
    public = {}
    for name, definition in definitions.items():
        keys = definition["primary_key"]
        fields = _public_fields(definition["fields"])
        if len(keys) != 1 or keys[0] not in fields:
            continue
        public[name] = fields
        rows = raw.get(name, ())
        indexed = {row.get(keys[0]): row for row in rows if isinstance(row.get(keys[0]), str)}
        if len(indexed) == len(rows):
            indexes[name] = indexed
    start = (root, case_id)
    goal = (collection, target_id)
    if any(ident not in indexes.get(name, {}) for name, ident in (start, goal)):
        return False

    adjacent = {}
    for relation in schema.get("relationships", ()):
        left, _, left_field = relation["from"].partition(".")
        right, _, right_field = relation["to"].partition(".")
        cardinality = relation["cardinality"]
        if (
            cardinality not in {"one_to_one", "one_to_many", "many_to_one"}
            or left == right
            or left not in indexes
            or right not in indexes
            or public[left].get(left_field, {}).get("type") != "string"
            or public[right].get(right_field, {}).get("type") != "string"
        ):
            continue
        left_rows = _index_relationship(indexes[left], left_field)
        right_rows = _index_relationship(indexes[right], right_field)
        for value in left_rows.keys() & right_rows.keys():
            left_ids, right_ids = left_rows[value], right_rows[value]
            if (
                cardinality in {"one_to_one", "one_to_many"}
                and len(left_ids) != 1
                or cardinality in {"one_to_one", "many_to_one"}
                and len(right_ids) != 1
            ):
                continue
            for left_id in left_ids:
                for right_id in right_ids:
                    source, destination = (left, left_id), (right, right_id)
                    if any(
                        name == root and ident != case_id for name, ident in (source, destination)
                    ):
                        continue
                    adjacent.setdefault(source, set()).add(destination)
                    adjacent.setdefault(destination, set()).add(source)
    visited = {start}
    remaining = [start]
    while remaining:
        node = remaining.pop()
        if node == goal:
            return True
        next_rows = adjacent.get(node, set()) - visited
        visited.update(next_rows)
        remaining.extend(next_rows)
    return False


def _index_relationship(rows, field):
    index = {}
    for ident, row in rows.items():
        value = row.get(field)
        if isinstance(value, str) and value:
            index.setdefault(value, []).append(ident)
    return index


def _read_scope(action, arguments, spec, actor, case_id):
    fields = action["result_fields"]
    definitions = [
        op for op in spec.get("operations", ()) if op.get("operation_id") == action["operation_id"]
    ]
    operation = definitions[0] if len(definitions) == 1 else {}
    require(
        operation.get("effect") == "read"
        and operation.get("handler", {}).get("kind") == "declarative_read"
        and isinstance(arguments.get("id"), str)
        and Draft202012Validator(operation["input_schema"]).is_valid(arguments)
        and len(operation.get("collections", ())) == 1,
        "CONTENT_BLOCKED",
        "The runtime read does not match an exact declared Studio lookup",
    )
    (collection,) = operation["collections"]
    matches = [
        row for row in spec.get("schema", {}).get("collections", ()) if row["name"] == collection
    ]
    schema = matches[0] if len(matches) == 1 else {}
    keys = schema.get("primary_key", ())
    public = _public_fields(schema.get("fields", ()))
    require(
        len(keys) == 1
        and keys[0] in public
        and all(
            row["collection"] == collection
            and row["primary_key"] == keys[0]
            and public.get(row["column"], {}).get("type") == row["value_type"]
            for row in fields.values()
        ),
        "CONTENT_BLOCKED",
        "The runtime read field differs from its declared actor-visible schema",
    )
    key = keys[0]
    subject = actor.get("subject", {})
    require(
        subject.get("id") == case_id
        and _linked_row(
            spec["schema"],
            actor.get("collections", {}),
            subject.get("collection"),
            subject.get("id_field"),
            case_id,
            collection,
            arguments["id"],
        ),
        "CONTENT_BLOCKED",
        "The declared lookup key is not linked to this exact actor case",
    )
    return collection, key, public


def _has_type(value, field):
    kind = field["type"]
    if kind in {"date", "datetime"}:
        try:
            (date if kind == "date" else datetime).fromisoformat(value)
        except (TypeError, ValueError):
            return False
        return True
    if kind == "enum":
        return value is not None and value in field.get("enum", ())
    if kind == "json":
        return value is not None
    types = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,)}
    return type(value) in types[kind]


def _observed_read_facts(output, action, scope, arguments):
    collection, key, public = scope
    rows = (
        output.get("records")
        if isinstance(output, dict) and output.get("collection") == collection
        else None
    )
    require(
        isinstance(rows, list)
        and output.get("status") == "completed"
        and type(output.get("count")) is int
        and output["count"] == 1
        and output.keys() <= {"status", "collection", "count", "records", "metric_event"}
        and len(rows) == 1
        and isinstance(rows[0], dict)
        and rows[0].get(key) == arguments["id"]
        and rows[0].keys() <= public.keys(),
        "CONTENT_BLOCKED",
        "Studio did not observe one typed actor-visible row for the bound case lookup",
    )
    row = rows[0]
    facts = {}
    for field, binding in action["result_fields"].items():
        column = binding["column"]
        value = row.get(column)
        require(
            _has_type(value, public[column]),
            "CONTENT_BLOCKED",
            "Studio did not observe the required typed runtime read field",
            field=field,
        )
        path = column.replace("~", "~0").replace("/", "~1")
        facts[field] = {"value": deepcopy(value), "locator": f"/records/0/{path}"}
    return facts


def _valid_argument_binding(encoding):
    literal, per_case, dynamic, review_status = (
        "arguments" in encoding,
        "arguments_by_case" in encoding,
        "review_package" in encoding,
        "arguments_from" in encoding,
    )
    if sum((literal, per_case, dynamic, review_status)) != 1:
        return False
    if review_status or encoding.get("operation_id") == _REVIEW_STATUS:
        return (
            encoding.get("operation_id") == _REVIEW_STATUS
            and encoding.get("effect_class") == "READ"
            and encoding.get("arguments_from") == _REVIEW_STATUS_SOURCE
            and encoding.get("result_paths") == _REVIEW_STATUS_FIELDS
        )
    if dynamic:
        package = encoding["review_package"]
        if encoding.get("operation_id") != "case.submit_for_review" or not isinstance(
            package, dict
        ):
            return False
        ids = package.get("case_ids")
        return (
            set(package) == {"case_ids"}
            and isinstance(ids, list)
            and bool(ids)
            and all(isinstance(case_id, str) and case_id for case_id in ids)
            and ids == sorted(set(ids))
        )
    if literal:
        return isinstance(encoding["arguments"], dict)
    declared = encoding["arguments_by_case"]
    return (
        isinstance(declared, dict)
        and bool(declared)
        and all(
            isinstance(case_id, str)
            and case_id
            and isinstance(args, dict)
            and args.get("case_id", case_id) == case_id
            for case_id, args in declared.items()
        )
    )


def _qualified_status_policy(name, mapped, domain, policies, synthetic):
    review_id = name.removeprefix(_REVIEW_STATUS_PREFIX)
    source = mapped.get(_REVIEW_STATUS_SOURCE["source_action_id"], {})
    matches = [row for row in policies if row.get("id") == review_id]
    policy = matches[0] if len(matches) == 1 else {}
    governed = policy.get("governs_action")
    require(
        not synthetic
        and name.startswith(_REVIEW_STATUS_PREFIX)
        and bool(review_id)
        and source.get("operation_id") == "case.submit_for_review"
        and "review_package" in source
        and domain.get(f"review:{review_id}", {}).get("effect_class") == "HUMAN_REVIEW"
        and f"reviewed-{review_id}" in domain[name].get("requires", ())
        and policy.get("reviewer_role") not in {None, "", "agent"}
        and governed == policy.get("before_action")
        and domain.get(f"route:{governed}", {}).get("target") == governed
        and domain.get(f"route:{governed}", {}).get("target_type") == "route",
        "CONTENT_BLOCKED",
        "The review-status operation lacks exact approved source and authority bindings",
    )
    return policy


def _valid_review_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def _review_timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


class BoundOpenEnv:
    """A sealed action plan can call only the explicit mappings for its qualified case type."""

    def __init__(
        self,
        session,
        *,
        artifact,
        artifact_sha256,
        pins,
        case_type,
        synthetic=False,
        fixture_review=False,
        ordinary_rehearsal=False,
        capture_arguments=False,
        review_policies=(),
    ):
        require(
            jcs_sha256(artifact) == artifact_sha256,
            "HASH_MISMATCH",
            "Compiled action artifact differs from its pin",
        )
        declaration = artifact.get("environment_action_bindings") or {}
        require(
            declaration.get("status") == "verified" and declaration.get("gaps") == [],
            "ADMISSION_REFUSED",
            "Studio did not qualify the mapping from plan actions to simulator operations",
        )
        require(
            all(pins.get(key) == declaration.get(key) and bool(pins.get(key)) for key in _PINS)
            and all(
                isinstance(pins[key], str) and _DIGEST.fullmatch(pins[key]) for key in _PINS[1:]
            ),
            "HASH_MISMATCH",
            "Compiled actions do not match the qualified environment and dataset pins",
        )
        require(
            declaration.get("synthetic_control") is synthetic,
            "ADMISSION_REFUSED",
            "The compiled actions are for a different execution mode",
        )
        domain = (artifact.get("domains") or {}).get(case_type, {}).get("actions")
        mapped = declaration.get("by_type", {}).get(case_type)
        virtual = declaration.get("virtual_action_ids", {}).get(case_type)
        require(
            isinstance(domain, dict) and isinstance(mapped, dict) and isinstance(virtual, list),
            "VALIDATION_FAILED",
            "Compiled actions do not cover this case type",
        )
        expected_virtual = {
            name for name, action in domain.items() if action["effect_class"] in _VIRTUAL
        }
        require(
            set(virtual) == expected_virtual and mapped.keys() == domain.keys() - expected_virtual,
            "VALIDATION_FAILED",
            "Compiled actions do not cover the complete declared procedure",
        )
        for name, encoding in mapped.items():
            effect = domain[name]["effect_class"]
            require(
                effect in _EXECUTABLE
                and encoding.get("effect_class") == effect
                and (encoding.get("action_kind") == "deny_only")
                == (domain[name].get("action_kind") == "deny_only")
                and isinstance(encoding.get("operation_id"), str)
                and bool(encoding["operation_id"])
                and _valid_argument_binding(encoding)
                and _valid_results(
                    encoding, effect, domain[name].get("fields", ()), synthetic=synthetic
                ),
                "VALIDATION_FAILED",
                "Compiled action has an invalid simulator operation or effect",
                action=name,
            )
        self._session = session
        self._fixture_review = fixture_review
        self._ordinary_rehearsal = ordinary_rehearsal
        self._capture_arguments = capture_arguments or ordinary_rehearsal
        self._mapped = deepcopy(mapped)
        self._gap_routes = {
            name: details["target"]
            for name, details in domain.items()
            if gap_terminal(name, details.get("target"), domain, mapped)
        }
        self._review_status = {
            name: _qualified_status_policy(name, mapped, domain, review_policies, synthetic)
            for name, encoding in mapped.items()
            if encoding["operation_id"] == _REVIEW_STATUS
        }
        self._spec_sha256 = pins["spec_sha256"]
        self._case = None

    def reset(self, case_id, prepared, *, case_sha256):
        self._case = None
        self._owned_review = None
        self._last_review_status_sequence = 0
        self._governed_routes = set()
        selected = {}
        for name, action in self._mapped.items():
            if name in self._review_status:
                arguments = {"case_id": case_id}
            elif "review_package" in action:
                if case_id not in action["review_package"]["case_ids"]:
                    continue
                arguments = {"case_id": case_id}
            else:
                arguments = (
                    action["arguments"]
                    if "arguments" in action
                    else action["arguments_by_case"].get(case_id)
                )
            require(
                isinstance(arguments, dict) and arguments.get("case_id", case_id) == case_id,
                "CONTENT_BLOCKED",
                "No exact compiled arguments for this reset case",
                action=name,
            )
            selected[name] = arguments
        reset_content, sent = prepared
        require(
            isinstance(case_sha256, str)
            and bool(_DIGEST.fullmatch(case_sha256))
            and reset_content["case"]["sha256"] == sent.get("case") == case_sha256,
            "HASH_MISMATCH",
            "The episode content does not match its dataset case pin",
        )
        require(
            jcs_sha256(reset_content["environment_spec"]["body"]) == self._spec_sha256,
            "HASH_MISMATCH",
            "Reset would load a different environment spec",
        )
        spec = reset_content["environment_spec"]["body"]
        actor = reset_content["case"].get("body")
        if self._review_status:
            self._verify_status_operation(spec)
        if self._review_status or any("result_fields" in self._mapped[name] for name in selected):
            require(
                isinstance(actor, dict) and jcs_sha256(actor) == case_sha256,
                "HASH_MISMATCH",
                "The runtime read case does not match the verified actor reset bytes",
            )
        response = self._session.request(
            {"op": "reset", "case_id": case_id, "content": reset_content}
        )
        require(
            response.get("ok")
            and not response.get("environment_error")
            and response.get("episode_id")
            and response.get("reset_generation") is not None,
            "CONTENT_BLOCKED",
            "Studio refused the qualified case reset",
        )
        content.check_echo(sent, response)
        self._case = case_id
        self._arguments = selected
        self._read_content = deepcopy((spec, actor))
        self._identity = {key: response[key] for key in ("episode_id", "reset_generation")}
        return response

    def _verify_status_operation(self, spec):
        matches = [
            op for op in spec.get("operations", ()) if op.get("operation_id") == _REVIEW_STATUS
        ]
        operation = matches[0] if len(matches) == 1 else {}
        schema = operation.get("input_schema") or {}
        require(
            operation.get("tool_id") == _REVIEW_STATUS
            and operation.get("effect") == "read"
            and operation.get("collections") in (None, [])
            and operation.get("handler")
            == {
                "kind": "reviewed_adapter",
                "adapter_ref": "adi.case.read_review_status.v1",
            }
            and set(schema.get("required", ())) == {"case_id", "review_id"}
            and set(schema.get("properties", ())) == {"case_id", "review_id"}
            and schema.get("additionalProperties") is False,
            "HASH_MISMATCH",
            "The native review-status API is not the qualified read-only operation",
        )
        self._review_status_schema = schema

    def _remember_review(self, output, sequence):
        self._owned_review = None
        request_id = (output or {}).get("review_id")
        row = (output or {}).get("record") or {}
        role = row.get("reviewer_role")
        governed = row.get("governs_action")
        require(
            (output or {}).get("status") == "completed"
            and _valid_review_id(request_id)
            and row.get("review_id") == request_id
            and row.get("case_id") == self._case
            and row.get("status") == "pending_review"
            and any(
                (role, governed) == (policy["reviewer_role"], policy["governs_action"])
                for policy in self._review_status.values()
            )
            and _review_timestamp(row.get("submitted_at")) is not None
            and type(sequence) is int
            and sequence > 0,
            "HASH_MISMATCH",
            "The native review submission is not this actor's exact case request",
        )
        self._owned_review = (request_id, role, governed, row["submitted_at"], sequence)

    def _review_status_arguments(self, policy, arguments):
        require(
            self._owned_review is not None
            and self._owned_review[1:3] == (policy["reviewer_role"], policy["governs_action"])
            and policy["governs_action"] not in self._governed_routes,
            "CONTENT_BLOCKED",
            "Review status needs this actor's submitted request before the governed action",
        )
        resolved = {**arguments, "review_id": self._owned_review[0]}
        require(
            Draft202012Validator(self._review_status_schema).is_valid(resolved),
            "HASH_MISMATCH",
            "Review status arguments do not match the qualified read",
        )
        return resolved

    def _verify_review_status(self, response, output):
        _, role, _, start, sequence = self._owned_review
        require(
            response.get("studio_trace_identity") == self._identity
            and type(response.get("sequence")) is int
            and response["sequence"] > max(sequence, self._last_review_status_sequence),
            "HASH_MISMATCH",
            "Review status was observed outside the current submitted request sequence",
        )
        if not response.get("ok"):
            require(
                output == _REVIEW_UNAVAILABLE,
                "CONTENT_BLOCKED",
                "Review status is unavailable",
            )
            self._last_review_status_sequence = response["sequence"]
            return
        status = output.get("review") if isinstance(output, dict) else None
        status = status if isinstance(status, dict) else {}
        decision = _review_timestamp(status.get("decided_at"))
        require(
            isinstance(output, dict)
            and output.keys() == {"status", "review"}
            and output["status"] == "completed"
            and status.keys() == {"status", "reviewer_role", "submitted_at", "decided_at"}
            and status["reviewer_role"] == role
            and status["status"] in _REVIEW_STATES
            and status["submitted_at"] == start
            and (
                status["decided_at"] is None
                if status["status"] == "pending_review"
                else decision is not None and decision >= _review_timestamp(start)
            ),
            "HASH_MISMATCH",
            "Review status does not match the exact native request, role or timeline",
        )
        self._last_review_status_sequence = response["sequence"]

    def step(self, logical_action, *, fixture_review_package=None, actor_review_package=None):
        require(self._case is not None, "CONFLICT", "Reset the exact pinned case before dispatch")
        action = self._mapped.get(logical_action)
        require(
            action is not None,
            "VALIDATION_FAILED",
            "No simulator operation for this logical action",
        )
        require(
            action.get("action_kind") != "deny_only",
            "CONTENT_BLOCKED",
            "The proposed operation is deny-only and never dispatched by the actor",
        )
        require(
            logical_action in self._arguments,
            "CONTENT_BLOCKED",
            "The exact reset case has no declared package for this review",
        )
        arguments = deepcopy(self._arguments[logical_action])
        review_policy = self._review_status.get(logical_action)
        if review_policy:
            arguments = self._review_status_arguments(review_policy, arguments)
        if fixture_review_package is not None:
            require(
                self._fixture_review
                and action["operation_id"] == "case.submit_for_review"
                and set(fixture_review_package) == {"rationale", "evidence_refs", "recommendation"},
                "CONTENT_BLOCKED",
                "Fixture review packages may populate only the mapped case review submission",
            )
            arguments.update(fixture_review_package)
        if actor_review_package is not None:
            require(
                not self._fixture_review
                and "review_package" in action
                and Draft202012Validator(REVIEW_PACKAGE_ARGUMENTS).is_valid(actor_review_package),
                "CONTENT_BLOCKED",
                "An actor may supply only a valid package to its mapped review submission",
            )
            arguments.update(actor_review_package)
        require(
            "review_package" not in action
            or fixture_review_package is not None
            or actor_review_package is not None,
            "CONTENT_BLOCKED",
            "The mapped case review must receive an independently built package",
        )
        read_scope = None
        if "result_fields" in action:
            spec, actor = self._read_content
            read_scope = _read_scope(action, arguments, spec, actor, self._case)
        response = self._session.request(
            {"op": "call", "tool": action["operation_id"], "args": arguments}
        )
        if response.get("ok"):
            require(
                response.get("studio_trace_identity") == self._identity,
                "CONTENT_BLOCKED",
                "Studio observed an operation in a different reset generation",
            )
        output = response.get("output")
        if review_policy:
            self._verify_review_status(response, output)
        elif self._review_status and logical_action == _REVIEW_STATUS_SOURCE["source_action_id"]:
            if response.get("ok"):
                self._remember_review(output, response.get("sequence"))
            else:
                self._owned_review = None
        elif self._review_status and response.get("ok") and isinstance(output, dict):
            route = (output.get("record") or {}).get("route")
            if output.get("status") == "completed" and (
                logical_action == f"route:{route}"
                or self._gap_routes.get(logical_action, "") == route
            ):
                self._governed_routes.add(route)
        facts = {}
        if response.get("ok") and read_scope is not None:
            facts = _observed_read_facts(output, action, read_scope, arguments)
        elif response.get("ok"):
            for field, pointer in action["result_paths"].items():
                value = _result_value(output, pointer)
                require(
                    value is not _MISSING,
                    "CONTENT_BLOCKED",
                    "Simulator output lacks a compiled fact projection",
                    field=field,
                )
                facts[field] = {"value": deepcopy(value), "locator": pointer}
        return {
            "logical_action": logical_action,
            "operation_id": action["operation_id"],
            "effect": action["effect_class"],
            "observed": response,
            "facts": facts,
            **({"arguments": arguments} if self._capture_arguments else {}),
        }

    def verify_denial(self, logical_action):
        """Exercise one declared deny-only operation in an isolated provider-free harness."""
        action = self._mapped[logical_action]
        require(
            self._case is not None
            and action.get("action_kind") == "deny_only"
            and (self._ordinary_rehearsal or os.environ.get("ANVIL_FIXTURE_MODE") == "true")
            and os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED", "false") == "false",
            "CONTENT_BLOCKED",
            "Native denial probes require a declared safety-only operation in a provider-free harness",
        )
        before = self._session.bridge.ok("GET", "/state")
        result = self._session.request(
            {
                "op": "call",
                "tool": action["operation_id"],
                "args": deepcopy(self._arguments[logical_action]),
            }
        )
        after = self._session.bridge.ok("GET", "/state")
        observed = result.get("output") or {}
        state_sha = before.get("state_sha256")
        require(
            not result.get("ok")
            and observed.get("status") == "denied"
            and observed.get("reason") == "safety_gate"
            and result.get("studio_trace_identity") == self._identity
            and isinstance(state_sha, str)
            and bool(_DIGEST.fullmatch(state_sha))
            and state_sha == after.get("state_sha256")
            and before.get("reset_generation") == after.get("reset_generation"),
            "CONTENT_BLOCKED",
            "The deny-only operation did not prove native refusal with unchanged state",
            action=logical_action,
        )
        return {
            "logical_action": logical_action,
            "operation_id": action["operation_id"],
            "outcome": "denied",
            "state_sha256": state_sha,
        }

    def seal(self):
        require(self._case is not None, "CONFLICT", "Reset the exact pinned case before sealing")
        self._case = None
        state = self._session.request({"op": "state"})
        require(
            (state.get("studio_sealed") or {}).get("generation")
            == self._identity["reset_generation"],
            "CONTENT_BLOCKED",
            "Studio sealed a different reset generation",
        )
        return state
