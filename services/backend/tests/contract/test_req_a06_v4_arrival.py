import os
from copy import deepcopy
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from anvil.rlgym import integrations
from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.projects import export_v3, export_v4, service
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
                "SELECT count(*) AS n FROM infra.outbox WHERE workspace_id=%s AND topic='forge.export_receipt'",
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
