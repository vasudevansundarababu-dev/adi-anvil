"""V4 readiness on the production Gym worker and registry mirror, with local stand-ins."""

import os
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.rlgym import common, routes
from anvil.rlgym.catalog import environment_probe, environment_readiness, registry
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import openenv

IMAGE = "sha256:" + "b" * 64
REGISTRY = "http://127.0.0.1:19991"
CHECKS = ["health", "probe_loaded", "write_state", "reset", "state_cleared", "pending_cleared"]


def published(version_id, *, write=False):
    spec = {
        "schema_version": registry.PROBE_SPEC,
        "deployment": {"image_digest": IMAGE},
        "input": {"record_type": "subject"},
        "schema": {
            "collections": [
                {
                    "name": "subject",
                    "primary_key": ["id"],
                    "fields": [{"name": "id", "type": "string"}, {"name": "on", "type": "date"}],
                }
            ]
        },
        "operations": [
            {
                "operation_id": "write",
                "effect": "write",
                "input_schema": {
                    "type": "object",
                    "required": ["id", "when"],
                    "properties": {
                        "id": {"type": "string"},
                        "when": {"type": "string", "format": "date"},
                    },
                },
            }
        ]
        if write
        else [],
    }
    return {
        "version": {
            "id": version_id,
            "schema_version": registry.PROBE_SPEC,
            "version": 1,
            "contract_id": f"fixture-{version_id}",
            "image_digest": IMAGE,
            "spec_sha256": jcs_sha256(spec),
            "runtime_profile": "fixture",
            "tools": len(spec["operations"]),
            "schema": spec["schema"],
            "operations": [],
            "image_recipe": {
                "kind": "studio-openenv",
                "image_ref": "fixture:immutable",
                "image_digest": IMAGE,
                "port": 8080,
            },
        },
        "spec": spec,
    }


class Bridge:
    """HTTP bridge stand-in with deterministic write and reset effects."""

    def __init__(self, probe, *, wrong_echo=False):
        self.probe = probe
        self.generation = 0
        self.writes = 0
        self.wrong_echo = wrong_echo
        self.deadline = float("inf")

    def call(self, method, path, body=None, timeout=None):
        if path == "/reset":
            assert body["content"] == self.probe["block"]
            self.generation += 1
            self.writes = 0
            echo = {f"{name}_sha256": digest for name, digest in self.probe["sent"].items()}
            if self.wrong_echo:
                echo["case_sha256"] = "a" * 64
            return {"status": 200, "body": {"observation": {"ready": True}, "content": echo}}
        if path == "/step":
            assert body["action"] == self.probe["write"]
            self.writes += 1
            return {"status": 200, "body": {"observation": {"state": "completed"}}}
        assert path in ("/readyz", "/healthz")
        return {"status": 200, "body": {"ready": True}}

    def ok(self, method, path):
        assert path == "/state"
        return {
            "state_sha256": str(self.writes),
            "reset_generation": self.generation,
            "writes": self.writes,
            "pending": 0,
        }


@pytest.mark.parametrize("write", [True, False])
def test_req_g01_probe_independent_identity_and_the_six_checks(write):
    entry = published(str(uuid4()), write=write)
    version = entry["version"]
    probe = environment_probe.make(entry["spec"], version)
    second = environment_probe.make(entry["spec"], version)
    assert probe["sha256"] != second["sha256"]
    assert (
        probe["sent"]["environment_spec"]
        == second["sent"]["environment_spec"]
        == version["spec_sha256"]
    )
    assert probe["sent"]["case"] != second["sent"]["case"]
    assert probe["sha256"] != probe["sent"]["case"]
    if write:
        assert probe["write"]["arguments"]["when"] == "2026-06-10"
    recipe = openenv.recipe(version, content_at_reset=True)
    updated = []
    checks, failure = openenv._probe_checks(Bridge(probe), version, recipe, probe, updated.append)
    assert failure is None and [check["name"] for check in checks] == CHECKS
    assert [len(item) for item in updated] == [1, 2, 3, 4, 5, 6]
    expected = "pass" if write else "not applicable"
    assert checks[2]["result"] == checks[4]["result"] == expected
    assert probe["block"]["case"]["id"] not in str(checks)
    checks, failure = openenv._probe_checks(
        Bridge(probe, wrong_echo=True), version, recipe, probe, lambda _: None
    )
    assert failure == "environment_defect" and checks[-1]["name"] == "probe_loaded"


