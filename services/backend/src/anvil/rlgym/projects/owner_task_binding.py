"""Verify an independently approved owner submission against its own Studio scope."""

from typing import Literal
from uuid import UUID, uuid5

from pydantic import ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects.export_v3 import (
    Digest,
    Document,
    OwnerRevision,
    _package_source,
    validate,
)


class Signoffs(Document):
    procedure: Digest
    coverage_attestation: Digest


class Task(Document):
    task_id: UUID
    task_revision_at_submission: OwnerRevision
    submission_id: UUID
    submission_version: OwnerRevision
    authored_sha256: Digest
    approved_record_id: UUID
    coverage_approval_id: UUID
    coverage_approval_sha256: Digest
    coverage_rows_sha256: Digest
    sme_signoff_sha256: Signoffs


class Parent(Document):
    release_sha256: Digest
    bundle_sha256: Digest
    case_manifest_sha256: Digest
    metric_protocol_sha256: Digest


class Artifact(Document):
    sha256: Digest
    body: dict


class Binding(Document):
    schema_version: Literal["studio.owner-task-binding.v1"]
    authority: Literal["A-246"]
    review_input_sha256: Digest
    export_sha256: Digest
    authoring_verification_sha256: Digest
    project_id: UUID
    task: Task
    source: Parent
    case_manifest: Artifact
    metric_protocol: Artifact


def project_id(authoring_project_id, submission_id):
    """The same Authoring project can keep its independent historical Gym binding."""
    return f"prj_{uuid5(authoring_project_id, f'owner-submission:{submission_id}').hex}"


def _cases(document):
    rows = document.get("cases")
    require(
        isinstance(rows, list)
        and rows
        and all(
            isinstance(row, dict) and isinstance(row.get("case_id"), str) and row["case_id"]
            for row in rows
        ),
        "HASH_MISMATCH",
        "The reviewed owner binding has no valid case rows",
    )
    return rows


def _verify_artifacts(binding, activation, manifest, coverage):
    source = binding.source
    parent_protocol = activation["protocol"]
    require(
        source.case_manifest_sha256 == jcs_sha256(manifest)
        and source.metric_protocol_sha256
        == jcs_sha256(parent_protocol)
        == activation["protocol_sha256"]
        == activation["envelope"]["metric_protocol_ref"]["sha256"]
        and binding.case_manifest.sha256 == jcs_sha256(binding.case_manifest.body)
        and binding.metric_protocol.sha256 == jcs_sha256(binding.metric_protocol.body),
        "HASH_MISMATCH",
        "The owner scope or its archived Studio artifacts failed digest verification",
    )
    cases = _cases(binding.case_manifest.body)
    selected = {row["case_id"] for row in cases}
    require(
        len(selected) == len(cases)
        and binding.case_manifest.body
        == {**manifest, "cases": [row for row in _cases(manifest) if row["case_id"] in selected]}
        and all(row.get("coverage_row_id") in coverage for row in cases),
        "HASH_MISMATCH",
        "Owner scope must preserve the ordered original cases within independently approved coverage",
    )
    task = binding.task
    protocol_cases = [
        {**row, "task_id": str(task.task_id), "revision": task.submission_version}
        for row in _cases(parent_protocol)
        if row["case_id"] in selected
    ]
    require(
        {row["case_id"] for row in protocol_cases} == selected
        and binding.metric_protocol.body == {**parent_protocol, "cases": protocol_cases},
        "HASH_MISMATCH",
        "The new metric protocol must preserve opportunities and pin the submitted owner task",
    )


