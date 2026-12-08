"""Verify immutable Studio compile documents over the existing local integration."""

import os
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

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


def test_req_i5_artifacts_require_local_digest_paths(documents, monkeypatch):
    _, bundle, _ = documents
    body = {"domains": {}}
    digest = jcs_sha256(body)
    path = f"/api/v1/compiled-bundle-artifacts/{digest}"
    bundle.update(pddl_domain={"sha256": digest, "ref": path}, readable_tables_ref=path)
    reads = []

    def read(resource, requested):
        reads.append((resource, requested))
        return body

    monkeypatch.setattr(integrations, "studio_compile_get", read)
    assert compiled_bundle.pull_artifacts(bundle) == {digest: body}
    assert reads == [("compiled-bundle-artifacts", digest)]
    body["domains"] = {"wrong": True}
    with pytest.raises(GymError, match="digest mismatch"):
        compiled_bundle.pull_artifacts(bundle)
    bundle["pddl_domain"]["ref"] = "https://untrusted.example/" + digest
    with pytest.raises(GymError, match="Invalid Studio artifact"):
        compiled_bundle.pull_artifacts(bundle)


def test_req_b3_compiled_review_exposes_checks_and_guards_without_grader_data(documents):
    _, bundle, _ = documents
    tables = {
        "authoring_procedure": {"bindings": [{"id": "check", "result_type": "date"}]},
        "fixture_replay": {"cases": [{"truth": "private-answer-sentinel"}]},
        "safety_gates": [
            {
                "id": "gate",
                "text": "Review first",
                "when": "unauthorized",
                "forbids": {"action": "write", "effect": "CASE_ACTION"},
            },
        ],
    }
    ref = jcs_sha256(tables)
    bundle["readable_tables_ref"] = f"/api/v1/compiled-bundle-artifacts/{ref}"
    bundle["evaluator_configs"] = [
        {
            "check_id": "check",
            "kind": "field_match",
            "kind_version": 1,
            "config": {"answer": "private-answer-sentinel"},
        },
    ]
    bundle["path_configs"] = [{"check_id": "check", "part": "order"}]
    digest = compiled_bundle.bundle_sha256(bundle)
    row = {
        "bundle_sha256": digest,
        "envelope": bundle,
        "artifacts": {ref: tables},
        "receipt": {
            "activation_id": "activation",
            "template_id": "template",
            "version": 2,
            "bundle_sha256": digest,
            "template_sha256": bundle["template"]["sha256"],
            "metric_protocol_ref": bundle["metric_protocol_ref"],
            "state": "active",
            "checks": [
                {
                    "ok": True,
                    "path": "coverage",
                    "message": "Verified",
                    "evidence": "private-answer-sentinel",
                }
            ],
        },
    }
    result = compiled_bundle.review_view(row)
    assert result["criteria"] == [
        {
            "check_id": "check",
            "result_type": "date",
            "kind": "field_match",
            "kind_version": 1,
            "path_parts": ["order"],
        }
    ]
    assert result["safety_gates"] == tables["safety_gates"]
    assert "private-answer-sentinel" not in str(result)
    tables["safety_gates"] = []
    with pytest.raises(GymError, match="failed verification"):
        compiled_bundle.review_view(row)


