"""Dispatch qualified compiled actions through Studio's OpenEnv session."""

import os
import re
from copy import deepcopy

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content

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


def _valid_argument_binding(encoding):
    literal, per_case, dynamic = (
        "arguments" in encoding,
        "arguments_by_case" in encoding,
        "review_package" in encoding,
    )
    if sum((literal, per_case, dynamic)) != 1:
        return False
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
            paths = encoding.get("result_paths")
            require(
                effect in _EXECUTABLE
                and encoding.get("effect_class") == effect
                and (encoding.get("action_kind") == "deny_only")
                == (domain[name].get("action_kind") == "deny_only")
                and isinstance(encoding.get("operation_id"), str)
                and bool(encoding["operation_id"])
                and _valid_argument_binding(encoding)
                and isinstance(paths, dict)
                and (effect != "READ" or paths.keys() == set(domain[name]["fields"]))
                and all(
                    isinstance(path, str) and _POINTER.fullmatch(path) for path in paths.values()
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
        self._spec_sha256 = pins["spec_sha256"]
        self._case = None

    def reset(self, case_id, prepared, *, case_sha256):
        self._case = None
        selected = {}
        for name, action in self._mapped.items():
            if "review_package" in action:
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
        self._identity = {key: response[key] for key in ("episode_id", "reset_generation")}
        return response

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
            from jsonschema import Draft202012Validator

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
        facts = {}
        if response.get("ok"):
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
