from types import SimpleNamespace

import httpx
import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.v3 import case_manifest


@pytest.fixture
def release_document():
    dataset = {"alias": "verified-dataset", "version": 2, "sha256": "d" * 64}
    problem = {"initial_facts": ["available-status"], "goal_routes": ["complete"]}
    cases = [
        {
            "case_id": case,
            "coverage_row_id": "row",
            "seed_id": "seed-" + case,
            "split": "eval",
            "variant": "original",
            "application_type": "case-type",
            "reset_digest": "b" * 64,
            "planning_problem_digest": jcs_sha256(problem),
            "truth_digest": "c" * 64,
        }
        for case in ("C2", "C1")
    ]
    manifest = {
        "schema_version": "adi.case-manifest.v1",
        "release_sha256": "e" * 64,
        "bundle_sha256": "f" * 64,
        "canonical_model": {"ref": "aml@2", "sha256": "1" * 64, "status": "approved"},
        "dataset": dataset,
        "coverage_verification_sha256": "a" * 64,
        "coverage_approval_id": "approval",
        "cases": cases,
    }
    return manifest, problem


def test_req_i7_a62_case_manifest_and_private_plans_are_verified_with_grader_only(
    monkeypatch, release_document
):
    document, problem = release_document
    release = document["release_sha256"]
    requested = []
    real_client = httpx.Client
    monkeypatch.setenv("RLGYM_STUDIO_GRADER_KEY", "fictional-grader")
    monkeypatch.setenv("RLGYM_ANVIL_KEY", "fictional-actor")

    def studio(request):
        assert request.headers["authorization"] == "Bearer fictional-grader"
        requested.append(request.url.path)
        body = document if request.url.path.endswith("/case-manifest") else problem
        return httpx.Response(
            200, content=jcs(body).encode(), headers={"X-ADI-Content-SHA256": jcs_sha256(body)}
        )

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(studio), **kwargs),
    )
    manifest, digest = case_manifest.load(
        release, bundle_digest=document["bundle_sha256"], dataset=document["dataset"]
    )
    assert digest == jcs_sha256(document)
    assert [row.case_id for row in manifest.cases] == ["C2", "C1"]
    assert requested == [f"/api/v1/releases/{release}/case-manifest"]
    problem_digest = jcs_sha256(problem)
    scoped = [case for case in manifest.cases if case.case_id == "C2"]
    single = manifest.model_copy(update={"cases": scoped})
    truth = SimpleNamespace(
        by_hash=lambda _: {"coverage_row_id": "row", "seed_id": "seed-C2", "split": "eval"}
    )
    assert case_manifest.planning_cases(
        single, {"domains": {"case-type": {"actions": {}}}}, truth
    ) == {"C2": problem}
    assert requested[-1] == f"/api/v1/planning-problems/{problem_digest}"
    monkeypatch.setenv("RLGYM_STUDIO_GRADER_KEY", "fictional-actor")
    with pytest.raises(GymError, match="distinct Studio grader"):
        case_manifest.load(
            release, bundle_digest=document["bundle_sha256"], dataset=document["dataset"]
        )


def test_req_e5_a62_manifest_refuses_changed_release_proposed_model_and_train_case(
    monkeypatch, release_document
):
    document, _ = release_document
    release = document["release_sha256"]
    monkeypatch.setattr(
        case_manifest.integrations,
        "studio_case_manifest",
        lambda _: (document, jcs_sha256(document)),
    )
    with pytest.raises(GymError, match="does not match the release"):
        case_manifest.load(
            "2" * 64, bundle_digest=document["bundle_sha256"], dataset=document["dataset"]
        )
    document["canonical_model"]["status"] = "proposed"
    with pytest.raises(GymError, match="proposed Studio"):
        case_manifest.load(
            release, bundle_digest=document["bundle_sha256"], dataset=document["dataset"]
        )
    document["canonical_model"]["status"] = "approved"
    document["cases"][0]["split"] = "train"
    with pytest.raises(GymError, match="eval or held-out"):
        case_manifest.load(
            release, bundle_digest=document["bundle_sha256"], dataset=document["dataset"]
        )


def test_req_i7_a63_counts_approved_origins_and_marks_unavailable(release_document):
    document, _ = release_document
    document["cases"][0].update(origin="sourced", synthetic_fields=["signed.date"])
    document["cases"].append({**document["cases"][1], "case_id": "C3", "origin": "generated"})
    manifest = case_manifest.CaseManifest.model_validate(document)
    assert case_manifest.provenance_counts(manifest) == {
        "sourced": 1,
        "generated": 1,
        "unavailable": 1,
        "with_synthetic_fields": 1,
    }


