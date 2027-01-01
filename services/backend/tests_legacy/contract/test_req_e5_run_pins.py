from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from anvil.config import ROOT
from anvil.rlgym.catalog.evaluators import execution_capabilities
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.runs import openenv
from anvil.rlgym.v3 import environment_actions, episode_records, plan_gate, plan_validate, run_pins
from anvil.rlgym.v3.case_manifest import CaseManifest
from anvil.rlgym.v3.run_pins import check_conformance, preload_truth, resolve_reviewer_truth


def test_req_e5_additive_truth_schema_keeps_exact_studio_bytes():
    schema = ROOT / "contracts/studio-v3-supplements/case-truth.v1.1.schema.json"
    assert sha256(schema.read_bytes()).hexdigest() == (
        "d53c5a5475625198777a7b34b7fb507a39481b432f46ea78d60a3965d9964c7e"
    )


def test_new_binding_fingerprints_the_loaded_harness_with_an_older_runtime_root(
    tmp_path, monkeypatch
):
    source = tmp_path / "services/backend/src/anvil/rlgym/v3"
    source.mkdir(parents=True)
    parts = (plan_gate, plan_validate, environment_actions)
    for item in parts:
        (source / Path(item.__file__).name).write_bytes(b"retired source")
    monkeypatch.setattr(run_pins, "ROOT", tmp_path)
    monkeypatch.setattr(run_pins, "_validate", lambda *_: None)
    monkeypatch.setattr(run_pins, "check_conformance", lambda *_args, **_kwargs: "conformance")
    monkeypatch.setattr(run_pins, "preload_truth", lambda *_args, **_kwargs: None)
    digest = "a" * 64
    dataset = {"alias": "data", "version": 1, "sha256": digest}
    bindings = run_pins.qualify_bindings(
        {
            "project_id": "project",
            "template": {"key": "example", "version": 1, "bundle_sha256": digest},
            "values": {"revision": 1, "sha256": digest},
            "dataset": dataset,
            "policy": {"sha256": digest},
        },
        {
            "id": "environment@1",
            "state": "qualified",
            "image_digest": f"sha256:{digest}",
            "seed_sha256": digest,
        },
        dataset,
        {"criterion": 1},
        [{"system_id": "example", "version": 1}],
        1,
        case_pins={"case": digest},
        held_out_set_sha256=digest,
        evaluator_registry_sha256=digest,
    )
    expected = sha256(b"".join(Path(item.__file__).read_bytes() for item in parts)).hexdigest()
    assert bindings.for_episode("example", 1, 1)["harness_version"] == expected


def test_historical_binding_keeps_its_frozen_harness_version(pins):
    binding = {**pins[0], "harness_version": sha256(b"retired source").hexdigest()}
    frozen_digest = jcs_sha256(binding)
    assert episode_records.binding_valid(binding)
    assert jcs_sha256(binding) == frozen_digest


@pytest.fixture
def pins(monkeypatch):
    digest = "0" * 64
    binding = {
        "template": {"key": "fixture", "version": 1, "bundle_sha256": digest},
        "project": {"id": "fixture-project", "values_revision": 3, "values_sha256": digest},
        "environment": {
            "version": "fixture@1",
            "image_digest": f"sha256:{digest}",
            "seed_snapshot_sha256": digest,
        },
        "dataset": {"alias": "fixture-set", "version": 1, "sha256": digest},
        "evaluator_versions": {"state": 1},
        "harness_version": 1,
        "model": {"system_id": "scripted-fixture", "version": 1},
        "memory_snapshot": None,
        "held_out_set_sha256": jcs_sha256([]),
        "attempt": 1,
    }
    truth = {
        "case_id": "fixture-case",
        "template": {"key": "fixture", "version": 1},
        "values_revision": 3,
        "split": "eval",
        "seed_id": "fixture-seed",
        "coverage_row_id": "fixture-row",
        "expected": [{"check_id": "record", "value": 17, "applies": True, "status": "applicable"}],
        "decision": "finish",
        "routes": ["finish"],
        "valid_plan": {"steps": ["route:finish"]},
        "planted": [],
    }
    conformance = {
        "template": {"key": "fixture", "version": 1},
        "environment": {"version": "fixture@1"},
        "result": "pass",
        "gaps": [],
    }
    monkeypatch.setenv("RLGYM_ANVIL_KEY", "fixture-registry-reader")
    monkeypatch.setenv("RLGYM_STUDIO_GRADER_KEY", "fixture-grader-reader")
    monkeypatch.setenv("RLGYM_STUDIO_URL", "http://127.0.0.1:8000")
    return binding, truth, conformance


