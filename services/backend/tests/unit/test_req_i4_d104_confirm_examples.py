"""D-104 uses fixture people and a throwaway migrated PostgreSQL database."""

import os
from contextlib import contextmanager
from uuid import uuid4

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_req_m4_llm_judge_store import scratch as scratch  # noqa: F401

from anvil.api import gym_error
from anvil.rlgym import routes
from anvil.rlgym.catalog import eval_readiness, standard_evaluators
from anvil.rlgym.common import Actor, Ctx, GymError, system_scope
from anvil.rlgym.judge import readiness as judge
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring import basic_registry

pytestmark = pytest.mark.skipif(
    not os.environ.get("M4_GYM_SCRATCH_ADMIN_URL"), reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres"
)


@pytest.fixture
def endpoint(scratch, monkeypatch):  # noqa: F811
    workspaces = {f"d104-{uuid4().hex}": {"id": uuid4()} for _ in range(2)}
    with system_scope() as conn:
        for slug, ws in workspaces.items():
            ws["slug"] = slug
            conn.execute(
                "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'Fixture','dev')",
                (ws["id"], ws["slug"]),
            )
    actor_id = str(uuid4())
    people = {
        "admin": Actor(actor_id, "person", "Fixture RL Admin", "admin"),
        "engineer": Actor(actor_id, "person", "Fixture RL Engineer", "rl_engineer"),
        "service": Actor(actor_id, "service", "Fixture service", "admin"),
    }

    @contextmanager
    def fixture_scope(request, slug, **_):
        ws = workspaces[slug]
        with system_scope(ws["id"]) as conn:
            conn.execute("SET LOCAL ROLE anvil_app")
            yield Ctx(conn, ws, people[request.headers.get("x-fixture-actor", "admin")])

    monkeypatch.setattr(routes, "scope", fixture_scope)
    app = FastAPI()
    app.include_router(routes.routes())
    app.add_exception_handler(GymError, gym_error)
    return TestClient(app), tuple(workspaces.values()), people["admin"]


def _catalog(ws):
    return f"/api/v1/workspaces/{ws['slug']}/catalog/evaluators"


def _confirm(client, ws, digest, key="review", actor="admin"):
    headers = {"x-fixture-actor": actor}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(
        _catalog(ws) + "/confirm-examples", json={"evaluator_sha256": digest}, headers=headers
    )


def test_req_i4_d104_admin_confirms_exact_fingerprint_and_retry_is_idempotent(endpoint):
    client, (ws, other), admin = endpoint
    version = basic_registry.version_registry()[0]
    digest = version["sha256"]
    assert _confirm(client, ws, digest, key=None).status_code == 428
    response = _confirm(client, ws, digest)
    assert response.status_code == 200, response.text
    saved = response.json()["data"]
    assert saved["actor_id"] == admin.id
    assert saved["actor_name"] == admin.name
    assert saved["evaluator_sha256"] == digest
    assert saved["confirmed_at"]
    assert _confirm(client, ws, digest).json()["data"] == saved
    reused = _confirm(client, ws, basic_registry.version_registry()[1]["sha256"])
    assert reused.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert _confirm(client, ws, digest, key="second-review").status_code == 409

    visible = client.get(_catalog(ws)).json()["data"]["standard_evaluators"][0]
    assert visible["confirmation"]["actor_id"] == admin.id
    assert visible["qualification"]["examples_confirmed"]
    assert client.get(_catalog(other)).json()["data"]["standard_evaluators"][0]["confirmation"] is None
    with system_scope(other["id"]) as conn:
        conn.execute("SET LOCAL ROLE anvil_app")
        assert not standard_evaluators.confirmations(conn, ws["id"])
    with pytest.raises(psycopg.errors.RaiseException, match="immutable record"), system_scope(ws["id"]) as conn:
        conn.execute("DELETE FROM catalog.standard_evaluator_confirmations WHERE workspace_id=%s", (ws["id"],))


@pytest.mark.parametrize("actor", ["engineer", "service"])
def test_req_i4_d104_refuses_non_admin_or_service_even_on_retry(endpoint, actor):
    client, (ws, _), _ = endpoint
    digest = basic_registry.version_registry()[0]["sha256"]
    assert _confirm(client, ws, digest, actor=actor).status_code == 403
    assert _confirm(client, ws, digest).status_code == 200
    assert _confirm(client, ws, digest, actor=actor).status_code == 403


