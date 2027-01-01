import json
import os
from contextlib import contextmanager
from copy import deepcopy
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from anvil.rlgym import common, integrations
from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.projects import arrivals, export_v3, export_v4, service
from anvil.rlgym.routes import routes
from anvil.rlgym.suites import service as suites


@pytest.fixture
def export_pair():
    project, template_id, release_id, reviewer, task_id, review_id = [
        str(uuid4()) for _ in range(6)
    ]
    template = {"key": "review_work", "version": 1}
    timestamp = "2026-01-01T10:01:00.000Z"
    handoff = {
        "schema_version": "adi.utility.release-handoff.v1",
        "release": {"id": release_id, "tenant": str(uuid4()), "revision": str(uuid4())},
        "template": template,
        "compiled": {"template": {"template": template}, "rules": {}},
        "fits": [],
        "released": {"by": {"id": reviewer, "name": "Fixture Admin"}, "at": timestamp},
    }
    handoff["digest"] = jcs_sha256(handoff)
    receipt = {
        "schema_version": "adi.utility.publish-receipt.v1",
        "release": {"id": release_id, "digest": handoff["digest"]},
        "authoring": {"template_version_id": template_id},
        "published": handoff["released"],
    }
    submission = {
        "kind": "studio_v4_task",
        "template": template,
        "screenEntries": {},
        "procedure": {},
        "signOff": {"name": "Fixture SME"},
        "signedSheet": {"fileName": "fixture.pdf"},
        "submittedOnBehalf": False,
    }
    entries = {
        "policy": {
            "value": "Fixture policy",
            "by": reviewer,
            "name": "Fixture Admin",
            "at": timestamp,
        }
    }
    return {
        "schema_version": export_v4.SCHEMA,
        "project_id": project,
        "project_name": "Fixture project",
        "workspace": "fixture-workspace",
        "template": {
            **template,
            "template_id": template_id,
            "release_id": release_id,
            "release_digest": handoff["digest"],
        },
        "publication": {"receipt_sha256": jcs_sha256(receipt)},
        "setup": {
            "revision": 1,
            "declaration_sha256": jcs_sha256([]),
            "confirmed": {"by": "Fixture Admin", "at": timestamp, "template_version": 1},
            "entries_sha256": jcs_sha256(entries),
            "entries": entries,
        },
        "tasks": [
            {
                "task_id": task_id,
                "submission_version": 1,
                "submission_sha256": jcs_sha256(submission),
                "submission": submission,
                "approval": {"review_id": review_id, "by": reviewer, "at": timestamp},
            }
        ],
    }, {"handoff": handoff, "receipt": receipt}


def command_for(document):
    return export_v3.PullRequest(
        authoring_project_id=document["project_id"], export_sha256=jcs_sha256(document)
    )


@pytest.mark.parametrize(
    "failure",
    [None, "workspace", "extra", "setup", "submission", "duplicate", "approval", "receipt"],
)
def test_req_a06_v4_arrival_verifies_authoring_and_studio(export_pair, monkeypatch, failure):
    source, publication = export_pair
    document = deepcopy(source)
    ctx = Ctx(
        None, {"slug": document["workspace"]}, Actor(str(uuid4()), "person", "Fixture", "admin")
    )
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _: publication)
    if failure == "workspace":
        document["workspace"] = "somewhere-else"
    elif failure == "extra":
        document["dataset"] = {}
    elif failure == "setup":
        document["setup"]["entries"] = {}
    elif failure == "submission":
        document["tasks"][0]["submission"]["signOff"] = {}
    elif failure == "duplicate":
        document["tasks"] *= 2
    elif failure == "approval":
        document["tasks"][0]["approval"] = None
    elif failure == "receipt":
        publication["receipt"]["authoring"]["template_version_id"] = str(uuid4())
    command = command_for(document)
    project = f"prj_{command.authoring_project_id.hex}"
    if failure:
        with pytest.raises(GymError):
            export_v4.verify(ctx, project, command, document)
    else:
        verified, pinned = export_v4.verify(ctx, project, command, document)
        assert verified.setup.confirmed.by == "Fixture Admin"
        assert pinned == publication
        assert UUID(document["project_id"]) == verified.project_id