def _verify_authoring(binding, verification, package):
    task = binding.task
    pins = {
        "schema_version": "adi.forge.human-task-export-verification.v1",
        "export_sha256": binding.export_sha256,
        "project_id": str(binding.project_id),
        "task_id": str(task.task_id),
        "bundle_sha256": binding.source.bundle_sha256,
        "submission_id": str(task.submission_id),
        "submission_version": task.submission_version,
        "submission_sha256": task.authored_sha256,
        "approved_record_id": str(task.approved_record_id),
        "coverage_approval_sha256": task.coverage_approval_sha256,
        "coverage_rows_sha256": task.coverage_rows_sha256,
    }
    require(
        isinstance(verification, dict)
        and jcs_sha256(verification) == binding.authoring_verification_sha256
        and all(verification.get(key) == value for key, value in pins.items())
        and type(verification.get("submission_version")) is int
        and verification.get("approval_review_id"),
        "HASH_MISMATCH",
        "Authoring did not verify the same approved human submission",
    )
    signoffs = verification.get("sme_signoffs")
    require(
        isinstance(signoffs, list)
        and len(signoffs) == 2
        and all(isinstance(row, dict) and row.get("signer_role") == "SME" for row in signoffs)
        and {row.get("scope"): row.get("sha256") for row in signoffs}
        == task.sme_signoff_sha256.model_dump(),
        "HASH_MISMATCH",
        "Authoring did not verify both human SME sign-offs for the owner submission",
    )
    authored = package.tasks[0].authored
    subject = {
        "procedure": {
            key: authored[key] for key in ("type_sections", "procedure_rows", "human_reviews")
        },
        "coverage_attestation": {
            "coverage": authored["coverage"],
            "coverage_rows_sha256": task.coverage_rows_sha256,
        },
    }
    export_signoffs = {row.scope: row for row in package.sme_signoffs}
    for row in signoffs:
        scope = row["scope"]
        signature = export_signoffs[scope]
        identity = {
            "signoff_id": str(signature.signoff_id),
            "scope": scope,
            "bundle_sha256": binding.source.bundle_sha256,
            "signer_role": "SME",
            "signed_at": row.get("signed_at"),
        }
        require(
            row.get("signoff_id") == identity["signoff_id"]
            and isinstance(identity["signed_at"], str)
            and identity["signed_at"]
            and row["sha256"] == signature.sha256 == jcs_sha256(identity)
            and row.get("subject_sha256") == jcs_sha256(subject[scope]),
            "HASH_MISMATCH",
            "The human signature did not match its exact signed submission content",
        )


def verify(raw, command, document, activation, manifest, authoring_verification, workspace):
    """Consume canonical authoring and Studio issuer documents without touching stored rows."""
    try:
        binding = Binding.model_validate(raw)
    except ValidationError:
        raise GymError(
            "VALIDATION_FAILED", "Studio did not issue the reviewed owner binding"
        ) from None
    requested = command.owner_task
    task = binding.task
    require(
        requested.binding_sha256 == jcs_sha256(raw)
        and requested.review_input_sha256 == binding.review_input_sha256
        and command.export_sha256 == binding.export_sha256 == jcs_sha256(document)
        and command.authoring_project_id == binding.project_id
        and requested.release_sha256
        == binding.source.release_sha256
        == manifest.get("release_sha256")
        and binding.source.bundle_sha256
        == activation["bundle_sha256"]
        == manifest.get("bundle_sha256")
        and (requested.task_id, requested.submission_id, requested.submission_version)
        == (task.task_id, task.submission_id, task.submission_version),
        "HASH_MISMATCH",
        "The owner binding does not match the reviewed submission and project",
    )
    package = validate(
        document,
        command.authoring_project_id,
        coverage_rows_sha256=task.coverage_rows_sha256,
        owner_workspace=workspace,
    )
    require(
        len(package.tasks) == 1 and package.template.bundle_sha256 == binding.source.bundle_sha256,
        "HASH_MISMATCH",
        "The owner export must contain exactly one task on the reviewed bundle",
    )
    _verify_authoring(binding, authoring_verification, package)
    approved = package.tasks[0]
    require(
        approved.task_id == task.task_id
        and approved.revision == task.submission_version
        and approved.revision_chain[-1].sha256 == task.authored_sha256
        and approved.approved_record_id == task.approved_record_id
        and approved.coverage_approval_id == task.coverage_approval_id == task.approved_record_id
        and approved.coverage_approval_sha256 == task.coverage_approval_sha256
        and approved.dataset.model_dump() == manifest.get("dataset")
        and {item.scope: item.sha256 for item in package.sme_signoffs}
        == task.sme_signoff_sha256.model_dump(),
        "HASH_MISMATCH",
        "The exact owner approval, dataset or human sign-off differs from Studio's verified scope",
    )
    _verify_artifacts(binding, activation, manifest, set(approved.coverage_rows))
    source, tasks = _package_source(package, command.export_sha256)
    source.update(
        workspace=workspace,
        release_sha256=requested.release_sha256,
        manifest_sha256=binding.case_manifest.sha256,
        owner_task_binding={
            "binding_sha256": requested.binding_sha256,
            "review_input_sha256": requested.review_input_sha256,
            "submission_id": str(task.submission_id),
            "task_id": str(task.task_id),
            "submission_version": task.submission_version,
            "metric_protocol_sha256": binding.metric_protocol.sha256,
            "authoring_verification_sha256": binding.authoring_verification_sha256,
        },
    )
    return source, tasks


