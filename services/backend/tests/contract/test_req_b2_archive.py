import os
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from anvil.api import app
from anvil.rlgym import common
from anvil.rlgym.projects import service as projects
from anvil.rlgym.results import report
from anvil.rlgym.results import service as results
from anvil.rlgym.v3 import archive

WS = "00000000-0000-0000-0000-000000000001"
PERSON = "00000000-0000-0000-0000-000000000002"
ROW = "00000000-0000-0000-0000-000000000003"
PROJECT = "prj_archive"
RUN = "run-1001"
BASE = "/api/v1/workspaces/archive-fixture"

MUTATIONS = [
    ("DELETE", f"suite-versions/{ROW}", {}),
    ("PATCH", f"suite-versions/{ROW}", {}),
    ("POST", "actions", {"kind": "rescore", "subject": RUN}),
    ("POST", "comparisons", {"baseline": RUN, "compared": "run-1002"}),
    ("POST", "comparisons", {"baseline": "run-1002", "compared": RUN}),
    ("POST", f"episodes/{RUN}-e0001/inbox-items", {}),
    ("POST", "inbox-items", {"project_id": PROJECT}),
    ("POST", "inbox-items", {"suite_version_id": ROW}),
    ("POST", "packages", {"run_ids": ["run-1002", RUN]}),
    ("POST", f"projects/{PROJECT}/exports", {}),
    ("POST", f"projects/{PROJECT}/suites", {}),
    ("POST", "rule-overrides", {"project_id": PROJECT}),
    ("POST", "rule-overrides/ov-0001/decision", {}),
    ("POST", "rule-overrides/ov-0001/remove", {}),
    ("POST", "runs", {"project_id": PROJECT, "suite_version_id": ROW}),
    ("POST", "runs", {"project_id": "prj_active", "suite_version_id": ROW}),
    ("POST", f"runs/{RUN}/cancel", {}),
    ("POST", f"runs/{RUN}/report/jobs", {}),
    ("POST", f"runs/{RUN}/report/jobs/{ROW}/cancel", {}),
    ("POST", f"runs/{RUN}/report/pdf", {}),
    ("POST", f"runs/{RUN}/rescore", {}),
    ("POST", f"runs/{RUN}/sme-review-batches", {}),
    ("POST", f"runs/{RUN}/verification", {}),
    ("POST", "sme-review-batches/smr-0001/decisions", {}),
    ("POST", "sme-review-items/item-fixture/grader-fix", {}),
    ("POST", "sme-review-items/item-fixture/validation-run", {}),
    *[
        ("POST", f"suite-versions/{ROW}/{suffix}", {})
        for suffix in (
            "bulletin-blind-run",
            "edge-variants",
            "edge-variants/sample/recipe",
            "lookup-run",
            "more-data",
            "probe-invents-run",
            "reference-run",
            "save",
            "suggestions/bindings",
            "ts/approve",
            "ts/generate",
            "ts/review",
        )
    ],
    ("POST", "suites/sample/drafts", {"project_id": PROJECT}),
    ("POST", f"task-imports/{ROW}/reference-confirmation", {}),
    ("PUT", f"episodes/{RUN}-e0001/diagnosis", {}),
    ("PUT", f"episodes/{RUN}-e0001/suspected-cause", {}),
    ("PUT", f"projects/{PROJECT}/evaluator-rules/decision", {}),
]


class Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class Connection:
    archived = True
    report_view = {"header": {"name": "Frozen fixture"}, "overview": {"score": 80}}
    pdf_render = None

    def execute(self, query, params=()):
        if query.startswith("SELECT id, slug"):
            return Cursor({"id": WS, "slug": "archive-fixture"})
        if "admin.membership" in query:
            return Cursor({"status": "active", "profile": "admin", "binding_approver": True})
        if "set_config" in query or "last_seen_at" in query:
            return Cursor(None)
        if "project_id IN (" in query:
            assert params[:2] == (WS, WS)
            return Cursor(
                {"found": 1}
                if self.archived and str(params[-1]) not in {"run-1002", "prj_active"}
                else None
            )
        if "stored.view_sha256" in query:
            assert params == (WS, RUN)
            return Cursor(
                {
                    "name": "Frozen fixture",
                    "state": "completed",
                    "view_sha256": "a" * 64,
                    "view": self.report_view,
                }
            )
        if "FROM results.report_renders" in query:
            assert params == (WS, RUN, 1)
            return Cursor(self.pdf_render)
        if "INSERT INTO admin.audit_events" in query:
            return Cursor(None)
        # Any original mutation has now been reached. Avoid fixture writes or external calls.
        raise common.GymError("CONFLICT", "Original route reached")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def client(monkeypatch):
    connection = Connection()
    monkeypatch.setattr(common, "_connect", lambda: connection)
    monkeypatch.setattr(common.auth, "identity", lambda request: {"id": PERSON, "name": "Fixture"})
    monkeypatch.setattr(
        common,
        "service_client",
        lambda request: (
            "adi-forge" if request.url.path.endswith(("/exports", "/decisions")) else None
        ),
    )
    return TestClient(app), connection


