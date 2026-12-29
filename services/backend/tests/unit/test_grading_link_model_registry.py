import json
import time
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from anvil.rlgym.catalog import grading_link_models
from anvil.rlgym.common import GymError, sign
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.routes import routes


def test_signed_studio_release_is_verified_and_replayed_without_registry_resync(monkeypatch):
    models, events = {}, {}

    class Connection:
        def execute(self, query, params):
            self.row = None
            if "INSERT INTO catalog.grading_link_models" in query:
                models.setdefault(params[:2], params[4])
            elif "SELECT sha256 FROM catalog.grading_link_models" in query:
                self.row = {"sha256": models[params]}
            elif "INSERT INTO catalog.grading_link_model_events" in query:
                events.setdefault(params[:2], params[2])
            elif "SELECT ref FROM catalog.grading_link_model_events" in query:
                self.row = {"ref": events[params]}
            else:
                pytest.fail(f"Unexpected registry query: {query}")
            return self

        def fetchone(self):
            return self.row

    @contextmanager
    def scope():
        yield Connection()

    key = "invented-webhook-test-secret"
    monkeypatch.setenv("RLGYM_REGISTRY_WEBHOOK_SECRET", key)
    monkeypatch.setattr(grading_link_models, "system_scope", scope)
    monkeypatch.setattr(grading_link_models.registry, "registry_id", lambda: "http://studio.invalid")
    app = FastAPI()
    app.include_router(routes())

    @app.exception_handler(GymError)
    async def failure(_request: Request, error: GymError):
        return JSONResponse({"code": error.code}, status_code=400)

    client = TestClient(app)
    event_id = str(uuid4())
    model = {"model_id": "fixture", "version": 2, "entities": []}
    digest = jcs_sha256(model)
    event = {
        "id": event_id, "source": "studio", "subject": "fixture@2",
        "canonical_model": {"ref": "fixture@2", "sha256": digest, "model": model},
    }

    def send(secret):
        raw = json.dumps(event).encode()
        now = str(int(time.time()))
        return client.post("/api/v1/registry-events", content=raw, headers={
            "X-ADI-Timestamp": now, "X-ADI-Signature": sign(secret, now, raw),
            "Idempotency-Key": f"registry:{event_id}",
        })

    assert send("wrong").json()["code"] == "SIGNATURE_INVALID"
    assert not models
    assert send(key).status_code == 202
    assert send(key).json()["data"] == {"sha256": digest}
    assert len(events) == len(models) == 1
    model["description"] = "changed"
    assert send(key).json()["code"] == "HASH_MISMATCH"
    event["canonical_model"]["sha256"] = jcs_sha256(model)
    assert send(key).json()["code"] == "CONFLICT"


def test_registry_pull_is_only_for_the_exact_locally_known_digest(monkeypatch):
    model = {"model_id": "fixture", "version": 2, "entities": []}
    digest = jcs_sha256(model)
    row = {"ref": "fixture@2", "sha256": digest, "model": model}
    lookups = []

    class Connection:
        def execute(self, query, params):
            assert "ORDER BY version DESC" in query
            assert params == ("http://studio.invalid", "fixture", 1)
            return self

        def fetchone(self):
            return row

    def registry_get(path, params, base):
        lookups.append((path, params, base))
        return {"ref": "fixture@2", "sha256": digest, "model": model}

    monkeypatch.setattr(grading_link_models.registry, "registry_id", lambda: "http://studio.invalid")
    monkeypatch.setattr(grading_link_models, "registry_get", registry_get)
    bank = {"model_ref": "fixture@1"}
    assert grading_link_models.for_bank(Connection(), bank).pin == {"ref": "fixture@2", "sha256": digest}
    assert not lookups
    row["model"] = {**model, "description": "unreadable local copy"}
    assert grading_link_models.for_bank(Connection(), bank).model == model
    assert lookups == [("/v4/canonical-models/fixture@2", {"sha256": digest}, "http://studio.invalid")]
