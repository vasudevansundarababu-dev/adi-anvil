import importlib
import json
from pathlib import Path

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[4]
WIRE = Draft202012Validator(
    json.loads((ROOT / "contracts/studio-v3/schemas/metric-observation.v1.schema.json").read_text())
)


def fixture(operation):
    return {
        "completion_action": {"operation_id": operation, "kind": "recorded"},
        "recoverable_incidents": {operation: "test-incident"},
    }


def metadata(reply):
    data = reply["metric_observation"]
    WIRE.validate(data)
    return {k: v for k, v in data.items() if k != "schema"}


def test_req_e6_stdio_observations_recovery_and_reset(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "services/stubs"))
    source = importlib.import_module("golden_kyc")
    image = importlib.import_module("env_image.golden_kyc_env")
    row = {**source._make_case("individual", 1), "metric_fixture": fixture("recommend")}
    seed = json.loads(source.image_seed([row]))
    session = image.Session({row["case_id"]: seed})
    call = {"op": "call", "tool": "recommend", "args": {}}
    assert metadata(image.handle(session, call)) == {"validation": "invalid"}
    session.reset(row["case_id"])
    withdrawn = image.handle(session, {**call, "args": []})
    assert metadata(withdrawn) == {"validation": "invalid"}
    incident = image.handle(session, call)
    assert not incident["ok"] and session.rows == []
    assert metadata(incident) == {"validation": "valid", "recoverable_incident": "test-incident"}
    successful = image.handle(session, call)
    assert successful["ok"] and len(session.rows) == 1
    assert metadata(successful) == {"validation": "valid", "completion_kind": "recorded"}
    session.reset(row["case_id"])
    assert metadata(image.handle(session, call)) == metadata(incident)


def test_req_e6_studio_http_stub_emits_the_same_wire_schema(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "services/stubs"))
    stub = importlib.import_module("studio_stub")
    monkeypatch.setattr(stub, "S", {"state": {"v": "test"}, "faults": {}})
    monkeypatch.setattr(stub, "ENV", {})
    monkeypatch.setattr(
        stub,
        "VERSIONS",
        {"v": {"_cases": [{"case_id": "fixture", "metric_fixture": fixture("finding.write")}]}},
    )
    client = TestClient(stub.app)
    base = "/stub/env/v"
    endpoint = base + "/tools/finding.write"
    assert client.post(base + "/episodes").status_code == 200

    def write(case_id):
        response = client.post(endpoint, json={"case_id": case_id})
        assert response.status_code == 200
        return metadata(response.json())

    assert write("invalid") == {"validation": "invalid"}
    assert write("fixture") == {"validation": "valid", "recoverable_incident": "test-incident"}
    assert client.get(base + "/state").json()["writable_rows"] == 0
    assert write("fixture") == {"validation": "valid", "completion_kind": "recorded"}
    assert client.get(base + "/state").json()["writable_rows"] == 1
    assert client.post(base + "/reset").status_code == 200
    assert write("fixture") == {"validation": "valid", "recoverable_incident": "test-incident"}