def _read_verified_binding(command, document, activation, workspace):
    from anvil.rlgym.v3 import case_manifest
    from anvil.rlgym.v3.compiled_bundle import review_tables

    requested = command.owner_task
    review_tables(activation)
    raw, digest = integrations.studio_owner_task_binding(
        requested.release_sha256, requested.review_input_sha256, command.export_sha256
    )
    require(
        digest == requested.binding_sha256,
        "HASH_MISMATCH",
        "Studio returned a different owner binding",
    )
    parent, parent_digest = integrations.studio_case_manifest(requested.release_sha256)
    case_manifest.verify(
        parent,
        parent_digest,
        release_digest=requested.release_sha256,
        bundle_digest=activation["bundle_sha256"],
        dataset=parent.get("dataset"),
        expected_manifest_sha256=None,
    )
    verification_sha = raw.get("authoring_verification_sha256") if isinstance(raw, dict) else None
    require(verification_sha, "HASH_MISMATCH", "Studio did not pin the approved human verification")
    verification = integrations.authoring_human_task_verification(
        command.authoring_project_id, command.export_sha256, requested.task_id, verification_sha
    )
    source, tasks = verify(raw, command, document, activation, parent, verification, workspace)
    return source, tasks, raw


def resolve(command, document, activation, workspace):
    source, tasks, _ = _read_verified_binding(command, document, activation, workspace)
    return source, tasks


def suite_artifacts(provenance, activation):
    """Re-read the imported scope. Protected manifests stay outside the public project record."""
    from anvil.rlgym.projects.export_v3 import PullRequest
    from anvil.rlgym.v3 import case_manifest

    scope = provenance["owner_task_binding"]
    try:
        command = PullRequest.model_validate(
            {
                "authoring_project_id": provenance["project_id"],
                "export_sha256": provenance["export_sha256"],
                "owner_task": {
                    **{
                        key: scope[key]
                        for key in (
                            "binding_sha256",
                            "review_input_sha256",
                            "submission_id",
                            "task_id",
                            "submission_version",
                        )
                    },
                    "release_sha256": provenance["release_sha256"],
                },
            }
        )
    except (KeyError, ValidationError):
        raise GymError("HASH_MISMATCH", "The stored owner import is incomplete") from None
    export = integrations.authoring_project_export(
        command.authoring_project_id, command.export_sha256
    )
    workspace = provenance.get("workspace")
    require(workspace, "HASH_MISMATCH", "The stored owner import lacks its workspace")
    verified, _, raw = _read_verified_binding(command, export, activation, workspace)
    require(
        verified == provenance,
        "HASH_MISMATCH",
        "The stored owner import differs from the verified scope",
    )
    signed_manifest = raw["case_manifest"]
    manifest = case_manifest.verify(
        signed_manifest["body"],
        signed_manifest["sha256"],
        release_digest=provenance["release_sha256"],
        bundle_digest=activation["bundle_sha256"],
        dataset=provenance["dataset"],
        expected_manifest_sha256=provenance["manifest_sha256"],
    )
    return manifest, signed_manifest["sha256"], raw["metric_protocol"]["body"]