def test_req_g01_admission_still_refuses_missing_or_different_image(monkeypatch):
    entry = published(str(uuid4()))
    version = entry["version"]
    probe = environment_probe.make(entry["spec"], version)
    monkeypatch.setattr(openenv, "local_image_id", lambda _: "sha256:" + "a" * 64)
    monkeypatch.setattr(
        openenv, "start_container", lambda *_: pytest.fail("An unverified image was started")
    )
    checks, reason = openenv.qualify(version, probe=probe)
    assert reason == "environment_defect" and checks[0]["name"] == "identity"
    monkeypatch.setattr(openenv, "local_image_id", lambda _: None)
    assert openenv.qualify(version, probe=probe)[1] == "infrastructure"


@pytest.mark.parametrize("local_write", [True, False])
def test_req_g01_bank_probe_uses_case_owned_write_routes(local_write):
    entry = published(str(uuid4()), write=True)
    spec, version = entry["spec"], entry["version"]
    spec["deployment"]["engine_id"] = "adi-bank-environment"
    operation = spec["operations"][0]
    spec["schema"]["collections"].append(
        {
            "name": "tenant_record",
            "primary_key": ["other_id"],
            "fields": [{"name": "other_id", "type": "string"}],
        }
    )
    spec["operations"] = [
        {**operation, "operation_id": "external-write", "collections": []},
        {**operation, "operation_id": "authorized-write", "collections": ["tenant_record"]},
    ]
    if local_write:
        spec["operations"].append(
            {**operation, "operation_id": "case-write", "collections": ["subject"]}
        )
    version["spec_sha256"] = jcs_sha256(spec)
    probe = environment_probe.make(spec, version)
    recipe = openenv.recipe(version, content_at_reset=True)
    checks, failure = openenv._probe_checks(Bridge(probe), version, recipe, probe, lambda _: None)
    assert failure is None
    assert [check["name"] for check in checks] == CHECKS
    if local_write:
        assert probe["write"]["operation_id"] == "case-write"
        assert all(check["result"] == "pass" for check in checks)

        class NoOpWrite(Bridge):
            def call(self, method, path, body=None, timeout=None):
                response = super().call(method, path, body, timeout)
                if path == "/step":
                    self.writes = 0
                return response

        checks, failure = openenv._probe_checks(
            NoOpWrite(probe), version, recipe, probe, lambda _: None
        )
        assert failure == "environment_defect"
        assert checks[-1] == {"name": "write_state", "result": "fail"}
    else:
        assert probe["write"] is None
        assert checks[2]["result"] == "not applicable"
        assert "isolated bank" in checks[2]["evidence"]["reason"]
        assert all(check["result"] == "pass" for check in checks[3:])


@pytest.mark.parametrize(
    ("version_number", "reported_number", "expected_failure"),
    [(3, 3, None), (1, None, None), (3, 1, "environment_defect"), (3, None, "environment_defect")],
)
def test_req_g01_qualification_uses_only_the_registered_catalog_pin(
    monkeypatch, version_number, reported_number, expected_failure
):
    entry = published(str(uuid4()))
    version = entry["version"]
    pin = {
        "id": "fixture-engine",
        "catalog_id": "fixture-model@1",
        "catalog_version": version_number,
    }
    version["image_recipe"]["environment_service"] = pin
    probe = environment_probe.make(entry["spec"], version)

    class CatalogBridge(Bridge):
        def call(self, method, path, body=None, timeout=None):
            response = super().call(method, path, body, timeout)
            if path == "/readyz" and reported_number is not None:
                response["body"]["environment_service"] = {
                    **pin,
                    "catalog_version": reported_number,
                }
            return response

        def close(self):
            pass

    def docker(args, *, timeout):
        assert timeout == 60
        assert args[-1] == IMAGE
        assert args[args.index("--network") + 1] == "none"
        assert "--mount" not in args
        assert [args[i + 1] for i, value in enumerate(args) if value == "-e"][1:] == [
            "BANK_PROBE_CATALOG_ID=fixture-model@1",
            f"BANK_PROBE_CATALOG_VERSION={version_number}",
        ]
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(openenv, "local_image_id", lambda _: IMAGE)
    monkeypatch.setattr(openenv.images, "_run", docker)
    monkeypatch.setattr(openenv.images, "stop_instance", lambda _: None)
    monkeypatch.setattr(openenv, "Bridge", lambda *_: CatalogBridge(probe))
    checks, failure = openenv.qualify(version, probe=probe, progress=lambda _: None)
    assert failure == expected_failure
    assert [check["name"] for check in checks] == (["identity"] if expected_failure else CHECKS)


