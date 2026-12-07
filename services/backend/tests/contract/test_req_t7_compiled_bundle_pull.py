"""Verify immutable Studio compile documents over the existing local integration."""

import httpx
import pytest

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import compiled_bundle


@pytest.fixture
def documents():
    digest = "a" * 64
    bundle = {
        "template": {"key": "fixture", "version": 2, "sha256": digest},
        "compiler_version": 1,
        "gozen_graphs": [],
        "pddl_domain": {"sha256": digest, "ref": "fixture-domain"},
        "evaluator_configs": [],
        "path_configs": [],
        "reference_plans": [],
        "readable_tables_ref": "fixture-tables",
        "release_gate_results": [],
    }
    bundle_digest = jcs_sha256(bundle)
    protocol = {
        "schema_id": "rlgym.enterprise-metrics.v1",
        "scope": "full",
        "environment_version": "fixture@1",
        "authoring_coverage_sha256": digest,
        "studio_evidence_sha256": bundle_digest,
        "cases": [{"task_id": "fixture-task", "revision": 1, "case_id": "fixture-case"}],
    }
    bundle["metric_protocol_ref"] = {"sha256": jcs_sha256(protocol)}
    return bundle_digest, bundle, protocol


@pytest.fixture
def studio(monkeypatch, documents):
    digest, bundle, protocol = documents
    requests = []
    monkeypatch.setenv("RLGYM_STUDIO_URL", "http://127.0.0.1:8000")
    monkeypatch.setenv("RLGYM_ANVIL_KEY", "synthetic-compile-reader")

    def serve(request):
        requests.append(request.url.path)
        assert request.method == "GET"
        assert request.url.host == "127.0.0.1"
        assert request.headers["authorization"] == "Bearer synthetic-compile-reader"
        if request.url.path == f"/api/v1/compiled-bundles/{digest}":
            return httpx.Response(200, json=bundle)
        if (
            request.url.path
            == f"/api/v1/metric-protocols/{bundle['metric_protocol_ref']['sha256']}"
        ):
            return httpx.Response(200, json=protocol)
        return httpx.Response(404)

    client = httpx.Client
    monkeypatch.setattr(
        integrations.httpx,
        "Client",
        lambda **kwargs: client(transport=httpx.MockTransport(serve), **kwargs),
    )
    return requests


def test_req_i2_req_t7_pull_verifies_bundle_projection_and_independent_protocol(documents, studio):
    digest, bundle, protocol = documents
    assert compiled_bundle.bundle_sha256(bundle) == digest
    assert compiled_bundle.pull(digest) == (bundle, protocol)
    assert studio == [
        f"/api/v1/compiled-bundles/{digest}",
        f"/api/v1/metric-protocols/{jcs_sha256(protocol)}",
    ]


@pytest.mark.parametrize(
    ("change", "code", "reads"),
    [
        ("bad_bundle_shape", "VALIDATION_FAILED", 1),
        ("changed_bundle", "HASH_MISMATCH", 1),
        ("changed_protocol", "HASH_MISMATCH", 2),
        ("different_bundle", "HASH_MISMATCH", 2),
    ],
)
def test_req_i2_req_t7_rejects_tampered_compile_documents(documents, studio, change, code, reads):
    digest, bundle, protocol = documents
    if change == "bad_bundle_shape":
        del bundle["pddl_domain"]
    elif change == "changed_bundle":
        bundle["compiler_version"] = 2
    elif change == "changed_protocol":
        protocol["environment_version"] = "fixture@2"
    else:
        protocol["studio_evidence_sha256"] = "b" * 64
        bundle["metric_protocol_ref"]["sha256"] = jcs_sha256(protocol)
    with pytest.raises(GymError) as rejected:
        compiled_bundle.pull(digest)
    assert rejected.value.code == code
    assert len(studio) == reads
