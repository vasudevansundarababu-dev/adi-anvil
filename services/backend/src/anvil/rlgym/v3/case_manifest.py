"""Private A-62 release case manifest readback and run-scope checks."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, require
from anvil.rlgym.projects.export_v3 import Dataset, Digest
from anvil.rlgym.v3.governed_run import fixture_approved
from anvil.rlgym.v3.h02_exclusion import Receipt as H02Exclusion
from anvil.rlgym.v3.native_route_recovery import Matcher
from anvil.rlgym.v3.scoped_record_query import Receipt as ScopedRecordQueryReceipt

NonEmpty = Annotated[str, StringConstraints(min_length=1)]


class CanonicalModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: NonEmpty
    sha256: Digest
    status: Literal["approved", "proposed"]
    provenance_sha256: Digest | None = None
    approval_id: NonEmpty | None = None


class FixtureParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: NonEmpty
    origin: Literal["fixture_synthetic"]
    approver_kind: Literal["fixture"]
    source_locator: NonEmpty
    source_sha256: Digest
    recipe_sha256: Digest


class SourceGap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clause_id: NonEmpty
    reason: Literal["source_gap"]
    dependency_ref: NonEmpty
    check_ids: list[NonEmpty]


class SourceObservationGap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: NonEmpty
    check_id: NonEmpty
    reason: Literal["source_gap"]
    dependency_ref: NonEmpty
    source_locators: list[NonEmpty]
    source_sha256: Digest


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
    fixture_parameters: list[FixtureParameter] | None = None
    review_evidence_sha256: Digest | None = None
    compile_inputs_digest: Digest | None = None


class SourceObligationCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: Digest
    clause_id: NonEmpty
    locator: NonEmpty


class SourceObligationAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action_id: NonEmpty
    operation_id: NonEmpty
    effect: Literal["READ", "CASE_ACTION"]


class SourceObligationField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: NonEmpty
    value_type: Literal["boolean", "integer", "number", "string", "date", "datetime", "json"]


class SourceObligationReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    review_id: NonEmpty
    role: NonEmpty


class SourceObligation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["studio.case-source-obligation.v1"]
    case_id: NonEmpty
    check_id: NonEmpty
    sources: list[SourceObligationCitation]
    actions: list[SourceObligationAction]
    expected_fields: list[SourceObligationField]
    review: SourceObligationReview | None = None
    receipt_sha256: Digest


class PrivateSourceAuthority(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: Digest
    locator: NonEmpty
    translation_entry_sha256: Digest


class GozenInputs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    row_type: NonEmpty
    project: dict
    facts: dict
    available: dict[str, bool]
    deferred: dict[str, bool] | None = None
    policy_facts: dict | None = None
    missing_policy_facts: list[NonEmpty] | None = None
    query_replays: dict[str, dict] | None = None
    narrative_rubrics: dict[str, dict] | None = None
    metric_events: dict | None = None
    route_recoveries: dict[NonEmpty, Matcher] | None = None
    scoped_record_query_receipts: dict[NonEmpty, ScopedRecordQueryReceipt] | None = None
    review_native_observations: dict[NonEmpty, dict[NonEmpty, Digest]] | None = None
    withheld_control: dict | None = None
    rename_projection: dict | None = None
    source_obligations: dict[NonEmpty, SourceObligation] | None = None
    private_source_authorities: dict[NonEmpty, PrivateSourceAuthority] | None = None
    h02_acceptance_exclusion: H02Exclusion | None = None


class CaseCompileInputs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["studio.case-compile-inputs.v1"]
    bundle_sha256: Digest
    case_id: NonEmpty
    case_truth_sha256: Digest
    compile_inputs: GozenInputs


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
    source_gaps: list[SourceGap] | None = None
    source_observation_gaps: list[SourceObservationGap] | None = None


def load(release_digest, *, bundle_digest, dataset, expected_manifest_sha256=None, fixture=False):
    if not release_digest:
        raise GymError(
            "ADMISSION_REFUSED",
            "The exact Studio release and private case manifest must be supplied",
        )
    raw, digest = integrations.studio_case_manifest(release_digest)
    return verify(
        raw,
        digest,
        release_digest=release_digest,
        bundle_digest=bundle_digest,
        dataset=dataset,
        expected_manifest_sha256=expected_manifest_sha256,
        fixture=fixture,
    ), digest


def verify(
    raw, digest, *, release_digest, bundle_digest, dataset, expected_manifest_sha256, fixture=False
):
    """Validate the raw canonical manifest without changing its serialized representation."""
    try:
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
    if not fixture:
        require(
            not any(case.fixture_parameters for case in doc.cases),
            "ADMISSION_REFUSED",
            "Fixture-synthetic authority parameters can run only through dry_run",
        )
    if not fixture:
        require(
            not doc.source_gaps and not doc.source_observation_gaps,
            "ADMISSION_REFUSED",
            "The Studio release has unresolved policy source gaps",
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
    return doc


def actor_case(c, dataset, case_id, digest):
    """Load the released E-022 dataset-case by exact identity, body digest and subject row."""
    from anvil.rlgym.runs import content

    envelope = content.fetch(
        c,
        "studio",
        "dataset_case",
        {"id": f"{dataset.alias}.{case_id}", "version": dataset.version, "sha256": digest},
        fetched_by="v3-release-admission",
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
    from anvil.rlgym.v3.grade import source_deferral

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
        require(
            not any(
                row.get("status") == "deferred" and source_deferral(row.get("reason"))
                for row in private.get("expected", ())
            ),
            "ADMISSION_REFUSED",
            "A release case is deferred because it has an unresolved source or fact gap",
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


def compiled_case_inputs(manifest):
    """Read release-pinned compiler facts into the private grader process only."""
    from anvil.rlgym.plugins.contract import jcs_sha256

    rows = {}
    for case in manifest.cases:
        digest = case.compile_inputs_digest
        if not digest:
            continue
        document = integrations.studio_release_case_artifact("case-truth", digest)
        try:
            parsed = CaseCompileInputs.model_validate(document)
        except ValidationError:
            raise GymError(
                "VALIDATION_FAILED", "Malformed protected release compile inputs"
            ) from None
        require(
            jcs_sha256(document) == digest
            and parsed.bundle_sha256 == manifest.bundle_sha256
            and parsed.case_id == case.case_id
            and parsed.case_truth_sha256 == case.truth_digest
            and parsed.compile_inputs.row_type == case.application_type,
            "HASH_MISMATCH",
            "Protected compile inputs do not match the exact release case",
        )
        for check_id, obligation in (
            document["compile_inputs"].get("source_obligations") or {}
        ).items():
            require(
                obligation["case_id"] == case.case_id
                and obligation["check_id"] == check_id
                and jcs_sha256(
                    {key: value for key, value in obligation.items() if key != "receipt_sha256"}
                )
                == obligation["receipt_sha256"],
                "HASH_MISMATCH",
                "A protected source obligation does not match its case or receipt pin",
            )
        rows[case.case_id] = {"sha256": digest, "document": document}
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


def fixture_provenance(manifest, truth_by_case):
    """Account for release-declared fixture authority and verified truth deferrals by family."""
    declared = {cid for gap in manifest.source_gaps or () for cid in gap.check_ids}
    source_gap_cases, missing_fact_cases = set(), set()
    missing_facts, observed_source_gaps = set(), set()
    for case_id, truth in truth_by_case.items():
        for line in truth["expected"]:
            if line.get("status") != "deferred":
                continue
            reason = line.get("reason", "")
            if reason == "source_gap":
                require(
                    line["check_id"] in declared and not line["applies"] and line["value"] is None,
                    "VALIDATION_FAILED",
                    "A source-gap case must have an explicit release dependency and excluded truth",
                )
                observed_source_gaps.add(line["check_id"])
                source_gap_cases.add(case_id)
            elif isinstance(reason, str) and reason.startswith("missing_fact:"):
                missing_facts.add(reason.removeprefix("missing_fact:"))
                missing_fact_cases.add(case_id)
    require(
        observed_source_gaps == declared,
        "VALIDATION_FAILED",
        "Declared release source gaps do not match deferred case truth",
    )
    fixture_parameters = [
        parameter.field for case in manifest.cases for parameter in case.fixture_parameters or ()
    ]
    return {
        "source_gap_count": len(manifest.source_gaps or ()),
        "source_gap_case_count": len(source_gap_cases),
        **(
            {"source_observation_gap_count": len(manifest.source_observation_gaps)}
            if manifest.source_observation_gaps
            else {}
        ),
        "missing_fact_count": len(missing_facts),
        "missing_fact_case_count": len(missing_fact_cases),
        "fixture_parameter_count": len(set(fixture_parameters)),
        "fixture_parameter_instances": len(fixture_parameters),
    }