def test_req_v4_d104_refuses_when_an_example_returns_the_wrong_result(endpoint, monkeypatch):
    client, (ws, _), _ = endpoint
    real_evaluate = basic_registry.evaluate
    version = basic_registry.version_registry()[0]
    example_input = version["examples"][0]["input"]

    def regression(identifier, inputs):
        result = real_evaluate(identifier, inputs)
        return {**result, "passed": False} if identifier == version["id"] and inputs == example_input else result

    monkeypatch.setattr(basic_registry, "evaluate", regression)
    card = client.get(_catalog(ws)).json()["data"]["standard_evaluators"][0]
    failed = card["qualification"]["checks"][0]
    assert failed["expected_pass"] and not failed["result"]["passed"] and not failed["passed"]
    response = _confirm(client, ws, version["sha256"])
    assert response.status_code == 409
    assert "different result" in response.json()["error"]["message"]
    with system_scope(ws["id"]) as conn:
        assert not standard_evaluators.confirmations(conn, ws["id"])


def test_req_v4_d104_changed_fingerprint_requires_fresh_confirmation(endpoint, monkeypatch):
    client, (ws, _), _ = endpoint
    library = basic_registry.version_registry()
    old = library[0]["sha256"]
    assert _confirm(client, ws, old).status_code == 200
    changed = {key: value for key, value in library[0].items() if key != "sha256"}
    changed["implementation_sha256"] = "f" * 64
    changed["sha256"] = jcs_sha256(changed)
    monkeypatch.setattr(standard_evaluators, "version_registry", lambda: [changed, *library[1:]])
    card = client.get(_catalog(ws)).json()["data"]["standard_evaluators"][0]
    assert card["sha256"] != old and card["confirmation"] is None
    assert not card["qualification"]["examples_confirmed"]
    assert _confirm(client, ws, old, key="stale-review").status_code == 409
    assert _confirm(client, ws, card["sha256"], key="fresh-review").status_code == 200
    with system_scope(ws["id"]) as conn:
        assert set(standard_evaluators.confirmations(conn, ws["id"])) == {old, card["sha256"]}


def test_req_v4_d104_readiness_unblocks_only_after_confirmation(endpoint, monkeypatch):
    client, (ws, other), _ = endpoint
    version = basic_registry.version_registry()[0]
    digest = version["sha256"]
    mapping = [{
        "evaluator_sha256": digest, "evaluator_id": version["id"], "version": version["version"],
        "gap": None, "step": "Measure", "field": "result_kind",
    }]
    job = {
        "workspace_id": ws["id"], "project_id": "fixture", "export_id": "export",
        "eval_set": {"id": "fit", "revision_id": "fixture", "mapping": mapping, "sha256": "fit-sha"},
        "actor_id": "person", "actor_name": "Fixture RL Admin",
    }
    compiled = {"template": {"steps": [], "case_kinds": [], "setup_needs": []}, "rules": {}}
    receipts = []
    monkeypatch.setattr(eval_readiness, "_snapshot", lambda _: (compiled, {}))
    monkeypatch.setattr(judge, "approved_points", lambda *_: {})
    monkeypatch.setattr(judge, "prepare", lambda *_, **__: None)
    monkeypatch.setattr(eval_readiness, "local_val", lambda: ("fixture-val", None))
    monkeypatch.setattr(eval_readiness, "qualify_procedure", lambda *_: [])
    monkeypatch.setattr(eval_readiness.custom_code, "resolve", lambda *_: None)
    monkeypatch.setattr(eval_readiness, "_check_dataset", lambda job, progress, work, *rest: (
        {"receipt": {"cases": [{"proof_sha256": "fixture-proof"}]}}, work
    ))
    monkeypatch.setattr(eval_readiness, "_record", lambda _, __, receipt=None: receipts.append(receipt) if receipt else None)

    assert _confirm(client, other, digest).status_code == 200
    eval_readiness._advance(job)
    assert receipts[-1]["status"] == "Blocked"
    assert receipts[-1]["work"][0]["gap"] == "The evaluator examples need confirmation."
    assert _confirm(client, ws, digest).status_code == 200
    eval_readiness._advance(job)
    assert receipts[-1]["status"] == "Ready" and not receipts[-1]["work"]
    assert receipts[-1]["qualifications"][digest]["examples_confirmed"]