def test_req_a06_v4_arrival_saves_one_receipt_and_keeps_approvals_private(export_pair, monkeypatch):
    dsn = os.environ.get("I9_GYM_SCRATCH_URL")
    if not dsn:
        pytest.skip("Requires the I9 isolated PostgreSQL fixture")
    target = urlsplit(dsn)
    assert target.hostname == "127.0.0.1" and target.port not in (5432, 5442, 5542, 55441, 55442)
    assert target.path.startswith("/i9_scratch_") and not target.query
    document, publication = export_pair
    document["workspace"] = f"fixture-{uuid4().hex[:12]}"
    start = command_for(document)
    project = f"prj_{start.authoring_project_id.hex}"
    ws = uuid4()
    actor_id = str(uuid4())
    monkeypatch.setenv("RLGYM_ANVIL_KEY", "fixture-studio")
    monkeypatch.setenv("RLGYM_AUTHORING_ANVIL_KEY", "fixture-authoring")
    monkeypatch.setenv("RLGYM_STUDIO_URL", "http://127.0.0.1:8211")
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:8212")

    def peer(request):
        assert request.method == "GET"
        if request.url.port == 8211:
            assert (
                request.url.path
                == "/api/v1/registry/v4/publications/" + document["template"]["release_id"]
            )
            assert request.headers["Authorization"] == "Bearer fixture-studio"
            return httpx.Response(200, json=publication)
        assert request.url.port == 8212
        digest = jcs_sha256(document)
        assert (
            request.url.path
            == f"/api/v1/integrations/anvil/exports/projects/{document['project_id']}/{digest}"
        )
        assert request.headers["Authorization"] == "Bearer fixture-authoring"
        return httpx.Response(200, content=jcs(document), headers={"X-ADI-Content-SHA256": digest})

    client = httpx.Client
    monkeypatch.setattr(
        integrations.httpx,
        "Client",
        lambda **kwargs: client(transport=httpx.MockTransport(peer), **kwargs),
    )
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        c.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Fixture Workspace','dev')",
            (ws, document["workspace"]),
        )
        c.execute("SET LOCAL ROLE anvil_app")
        c.execute("SELECT set_config('rlgym.workspace', %s, true)", (str(ws),))
        workspace = {"id": ws, "slug": document["workspace"]}
        ctx = Ctx(c, workspace, Actor(actor_id, "person", "Fixture", "admin"))
        first = export_v3.pull(ctx, project, start)
        assert export_v3.pull(ctx, project, start) == first
        assert first["receipt"]["export_sha256"] == start.export_sha256
        assert first["receipt_sha256"] == jcs_sha256(first["receipt"])
        assert (
            c.execute(
                "SELECT count(*) AS n FROM infra.outbox WHERE workspace_id=%s AND topic='forge.v4_export_receipt'",
                (ws,),
            ).fetchone()["n"]
            == 1
        )
        row = service.get_project_row(c, ws, project)
        assert row["name"] == "Fixture project"
        summary = service.project_summary(c, ws, row)
        assert summary["v4_arrival"]["setup_revision"] == 1
        assert "Fixture policy" not in str(summary)
        with pytest.raises(GymError, match="needs the V4 suite checks"):
            suites.create_suite(c, ws, ctx.actor, project, "Fixture legacy suite")
        task_id = document["tasks"][0]["task_id"]
        viewer = Actor(actor_id, "person", "Fixture", "viewer")
        assert service.task_detail(c, ws, viewer, project, task_id)["private"] is None
        engineer = Actor(actor_id, "person", "Fixture", "rl_engineer")
        assert (
            service.task_detail(c, ws, engineer, project, task_id)["private"]
            == document["tasks"][0]
        )
        assert "Fixture SME" not in str(
            c.execute("SELECT content FROM projects.task_payloads").fetchall()
        )

        # A valid and correctly hashed change at the same setup revision is a conflict.
        document["setup"]["entries"]["policy"]["value"] = "Amended policy"
        document["setup"]["entries_sha256"] = jcs_sha256(document["setup"]["entries"])
        with pytest.raises(GymError, match="same revision"):
            export_v3.pull(ctx, project, command_for(document))
        document["setup"]["revision"] += 1
        newer = command_for(document)
        assert (
            export_v3.pull(ctx, project, newer)["receipt"]["export_sha256"] == newer.export_sha256
        )
        assert export_v3.pull(ctx, project, start) == first
        assert (
            c.execute(
                "SELECT count(*) AS n FROM projects.v4_export_snapshots WHERE workspace_id=%s AND project_id=%s",
                (ws, project),
            ).fetchone()["n"]
            == 2
        )
        c.execute("SELECT set_config('rlgym.workspace', %s, true)", (str(uuid4()),))
        assert (
            c.execute("SELECT count(*) AS n FROM projects.v4_export_snapshots").fetchone()["n"] == 0
        )


