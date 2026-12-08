"""Verified references from an ordinary project to A-116 pre-release evidence."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, PositiveInt, StringConstraints, ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects.export_v3 import Dataset, Digest, Document, Label, Revision, Template

EXPORT_KIND = "adi.forge.delegated-project-export.v1"
REFERENCE_KIND = "adi.forge.delegated-review-reference.v1"
DELEGATION_LABEL = "Delegated approval (automation on behalf of Vasudevan, owner grant A-116)"
Scopes = Literal["procedure", "coverage_attestation"]
CoverageRows = Annotated[list[Label], Field(min_length=1)]


class Package(Document):
    schema_version: Literal[EXPORT_KIND]
    project_id: UUID
    delegated_review_reference_sha256: Digest
    workspace: Label


class Proof(Document):
    actor_kind: Literal["delegated_automation"]
    delegated_by: UUID
    grant_id: Literal["A-116"]
    reason: Literal[DELEGATION_LABEL]
    scope: Label
    receipt_sha256: Digest


class Values(Revision):
    approval_provenance: Proof


class ActorTask(Document):
    title: Annotated[str, StringConstraints(min_length=1)]
    assignment: Annotated[str, StringConstraints(min_length=1)]


class Selector(Document):
    coverage_rows: CoverageRows
    dataset: Dataset


class ReviewEvidence(Document):
    id: UUID
    task_id: UUID
    revision: PositiveInt
    authored_sha256: Digest
    coverage_rows_sha256: Digest
    coverage_rows: CoverageRows
    procedure_sha256: Digest
    coverage_attestation_sha256: Digest
    approval_provenance: Proof
    task_reservation_sha256: Digest | None = None


class Reference(Document):
    schema_version: Literal[REFERENCE_KIND]
    project_id: UUID
    review_project_id: UUID
    release_sha256: Digest
    release_evidence_sha256: Digest
    template: Template
    evidence: ReviewEvidence
    values: Values
    policy_library: Revision
    dataset: Dataset
    actor_task: ActorTask
    actor_task_sha256: Digest
    case_selector: Selector


class Signoff(Document):
    signoff_id: UUID
    project_id: UUID
    task_id: UUID
    submission_id: UUID
    submission_version: PositiveInt
    bundle_sha256: Digest
    subject_sha256: Digest
    authored_sha256: Digest
    coverage_rows_sha256: Digest
    scope: Scopes
    signer_role: Literal["delegated_automation"]
    actor_id: UUID
    signed_at: Label
    approval_provenance: Proof
    sha256: Digest


def _valid_proof(proof, scope):
    return (
        proof.scope == scope
        and jcs_sha256(proof.model_dump(mode="json", exclude={"receipt_sha256"}))
        == proof.receipt_sha256
    )


def validate(document, project):
    try:
        ref = Reference.model_validate(document)
    except ValidationError:
        raise GymError(
            "VALIDATION_FAILED", "Authoring returned an invalid delegated review reference"
        ) from None
    version = document["template"]["version"]
    require(
        (
            type(version) is int
            or (isinstance(version, str) and version == str(ref.template.version))
        )
        and str(ref.project_id) == str(project)
        and ref.review_project_id != ref.project_id
        and ref.evidence.procedure_sha256 != ref.evidence.coverage_attestation_sha256,
        "HASH_MISMATCH",
        "The delegated reference must bind a distinct ordinary project and exact release version",
    )
    now = ref.evidence.approval_provenance
    values = ref.values.approval_provenance
    require(
        ref.actor_task.title.strip()
        and ref.actor_task.assignment.strip()
        and jcs_sha256(ref.actor_task.model_dump()) == ref.actor_task_sha256
        and ref.case_selector.dataset == ref.dataset
        and ref.case_selector.coverage_rows == ref.evidence.coverage_rows
        and len(ref.evidence.coverage_rows) == len(set(ref.evidence.coverage_rows))
        and now.delegated_by == values.delegated_by
        and _valid_proof(now, "authoring.sme.signoff")
        and _valid_proof(values, "authoring.project_values.approve"),
        "HASH_MISMATCH",
        "The delegated task, case selector or approval provenance changed",
    )
    return ref


def verify_signoffs(ref, documents):
    evidence = ref.evidence
    pins = {
        scope: getattr(evidence, f"{scope}_sha256")
        for scope in ("procedure", "coverage_attestation")
    }
    actors = set()
    for scope, digest in pins.items():
        try:
            signed = Signoff.model_validate(documents[scope])
        except ValidationError:
            raise GymError(
                "VALIDATION_FAILED", "Authoring returned an invalid delegated sign-off"
            ) from None
        require(
            signed.sha256
            == digest
            == jcs_sha256(
                {key: value for key, value in documents[scope].items() if key != "sha256"}
            )
            and signed.scope == scope
            and signed.project_id == ref.review_project_id
            and signed.task_id == evidence.task_id
            and signed.submission_id == evidence.id
            and signed.submission_version == evidence.revision
            and signed.bundle_sha256 == ref.template.bundle_sha256
            and signed.authored_sha256 == evidence.authored_sha256
            and signed.coverage_rows_sha256 == evidence.coverage_rows_sha256
            and signed.approval_provenance == evidence.approval_provenance
            and signed.actor_id != signed.approval_provenance.delegated_by,
            "HASH_MISMATCH",
            "The delegated sign-off does not match the exact pre-release evidence",
        )
        if scope == "coverage_attestation":
            require(
                signed.subject_sha256
                == jcs_sha256(
                    {
                        "coverage": evidence.coverage_rows,
                        "coverage_rows_sha256": evidence.coverage_rows_sha256,
                    }
                ),
                "HASH_MISMATCH",
                "The delegated sign-off does not match the exact coverage subject",
            )
        actors.add(signed.actor_id)
    require(len(actors) == 1, "HASH_MISMATCH", "The delegated sign-offs name different approvers")


def resolve(ctx, document, project):
    from anvil.rlgym.v3 import case_manifest

    try:
        package = Package.model_validate(document)
    except ValidationError:
        raise GymError(
            "VALIDATION_FAILED", "Authoring returned an invalid delegated project export"
        ) from None
    require(
        package.project_id == project and package.workspace == ctx.workspace["slug"],
        "HASH_MISMATCH",
        "The delegated export refers to another project or workspace",
    )
    reference_sha = package.delegated_review_reference_sha256
    ref = validate(integrations.authoring_delegated_review(reference_sha), project)
    evidence, bundle = ref.evidence, ref.template.bundle_sha256
    signed = {
        scope: integrations.authoring_delegated_signoff(
            ref.review_project_id, bundle, scope, getattr(evidence, f"{scope}_sha256")
        )
        for scope in ("procedure", "coverage_attestation")
    }
    verify_signoffs(ref, signed)
    dataset = ref.dataset.model_dump()
    manifest, manifest_sha = case_manifest.load(
        ref.release_sha256, bundle_digest=bundle, dataset=dataset
    )
    require(
        {case.coverage_row_id for case in manifest.cases} <= set(evidence.coverage_rows),
        "HASH_MISMATCH",
        "The ordinary release contains cases outside the delegated coverage attestation",
    )

    source = {
        "project_id": str(ref.project_id),
        "review_project_id": str(ref.review_project_id),
        "delegated_review_reference_sha256": reference_sha,
        **(
            {"task_reservation_sha256": evidence.task_reservation_sha256}
            if evidence.task_reservation_sha256
            else {}
        ),
        "template": ref.template.model_dump(),
        "release_sha256": ref.release_sha256,
        "release_evidence_sha256": ref.release_evidence_sha256,
        "manifest_sha256": manifest_sha,
        "dataset": dataset,
        "datasets": {str(evidence.task_id): dataset},
        "values": ref.values.model_dump(exclude={"approval_provenance"}),
        "policy": ref.policy_library.model_dump(),
        "approval_provenance": [
            evidence.approval_provenance.model_dump(mode="json"),
            ref.values.approval_provenance.model_dump(mode="json"),
        ],
    }
    # The executor receives only the two actor fields and the exact selector. Its private import stub keeps issuer digests.
    task = {
        "task_id": str(evidence.task_id),
        "revision": evidence.revision,
        "case_selector": ref.case_selector.model_dump(),
        "actor": ref.actor_task.model_dump(),
        "private": {
            "reference_sha256": reference_sha,
            "review_project_id": str(ref.review_project_id),
            "evidence": evidence.model_dump(mode="json", exclude_none=True),
        },
    }
    return source, task