@pytest.fixture
def scratch(monkeypatch):
    dsn = os.environ.get("I9_GYM_SCRATCH_URL")
    if not dsn:
        pytest.skip("Requires the isolated I9 PostgreSQL fixture")
    target = urlsplit(dsn)
    assert target.hostname == "127.0.0.1" and target.port not in (5432, 5442, 5542, 55441, 55442)
    assert target.path.startswith("/i9_scratch_") and not target.query
    monkeypatch.setenv("RLGYM_STUDIO_URL", REGISTRY)

    def connect():
        connection = psycopg.connect(dsn, row_factory=dict_row)
        connection.execute("SET ROLE anvil_app")
        return connection

    monkeypatch.setattr(common, "_connect", connect)
    return dsn


def test_req_g01_job_blocks_missing_tools_and_resumes_through_mirror_and_receipt(
    scratch, monkeypatch
):
    ws, release_id, version_id = (str(uuid4()) for _ in range(3))
    project = f"prj_{uuid4().hex}"
    slug = f"scratch-{uuid4().hex[:8]}"
    entry = published(version_id)
    actor = common.Actor(str(uuid4()), "person", "Fixture Admin", "admin")
    with psycopg.connect(scratch, row_factory=dict_row) as c:
        c.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Scratch project','dev')",
            (ws, slug),
        )
        c.execute(
            """INSERT INTO projects.projects
               (workspace_id,project_id,name,template_id,template_version,spec_sha256,forge_template_id,
                forge_version,mode,config,state)
               VALUES (%s,%s,'Scratch project','fixture',1,%s,'fixture',1,'single_agent',%s,'blocked')""",
            (
                ws,
                project,
                "a" * 64,
                Jsonb({"v4_arrival": {"template": {"release_id": release_id}}}),
            ),
        )

    coverage = False
    image = False
    qualified_event = False
    newer, newer_id = False, str(uuid4())

    def event(seq, state):
        return {
            "id": str(uuid4()),
            "type": f"version.{state}",
            "subject": version_id,
            "data": {"seq": seq, "version": entry["version"]},
        }

    registered = event(1, "registered")
    qualified = event(2, "qualified")

    def read(path, params=None, base=None):
        if path.endswith("/fit-status"):
            assert path == f"/v4/publications/{release_id}/fit-status"
            return {
                "fitted": [
                    {
                        "covered": False,
                        "frozen": False,
                        "tool_requests": [{"tool": "fixture.reader", "field": "value"}],
                    }
                ],
                "later_covered": [{"id": version_id, "key": "fixture", "version": 1}]
                + ([{"id": newer_id, "key": "fixture", "version": 2}] if newer else [])
                if coverage
                else [],
            }
        if path.endswith("/compile-request"):
            assert (
                path == f"/v4/environment-versions/{version_id}/compile-request"
                and base == REGISTRY
            )
            return {
                "compile": {
                    "state": "succeeded" if image else "running",
                    "stage": "Image published" if image else "Building image",
                },
                **({"published": entry} if image else {}),
            }
        assert path == "/events"
        return {
            "events": [
                item
                for item in ([registered, qualified] if qualified_event else [registered])
                if item["data"]["seq"] > params["after_seq"]
            ]
        }

    monkeypatch.setattr(environment_readiness, "registry_get", read)
    monkeypatch.setattr(registry, "registry_get", read)

    @contextmanager
    def scope(_request, slug):
        with common.system_scope(ws) as c:
            yield common.Ctx(c, {"id": ws, "slug": slug}, actor)

    def on_call(version, *, probe, progress):
        assert version["image_digest"] == IMAGE
        return openenv._probe_checks(
            Bridge(probe),
            version,
            openenv.recipe(version, content_at_reset=True),
            probe,
            progress,
        )

    monkeypatch.setattr(routes, "scope", scope)
    monkeypatch.setattr(openenv, "qualify", on_call)
    app = FastAPI()
    app.include_router(routes.routes())

    @app.exception_handler(common.GymError)
    async def error_handler(_request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse({"message": exc.message}, status_code=exc.status)

    client = TestClient(app)
    path = f"/api/v1/workspaces/{slug}/catalog/environment-readiness"
    post = f"{path}/{project}/{version_id}"
    headers = {"Idempotency-Key": str(uuid4())}
    actor.profile = "rl_engineer"
    assert client.get(path).status_code == 403
    assert client.post(post, headers=headers).status_code == 403
    actor.profile = "admin"
    assert (
        client.get(path).json()["data"]["items"][0]["blocked"] == "Tool requested: fixture.reader"
    )
    assert client.post(post, headers=headers).status_code == 422
    coverage = True
    assert client.post(post).status_code == 428
    created = client.post(post, headers=headers).json()["data"]
    assert client.post(post, headers=headers).json()["data"] == created
    assert client.post(post, headers=headers, json={"changed": True}).status_code == 409
    environment_readiness.tick()
    running = client.get(path).json()["data"]["items"][0]["job"]
    assert running["state"] == "running" and running["progress"]["stage"] == "Building image"
    assert running["actor_name"] == actor.name
    image = True
    environment_readiness.tick()
    registering = client.get(path).json()["data"]["items"][0]["job"]
    assert registering["progress"]["stage"] == "Registering"
    with common.system_scope(ws) as c:
        receipt = c.execute(
            "SELECT * FROM catalog.qualification_receipts WHERE subject_id=%s",
            (version_id,),
        ).fetchone()
        assert receipt["requested_by"] == actor.id and len(receipt["probe_sha256"]) == 64
        assert "probe-" not in str(receipt)
        assert (
            c.execute("SELECT count(*) n FROM infra.outbox WHERE key=%s", (version_id,)).fetchone()[
                "n"
            ]
            == 1
        )
    qualified_event = True
    registry.resync()
    environment_readiness.tick()
    ready = client.get(path).json()["data"]["items"][0]
    assert (
        ready["job"]["state"] == "succeeded" and ready["job"]["progress"]["stage"] == "Registered"
    )
    assert ready["ready"][0]["id"] == version_id
    # D-102: with one ready, the same version is refused, and only a newer fitted version can be made ready, by the
    # same person step; the ready one stays ready.
    assert ready["makeable"] == []
    assert client.post(post, headers={"Idempotency-Key": str(uuid4())}).status_code == 409
    newer = True
    listed = client.get(path).json()["data"]["items"][0]
    assert listed["makeable"] == [newer_id] and [row["id"] for row in listed["ready"]] == [version_id]
    second = client.post(f"{path}/{project}/{newer_id}", headers={"Idempotency-Key": str(uuid4())})
    assert second.status_code < 300, second.text
    after = client.get(path).json()["data"]["items"][0]
    assert after["job"]["version_id"] == newer_id and after["job"]["state"] == "queued"
    assert [row["id"] for row in after["ready"]] == [version_id]


def test_req_g01_mirror_keeps_data_free_and_legacy_identity_constraints(scratch):
    version_id = str(uuid4())
    v4 = published(version_id)["version"]
    legacy = {**v4, "id": str(uuid4()), "contract_id": "legacy-fixture"}
    legacy.pop("schema_version")
    with common.system_scope() as c:
        assert registry._upsert_version(c, v4, 1, "registered", REGISTRY) == []
        assert registry._upsert_version(
            c, {**v4, "image_digest": "sha256:" + "c" * 64}, 2, "registered", REGISTRY
        ) == ["image_digest"]
        assert registry._upsert_version(c, {**v4, "seed_ref": None}, 2, "registered", REGISTRY)
        with pytest.raises(psycopg.errors.NotNullViolation), c.transaction():
            registry._upsert_version(c, {**legacy, "image_digest": None}, 2, "registered", REGISTRY)
        with pytest.raises(psycopg.errors.CheckViolation), c.transaction():
            registry._upsert_version(c, legacy, 2, "registered", REGISTRY)
        with pytest.raises(psycopg.errors.RaiseException), c.transaction():
            c.execute(
                "UPDATE catalog.environment_versions SET image_digest='different' WHERE id=%s",
                (version_id,),
            )
        with pytest.raises(psycopg.errors.RaiseException), c.transaction():
            c.execute(
                "UPDATE catalog.environment_versions SET schema_version=NULL WHERE id=%s",
                (version_id,),
            )
        current = c.execute(
            "SELECT * FROM catalog.environment_versions WHERE id=%s", (version_id,)
        ).fetchone()
        assert current["seed_ref"] is current["seed_sha256"] is current["seed_family"] is None


def test_req_g01_d77_eight_projects_list_two_signed_environments(scratch, monkeypatch):
    import time

    from anvil.rlgym.plugins.contract import jcs

    workspace, *releases = [str(uuid4()) for _ in range(9)]
    slug = "scratch-" + uuid4().hex[:8]
    actor = common.Actor(str(uuid4()), "person", "Fixture Admin", "admin")
    entries = [published(str(uuid4())) for _ in range(2)]
    labels = ["alpha-fixture", "beta-fixture"]
    monkeypatch.setenv("RLGYM_REGISTRY_WEBHOOK_SECRET", "fixture-secret")

    def unexpected(*_args, **_kwargs):
        pytest.fail("The received records should satisfy the readiness screen without a pull")

    monkeypatch.setattr(environment_readiness, "registry_get", unexpected)

    @contextmanager
    def scope(_request, _slug):
        with common.system_scope(workspace) as c:
            yield common.Ctx(c, {"id": workspace, "slug": slug}, actor)

    monkeypatch.setattr(routes, "scope", scope)
    app = FastAPI()
    app.include_router(routes.routes())

    @app.exception_handler(common.GymError)
    async def on_error(_request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse({"message": exc.message}, status_code=exc.status)

    client = TestClient(app)

    def send(event, *, valid=True):
        raw = jcs(event).encode()
        timestamp = str(int(time.time()))
        return client.post(
            "/api/v1/registry-events",
            content=raw,
            headers={
                "Idempotency-Key": f"registry:{event['id']}",
                "X-ADI-Timestamp": timestamp,
                "X-ADI-Signature": common.sign("fixture-secret", timestamp, raw)
                if valid
                else "wrong",
            },
        )

    # Use a separate registry cursor so other scratch cases can also exercise sequence one.
    monkeypatch.setenv("RLGYM_STUDIO_URL", "http://127.0.0.1:19992")
    with psycopg.connect(scratch) as c:
        c.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Fixture','dev')",
            (workspace, slug),
        )
        for number, release in enumerate(releases):
            c.execute(
                """INSERT INTO projects.projects
                   (workspace_id,project_id,name,template_id,template_version,spec_sha256,forge_template_id,
                    forge_version,mode,config,state)
                   VALUES (%s,%s,%s,'fixture',1,%s,'fixture',1,'single_agent',%s,'blocked')""",
                (
                    workspace,
                    f"prj_{uuid4().hex}",
                    f"Fixture project {number + 1}",
                    "a" * 64,
                    Jsonb({"v4_arrival": {"template": {"release_id": release}}}),
                ),
            )
    for seq, entry in enumerate(entries, 1):
        event = {
            "id": str(uuid4()),
            "type": "version.registered",
            "source": "studio",
            "subject": entry["version"]["id"],
            "data": {"seq": seq, **entry},
        }
        assert send(event, valid=False).status_code >= 400
        assert send(event).json()["data"]["status"] == "applied"
        assert send(event).json()["data"]["status"] == "duplicate"

    for number, release in enumerate(releases):
        handoff = {"schema_version": "adi.utility.release-handoff.v1", "release": {"id": release}}
        handoff["digest"] = jcs_sha256(handoff)
        publication = {
            "handoff": handoff,
            "receipt": {
                "schema_version": "adi.utility.publish-receipt.v1",
                "release": {"id": release, "digest": handoff["digest"]},
            },
        }
        entry = entries[number // 4]
        fit = {
            "release_digest": handoff["digest"],
            "later_covered": [],
            "fitted": [
                {
                    "environment": {
                        "id": entry["version"]["id"],
                        "key": labels[number // 4],
                        "version": 1,
                    },
                    "covered": True,
                    "frozen": True,
                    "tool_requests": [],
                }
            ],
        }
        for kind, document in [("publication", publication), ("fit_status", fit)]:
            snapshot = {
                "id": str(uuid4()),
                "source": "studio",
                "subject": release,
                kind: {"seq": 1, "document": document, "sha256": jcs_sha256(document)},
            }
            assert send(snapshot).json()["data"]["sha256"] == jcs_sha256(document)
            assert send(snapshot).status_code == 202
            tampered = {**snapshot, kind: {**snapshot[kind], "sha256": "0" * 64}}
            assert send(tampered).status_code >= 400

    screen = client.get(f"/api/v1/workspaces/{slug}/catalog/environment-readiness").json()["data"][
        "items"
    ]
    assert len(screen) == 8
    for idx, row in enumerate(screen):
        assert row["job"] is None and row["ready"] == []
        assert [(choice["key"], choice["registry_received"]) for choice in row["choices"]] == [
            (labels[idx // 4], True)
        ]
