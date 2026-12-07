"""Resolve the grader's immutable truth and conformance inputs before execution."""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from uuid import UUID

from jsonschema import Draft202012Validator

from anvil.config import ROOT
from anvil.rlgym import integrations
from anvil.rlgym.catalog.evaluators import execution_capabilities
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs


@lru_cache(maxsize=3)
def _validator(schema):
    directory = "studio-v3-supplements" if schema == "case-truth.v1.1" else "studio-v3/schemas"
    path = ROOT / "contracts" / directory / f"{schema}.schema.json"
    return Draft202012Validator(json.loads(path.read_bytes()))


def _validate(schema, document):
    require(
        _validator(schema).is_valid(document), "VALIDATION_FAILED", f"Invalid {schema} document"
    )


@dataclass(frozen=True)
class RunTruth:
    case_digests: MappingProxyType
    held_out: frozenset[str]
    _documents: MappingProxyType

    def by_hash(self, digest):
        """Return an independent copy of already qualified bytes. No network on a grader read."""
        try:
            return json.loads(self._documents[digest])
        except KeyError:
            raise GymError("NOT_FOUND", "No qualified truth with this digest in the run") from None


def check_conformance(binding, *, policy_sha256=None, evaluator_registry_sha256=None):
    _validate("effective-binding.v2", binding)
    template = binding["template"]
    version = binding["environment"]["version"]
    pins = None
    if policy_sha256 is not None or evaluator_registry_sha256 is not None:
        require(
            all(
                isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
                for digest in (policy_sha256, evaluator_registry_sha256)
            ),
            "VALIDATION_FAILED",
            "Conformance requires both the policy and evaluator registry digests",
        )
        try:
            project = UUID(binding["project"]["id"])
        except ValueError:
            raise GymError(
                "VALIDATION_FAILED", "Conformance requires the exact Authoring project ID"
            ) from None
        execution_capabilities(evaluator_registry_sha256)
        pins = {
            "project_id": str(project),
            "policy_sha256": policy_sha256,
            "evaluator_registry_sha256": evaluator_registry_sha256,
        }
    report, digest = integrations.studio_conformance(template, version, policy_pins=pins)
    _validate("conformance.v1", report)
    require(
        report["template"]["key"] == template["key"]
        and str(report["template"]["version"]) == str(template["version"])
        and str(report["environment"]["version"]) == str(version),
        "HASH_MISMATCH",
        "Conformance does not describe the run's environment and template",
    )
    if report["result"] != "pass" or report["gaps"]:
        raise GymError(
            "VALIDATION_FAILED", "Studio reported conformance gaps", {"gaps": report["gaps"]}
        )
    return digest


def preload_truth(binding, case_ids, *, expected_pins=None):
    """Fetch once during admission and scope the private cache to the run's ordered cases."""
    _validate("effective-binding.v2", binding)
    require(
        binding["memory_snapshot"] is None,
        "ADMISSION_REFUSED",
        "The run has an unverified memory snapshot",
    )
    held_out = integrations.studio_held_out_set(binding["held_out_set_sha256"])
    pins, documents = {}, {}
    template = binding["template"]
    version = binding["environment"]["version"]
    for case_id in case_ids:
        if case_id in pins:
            continue
        body, digest = integrations.studio_case_truth(version, case_id)
        _validate("case-truth.v1.1", body)
        expected_split = "held_out" if case_id in held_out else "eval"
        require(
            body["case_id"] == case_id
            and body["template"]["key"] == template["key"]
            and str(body["template"]["version"]) == str(template["version"])
            and str(body["values_revision"]) == str(binding["project"]["values_revision"])
            and body.get("split", "eval") == expected_split
            and (expected_pins is None or expected_pins.get(case_id) == digest),
            "HASH_MISMATCH",
            "Case truth differs from the pinned run inputs",
        )
        pins[case_id] = digest
        documents[digest] = jcs(body)
    require(bool(pins), "VALIDATION_FAILED", "A v3 run requires pinned case truth")
    return RunTruth(MappingProxyType(pins), held_out, MappingProxyType(documents))
