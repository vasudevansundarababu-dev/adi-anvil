"""Resolve the grader's immutable truth and conformance inputs before execution."""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType
from uuid import UUID

from jsonschema import Draft202012Validator

from anvil.config import ROOT
from anvil.rlgym import integrations
from anvil.rlgym.catalog.evaluators import execution_capabilities
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs


@lru_cache(maxsize=5)
def _validator(schema):
    supplements = {"case-truth.v1.1", "effective-binding.v2.release-bound"}
    directory = "studio-v3-supplements" if schema in supplements else "studio-v3/schemas"
    path = ROOT / "contracts" / directory / f"{schema}.schema.json"
    return Draft202012Validator(json.loads(path.read_bytes()))


def _validate(schema, document):
    if (
        schema == "effective-binding.v2"
        and isinstance(document, dict)
        and {"release_sha256", "manifest_sha256"}.intersection(document)
    ):
        schema = "effective-binding.v2.release-bound"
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


def check_conformance(
    binding, *, policy_sha256=None, evaluator_registry_sha256=None, policy_project_id=None
):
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
            project = UUID(policy_project_id or binding["project"]["id"])
        except ValueError:
            raise GymError(
                "VALIDATION_FAILED", "Conformance requires the exact Authoring project ID"
            ) from None
        execution_capabilities(evaluator_registry_sha256)
        pins = {
            "project_id": str(project),
            "policy_sha256": policy_sha256,
            "project_values_revision": binding["project"]["values_revision"],
            "project_values_sha256": binding["project"]["values_sha256"],
            "evaluator_registry_sha256": evaluator_registry_sha256,
        }
    return verified_conformance(template, version, pins)


def verified_conformance(template, version, policy_pins, *, simulation_epoch=None):
    """Verify Studio's exact conformance for an immutable execution tuple."""
    report, digest = integrations.studio_conformance(
        template, version, policy_pins=policy_pins, simulation_epoch=simulation_epoch
    )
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
        if binding.get("release_sha256"):
            require(
                expected_pins and case_id in expected_pins,
                "ADMISSION_REFUSED",
                "The release lacks a pinned truth artifact",
            )
            digest = expected_pins[case_id]
            body = integrations.studio_release_case_artifact("case-truth", digest)
        else:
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


def resolve_reviewer_truth(binding, frozen_cases):
    """Read ordinary reviewer truth only for cases in the immutable admitted release."""
    from anvil.rlgym.v3 import case_manifest

    _validate("effective-binding.v2.release-bound", binding)
    raw, sha256 = integrations.studio_case_manifest(binding["release_sha256"])
    release = case_manifest.verify(
        raw,
        sha256,
        release_digest=binding["release_sha256"],
        bundle_digest=binding["template"]["bundle_sha256"],
        dataset=binding["dataset"],
        expected_manifest_sha256=binding["manifest_sha256"],
    )
    cases = {case.case_id: case for case in release.cases}
    require(
        bool(frozen_cases)
        and all(
            case_id in cases and cases[case_id].model_dump() == frozen
            for case_id, frozen in frozen_cases.items()
        ),
        "HASH_MISMATCH",
        "The requested reviewer cases differ from the admitted release manifest",
    )
    pins = {case_id: cases[case_id].truth_digest for case_id in frozen_cases}
    truth = preload_truth(binding, pins, expected_pins=pins)
    for case_id, digest in pins.items():
        private = truth.by_hash(digest)
        case = cases[case_id]
        require(
            private.get("seed_id") == case.seed_id
            and private.get("coverage_row_id") == case.coverage_row_id
            and private.get("split") == case.split,
            "HASH_MISMATCH",
            "Reviewer truth differs from the case's admitted coverage",
        )
    return raw, truth