def install_studio(monkeypatch, handler, *, held_out=()):
    client = httpx.Client

    def dispatch(request):
        if request.url.path.startswith("/api/v1/held-out-sets/"):
            assert request.headers["authorization"] == "Bearer fixture-registry-reader"
            assert request.url.path == f"/api/v1/held-out-sets/{jcs_sha256(list(held_out))}"
            return signed(list(held_out))
        return handler(request)

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(dispatch), **kw)
    )


def signed(document):
    return httpx.Response(
        200, json=document, headers={"X-ADI-Content-SHA256": jcs_sha256(document)}
    )


def test_req_e5_truth_preloaded_with_dedicated_role_and_never_refetched_by_grader(
    pins, monkeypatch
):
    binding, truth, _ = pins
    calls = []

    def handler(request):
        assert (
            request.url.raw_path
            == b"/api/v1/registry/versions/fixture%401/cases/fixture-case/truth"
        )
        assert request.headers["authorization"] == "Bearer fixture-grader-reader"
        calls.append(request)
        return signed(truth)

    install_studio(monkeypatch, handler)
    cache = preload_truth(binding, ["fixture-case", "fixture-case"])
    digest = cache.case_digests["fixture-case"]
    cache.by_hash(digest)["expected"][0]["value"] = "candidate mutation"
    assert cache.by_hash(digest) == truth
    assert len(calls) == 1
    with pytest.raises(GymError, match="No qualified truth"):
        cache.by_hash("f" * 64)


def test_req_e5_truth_fails_closed_on_bad_identity_and_wire_digest(pins, monkeypatch):
    binding, truth, _ = pins
    install_studio(monkeypatch, lambda _: httpx.Response(200, json=truth))
    with pytest.raises(GymError, match="failed digest verification"):
        preload_truth(binding, [truth["case_id"]])


def test_req_e5_truth_fails_closed_on_wrong_release_case_or_split(pins, monkeypatch):
    binding, truth, _ = pins
    for body in (
        {**truth, "split": "train"},
        {**truth, "values_revision": 4},
        {**truth, "case_id": "other"},
    ):
        with monkeypatch.context() as patch:
            install_studio(patch, lambda _, body=body: signed(body))
            with pytest.raises(GymError, match="differs from the pinned run inputs"):
                preload_truth(binding, [truth["case_id"]])
    install_studio(monkeypatch, lambda _: signed(truth))
    with pytest.raises(GymError, match="differs from the pinned run inputs"):
        preload_truth(binding, [truth["case_id"]], expected_pins={truth["case_id"]: "d" * 64})


def test_req_e5_truth_actor_key_cannot_be_reused(pins, monkeypatch):
    binding, truth, _ = pins
    monkeypatch.setenv("RLGYM_STUDIO_GRADER_KEY", "fixture-registry-reader")

    def unexpected(_):
        pytest.fail("Truth request used the actor credential")

    install_studio(monkeypatch, unexpected)
    with pytest.raises(GymError, match="distinct Studio grader credential"):
        preload_truth(binding, [truth["case_id"]])


@pytest.fixture
def reviewer_release(pins):
    binding, truth, _ = pins
    release = {
        "schema_version": "adi.case-manifest.v1",
        "release_sha256": "c" * 64,
        "bundle_sha256": binding["template"]["bundle_sha256"],
        "canonical_model": {"ref": "test@2", "sha256": "4" * 64, "status": "approved"},
        "dataset": binding["dataset"],
        "coverage_verification_sha256": "a" * 64,
        "coverage_approval_id": "local-review-contract",
        "cases": [
            {
                **{key: truth[key] for key in ("case_id", "coverage_row_id", "seed_id", "split")},
                "variant": "original",
                "application_type": "reviewed-type",
                "reset_digest": "b" * 64,
                "planning_problem_digest": "f" * 64,
                "truth_digest": jcs_sha256(truth),
            }
        ],
    }
    binding.update(release_sha256=release["release_sha256"], manifest_sha256=jcs_sha256(release))
    cases = {case.case_id: case.model_dump() for case in CaseManifest.model_validate(release).cases}
    return binding, release, cases, truth