@pytest.fixture
def d77_routes(monkeypatch):
    dsn = os.environ.get("I9_GYM_SCRATCH_URL")
    if not dsn:
        pytest.skip("Requires the I9 isolated PostgreSQL fixture")
    target = urlsplit(dsn)
    assert target.hostname == "127.0.0.1" and target.port not in (
        5432,
        5442,
        5542,
        55441,
        55442,
        55443,
    )
    assert target.path.startswith("/i9_scratch_") and not target.query
    ws, admin, engineer = uuid4(), uuid4(), uuid4()
    slug = f"fixture-{ws.hex[:12]}"
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        c.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Fixture','dev')",
            (ws, slug),
        )
        for user, profile in [(admin, "admin"), (engineer, "rl_engineer")]:
            c.execute(
                """INSERT INTO admin.users(id,workspace_id,email,name,profile,status)
                   VALUES (%s,%s,%s,'Fixture',%s,'active')""",
                (user, ws, f"{user}@example.test", profile),
            )

    @contextmanager
    def connect():
        with psycopg.connect(dsn, row_factory=dict_row) as c:
            c.execute("SET LOCAL ROLE anvil_app")
            yield c

    monkeypatch.setattr(common, "_connect", connect)
    monkeypatch.setattr(
        common,
        "_session_identity",
        lambda req: {
            "id": engineer if req.headers.get("X-Fixture-Engineer") else admin,
            "name": "Fixture",
        },
    )
    for key, value in {
        "RLGYM_WORKSPACE": slug,
        "RLGYM_FORGE_URL": "http://127.0.0.1:8212",
        "RLGYM_STUDIO_URL": "http://127.0.0.1:8211",
        "RLGYM_ANVIL_KEY": "fixture-studio",
        "RLGYM_FORGE_CLIENT_KEY": "fixture-forge",
        "RLGYM_AUTHORING_ANVIL_KEY": "fixture-authoring",
    }.items():
        monkeypatch.setenv(key, value)
    app = FastAPI()
    app.include_router(routes())

    @app.exception_handler(GymError)
    async def error(_request: Request, exc: GymError):
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status
        )

    with TestClient(app) as client:
        yield client, {"id": ws, "slug": slug}, f"/api/v1/workspaces/{slug}/v4-export-arrivals"


