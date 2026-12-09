from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs, jcs_sha256

UUIDS = [f"00000000-0000-4000-a000-00000000000{i}" for i in range(1, 8)]
TARGET, REVIEW, TASK, EVIDENCE, OWNER, ACTOR, SIGNOFF = UUIDS
HASH = "a" * 64
LABEL = "Delegated approval (automation on behalf of Vasudevan, owner grant A-116)"


def proof(scope):
    doc = {
        "actor_kind": "delegated_automation",
        "delegated_by": OWNER,
        "grant_id": "A-116",
        "reason": LABEL,
        "scope": scope,
    }
    return {**doc, "receipt_sha256": jcs_sha256(doc)}


@pytest.fixture
def export():
    statement = {"title": "Case review", "assignment": "Use the approved procedure."}
    dataset = {"alias": "dataset", "version": 1, "sha256": HASH}
    signed = {
        "signoff_id": SIGNOFF,
        "project_id": REVIEW,
        "task_id": TASK,
        "submission_id": EVIDENCE,
        "submission_version": 3,
        "bundle_sha256": HASH,
        "subject_sha256": HASH,
        "authored_sha256": HASH,
        "coverage_rows_sha256": HASH,
        "signer_role": "delegated_automation",
        "actor_id": ACTOR,
        "signed_at": "2026-12-08T02:14:00Z",
        "approval_provenance": proof("authoring.sme.signoff"),
    }
    coverage = {"coverage": ["coverage-1"], "coverage_rows_sha256": HASH}
    receipts = {
        scope: {
            **signed,
            "scope": scope,
            "subject_sha256": jcs_sha256(coverage) if scope == "coverage_attestation" else HASH,
        }
        for scope in ("procedure", "coverage_attestation")
    }
    for doc in receipts.values():
        doc["sha256"] = jcs_sha256(doc)
    reference = {
        "schema_version": "adi.forge.delegated-review-reference.v1",
        "project_id": TARGET,
        "review_project_id": REVIEW,
        "release_sha256": HASH,
        "release_evidence_sha256": HASH,
        "template": {"key": "family", "version": "1", "bundle_sha256": HASH},
        "evidence": {
            "id": EVIDENCE,
            "task_id": TASK,
            "revision": 3,
            "authored_sha256": HASH,
            "coverage_rows_sha256": HASH,
            "coverage_rows": ["coverage-1"],
            "procedure_sha256": receipts["procedure"]["sha256"],
            "coverage_attestation_sha256": receipts["coverage_attestation"]["sha256"],
            "approval_provenance": proof("authoring.sme.signoff"),
        },
        "values": {
            "revision": 2,
            "sha256": HASH,
            "approval_provenance": proof("authoring.project_values.approve"),
        },
        "policy_library": {"revision": 4, "sha256": HASH},
        "dataset": dataset,
        "actor_task": statement,
        "actor_task_sha256": jcs_sha256(statement),
        "case_selector": {"coverage_rows": ["coverage-1"], "dataset": dataset},
    }
    return reference, receipts


def test_req_i5_delegated_reference_matches_target_signatures_and_actor_projection(export):
    from anvil.rlgym.projects import delegated_export

    reference, receipts = export
    parsed = delegated_export.validate(reference, TARGET)
    delegated_export.verify_signoffs(parsed, receipts)
    assert parsed.template.version == 1
    assert parsed.actor_task.model_dump() == reference["actor_task"]
    assert not hasattr(parsed.evidence, "approved_record_id")


@pytest.mark.parametrize(
    "mutation", ["foreign_target", "source_as_target", "altered_actor_task", "coverage"]
)
def test_req_i5_delegated_reference_refuses_scope_or_digest_mismatch(export, mutation):
    from anvil.rlgym.projects import delegated_export

    reference, _ = export
    document = deepcopy(reference)
    target = TARGET
    if mutation == "foreign_target":
        target = ACTOR
    elif mutation == "source_as_target":
        document["review_project_id"] = TARGET
    elif mutation == "altered_actor_task":
        document["actor_task"]["assignment"] = "Unapproved instructions."
    else:
        document["case_selector"]["coverage_rows"] = ["other"]
    with pytest.raises(GymError):
        delegated_export.validate(document, target)