def test_req_i5_reviewer_uses_only_case_truth_pinned_by_the_ordinary_release(
    monkeypatch, reviewer_release
):
    binding, release, cases, truth = reviewer_release
    calls = []

    def grader(request):
        assert request.headers["authorization"] == "Bearer fixture-grader-reader"
        calls.append(request.url.path)
        document = release if len(calls) == 1 else truth
        return httpx.Response(
            200,
            content=jcs(document).encode(),
            headers={"X-ADI-Content-SHA256": jcs_sha256(document)},
        )

    install_studio(monkeypatch, grader)
    raw, scoped = resolve_reviewer_truth(binding, cases)
    assert raw == release
    assert scoped.by_hash(jcs_sha256(truth)) == truth
    assert calls == [
        f"/api/v1/releases/{binding['release_sha256']}/case-manifest",
        f"/api/v1/case-truth/{jcs_sha256(truth)}",
    ]
    calls.clear()
    foreign_case = {**cases[truth["case_id"]], "coverage_row_id": "other-tenant"}
    with pytest.raises(GymError, match="differ from the admitted release"):
        resolve_reviewer_truth(binding, {truth["case_id"]: foreign_case})
    assert len(calls) == 1


def test_req_i5_reviewer_refuses_missing_or_mismatched_release_without_legacy_fallback(
    monkeypatch, reviewer_release
):
    binding, release, cases, _ = reviewer_release
    seen = []

    def grader(request):
        seen.append(request.url.path)
        assert request.url.path.endswith("/case-manifest")
        return httpx.Response(
            200,
            content=jcs(release).encode(),
            headers={"X-ADI-Content-SHA256": jcs_sha256(release)},
        )

    install_studio(monkeypatch, grader)
    with pytest.raises(GymError, match="Invalid effective-binding"):
        resolve_reviewer_truth({**binding, "release_sha256": None}, cases)
    assert not seen
    with pytest.raises(GymError, match="does not match the release"):
        resolve_reviewer_truth({**binding, "manifest_sha256": "d" * 64}, cases)
    assert len(seen) == 1
    monkeypatch.setenv("RLGYM_STUDIO_GRADER_KEY", "fixture-registry-reader")
    with pytest.raises(GymError, match="distinct Studio grader"):
        resolve_reviewer_truth(binding, cases)
    assert len(seen) == 1


@pytest.mark.parametrize("acknowledged", [True, False])
def test_req_i5_ordinary_reviewer_mount_is_private_and_acknowledged(
    monkeypatch, tmp_path, acknowledged
):
    private = tmp_path / "inputs.json"
    contents = b'{"grader_only":"fixture sentinel"}'
    private.write_bytes(contents)
    digest = sha256(contents).hexdigest()
    image = "sha256:" + "e" * 64
    env = {
        "image_digest": image,
        "image_recipe": {
            "image_ref": "local-only-fixture",
            "image_digest": image,
            "port": 18100,
            "qualification": {
                "read_operation": "case.read",
                "write_call": {"operation_id": "case.attach_evidence"},
            },
        },
    }
    run = Mock(
        side_effect=[
            SimpleNamespace(returncode=0),
            SimpleNamespace(returncode=0, stdout=(digest + "\n").encode() if acknowledged else b""),
        ]
    )
    stop = Mock()
    monkeypatch.setenv("RLGYM_STUDIO_GRADER_KEY", "fixture-credential-sentinel")
    monkeypatch.setattr(openenv.images, "_run", run)
    monkeypatch.setattr(openenv.images, "stop_instance", stop)
    monkeypatch.setattr(openenv, "Bridge", Mock())
    monkeypatch.setattr(openenv, "wait_ready", lambda *_: {"ready": True})
    if acknowledged:
        assert openenv.start_instance(
            "private", env, image, True, ordinary_review=(private, digest)
        )[1] == {"ready": True}
        stop.assert_not_called()
    else:
        with pytest.raises(GymError, match="did not acknowledge"):
            openenv.start_instance("private", env, image, True, ordinary_review=(private, digest))
        stop.assert_called_once()
    start, confirmation = [call.args[0] for call in run.call_args_list]
    assert start[start.index("--network") + 1] == "none"
    assert "--read-only" in start
    assert f"type=bind,src={private},dst=/run/adi-review/inputs.json,readonly" in start
    assert f"SIMULATOR_REVIEW_INPUTS_SHA256={digest}" in start
    assert all(
        "fixture sentinel" not in argument and "fixture-credential-sentinel" not in argument
        for argument in start
    )
    assert all("SIMULATOR_FIXTURE_REVIEW" not in argument for argument in start)
    assert confirmation[2:] == ["cat", "/tmp/adi-review-inputs.loaded"]