def test_a590_empty_coverage_arrives_and_can_reexport_a_legacy_submission(
    export_pair, d77_routes, monkeypatch
):
    from anvil.rlgym.zen_grading import service as zen

    client, workspace, path = d77_routes
    incoming, publication = export_pair
    incoming["workspace"] = workspace["slug"]
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **_kwargs: publication)
    monkeypatch.setattr(zen, "on_arrival", lambda *args: None)

    def push(document):
        digest = jcs_sha256(document)
        headers = {
            "Authorization": "Bearer fixture-forge",
            "Idempotency-Key": digest,
            "X-ADI-Content-SHA256": digest,
        }
        response = client.post(
            f"{path}/{document['project_id']}/{digest}", content=jcs(document).encode(), headers=headers,
        )
        assert response.status_code in (200, 201, 202), response.text
        arrivals.process(workspace)
        return next(
            item for item in client.get(path).json()["data"]["items"] if item["export_sha256"] == digest
        )

    task = incoming["tasks"][0]
    task["submission"]["authoring"] = {"assignment": {"title": "Review"}}
    task["submission_sha256"] = jcs_sha256(task["submission"])
    incoming["data_requests"] = []
    incoming["exported_at"] = "2026-12-20T09:00:00.000Z"
    assert zen.export_data_requests(incoming) == []
    assert push(incoming)["state"] == "received"

    legacy = deepcopy(incoming)
    legacy["project_id"] = str(uuid4())
    legacy_task = legacy["tasks"][0]
    legacy_task["submission"]["authoring"]["situations"] = [
        {"facts": [{"fact": "channel", "value": "online"}], "cases": 3}
    ]
    legacy_task["submission_sha256"] = jcs_sha256(legacy_task["submission"])
    legacy["data_requests"] = [{
        "schema_version": "adi.forge.coverage-situation.v1", "task_id": task["task_id"], "situation": 1,
        "facts": [{"fact": "channel", "value": "online"}], "cases": 3,
    }]
    assert push(legacy)["state"] == "received"

    updated = deepcopy(incoming)
    updated["project_id"] = legacy["project_id"]
    updated["exported_at"] = "2026-12-20T10:00:00.000Z"
    clean = push(updated)
    assert clean["state"] == "received", clean

    repeated = deepcopy(updated)
    repeated["exported_at"] = "2026-12-20T11:00:00.000Z"
    assert push(repeated)["state"] == "received"
    with common.system_scope(workspace["id"]) as connection:
        pid = f"prj_{UUID(legacy['project_id']).hex}"
        actor = Actor(str(uuid4()), "person", "Fixture", "admin")
        import_row = connection.execute(
            """SELECT export_id, task_id, revision, package_sha256 FROM projects.task_imports
                WHERE workspace_id=%s AND project_id=%s""",
            (workspace["id"], pid),
        ).fetchone()
        assert import_row["export_id"] == jcs_sha256(legacy)
        assert export_v4.approved_submission(connection, workspace["id"], actor, pid, import_row) == legacy_task

    changed = deepcopy(updated)
    changed["exported_at"] = "2026-12-20T12:00:00.000Z"
    changed_task = changed["tasks"][0]
    changed_task["submission"]["authoring"]["assignment"]["title"] = "Changed"
    changed_task["submission_sha256"] = jcs_sha256(changed_task["submission"])
    assert push(changed)["state"] == "refused"


def test_req_a06_d77_push_refusal_retry_and_deduplication(export_pair, d77_routes, monkeypatch):
    client, workspace, path = d77_routes
    document, publication = export_pair
    document["workspace"] = workspace["slug"]
    digest = jcs_sha256(document)
    url = f"{path}/{document['project_id']}/{digest}"
    raw = jcs(document).encode()
    headers = {
        "Authorization": "Bearer fixture-forge",
        "Idempotency-Key": digest,
        "X-ADI-Content-SHA256": digest,
    }
    assert client.post(url, content=raw).status_code == 401
    assert (
        client.post(url, content=raw, headers={**headers, "Idempotency-Key": "other"}).status_code
        == 409
    )
    assert client.post(url, content=raw + b" ", headers=headers).status_code == 422
    assert client.post(url, content=raw, headers=headers).json()["data"]["state"] == "receiving"
    assert client.get(path).json()["data"]["items"][0]["state"] == "receiving"
    assert (
        client.post(url + "/retry", json={}, headers={"Idempotency-Key": "too-early"}).status_code
        == 409
    )
    invalid = deepcopy(publication)
    invalid["receipt"]["authoring"]["template_version_id"] = str(uuid4())
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **_kwargs: invalid)
    arrivals.process(workspace)
    refusal = client.get(path).json()["data"]["items"][0]
    assert refusal["state"] == "refused"
    assert (
        refusal["message"] == "Studio's verified V4 publication does not match the Authoring export"
    )
    assert (
        client.post(url, content=raw, headers=headers).json()["error"]["message"]
        == refusal["message"]
    )
    receipt_url = (
        f"/api/v1/workspaces/{workspace['slug']}/projects/"
        f"prj_{UUID(document['project_id']).hex}/exports/{digest}/receipt"
    )
    repaired = client.get(receipt_url, headers=headers)
    assert repaired.json()["message"] == refusal["message"]
    assert repaired.headers["X-ADI-Content-SHA256"] == jcs_sha256(repaired.json())
    assert (
        client.post(url + "/retry", json={}, headers={"X-Fixture-Engineer": "yes"}).status_code
        == 403
    )
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **_kwargs: publication)
    retry = {"Idempotency-Key": "retry-once"}
    assert client.post(url + "/retry", json={}, headers=retry).status_code == 202
    arrivals.process(workspace)
    assert client.post(url + "/retry", json={}, headers=retry).status_code == 202
    assert (
        client.post(
            url + "/retry", json={}, headers={"Idempotency-Key": "already-done"}
        ).status_code
        == 409
    )
    received = client.post(url, content=raw, headers=headers).json()["data"]
    assert received["state"] == "received"
    assert client.post(url, content=raw, headers=headers).json()["data"] == received
    with common.system_scope(workspace["id"]) as c:
        assert (
            c.execute("SELECT count(*) AS n FROM projects.v4_export_snapshots").fetchone()["n"] == 1
        )
        outbox = c.execute(
            """SELECT * FROM infra.outbox WHERE workspace_id=%s AND topic='forge.v4_export_receipt'
               ORDER BY created_at""",
            (workspace["id"],),
        ).fetchall()
    calls = []
    http = httpx.Client

    def receipt_peer(request):
        assert request.url.path == "/api/v1/integrations/rl-gym/export-receipts"
        assert request.headers["Authorization"] == "Bearer fixture-authoring"
        body = json.loads(request.content)
        receipt = json.loads(body["receipt_bytes"])
        assert request.headers["Idempotency-Key"] == receipt["receipt_id"]
        assert (
            request.headers["X-ADI-Content-SHA256"] == jcs_sha256(receipt) == body["receipt_sha256"]
        )
        assert body["receipt_bytes"] == jcs(receipt)
        calls.append(receipt)
        return httpx.Response(201, json={})

    monkeypatch.setattr(
        integrations.httpx,
        "Client",
        lambda **kwargs: http(transport=httpx.MockTransport(receipt_peer), **kwargs),
    )
    assert len(outbox) == 2
    assert integrations.dispatch_once(topic="forge.v4_export_receipt") >= 2
    assert integrations.dispatch_once(topic="forge.v4_export_receipt") == 0
    receipts = [receipt for receipt in calls if receipt["export_sha256"] == digest]
    assert [row["state"] for row in receipts] == ["refused", "imported"]
    assert receipts[0]["message"] == refusal["message"]
    assert receipts[1] == received["receipt"]