@pytest.mark.parametrize(("method", "path", "body"), MUTATIONS)
def test_req_b2_archived_write_refused_and_active_path_unchanged(
    client, monkeypatch, method, path, body
):
    http, connection = client

    def call():
        return http.request(
            method,
            f"{BASE}/{path}",
            json=body,
            headers={"Idempotency-Key": str(uuid4())},
        )

    rejected = call()
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "ARCHIVED_SCHEMA"

    connection.archived = False
    active = call()
    monkeypatch.setattr(archive, "_require_writable", lambda *args, **kwargs: None)
    baseline = call()
    assert (active.status_code, active.json()["error"]["code"]) == (
        baseline.status_code,
        baseline.json()["error"]["code"],
    )
    assert active.status_code < 500


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", f"projects/{PROJECT}/grader-drafts"),
        ("POST", f"projects/{PROJECT}/grader-drafts"),
        ("POST", "grader-drafts/draft-fixture/propose"),
        ("POST", "grader-promotions/promotion-fixture/decide"),
        ("POST", f"runs/{RUN}/draft-rescore"),
        ("GET", f"runs/{RUN}/draft-passes/pass-fixture"),
    ],
)
def test_req_b3_retired_workbench_routes_return_404(client, method, path):
    http, _ = client
    assert http.request(method, f"{BASE}/{path}").status_code == 404


def test_req_b2_archive_report_is_read_from_storage(client, monkeypatch):
    http, _ = client

    def rebuild(*args, **kwargs):
        pytest.fail("Archived report must use its stored view")

    monkeypatch.setattr(report, "build", rebuild)
    monkeypatch.setattr(results, "renders", lambda c, run_id: [{"revision": 1}])
    response = http.get(f"{BASE}/runs/{RUN}/report")
    assert response.status_code == 200
    stored = response.json()["data"]
    assert stored["view"] == {"score": 80}
    assert stored["view_sha256"] == "a" * 64


def test_req_b2_archive_missing_report_stays_unavailable(client, monkeypatch):
    http, connection = client
    connection.report_view = None
    monkeypatch.setattr(results, "renders", lambda c, run_id: [])
    response = http.get(f"{BASE}/runs/{RUN}/report")
    assert response.status_code == 200
    assert response.json()["data"]["ready"] is False


def test_req_b2_archive_pdf_keeps_stored_bytes(client, monkeypatch, tmp_path):
    http, connection = client
    content = b"%PDF-1.4\narchived fixture"
    (tmp_path / "report.pdf").write_bytes(content)
    connection.pdf_render = {
        "pdf_ref": "report.pdf",
        "pdf_sha256": sha256(content).hexdigest(),
    }
    monkeypatch.setattr(results, "REPORT_ROOT", tmp_path)
    response = http.get(f"{BASE}/runs/{RUN}/report/pdf/1")
    assert response.status_code == 200
    assert response.content == content
    assert (
        response.headers["content-disposition"] == 'attachment; filename="report-run-1001-r1.pdf"'
    )


def test_req_b2_archive_reselection_never_mutates_project():
    class NoWrites:
        def execute(self, *args):
            pytest.fail("Archived project must be ignored by the registry reselector")

    out = projects.reselect_project(
        NoWrites(),
        WS,
        {"project_id": PROJECT, "state": "archived", "name": "Frozen fixture"},
        {"event": "version.qualified"},
    )
    assert out == {
        "project_id": PROJECT,
        "name": "Frozen fixture",
        "state": "archived",
        "env_changed": False,
        "evaluator_changed": False,
    }


def test_req_b2_archive_migration_preserves_rows_and_is_idempotent():
    dsn = os.environ.get("ANVIL_M1_ARCHIVE_TEST_DSN")
    if not dsn:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("ANVIL_M1_ARCHIVE_TEST_DSN is required in GitHub Actions")
        pytest.skip("Supply the disposable baseline-094 PostgreSQL fixture")
    sql = (Path(__file__).resolve().parents[2] / "migrations/095_v3_archive.sql").read_text()
    with psycopg.connect(dsn) as c:
        assert c.execute("SELECT version_num FROM anvil.alembic_version").fetchone() == ("094",)
        insert = """INSERT INTO projects.projects
          (workspace_id, project_id, name, template_id, template_version, spec_sha256,
           forge_template_id, forge_version, mode, state)
          VALUES (%s,%s,'Archive fixture','template',1,%s,'forge',1,'single_agent',%s)"""
        c.execute(insert, (WS, PROJECT, "a" * 64, "ready"))
        c.execute(insert, (WS, "prj_oldblocked", "b" * 64, "blocked"))
        c.execute(
            """INSERT INTO projects.project_exports
               (workspace_id,project_id,export_id,export_sha256,new_count,superseding_count,
                unchanged_count,blocked_count,receipt,receipt_sha256)
               VALUES (%s,%s,'exp-archive-fixture',%s,1,0,0,0,'{}',%s)""",
            (WS, PROJECT, "d" * 64, "e" * 64),
        )
        exports = c.execute("SELECT * FROM projects.project_exports").fetchall()
        before = c.execute("SELECT count(*) FROM projects.projects").fetchone()
        c.execute(sql)
        assert c.execute("SELECT count(*) FROM projects.projects").fetchone() == before
        assert c.execute("SELECT * FROM projects.project_exports").fetchall() == exports
        assert (
            c.execute(
                "SELECT state, state_reason FROM projects.projects WHERE workspace_id=%s ORDER BY project_id",
                (WS,),
            ).fetchall()
            == [("archived", "pre-v3")] * 2
        )
        c.execute(insert, (WS, "prj_newactive", "c" * 64, "ready"))
        c.execute(sql)
        assert c.execute(
            "SELECT state, state_reason FROM projects.projects WHERE workspace_id=%s AND project_id='prj_newactive'",
            (WS,),
        ).fetchone() == ("ready", None)
        with pytest.raises(common.GymError, match="archived") as refused:
            archive.require_writable_project(c, WS, PROJECT)
        assert refused.value.code == "ARCHIVED_SCHEMA"
        archive.require_writable_project(c, WS, "prj_newactive")
        archive.require_writable_project(c, PERSON, PROJECT)
        c.rollback()