def test_req_i5_ordinary_reviewer_mount_does_not_fall_back_to_fixture(monkeypatch, tmp_path):
    private = tmp_path / "inputs.json"
    private.write_text("mismatched")
    run = Mock()
    monkeypatch.setattr(openenv.images, "_run", run)
    with pytest.raises(GymError, match="requires exact bytes"):
        openenv.start_container("private", "image", ordinary_review=(private, "0" * 64))
    with pytest.raises(GymError, match="cannot share an instance"):
        openenv.start_container(
            "private",
            "image",
            fixture_review=(private, "0" * 64),
            ordinary_review=(private, "0" * 64),
        )
    run.assert_not_called()


def test_req_e5_held_out_membership_is_verified_and_unverifiable_memory_is_refused(
    pins, monkeypatch
):
    binding, truth, _ = pins
    case = truth["case_id"]
    binding["held_out_set_sha256"] = jcs_sha256([case])
    install_studio(monkeypatch, lambda _: signed(truth), held_out=[case])
    with pytest.raises(GymError, match="differs from the pinned run inputs"):
        preload_truth(binding, [case])
    truth["split"] = "held_out"
    assert preload_truth(binding, [case]).held_out == frozenset([case])
    binding["memory_snapshot"] = {"id": "unverified", "sha256": "b" * 64}
    with pytest.raises(GymError, match="unverified memory snapshot"):
        preload_truth(binding, [case])


def test_req_e5_conformance_refuses_a_gap_before_admission(pins, monkeypatch):
    binding, _, document = pins

    def handler(request):
        assert request.url.path == "/api/v1/conformance"
        assert dict(request.url.params) == {
            "template_key": "fixture",
            "template_version": "1",
            "environment_version": "fixture@1",
            "bundle_sha256": binding["template"]["bundle_sha256"],
        }
        assert request.headers["authorization"] == "Bearer fixture-registry-reader"
        response = signed(document)
        response.headers["X-ADI-Bundle-SHA256"] = binding["template"]["bundle_sha256"]
        return response

    install_studio(monkeypatch, handler)
    assert check_conformance(binding) == jcs_sha256(document)
    document.update(
        result="fail", gaps=[{"kind": "field", "id": "record.status", "detail": "missing"}]
    )
    with pytest.raises(GymError, match="reported conformance gaps"):
        check_conformance(binding)


def test_req_e5_conformance_sends_the_immutable_authoring_policy_and_registry_pins(
    pins, monkeypatch
):
    binding, _, document = pins
    project_id = "a01a3f4d-5665-45a6-848f-930a4cc08f59"
    binding["project"]["id"] = project_id
    policy, registry = "a" * 64, execution_capabilities()["registry_sha256"]

    echoed_values_sha = binding["project"]["values_sha256"]

    def handler(request):
        assert dict(request.url.params) == {
            "template_key": "fixture",
            "template_version": "1",
            "environment_version": "fixture@1",
            "bundle_sha256": binding["template"]["bundle_sha256"],
            "project_id": project_id,
            "policy_sha256": policy,
            "project_values_revision": str(binding["project"]["values_revision"]),
            "project_values_sha256": binding["project"]["values_sha256"],
            "evaluator_registry_sha256": registry,
        }
        response = signed(document)
        response.headers["X-ADI-Bundle-SHA256"] = binding["template"]["bundle_sha256"]
        response.headers["X-ADI-Project-Values-SHA256"] = echoed_values_sha
        return response

    install_studio(monkeypatch, handler)
    assert check_conformance(
        binding, policy_sha256=policy, evaluator_registry_sha256=registry
    ) == jcs_sha256(document)
    echoed_values_sha = "1" * 64
    with pytest.raises(GymError, match="did not bind the requested project values"):
        check_conformance(binding, policy_sha256=policy, evaluator_registry_sha256=registry)
    with pytest.raises(GymError, match="requires both"):
        check_conformance(binding, policy_sha256=policy)
    with pytest.raises(GymError, match="registry is not installed"):
        check_conformance(binding, policy_sha256=policy, evaluator_registry_sha256="0" * 64)