def test_req_a06_d77_catches_eight_missed_exports(export_pair, d77_routes, monkeypatch):
    client, workspace, path = d77_routes
    base, publication = export_pair
    documents = {}
    for number in range(8):
        document = {
            **deepcopy(base),
            "project_id": str(uuid4()),
            "workspace": workspace["slug"],
            "project_name": f"Fixture project {number + 1}",
        }
        documents[jcs_sha256(document)] = document
    listing = [
        {"project_id": doc["project_id"], "export_sha256": digest}
        for digest, doc in documents.items()
    ]
    cursor = str(uuid4())
    reads = []
    http = httpx.Client

    def peer(request):
        if request.url.port == 8211:
            assert request.headers["Authorization"] == "Bearer fixture-studio"
            return httpx.Response(200, json=publication)
        assert request.headers["Authorization"] == "Bearer fixture-authoring"
        if request.url.path.endswith("/exports/v4"):
            assert request.url.params["workspace"] == workspace["slug"]
            page = (
                {"items": listing[4:], "next": None}
                if request.url.params.get("after") == cursor
                else {
                    "items": listing[:4],
                    "next": cursor,
                }
            )
            return httpx.Response(200, json=page)
        digest = request.url.path.rsplit("/", 1)[-1]
        reads.append(digest)
        assert request.url.path.split("/")[-2] == documents[digest]["project_id"]
        return httpx.Response(
            200, content=jcs(documents[digest]), headers={"X-ADI-Content-SHA256": digest}
        )

    monkeypatch.setattr(
        integrations.httpx,
        "Client",
        lambda **kwargs: http(transport=httpx.MockTransport(peer), **kwargs),
    )
    arrivals.discover(workspace)
    assert [item["state"] for item in client.get(path).json()["data"]["items"]] == ["receiving"] * 8
    arrivals.process(workspace)
    arrivals.discover(workspace)
    arrivals.process(workspace)
    assert sorted(reads) == sorted(documents)
    assert [item["state"] for item in client.get(path).json()["data"]["items"]] == ["received"] * 8


