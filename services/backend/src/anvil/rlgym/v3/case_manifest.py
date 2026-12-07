"""Private A-62 release case manifest readback and run-scope checks."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, require
from anvil.rlgym.projects.export_v3 import Dataset, Digest
from anvil.rlgym.v3.governed_run import fixture_approved

NonEmpty = Annotated[str, StringConstraints(min_length=1)]


class CanonicalModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: NonEmpty
    sha256: Digest
    status: Literal["approved", "proposed"]
    provenance_sha256: Digest | None = None
    approval_id: NonEmpty | None = None


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: NonEmpty
    coverage_row_id: NonEmpty
    seed_id: NonEmpty
    split: Literal["eval", "held_out", "train"]
    variant: Literal["original", "renamed", "withheld", "injection"]
    application_type: NonEmpty
    reset_digest: Digest
    planning_problem_digest: Digest
    truth_digest: Digest
    origin: Literal["sourced", "generated"] | None = None
    synthetic_fields: list[NonEmpty] | None = None


class CaseManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["adi.case-manifest.v1"]
    release_sha256: Digest
    bundle_sha256: Digest
    canonical_model: CanonicalModel
    dataset: Dataset
    coverage_verification_sha256: Digest
    coverage_approval_id: NonEmpty
    cases: list[Case]
    approval: dict | None = None


def load(release_digest, *, bundle_digest, dataset, expected_manifest_sha256=None, fixture=False):
    if not release_digest:
        raise GymError(
            "ADMISSION_REFUSED",
            "The exact Studio release and private case manifest must be supplied",
        )
    try:
        raw, digest = integrations.studio_case_manifest(release_digest)
        doc = CaseManifest.model_validate(raw)
    except ValidationError:
        raise GymError(
            "VALIDATION_FAILED", "Studio's private case manifest failed the A-62 contract"
        ) from None
    require(
        doc.release_sha256 == release_digest
        and doc.bundle_sha256 == bundle_digest
        and (dataset is None or doc.dataset.model_dump() == dataset)
        and (expected_manifest_sha256 is None or digest == expected_manifest_sha256),
        "HASH_MISMATCH",
        "The private case manifest does not match the release, bundle and approved dataset",
    )
    if fixture:
        approval = doc.approval or {}
        require(
            approval.get("approver_kind") == "fixture"
            and approval.get("role") == "fixture_admin"
            and approval.get("actor_id"),
            "ADMISSION_REFUSED",
            "A mechanical release requires an explicit Studio fixture administrator approval",
        )
    else:
        require(
            dataset is not None and doc.canonical_model.status == "approved",
            "ADMISSION_REFUSED",
            "A proposed Studio canonical model can run only through dry_run",
        )
        require(
            not fixture_approved(doc.approval or {}),
            "ADMISSION_REFUSED",
            "Fixture-approved v3 inputs can run only through dry_run",
        )
    require(
        doc.cases
        and len({row.case_id for row in doc.cases}) == len(doc.cases)
        and all(row.split in {"eval", "held_out"} for row in doc.cases),
        "ADMISSION_REFUSED",
        "The evaluation release needs unique ordered eval or held-out cases",
    )
    return doc, digest


def actor_case(case_id, digest):
    """Load the exact E-022 dataset-case envelope and confirm its subject row."""
    from anvil.rlgym.runs import content

    envelope = content.verify(
        integrations.content_by_hash("studio", digest), "dataset_case", digest
    )
    body = envelope.get("body")
    subject = body.get("subject") if isinstance(body, dict) else None
    collections = body.get("collections") if isinstance(body, dict) else None
    require(
        isinstance(subject, dict)
        and subject.get("id") == case_id
        and isinstance(subject.get("collection"), str)
        and isinstance(subject.get("id_field"), str)
        and isinstance(collections, dict),
        "HASH_MISMATCH",
        "Actor reset data belongs to another release case",
    )
    rows, id_field = collections.get(subject["collection"]), subject["id_field"]
    require(
        isinstance(rows, list)
        and sum(isinstance(row, dict) and row.get(id_field) == case_id for row in rows) == 1,
        "HASH_MISMATCH",
        "Actor reset data belongs to another release case",
    )
    return envelope


def planning_cases(manifest, artifact, truth):
    """Resolve protected planning inputs once. Match each readback to the declared case and domain."""
    rows = {}
    domains = artifact["domains"]
    for case in manifest.cases:
        domain = domains.get(case.application_type)
        private = truth.by_hash(case.truth_digest)
        require(
            domain
            and private.get("coverage_row_id") == case.coverage_row_id
            and private.get("seed_id") == case.seed_id
            and private.get("split") == case.split,
            "HASH_MISMATCH",
            "Protected case facts disagree with release coverage and application type",
        )
        problem = integrations.studio_release_case_artifact(
            "planning-problems", case.planning_problem_digest
        )
        require(
            isinstance(problem, dict)
            and set(problem) == {"initial_facts", "goal_routes"}
            and all(
                isinstance(problem[key], list)
                and all(isinstance(value, str) and value for value in problem[key])
                for key in problem
            )
            and bool(problem["goal_routes"]),
            "VALIDATION_FAILED",
            "The grading plan problem is malformed",
        )
        rows[case.case_id] = problem
    return rows


def provenance_counts(manifest):
    """Only aggregate the measured origins; the private case attribution stays sealed."""
    cases = manifest.cases
    return {
        "sourced": sum(case.origin == "sourced" for case in cases),
        "generated": sum(case.origin == "generated" for case in cases),
        "unavailable": sum(case.origin is None for case in cases),
        "with_synthetic_fields": sum(bool(case.synthetic_fields) for case in cases),
    }