def test_req_e5_conformance_requires_response_binding_to_the_exact_studio_bundle(pins, monkeypatch):
    binding, _, document = pins
    install_studio(monkeypatch, lambda request: signed(document))
    with pytest.raises(GymError, match="did not bind the requested bundle"):
        check_conformance(binding)


def test_req_e5_req_i7_mint_independent_effective_documents_for_each_verified_model_attempt(
    pins, monkeypatch
):
    from uuid import UUID

    from anvil.rlgym.v3.run_pins import qualify_bindings

    binding, truth, conformance = pins
    project = str(UUID("a01a3f4d-5665-45a6-848f-930a4cc08f59"))
    authoring = {
        "project_id": project,
        "template": binding["template"],
        "dataset": binding["dataset"],
        "values": {
            "revision": binding["project"]["values_revision"],
            "sha256": binding["project"]["values_sha256"],
        },
        "policy": {"revision": 1, "sha256": "a" * 64},
    }
    environment = {
        "id": binding["environment"]["version"],
        "image_digest": binding["environment"]["image_digest"],
        "seed_sha256": binding["environment"]["seed_snapshot_sha256"],
        "state": "qualified",
    }
    observed = []

    def respond(request):
        observed.append(request.url.path)
        if request.url.path == "/api/v1/conformance":
            assert request.url.params["project_id"] == project
            assert (
                request.url.params["project_values_sha256"] == binding["project"]["values_sha256"]
            )
            response = signed(conformance)
            response.headers["X-ADI-Bundle-SHA256"] = binding["template"]["bundle_sha256"]
            response.headers["X-ADI-Project-Values-SHA256"] = binding["project"]["values_sha256"]
            return response
        return signed(truth)

    install_studio(monkeypatch, respond)
    inputs = qualify_bindings(
        authoring,
        environment,
        binding["dataset"],
        {"state": 1},
        [{"system_id": "mock-a", "version": 1}, {"system_id": "mock-b", "version": 3}],
        2,
        case_pins={truth["case_id"]: jcs_sha256(truth)},
        held_out_set_sha256=binding["held_out_set_sha256"],
        evaluator_registry_sha256=execution_capabilities()["registry_sha256"],
    )
    assert len(inputs.documents) == 4
    assert inputs.for_episode("mock-a", 1, 1)["attempt"] == 1
    assert inputs.for_episode("mock-b", 3, 2)["model"] == {"system_id": "mock-b", "version": 3}
    assert inputs.truth.by_hash(jcs_sha256(truth)) == truth
    assert len(observed) == 2
    with pytest.raises(GymError, match="no qualified model"):
        inputs.for_episode("mock-b", 1, 2)


def test_req_e5_a65_fixture_conformance_requires_exact_approval_and_epoch_echo(pins, monkeypatch):
    binding, _, document = pins
    from anvil.rlgym.v3.run_pins import verified_conformance

    template, version = binding["template"], binding["environment"]["version"]
    approval, epoch = "d" * 64, "2026-01-01"
    headers = {
        "X-ADI-Bundle-SHA256": template["bundle_sha256"],
        "X-ADI-Fixture-Approval-SHA256": approval,
        "X-ADI-Simulation-Epoch": epoch,
    }

    def handler(request):
        assert request.url.params["fixture_approval_sha256"] == approval
        assert "simulation_epoch" not in request.url.params
        response = signed(document)
        response.headers.update(headers)
        return response

    install_studio(monkeypatch, handler)
    query = {"fixture_approval_sha256": approval}
    assert verified_conformance(template, version, query, simulation_epoch=epoch) == jcs_sha256(
        document
    )
    headers["X-ADI-Simulation-Epoch"] = "2026-01-02"
    with pytest.raises(GymError, match="did not bind the fixture policy epoch"):
        verified_conformance(template, version, query, simulation_epoch=epoch)
    headers["X-ADI-Fixture-Approval-SHA256"] = "b" * 64
    with pytest.raises(GymError, match="did not bind the fixture approval"):
        verified_conformance(template, version, query, simulation_epoch=epoch)