def test_req_a06_d77_missing_links_are_explicit(export_pair, d77_routes, monkeypatch):
    client, workspace, path = d77_routes
    document, _ = export_pair
    document["workspace"] = workspace["slug"]
    digest = jcs_sha256(document)
    url = f"{path}/{document['project_id']}/{digest}"
    monkeypatch.delenv("RLGYM_FORGE_CLIENT_KEY")
    result = client.post(url, content=jcs(document))
    assert result.json()["error"]["message"] == "The export intake needs RLGYM_FORGE_CLIENT_KEY."
    monkeypatch.setenv("RLGYM_FORGE_CLIENT_KEY", "fixture-forge")
    monkeypatch.delenv("RLGYM_ANVIL_KEY")
    assert "RLGYM_ANVIL_KEY" in client.get(path).json()["data"]["link_error"]


def test_req_a06_an_older_export_is_replaced_by_a_newer_one_and_not_retried(export_pair, d77_routes, monkeypatch):
    # Owner, 20 Dec 2026: once a newer export of the same project is received, an older one still waiting or
    # refused shows "Replaced by a newer export", with no message and no Retry.
    client, workspace, path = d77_routes
    document, publication = export_pair
    document["workspace"] = workspace["slug"]
    older = deepcopy(document)
    older["project_name"] = "Fixture project (first export)"
    older["exported_at"] = "2026-12-20T08:00:00.000Z"
    newer = deepcopy(document)
    newer["project_name"] = "Fixture project (second export)"
    newer["exported_at"] = "2026-12-20T09:00:00.000Z"

    def push(doc):
        digest = jcs_sha256(doc)
        headers = {"Authorization": "Bearer fixture-forge", "Idempotency-Key": digest,
                   "X-ADI-Content-SHA256": digest}
        assert client.post(f"{path}/{doc['project_id']}/{digest}", content=jcs(doc).encode(),
                           headers=headers).status_code in (200, 201, 202)
        return digest

    first = push(older)
    invalid = deepcopy(publication)
    invalid["receipt"]["authoring"]["template_version_id"] = str(uuid4())
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **_kwargs: invalid)
    arrivals.process(workspace)
    states = {i["export_sha256"]: i for i in client.get(path).json()["data"]["items"]}
    assert states[first]["state"] == "refused"
    second = push(newer)
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **_kwargs: publication)
    arrivals.process(workspace)
    states = {i["export_sha256"]: i for i in client.get(path).json()["data"]["items"]}
    assert states[second]["state"] == "received"
    assert states[first]["state"] == "replaced" and states[first]["message"] is None
    retried = client.post(f"{path}/{older['project_id']}/{first}/retry", json={},
                          headers={"Idempotency-Key": "replaced-retry"})
    assert retried.status_code == 409 and "replaced" in retried.json()["error"]["message"]

    # Newer is what the exports say (Setup revision, then export time), not which one the RL Gym found last: a later
    # export of an earlier Setup revision does not replace one of a later revision.
    later_setup = deepcopy(document)
    later_setup["project_name"] = "Fixture project (Setup revision 2)"
    later_setup["setup"]["revision"] = 2
    later_setup["exported_at"] = "2026-12-20T07:00:00.000Z"
    third = push(later_setup)
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **_kwargs: invalid)
    arrivals.process(workspace)
    states = {i["export_sha256"]: i for i in client.get(path).json()["data"]["items"]}
    assert states[third]["state"] == "refused", "a newer Setup revision is never replaced by an older one"