def test_req_e5_a59_proposed_model_requires_dedicated_fixture_on_dry_run(
    monkeypatch, release_document
):
    document, _ = release_document
    document["canonical_model"]["status"] = "proposed"
    monkeypatch.setattr(
        case_manifest.integrations,
        "studio_case_manifest",
        lambda _: (document, jcs_sha256(document)),
    )
    release = document["release_sha256"]
    bundle = document["bundle_sha256"]
    with pytest.raises(GymError, match="fixture administrator approval"):
        case_manifest.load(release, bundle_digest=bundle, dataset=None, fixture=True)
    document["approval"] = {
        "approver_kind": "fixture",
        "role": "fixture_admin",
        "actor_id": "seeded",
    }
    release_manifest, _ = case_manifest.load(
        release, bundle_digest=bundle, dataset=None, fixture=True
    )
    assert release_manifest.canonical_model.status == "proposed"
    with pytest.raises(GymError, match="proposed Studio"):
        case_manifest.load(release, bundle_digest=bundle, dataset=document["dataset"])


def test_req_e5_a67_normal_admission_refuses_fixture_parameters_without_other_markers(
    monkeypatch, release_document
):
    document, _ = release_document
    fixture = {
        "field": "authority.product_rules",
        "origin": "fixture_synthetic",
        "approver_kind": "fixture",
        "source_locator": "SOP clause 7",
        "source_sha256": "2" * 64,
        "recipe_sha256": "3" * 64,
    }
    document["cases"][0]["fixture_parameters"] = [fixture]
    monkeypatch.setattr(
        case_manifest.integrations,
        "studio_case_manifest",
        lambda _: (document, jcs_sha256(document)),
    )
    with pytest.raises(
        GymError, match="Fixture-synthetic authority parameters can run only through dry_run"
    ):
        case_manifest.load(
            document["release_sha256"],
            bundle_digest=document["bundle_sha256"],
            dataset=document["dataset"],
        )
    document["cases"][1]["fixture_parameters"] = [fixture]
    document["source_gaps"] = [
        {
            "clause_id": "funding",
            "reason": "source_gap",
            "dependency_ref": "PILOT-DEPENDENCIES.md#funding",
            "check_ids": ["funding-check"],
        }
    ]
    manifest = case_manifest.CaseManifest.model_validate(document)
    deferred = {
        "check_id": "funding-check",
        "status": "deferred",
        "reason": "source_gap",
        "applies": False,
        "value": None,
    }
    truth = {"C2": {"expected": [deferred]}, "C1": {"expected": []}}
    assert case_manifest.fixture_provenance(manifest, truth) == {
        "source_gap_count": 1,
        "source_gap_case_count": 1,
        "missing_fact_count": 0,
        "missing_fact_case_count": 0,
        "fixture_parameter_count": 1,
        "fixture_parameter_instances": 2,
    }
    deferred["applies"] = True
    with pytest.raises(GymError, match="explicit release dependency and excluded truth"):
        case_manifest.fixture_provenance(manifest, truth)


def test_req_i7_a69_review_mount_pull_uses_only_grader_and_exact_canonical_release_scope(
    monkeypatch,
):
    from anvil.rlgym import integrations

    release = "a" * 64
    payload = {"schema_version": "adi.fixture-review-inputs.v1", "cases": {}, "documents": {}}
    real_client = httpx.Client
    read = []

    def studio(request):
        read.append(request.url.path)
        assert request.headers["authorization"] == "Bearer isolated-grader-test"
        assert request.method == "GET"
        return httpx.Response(
            200,
            content=jcs(payload).encode(),
            headers={"X-ADI-Content-SHA256": jcs_sha256(payload)},
        )

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(studio), **kwargs),
    )
    monkeypatch.setenv("RLGYM_ANVIL_KEY", "isolated-actor-test")
    monkeypatch.setenv("RLGYM_STUDIO_GRADER_KEY", "isolated-grader-test")
    assert integrations.studio_fixture_review(release) == (payload, jcs_sha256(payload))
    assert read == [f"/api/v1/releases/{release}/fixture-review"]
    monkeypatch.setenv("RLGYM_STUDIO_GRADER_KEY", "isolated-actor-test")
    with pytest.raises(GymError, match="distinct Studio grader credential"):
        integrations.studio_fixture_review(release)
    assert len(read) == 1


def test_req_e5_a68_observation_gap_is_reported_separately_and_blocks_normal_release(
    monkeypatch, release_document
):
    document, _ = release_document
    document["cases"][0]["review_evidence_sha256"] = "7" * 64
    document["source_observation_gaps"] = [
        {
            "check_id": "pattern",
            "id": "rapid_movement_classification",
            "reason": "source_gap",
            "dependency_ref": "A68 RAPID-MOVEMENT",
            "source_locators": ["INV-01 step 2"],
            "source_sha256": "8" * 64,
        }
    ]
    manifest = case_manifest.CaseManifest.model_validate(document)
    assert manifest.cases[0].review_evidence_sha256 == "7" * 64
    proof = case_manifest.fixture_provenance(manifest, {"C2": {"expected": []}})
    assert proof["source_gap_count"] == 0 and proof["source_observation_gap_count"] == 1
    monkeypatch.setattr(
        case_manifest.integrations,
        "studio_case_manifest",
        lambda _: (document, jcs_sha256(document)),
    )
    with pytest.raises(GymError, match="unresolved policy source gaps"):
        case_manifest.load(
            document["release_sha256"],
            bundle_digest=document["bundle_sha256"],
            dataset=document["dataset"],
        )