def test_req_i5_a161_mount_accepts_exact_v2_only_for_bound_review(monkeypatch, reviewer_release):
    from anvil.rlgym import integrations
    from anvil.rlgym.v3 import governed_worker, run_pins

    binding, release, cases, truth = reviewer_release
    case = truth["case_id"]
    truth["valid_plan"]["steps"] = ["review:review-policy", "route:finish"]
    digest = jcs_sha256(truth)
    scope = SimpleNamespace(case_digests={case: digest}, by_hash=lambda _: truth)
    monkeypatch.setattr(run_pins, "resolve_reviewer_truth", lambda *_: (release, scope))
    release["cases"][0]["truth_digest"] = digest
    sourced = cases[case]
    sourced["truth_digest"] = digest
    companion = {
        "schema_version": "studio.required-review-evidence.v2",
        "case_id": case,
        "case_truth_sha256": digest,
        "review_check_id": "review-policy",
        "required_evidence_refs": [
            {
                "collection": "item",
                "record_id": "item-1",
                "record_sha256": "8" * 64,
                "source_locator": "Step 1",
            }
        ],
        "required_rationale_observations": {"observed-1": "9" * 64},
    }
    reads = []

    def read(resource, supplied):
        reads.append((resource, supplied))
        return companion

    monkeypatch.setattr(integrations, "studio_release_case_artifact", read)
    obligation = {
        "schema_version": "studio.case-source-obligation.v1",
        "case_id": case,
        "check_id": "review-check",
        "sources": [{"sha256": "7" * 64, "clause_id": "SOP-1", "locator": "Review evidence"}],
        "actions": [
            {
                "action_id": "submit-for-review",
                "effect": "CASE_ACTION",
                "operation_id": "case.submit_for_review",
            },
        ],
        "expected_fields": [{"path": "expected.review", "value_type": "string"}],
        "review": {"review_id": "review-policy", "role": "independent"},
    }
    document = {
        "schema_version": "studio.case-compile-inputs.v1",
        "case_id": case,
        "case_truth_sha256": digest,
        "bundle_sha256": binding["template"]["bundle_sha256"],
        "compile_inputs": {
            "row_type": "reviewed-type",
            "project": {},
            "facts": {},
            "available": {},
            "source_obligations": {
                "review-check": {**obligation, "receipt_sha256": jcs_sha256(obligation)}
            },
        },
    }
    source_digest = jcs_sha256(document)
    sourced["compile_inputs_digest"] = source_digest
    inputs = {
        "cases": cases,
        "truth": {case: truth},
        "compile_inputs_by_case": {case: {"document": document, "sha256": source_digest}},
    }
    sourced["review_evidence_sha256"] = jcs_sha256(companion)
    mount, mount_digest = governed_worker.reviewer_mount_document(
        "workspace", binding, inputs, {}, {}, [case], "a" * 64
    )
    import json

    observed = json.loads(mount)
    assert jcs_sha256(observed) == mount_digest
    assert observed["documents"][sourced["review_evidence_sha256"]] == companion
    assert reads == [("case-truth", sourced["review_evidence_sha256"])]

    companion["schema_version"] = "studio.required-review-evidence.v1"
    companion.pop("required_rationale_observations")
    sourced["review_evidence_sha256"] = jcs_sha256(companion)
    with pytest.raises(GymError, match="protected review"):
        governed_worker.reviewer_mount_document(
            "workspace", binding, inputs, {}, {}, [case], "a" * 64
        )
    assert len(reads) == 2