def _zen_fixture():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "unit" / "zen_grading_fixture.py"
    spec = importlib.util.spec_from_file_location("zen_grading_fixture_a06", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("already_received", [False, True], ids=["fresh", "re-export"])
def test_req_a06_a_full_export_with_its_catalog_map_and_exporter_is_read_on_arrival(
    export_pair, d77_routes, monkeypatch, already_received
):
    """The export as Authoring's builder makes it (adi-praxis#170, v4ExportBody): rule_library with its catalog
    {name, sha256, document} and fact_map {sha256, map}, and exported_by {id, name, role}. It passes the wire format,
    is received, and is read on arrival under the exporter (admit -> pull -> on_arrival), with no Take."""
    from anvil.rlgym.zen_grading import readiness
    from anvil.rlgym.zen_grading import service as zen

    fixture = _zen_fixture()
    if not fixture.zen_available():
        pytest.skip("The offline ZEN verifier image is not built here")
    client, workspace, path = d77_routes
    document, publication = export_pair
    document["workspace"] = workspace["slug"]
    library = fixture.library_v14()
    catalog = fixture.CATALOG
    fmap = deepcopy(fixture.FACT_MAP)
    fmap["catalog"] = {"facts_sha256": jcs_sha256({f["id"]: f for f in catalog["facts"] if f["id"] in fmap["facts"]})}
    document["rule_library"] = {
        "source_project_id": document["project_id"], "revision": 2, "export_id": str(uuid4()),
        "sha256": jcs_sha256(library),
        "library": library,
        "catalog": {"name": "fixture.facts@1", "sha256": jcs_sha256(catalog), "document": catalog},
        "fact_map": {"sha256": jcs_sha256(fmap), "map": fmap},
    }
    document["exported_by"] = {"id": str(uuid4()), "name": "Fixture PM", "role": "PM"}
    document["exported_at"] = "2026-12-20T09:00:00.000Z"
    document["tasks"][0]["steps"] = [
        {"key": "1", "name": "Collect", "rules": [{"rule_id": "R-ID-NUMBER", "version": 1}]},
        {"key": "2", "name": "Decide", "rules": [{"rule_id": "R-FLAG", "version": 1}]}]
    setup = {"steps": {"Collect": {"findingValues": ["Evidence collected"]},
                       "Decide": {"findingValues": ["Review recorded"]}}}
    document["setup_brief"] = {"revision": 1, "content": setup, "content_sha256": jcs_sha256(setup)}
    export_v4.Package.model_validate(document)  # the wire format takes every agreed field
    digest = jcs_sha256(document)
    headers = {"Authorization": "Bearer fixture-forge", "Idempotency-Key": digest, "X-ADI-Content-SHA256": digest}
    url = f"{path}/{document['project_id']}/{digest}"
    content = jcs(document).encode()
    assert client.post(url, content=content, headers=headers).status_code == 202
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **_kwargs: publication)
    monkeypatch.setattr(zen, "_outcome_step", lambda ctx, project: "Decide")
    if already_received:
        blockers = readiness.rule_blockers
        with monkeypatch.context() as old:
            old.setattr(readiness, "rule_blockers", lambda *args, **kwargs: [
                *blockers(*args, **kwargs), {"name": "Decision mapping", "gap": "Save an outcome finding."},
            ])
            arrivals.process(workspace)
    else:
        arrivals.process(workspace)
    states = {i["export_sha256"]: i for i in client.get(path).json()["data"]["items"]}
    assert states[digest]["state"] == "received", states[digest]
    pid = f"prj_{UUID(document['project_id']).hex}"
    if already_received:
        with common.system_scope(workspace["id"]) as c:
            before = zen._state(c, workspace["id"], pid)
            assert "plan" not in before["approvals"]
        first = client.post(url, content=content, headers=headers)
        assert first.status_code == 202, first.text
        second = client.post(url, content=content, headers=headers)
        assert second.status_code == 202 and second.json()["data"] == first.json()["data"]
    with common.system_scope(workspace["id"]) as c:
        intake = c.execute("SELECT * FROM catalog.zen_export_intakes WHERE workspace_id=%s AND project_id=%s",
                           (workspace["id"], pid)).fetchone()
        state = zen._state(c, workspace["id"], pid)
        row = c.execute(
            "SELECT state,state_reason FROM projects.projects WHERE workspace_id=%s AND project_id=%s",
            (workspace["id"], pid),
        ).fetchone()
        event = c.execute("""SELECT actor, actor_kind FROM admin.audit_events
                             WHERE workspace_id=%s AND action='zen_export.take'""", (workspace["id"],)).fetchone()
    result = intake["result"]
    assert intake["actor_name"] == "Fixture PM" and intake["export_sha256"] == digest
    assert result["library"] == "read" and result["catalog"]["from"] == "export"
    assert result["fact_map"]["saved"] and result["sort"]["made"] and result["sort"]["passed"]
    assert all("finding" not in step for step in state["plan"]["plan"]["steps"])
    assert state["approvals"]["plan"]["actor_name"] == "Fixture PM"
    assert row == {"state": "blocked", "state_reason": "Make a data set ready for a run."}
    if already_received:
        assert state["plan"]["id"] == before["plan"]["id"]
    assert state["fact_map"]["actor_name"] == "Fixture PM" and state["library"]["actor_name"] == "Fixture PM"
    assert event["actor"] == document["exported_by"]["id"] and event["actor_kind"] == "person"  # never a service


