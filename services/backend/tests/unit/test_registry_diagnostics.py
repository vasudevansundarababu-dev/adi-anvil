from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from anvil.rlgym import integrations
from anvil.rlgym.catalog import datasets, environment_readiness
from anvil.rlgym.common import GymError


def test_data_studio_reports_the_missing_snapshot(monkeypatch):
    release = str(uuid4())
    client = httpx.Client

    def respond(request):
        assert request.url.path == f"/api/v1/registry/v4/publications/{release}/cases"
        assert request.url.params["include_withdrawn"] == "true"
        return httpx.Response(
            503,
            json={
                "code": "PLATFORM_UNAVAILABLE",
                "message": "No bank snapshot is recorded for this revision.",
            },
        )

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw)
    )
    with pytest.raises(GymError, match="HTTP 503. No bank snapshot is recorded") as error:
        datasets.release_catalog(release, ["fixture-kind"], include_withdrawn=True)
    assert error.value.code == "REGISTRY_UNAVAILABLE"
    assert error.value.details == {"studio_status": 503, "studio_code": "PLATFORM_UNAVAILABLE"}


@pytest.mark.parametrize("method", ["read", "write"])
@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout])
def test_transport_error_reports_operation_and_cause(monkeypatch, method, failure):
    client = httpx.Client

    def fail(request):
        raise failure("private transport context", request=request)

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(fail), **kw)
    )
    with pytest.raises(GymError, match=f"registry {method} .*{failure.__name__}") as error:
        if method == "read":
            integrations.registry_get("/fixture")
        else:
            integrations.registry_post("/fixture", {})
    assert error.value.details == {"cause": failure.__name__}
    assert "private transport context" not in error.value.message


def test_authoring_readiness_accepts_uuid_path_parameters(monkeypatch):
    authoring_id, release_id = uuid4(), uuid4()
    monkeypatch.setattr(environment_readiness.registry, "mirrored_record", lambda *a, **kw: None)

    def fit(path):
        assert path == f"/v4/publications/{release_id}/fit-status"
        return {"fitted": [], "later_covered": []}

    class Connection:
        def execute(self, sql, args):
            if "eval_readiness_jobs" in sql:
                assert args == ("fixture-workspace", f"prj_{authoring_id.hex}", str(release_id))
                return SimpleNamespace(fetchone=lambda: None)
            return SimpleNamespace(fetchall=lambda: [])

    monkeypatch.setattr(environment_readiness, "registry_get", fit)
    ctx = SimpleNamespace(c=Connection(), ws="fixture-workspace")
    assert environment_readiness.authoring_status(ctx, authoring_id, release_id) == {
        "environments": [],
        "eval_work": None,
    }