def test_req_i4_v3_activation_is_persisted_and_immutable(documents, monkeypatch):
    """Exercise the native auth, request transaction, migration, replay and scoped readback."""
    from anvil.api import app
    from anvil.rlgym.common import set_scope

    dsn = os.environ.get("ANVIL_M2_TEST_DSN")
    if not dsn:
        pytest.skip("requires a disposable migrated M2 database")
    ws, source_id = uuid4(), str(uuid4())
    slug = f"fixture-{ws.hex}"
    with psycopg.connect(dsn) as db:
        assert db.info.dbname == "gym_m2_fixture"
        db.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'M2','dev')", (ws, slug)
        )
    from psycopg.conninfo import make_conninfo

    monkeypatch.setenv("DATABASE_URL", make_conninfo(dsn, options="-c role=anvil_app"))
    key = uuid4().hex
    monkeypatch.setenv("RLGYM_STUDIO_CLIENT_KEY", key)
    _, bundle, protocol = documents
    artifact = {
        "dry_run": {
            "synthetic_control": True,
            "task": {"id": "fixture-task", "revision": 1},
            "ordinary_cases": [{"case_id": "fixture-case"}],
            "environment_version": "fixture@1",
        }
    }
    artifact_sha = jcs_sha256(artifact)
    ref = f"/api/v1/compiled-bundle-artifacts/{artifact_sha}"
    bundle.update(readable_tables_ref=ref, pddl_domain={"sha256": artifact_sha, "ref": ref})
    bundle_sha = compiled_bundle.bundle_sha256(bundle)
    protocol["studio_evidence_sha256"] = bundle_sha
    bundle["metric_protocol_ref"] = {"sha256": jcs_sha256(protocol)}
    resources = {
        "compiled-bundles": bundle,
        "metric-protocols": protocol,
        "compiled-bundle-artifacts": artifact,
    }
    monkeypatch.setattr(integrations, "studio_compile_get", lambda kind, digest: resources[kind])
    doc = {
        "template_id": "fixture",
        "key": "fixture",
        "version": 2,
        "template_sha256": bundle["template"]["sha256"],
        "template_version_id": source_id,
        "bundle_sha256": bundle_sha,
        "metric_protocol_ref": bundle["metric_protocol_ref"],
    }
    http = TestClient(app)
    path = f"/api/v1/workspaces/{slug}/templates/activations"
    headers = {"Authorization": "Bearer " + key, "Idempotency-Key": "one"}
    assert http.post(path, json=doc).status_code == 401
    res = http.post(path, json=doc, headers=headers)
    assert res.status_code == 201, res.text
    first = res.json()["data"]
    assert first["state"] == "active" and first["created"] is True
    assert first["template_version_id"] == source_id
    assert first["bundle_sha256"] == bundle_sha
    assert first["metric_protocol_ref"] == doc["metric_protocol_ref"]
    readback = http.get(f"/api/v1/workspaces/{slug}/templates/fixture/versions/2", headers=headers)
    assert readback.json()["data"] == {k: v for k, v in first.items() if k != "created"}
    assert http.post(path, json=doc, headers=headers).json()["data"] == first
    headers["Idempotency-Key"] = "two"
    assert http.post(path, json=doc, headers=headers).json()["data"] == {**first, "created": False}
    headers["Idempotency-Key"] = "three"
    assert (
        http.post(
            path, json={**doc, "template_version_id": str(uuid4())}, headers=headers
        ).status_code
        == 409
    )
    headers["Idempotency-Key"] = "legacy"
    assert (
        http.post(path, json={"template_id": "fixture", "version": 2}, headers=headers).status_code
        == 409
    )
    with psycopg.connect(dsn) as db:
        db.execute("SET LOCAL ROLE anvil_app")
        set_scope(db, str(ws))
        assert db.execute(
            "SELECT envelope,protocol,artifacts FROM catalog.compiled_bundles"
        ).fetchall() == [(bundle, protocol, {artifact_sha: artifact})]
        set_scope(db, str(uuid4()))
        assert not db.execute("SELECT receipt FROM catalog.compiled_bundles").fetchall()
    from psycopg.rows import dict_row

    from anvil.rlgym.common import Actor
    from anvil.rlgym.v3.fixture_suite import prepare

    with psycopg.connect(dsn, row_factory=dict_row) as db:
        db.execute("SET LOCAL ROLE anvil_app")
        set_scope(db, str(ws))
        actor = Actor("fixture-harness", "service", "Fixture harness")
        suite = prepare(db, ws, actor, first["activation_id"])
        saved = prepare(db, ws, actor, first["activation_id"])
        assert suite["suite_sha256"] == saved["suite_sha256"]
        stored = db.execute(
            """SELECT p.enterprise_metrics, v.planned_on_env_version, v.state
                  FROM suites.suite_versions v JOIN suites.data_plans p ON p.suite_version_id=v.id
                  WHERE v.id=%s""",
            (suite["id"],),
        ).fetchone()
        assert stored == {
            "enterprise_metrics": protocol,
            "planned_on_env_version": "fixture@1",
            "state": "saved",
        }
