from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient

from anvil.api import app
from anvil.config import setting
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring import kinds


def test_req_e5_studio_reads_and_verifies_the_exact_evaluator_registry(monkeypatch):
    ws = uuid4()
    slug = f"registry-{ws.hex}"
    with psycopg.connect(setting("MIGRATION_DATABASE_URL")) as c:
        c.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Fixture','dev')",
            (ws, slug),
        )
    studio, authoring = "fixture-studio-" + uuid4().hex, "fixture-authoring-" + uuid4().hex
    monkeypatch.setenv("RLGYM_STUDIO_CLIENT_KEY", studio)
    monkeypatch.setenv("RLGYM_FORGE_CLIENT_KEY", authoring)
    client = TestClient(app)
    path = f"/api/v1/workspaces/{slug}/catalog/execution-capabilities"
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"Authorization": f"Bearer {authoring}"}).status_code == 403
    headers = {"Authorization": f"Bearer {studio}"}
    result = client.get(path, headers=headers)
    assert result.status_code == 200
    registry = result.json()["data"]
    assert registry["registry_version"] == kinds.KINDS_VERSION
    assert registry["evaluator_kinds"] == [
        {"kind": name, "major_version": kinds.KINDS_VERSION} for name in sorted(kinds.KINDS)
    ]
    pinned = registry["registry_sha256"]
    assert pinned == jcs_sha256(
        {key: value for key, value in registry.items() if key != "registry_sha256"}
    )
    assert client.get(path, params={"sha256": pinned}, headers=headers).json()["data"] == registry
    assert client.get(path, params={"sha256": "0" * 64}, headers=headers).status_code == 404
    assert client.get(path, params={"sha256": "not-a-digest"}, headers=headers).status_code == 422