def test_req_i5_delegated_receipt_cannot_acquire_new_project_by_rehashing(export):
    from anvil.rlgym.projects import delegated_export

    reference, receipts = export
    coverage = receipts["coverage_attestation"]
    del coverage["sha256"]
    coverage["project_id"] = TARGET
    coverage["sha256"] = jcs_sha256(coverage)
    reference["evidence"]["coverage_attestation_sha256"] = coverage["sha256"]
    with pytest.raises(GymError, match="exact pre-release evidence"):
        delegated_export.verify_signoffs(delegated_export.validate(reference, TARGET), receipts)


def test_req_i5_delegated_export_verifies_each_issuer_and_leaves_reference_nonhuman(
    export, monkeypatch
):
    from anvil.rlgym import integrations
    from anvil.rlgym.projects import delegated_export

    reference, receipts = export
    reference_digest = jcs_sha256(reference)
    package = {
        "schema_version": delegated_export.EXPORT_KIND,
        "project_id": TARGET,
        "delegated_review_reference_sha256": reference_digest,
        "workspace": "pilot",
    }
    manifest = {
        "schema_version": "adi.case-manifest.v1",
        "release_sha256": HASH,
        "bundle_sha256": HASH,
        "canonical_model": {"ref": "aml@4", "sha256": HASH, "status": "approved"},
        "dataset": reference["dataset"],
        "coverage_verification_sha256": HASH,
        "coverage_approval_id": "coverage",
        "cases": [
            {
                "case_id": "case-1",
                "coverage_row_id": "coverage-1",
                "seed_id": "seed-1",
                "split": "eval",
                "variant": "original",
                "application_type": "family",
                "reset_digest": HASH,
                "planning_problem_digest": HASH,
                "truth_digest": HASH,
            }
        ],
    }
    observed = []
    fail_signoff_header = False

    def peer(request):
        observed.append(request.url.path)
        if request.url.path.endswith(reference_digest):
            return httpx.Response(
                200,
                content=jcs(reference).encode(),
                headers={"X-ADI-Content-SHA256": reference_digest},
            )
        if request.url.path == "/api/v1/integrations/studio/signoffs":
            assert request.url.params["project_id"] == REVIEW
            scope = request.url.params["scope"]
            body = receipts[scope]
            assert request.url.params["sha256"] == body["sha256"]
            return httpx.Response(
                200,
                json=body,
                headers={"X-Signoff-SHA256": HASH if fail_signoff_header else body["sha256"]},
            )
        assert request.url.path == f"/api/v1/releases/{HASH}/case-manifest"
        assert request.headers["Authorization"] == "Bearer dummy-grader"
        return httpx.Response(
            200,
            content=jcs(manifest).encode(),
            headers={"X-ADI-Content-SHA256": jcs_sha256(manifest)},
        )

    standard = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **opts: standard(transport=httpx.MockTransport(peer), **opts)
    )
    monkeypatch.setattr(integrations, "forge_url", lambda: "http://127.0.0.1:18232")
    monkeypatch.setattr(integrations, "studio_url", lambda: "http://127.0.0.1:18230")
    monkeypatch.setenv("RLGYM_STUDIO_GRADER_KEY", "dummy-grader")
    monkeypatch.setenv("RLGYM_ANVIL_KEY", "dummy-gym")
    ctx = SimpleNamespace(workspace={"slug": "pilot"})
    source, task = delegated_export.resolve(ctx, package, UUID(TARGET))
    assert source["project_id"] == TARGET and source["review_project_id"] == REVIEW
    assert source["manifest_sha256"] == jcs_sha256(manifest)
    assert task["actor"] == reference["actor_task"] and set(task["private"]) == {
        "reference_sha256",
        "review_project_id",
        "evidence",
    }
    assert len(observed) == 4
    with pytest.raises(GymError, match="another project or workspace"):
        delegated_export.resolve(ctx, {**package, "workspace": "other"}, UUID(TARGET))
    assert len(observed) == 4
    fail_signoff_header = True
    with pytest.raises(GymError, match="different sign-off digest"):
        delegated_export.resolve(ctx, package, UUID(TARGET))
    assert len(observed) == 6
