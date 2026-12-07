from hashlib import sha256

import httpx
import pytest

from anvil.config import ROOT
from anvil.rlgym.catalog.evaluators import execution_capabilities
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.run_pins import check_conformance, preload_truth


def test_req_e5_additive_truth_schema_keeps_exact_studio_bytes():
    schema = ROOT / "contracts/studio-v3-supplements/case-truth.v1.1.schema.json"
    assert sha256(schema.read_bytes()).hexdigest() == (
        "d53c5a5475625198777a7b34b7fb507a39481b432f46ea78d60a3965d9964c7e"
    )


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