@dataclass(frozen=True)
class QualifiedRunBindings:
    """Server-built immutable bindings and a grader-only truth cache."""

    documents: MappingProxyType
    truth: RunTruth
    conformance_sha256: str
    evaluator_registry_sha256: str

    def for_episode(self, system_id, system_version, attempt):
        try:
            return json.loads(self.documents[(system_id, str(system_version), attempt)])
        except KeyError:
            raise GymError(
                "ADMISSION_REFUSED", "The episode has no qualified model and attempt binding"
            ) from None


def qualify_bindings(
    provenance,
    environment,
    dataset,
    evaluator_versions,
    models,
    attempts,
    *,
    case_pins,
    held_out_set_sha256,
    evaluator_registry_sha256,
    memory_snapshot=None,
    release_sha256=None,
    manifest_sha256=None,
):
    """Mint v3 documents from verified admission sources, then resolve private truth once."""
    import hashlib

    from anvil.rlgym.v3 import environment_actions, plan_gate, plan_validate
    from anvil.rlgym.v3.governed_run import fixture_approved

    require(
        not fixture_approved(provenance) and not fixture_approved(environment),
        "ADMISSION_REFUSED",
        "Fixture-approved v3 inputs can run only through dry_run",
    )
    require(
        environment.get("state") == "qualified",
        "ADMISSION_REFUSED",
        "Studio environment is not qualified",
    )
    require(
        memory_snapshot is None, "ADMISSION_REFUSED", "The run has an unverified memory snapshot"
    )
    require(
        dataset == provenance.get("dataset"),
        "HASH_MISMATCH",
        "Studio's dataset differs from the approved Authoring export",
    )
    require(
        bool(models) and type(attempts) is int and 1 <= attempts <= 10,
        "VALIDATION_FAILED",
        "A governed run requires models and between one and ten attempts",
    )
    require(
        isinstance(case_pins, dict)
        and bool(case_pins)
        and all(
            isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
            for digest in case_pins.values()
        ),
        "ADMISSION_REFUSED",
        "Every ordered case must have an exact grader-only truth pin",
    )
    project = provenance["values"]
    version = hashlib.sha256(
        b"".join(
            files(module).joinpath(Path(module.__file__).name).read_bytes()
            for module in (plan_gate, plan_validate, environment_actions)
        )
    ).hexdigest()
    common = {
        "template": provenance["template"],
        "project": {
            "id": provenance["project_id"],
            "values_revision": project["revision"],
            "values_sha256": project["sha256"],
        },
        "environment": {
            "version": environment["id"],
            "image_digest": environment["image_digest"],
            "seed_snapshot_sha256": environment["seed_sha256"],
        },
        "dataset": dataset,
        "evaluator_versions": evaluator_versions,
        "harness_version": version,
        "memory_snapshot": memory_snapshot,
        "held_out_set_sha256": held_out_set_sha256,
    }
    if release_sha256 is not None or manifest_sha256 is not None:
        common.update(release_sha256=release_sha256, manifest_sha256=manifest_sha256)
    documents = {}
    for model in models:
        identity = {key: model[key] for key in ("system_id", "version")}
        for attempt in range(1, attempts + 1):
            key = (identity["system_id"], str(identity["version"]), attempt)
            require(
                key not in documents, "VALIDATION_FAILED", "A governed run selected a model twice"
            )
            document = {**common, "model": identity, "attempt": attempt}
            _validate("effective-binding.v2", document)
            documents[key] = jcs(document)
    representative = json.loads(next(iter(documents.values())))
    conformance = check_conformance(
        representative,
        policy_sha256=provenance["policy"]["sha256"],
        evaluator_registry_sha256=evaluator_registry_sha256,
        policy_project_id=provenance.get("review_project_id")
        if provenance.get("delegated_review_reference_sha256")
        else None,
    )
    truth = preload_truth(representative, case_pins, expected_pins=case_pins)
    return QualifiedRunBindings(
        MappingProxyType(documents), truth, conformance, evaluator_registry_sha256
    )