def test_req_a06_projects_table_tracks_first_open_and_current_failed_exports(
    export_pair, d77_routes, monkeypatch
):
    from anvil.rlgym.zen_grading import service as zen

    # This fixture tests the Projects table and receipt flow. The full export test covers ZEN intake.
    monkeypatch.setattr(zen, "on_arrival", lambda *args: None)
    client, workspace, arrival_path = d77_routes
    projects_path = f"/api/v1/workspaces/{workspace['slug']}/projects"
    table_path = projects_path + "?include_failed_arrivals=true"
    document, publication = export_pair
    document["workspace"] = workspace["slug"]
    document["setup"]["confirmed"] = None
    document["setup_brief"] = {
        "revision": 1,
        "confirmed": {"by": "Fixture Admin", "at": "2026-12-20T07:00:00.000Z"},
        "content": {},
        "content_sha256": jcs_sha256({}),
    }

    def push(name, revision, exported_at):
        doc = deepcopy(document)
        doc["project_name"] = name
        doc["setup_brief"]["revision"] = revision
        doc["exported_at"] = exported_at
        digest = jcs_sha256(doc)
        url = f"{arrival_path}/{doc['project_id']}/{digest}"
        response = client.post(
            url, content=jcs(doc).encode(),
            headers={
                "Authorization": "Bearer fixture-forge",
                "Idempotency-Key": digest,
                "X-ADI-Content-SHA256": digest,
            },
        )
        assert response.status_code == 202
        return digest, url

    invalid = deepcopy(publication)
    invalid["receipt"]["authoring"]["template_version_id"] = str(uuid4())
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **kwargs: invalid)
    older, _ = push("Older export", 1, "2026-12-20T10:00:00.000Z")
    assert client.get(table_path).json()["data"]["failed_arrivals"] == []
    arrivals.process(workspace)
    failures = client.get(table_path + "&state=failed").json()["data"]["failed_arrivals"]
    assert [row["export_sha256"] for row in failures] == [older]
    assert "does not match" in failures[0]["message"]
    assert client.get(table_path + "&q=unrelated").json()["data"]["failed_arrivals"] == []

    current, _ = push("Current project", 2, "2026-12-20T09:00:00.000Z")
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **kwargs: publication)
    arrivals.process(workspace)
    table = client.get(table_path).json()["data"]
    assert table["failed_arrivals"] == []
    assert len(table["items"]) == 1
    project = table["items"][0]
    assert (project["name"], project["last_export"]["export_id"], project["is_new"]) == (
        "Current project", current, True,
    )
    project_path = f"{projects_path}/{project['project_id']}"
    assert client.get(project_path).json()["data"]["is_new"]
    open_url = project_path + "?opened=true"
    assert client.get(open_url, headers={"Authorization": "Bearer fixture-forge"}).status_code == 403
    opened = client.get(open_url, headers={"X-Fixture-Engineer": "yes"}).json()["data"]
    assert not opened["is_new"]
    opened_at = opened["config"]["v4_first_opened_at"]
    assert opened_at and client.get(open_url).json()["data"]["config"]["v4_first_opened_at"] == opened_at
    assert not client.get(table_path).json()["data"]["items"][0]["is_new"]

    newer, retry_url = push("Updated project", 3, "2026-12-20T08:00:00.000Z")
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **kwargs: invalid)
    arrivals.process(workspace)
    table = client.get(table_path).json()["data"]
    assert [row["export_sha256"] for row in table["failed_arrivals"]] == [newer]
    assert table["items"][0]["last_export"]["export_id"] == current
    assert client.post(
        retry_url + "/retry", json={}, headers={"X-Fixture-Engineer": "yes"},
    ).status_code == 403
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _, **kwargs: publication)
    assert client.post(
        retry_url + "/retry", json={}, headers={"Idempotency-Key": "retry-later-setup"},
    ).status_code == 202
    arrivals.process(workspace)
    table = client.get(table_path).json()["data"]
    assert table["failed_arrivals"] == []
    assert len(table["items"]) == 1
    project = table["items"][0]
    assert (project["name"], project["last_export"]["export_id"], project["is_new"]) == (
        "Updated project", newer, False,
    )
    assert project["config"]["v4_first_opened_at"] == opened_at
