"""RL Gym v2 HTTP API (ARCHITECTURE 9): `/api/v1/workspaces/{ws}/…` for the UI and integrations, plus the registry
webhook and qualification routes. People use an OIDC session or a personal Admin bearer token. Session writes require
CSRF. Studio and ADI Forge use client keys. Every POST/PUT carries an Idempotency-Key."""

import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Path, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from anvil import auth
from anvil.rlgym import integrations
from anvil.rlgym.admin import personal_tokens, todo, users
from anvil.rlgym.catalog import (
    dataset_requests,
    datasets,
    environment_readiness,
    eval_readiness,
    evaluators,
    grading_link_models,
    inbox,
    registry,
    rule_studio,
    selection,
    standard_evaluators,
    templates,
    verifier,
)
from anvil.rlgym.common import (
    GymError,
    idempotent,
    paginate,
    require,
    scope,
    service_client,
    system_scope,
    verify_signature,
)
from anvil.rlgym.plugins.contract import jcs
from anvil.rlgym.projects import arrivals, export_v3, export_v4
from anvil.rlgym.projects import service as projects
from anvil.rlgym.scoring.basic_registry import version_registry
from anvil.rlgym.suite_runs import compare as suite_compare
from anvil.rlgym.suite_runs import pdf as suite_pdf
from anvil.rlgym.suite_runs import report as suite_report
from anvil.rlgym.suite_runs import service as suite_runs
from anvil.rlgym.suites import dataset_safety, dataset_suite, safety_data, trust_safety
from anvil.rlgym.v3.archive import (
    archive_project,
    delete_project,
    require_writable_project,
    require_writable_runs,
    require_writable_suite,
)

W = "/api/v1/workspaces/{ws}"
STUDIO = ("studio",)
FORGE = ("adi-forge",)


def ok(data, request: Request, status=200):
    return JSONResponse(
        {
            "data": json.loads(json.dumps(data, default=str)),
            "meta": {"request_id": getattr(request.state, "request_id", None)},
        },
        status_code=status,
    )


def routes():
    from anvil.config import C4_PROFILES, c4_oidc

    r = APIRouter()

    # --- identity and home -------------------------------------------------------------------------------------
    @r.get("/api/v1/rlgym/me")
    def me(request: Request):
        if token := personal_tokens.presented(request):
            with system_scope() as c:
                member = personal_tokens.authenticate(c, token)
            require(member, "UNAUTHENTICATED", "Invalid or expired personal token")
            if c4_oidc():
                require(member["profile"] in C4_PROFILES, "FORBIDDEN", "Profile not active in C4")
            return ok(
                {
                    "id": member["id"],
                    "name": member["name"],
                    "workspaces": [
                        {
                            "id": member["workspace_id"],
                            "slug": member["workspace_slug"],
                            "name": member["workspace_name"],
                            "profile": member["profile"],
                        }
                    ],
                },
                request,
            )
        try:
            user = auth.identity(request)
        except Exception:
            raise GymError("UNAUTHENTICATED", "Sign in required") from None
        return ok(
            {"id": user["id"], "name": user["name"], "workspaces": users.my_workspaces(user["id"])},
            request,
        )

    # Page help (owner, 26 Nov: "Every page has help"): the RL Gym help pack, read-only text for every member.
    @r.get(W + "/help")
    def page_help(ws: str, request: Request):
        from anvil import rlgym_help_pack

        with scope(request, ws):
            return ok(
                {"version": rlgym_help_pack.HELP_VERSION, "pages": rlgym_help_pack.PAGES}, request
            )

    @r.get(W + "/home")
    def home(ws: str, request: Request):
        with scope(request, ws) as ctx:
            board = []
            for p in ctx.c.execute(
                """SELECT p.project_id, p.name, p.state, p.test_only,
                          (SELECT r.id FROM runs.runs r JOIN runs.run_manifests m ON m.run_id=r.id
                           WHERE r.workspace_id=p.workspace_id AND r.project_id=p.project_id
                           AND r.state='completed' AND r.purpose='benchmark'
                           AND (m.manifest->'leaderboard')::boolean IS TRUE AND (m.manifest->'test_only') IS NULL
                           ORDER BY r.finished_at DESC NULLS LAST LIMIT 1) latest_run
                   FROM projects.projects p WHERE p.workspace_id=%s ORDER BY p.name""",
                (ctx.ws,),
            ).fetchall():
                board.append({**p, "has_results": p["latest_run"] is not None})
            # Test-only projects (Authoring's marker) are kept off the cross-project board, listed apart as TEST.
            test_projects = [p for p in board if p["test_only"]]
            board = [p for p in board if not p["test_only"]]
            counts = ctx.c.execute(
                """SELECT
                   (SELECT count(*) FROM runs.runs WHERE workspace_id=%s AND state IN ('admitted','running')) active_runs,
                   (SELECT count(*) FROM runs.runs r JOIN projects.projects p USING (workspace_id,project_id)
                    LEFT JOIN LATERAL (
                        SELECT finished_at FROM scoring.scoring_passes s
                        WHERE s.workspace_id=r.workspace_id AND s.run_id=r.id AND s.reason<>'draft'
                        ORDER BY s.pass DESC LIMIT 1
                    ) latest ON true
                    WHERE r.workspace_id=%s AND r.state IN ('completed','failed','cancelled')
                      AND ((p.state<>'archived' AND latest.finished_at IS NOT NULL) OR
                           (p.state='archived' AND EXISTS (SELECT 1 FROM results.reports s
                             WHERE s.workspace_id=r.workspace_id AND s.run_id=r.id)))) reports_ready,
                   (SELECT count(*) FROM projects.task_imports WHERE workspace_id=%s AND state='blocked') blocked_imports""",
                (ctx.ws, ctx.ws, ctx.ws),
            ).fetchone()
            dry_runs = ctx.c.execute(
                """SELECT r.id,r.name,r.state,m.manifest_sha256,r.finished_at,p.name project_name
                   FROM runs.runs r JOIN runs.run_manifests m ON m.workspace_id=r.workspace_id AND m.run_id=r.id
                   JOIN projects.projects p ON p.workspace_id=r.workspace_id AND p.project_id=r.project_id
                   WHERE r.workspace_id=%s AND m.manifest->>'synthetic_control'='true'
                     AND m.manifest->>'provider_mode'='not_invoked' AND m.manifest ? 'bundle_sha256'
                   ORDER BY r.finished_at DESC NULLS LAST, r.id DESC LIMIT 5""",
                (ctx.ws,),
            ).fetchall()
            return ok(
                {
                    "workspace": ctx.workspace,
                    "me": ctx.actor.__dict__,
                    "todo_count": todo.list_open(ctx.c, ctx.ws, ctx.actor)["count"],
                    "projects": board,
                    "test_projects": test_projects,
                    "counts": counts,
                    "dry_runs": dry_runs,
                },
                request,
            )

    @r.get(W + "/projects/{pid}/leaderboard")
    def leaderboard(ws: str, pid: str, request: Request, cohort: str | None = None):
        from anvil.rlgym.results import leaderboard as board

        with scope(request, ws) as ctx:
            return ok(board.leaderboard(ctx.c, ctx.ws, pid, cohort), request)

    @r.get(W + "/todo")
    def todo_list(ws: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(todo.list_open(ctx.c, ctx.ws, ctx.actor), request)

    @r.get(W + "/projects/{pid}/data-studio")
    def data_studio(ws: str, pid: str, request: Request):
        from anvil.rlgym.zen_grading import readiness

        with scope(request, ws) as ctx:
            bank = datasets.bank_catalog(ctx, pid, include_withdrawn=True)
            checks = datasets.case_checks(ctx, pid, bank["revision"])
            return ok({
                "bank": bank,
                "proven_cases": [case_id for case_id, check in checks.items()
                                 if check.get("proof_sha256")],
                "versions": datasets.versions(ctx, pid),
                "history": datasets.request_history(ctx, pid),
                "library_graded": readiness.applies(ctx.c, ctx.ws, pid),
            }, request)

    @r.post(W + "/projects/{pid}/data-studio/requests", status_code=201)
    def preview_data_request(ws: str, pid: str, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            ctx.c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"dataset:{ctx.ws}:{pid}",))
            # Where a request came from is the server's to say (zen_grading's send-data-request), never the client's.
            body = {k: v for k, v in body.items() if k != "source"}
            return ok(idempotent(ctx, request, body, lambda: datasets.preview_request(ctx, pid, body)), request, 201)

    @r.get(W + "/projects/{pid}/data-studio/cases/{case_id}")
    def data_studio_case(ws: str, pid: str, case_id: str, request: Request, case_kind: str, revision: int):
        with scope(request, ws) as ctx:
            return ok(datasets.browse_case(ctx, pid, case_id, case_kind, revision), request)

    @r.post(W + "/projects/{pid}/data-studio/refine")
    def refine_data_request(ws: str, pid: str, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            return ok(idempotent(ctx, request, body, lambda: dataset_requests.refine(
                ctx, pid, body, request.headers["idempotency-key"],
            )), request)

    @r.post(W + "/projects/{pid}/data-studio/requests/{request_id}/make", status_code=202)
    def make_data_request(ws: str, pid: str, request_id: str, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            require(not body, "VALIDATION_FAILED", "Confirm the existing preview")
            return ok(idempotent(ctx, request, body, lambda: dataset_requests.enqueue(
                ctx, pid, request_id,
            )), request, 202)

    @r.post(W + "/projects/{pid}/dataset-versions", status_code=201)
    def save_dataset_version(ws: str, pid: str, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            ctx.c.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"dataset:{ctx.ws}:{pid}",),
            )
            return ok(idempotent(ctx, request, body, lambda: datasets.save(ctx, pid, body)), request, 201)

    @r.get(W + "/projects/{pid}/dataset-versions")
    def list_dataset_versions(ws: str, pid: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(datasets.versions(ctx, pid), request)

    @r.post(W + "/projects/{pid}/data-studio/cases/{case_id}/withdraw")
    def withdraw_dataset_case(ws: str, pid: str, case_id: str, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            ctx.c.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"dataset:{ctx.ws}:{pid}",),
            )
            return ok(idempotent(
                ctx, request, body, lambda: datasets.withdraw(
                    ctx, pid, case_id, body, request.headers["idempotency-key"],
                ),
            ), request)

    @r.get(W + "/projects/{pid}/dataset-suite")
    def dataset_suite_status(ws: str, pid: str, request: Request, dataset_id: UUID | None = None):
        with scope(request, ws) as ctx:
            return ok(dataset_suite.status(ctx, pid, dataset_id), request)

    @r.post(W + "/projects/{pid}/dataset-suite/{dataset_id}", status_code=201)
    def create_dataset_suite(ws: str, pid: str, dataset_id: UUID, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
            require(not body or (set(body) == {"expected_revision"} and type(body["expected_revision"]) is int),
                    "VALIDATION_FAILED", "Pass the expected Trust & Safety revision")
            dataset_safety.lock(ctx, pid)
            return ok(idempotent(ctx, request, body, lambda: dataset_suite.create(
                ctx, pid, dataset_id, body.get("expected_revision"),
            )), request, 201)

    @r.get(W + "/projects/{pid}/dataset-suite/{dataset_id}/trust-safety")
    def dataset_safety_get(ws: str, pid: str, dataset_id: UUID, request: Request):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
            dataset_safety.validate_dataset(ctx, pid, dataset_id)
            return ok({"draft": dataset_safety.draft(ctx, pid, dataset_id),
                       "categories": trust_safety.category_options()}, request)

    @r.get(W + "/projects/{pid}/dataset-suite/{dataset_id}/trust-safety/data")
    def dataset_safety_data(ws: str, pid: str, dataset_id: UUID, request: Request):
        """D-97: what each chosen category's cases must hold, and its pinned safety cases and linked request."""
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
            dataset_safety.validate_dataset(ctx, pid, dataset_id)
            return ok(safety_data.view(ctx, pid, dataset_safety.draft(ctx, pid, dataset_id)), request)

    @r.post(W + "/projects/{pid}/dataset-suite/{dataset_id}/trust-safety")
    def dataset_safety_update(ws: str, pid: str, dataset_id: UUID, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
            dataset_safety.lock(ctx, pid)
            return ok(idempotent(ctx, request, body, lambda: dataset_safety.update(
                ctx, pid, dataset_id, body,
            )), request)

    # ---- M6: runs from a V4 suite, grading and the report ----
    @r.get(W + "/projects/{pid}/suite-runs")
    def suite_runs_list(ws: str, pid: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(suite_runs.list_runs(ctx, pid), request)

    @r.post(W + "/projects/{pid}/suite-runs", status_code=201)
    def suite_runs_start(ws: str, pid: str, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            ctx.c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"suite-run:{ctx.ws}:{pid}",))
            return ok(idempotent(ctx, request, body, lambda: suite_runs.start(ctx, pid, body)), request, 201)

    @r.post(W + "/projects/{pid}/suite-runs/live-preview")
    def suite_runs_live_preview(ws: str, pid: str, request: Request, body: dict = Body(...)):
        """What a live model run would be and cost, for the person to confirm (G1). Reads only."""
        with scope(request, ws) as ctx:
            return ok(suite_runs.preview_live(ctx, pid, body), request)

    @r.get(W + "/projects/{pid}/suite-runs/compare")
    def suite_runs_compare(ws: str, pid: str, request: Request, runs: str = Query(...)):
        with scope(request, ws) as ctx:
            ids = [UUID(item) for item in runs.split(",") if item]
            return ok(suite_compare.compare(ctx, pid, ids), request)

    @r.get(W + "/suite-runs/{run_id}")
    def suite_run_get(ws: str, run_id: UUID, request: Request):
        with scope(request, ws) as ctx:
            return ok(suite_runs.get_run(ctx, run_id), request)

    @r.get(W + "/suite-runs/{run_id}/report")
    def suite_run_report(ws: str, run_id: UUID, request: Request):
        with scope(request, ws) as ctx:
            return ok(suite_report.latest(ctx, run_id), request)

    @r.post(W + "/suite-runs/{run_id}/report", status_code=201)
    def suite_run_report_write(ws: str, run_id: UUID, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            row = idempotent(ctx, request, body, lambda: suite_report.write(ctx, run_id))
            return ok({"revision": row["revision"], "view": row["view"]}, request, 201)

    @r.post(W + "/suite-runs/{run_id}/report/{revision}/pdf", status_code=201)
    def suite_run_pdf(ws: str, run_id: UUID, revision: int, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            return ok(idempotent(ctx, request, body, lambda: suite_pdf.render(ctx, run_id, revision)), request, 201)

    @r.get(W + "/suite-runs/{run_id}/report/{revision}/pdf")
    def suite_run_pdf_get(ws: str, run_id: UUID, revision: int, request: Request):
        with scope(request, ws) as ctx:
            data, name = suite_pdf.pdf_bytes(ctx, run_id, revision)
            return Response(data, media_type="application/pdf",
                            headers={"content-disposition": f'attachment; filename="{name}"'})

    @r.post(W + "/suite-runs/{run_id}/reviews", status_code=201)
    def suite_run_review(ws: str, run_id: UUID, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            return ok(idempotent(ctx, request, body, lambda: suite_runs.record_review(ctx, run_id, body)),
                      request, 201)

    @r.post(W + "/suite-run-reviews/{review_id}/resolve")
    def suite_run_review_resolve(ws: str, review_id: UUID, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            return ok(idempotent(ctx, request, body, lambda: suite_runs.resolve_review(ctx, review_id, body)),
                      request)

    @r.post(W + "/suite-runs/{run_id}/rescore-preview")
    def suite_run_rescore_preview(ws: str, run_id: UUID, request: Request):
        """A live run's re-score: the judge and the most it may cost, for the Admin to confirm (G1). Reads only."""
        with scope(request, ws) as ctx:
            return ok(suite_runs.preview_rescore(ctx, run_id), request)

    @r.post(W + "/suite-runs/{run_id}/rescore")
    def suite_run_rescore(ws: str, run_id: UUID, request: Request, body: dict = Body(...)):
        with scope(request, ws) as ctx:
            return ok(idempotent(ctx, request, body, lambda: suite_runs.rescore(ctx, run_id, body)), request)

    @r.get(W + "/authoring-readiness/{authoring_id}/{release_id}")
    def authoring_readiness(ws: str, authoring_id: UUID, release_id: UUID, request: Request):
        with scope(request, ws, services=FORGE, people=False) as ctx:
            return ok(environment_readiness.authoring_status(ctx, authoring_id, release_id), request)

    # --- projects (A-04 and views) -----------------------------------------------------------------------------
    @r.post(W + "/v4-export-arrivals/{authoring_id}/{digest}", status_code=202)
    async def receive_v4_export(
        ws: str, authoring_id: UUID, digest: export_v3.Digest, request: Request
    ):
        arrivals.require_push_link(ws)
        raw = await request.body()

        def receive():
            with scope(request, ws, services=FORGE, people=False) as ctx:
                result = arrivals.receive(
                    ctx,
                    authoring_id,
                    digest,
                    request.headers.get("X-ADI-Content-SHA256"),
                    request.headers.get("Idempotency-Key"),
                    raw,
                )
                if result["state"] == "refused":
                    raise GymError(result["code"], result["message"])
                return ok(result, request, 202)

        return await run_in_threadpool(receive)

    @r.get(W + "/v4-export-arrivals")
    def list_v4_arrivals(ws: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(
                {"items": arrivals.list_arriving(ctx), "link_error": arrivals.link_error(ws)},
                request,
            )

    @r.post(W + "/v4-export-arrivals/{authoring_id}/{digest}/retry", status_code=202)
    def retry_v4_arrival(
        ws: str,
        authoring_id: UUID,
        digest: export_v3.Digest,
        request: Request,
        body: dict = Body(default_factory=dict),
    ):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            require(
                ctx.actor.profile == "admin",
                "FORBIDDEN",
                "Only a workspace Admin may retry an export.",
            )
            require(not body, "VALIDATION_FAILED", "Retry takes an empty JSON object.")
            arrivals.lock(ctx, authoring_id)
            return ok(
                idempotent(ctx, request, body, lambda: arrivals.retry(ctx, authoring_id, digest)),
                request,
                202,
            )

    @r.post(W + "/projects/{pid}/exports", status_code=201)
    def receive_export(
        ws: str, pid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws, services=FORGE, people=False) as ctx:
            current = ctx.c.execute(
                "SELECT config FROM projects.projects WHERE workspace_id=%s AND project_id=%s",
                (ctx.ws, pid),
            ).fetchone()
            if body.get("schema_version") in (
                "adi.forge.project-export.v3",
                "adi.forge.delegated-project-export.v1",
                export_v4.SCHEMA,
            ) or (
                current
                and (current["config"].get("bundle_sha256") or current["config"].get("v4_arrival"))
            ):
                raise GymError(
                    "USE_API_HANDOFF",
                    "Pull the Authoring export by project ID and SHA-256",
                )
            if "pilot_protocol" in body:
                # Serialize before the receipt lookup, including a first export without a project row.
                ctx.c.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"pilot-export:{ctx.ws}:{pid}",),
                )
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: projects.receive_export(ctx.c, ctx.ws, ctx.actor, pid, body),
                ),
                request,
                201,
            )

    @r.post(W + "/projects/{pid}/exports/pull", status_code=201)
    @r.post(W + "/projects/{pid}/bind", status_code=201)
    def pull_v3_export(
        ws: str,
        request: Request,
        body: export_v3.PullRequest,
        pid: Annotated[str, Path(pattern=r"^prj_[a-z0-9]{4,40}$")],
    ):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            require(
                ctx.actor.profile == "admin",
                "FORBIDDEN",
                "Only a workspace Admin may bind a project",
            )
            result = idempotent(
                ctx,
                request,
                body.model_dump(mode="json", exclude_none=True),
                lambda: export_v3.pull(ctx, pid, body),
            )
            return ok(result, request, 201)

    @r.get(W + "/projects/{pid}/exports/{export_sha256}/receipt")
    def v3_export_receipt(
        ws: str,
        pid: str,
        request: Request,
        export_sha256: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")],
    ):
        with scope(request, ws, services=FORGE, people=False) as ctx:
            result = export_v3.receipt(
                ctx.c, ctx.ws, pid, export_sha256
            ) or arrivals.refused_receipt(ctx, pid, export_sha256)
            require(result, "NOT_FOUND", "No verified receipt for this Authoring export")
            return Response(
                jcs(result["receipt"]),
                media_type="application/json",
                headers={
                    "X-ADI-Content-SHA256": result["receipt_sha256"],
                    "Cache-Control": "no-store",
                },
            )

    @r.get(W + "/projects")
    def project_list(ws: str, request: Request, q: str | None = None, state: str | None = None):
        with scope(request, ws) as ctx:
            rows = projects.list_projects(ctx.c, ctx.ws, q, state)
            return ok({"items": rows, "total": len(rows)}, request)

    @r.get(W + "/projects/{pid}")
    def project_get(ws: str, pid: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(
                projects.project_summary(
                    ctx.c, ctx.ws, projects.get_project_row(ctx.c, ctx.ws, pid)
                ),
                request,
            )

    @r.post(W + "/projects/{pid}/archive")
    def project_archive(ws: str, pid: str, request: Request):
        with scope(request, ws, project_lifecycle=True) as ctx:
            return ok(
                idempotent(ctx, request, {}, lambda: archive_project(ctx.c, ctx.ws, ctx.actor, pid)),
                request,
            )

    @r.delete(W + "/projects/{pid}")
    def project_delete(ws: str, pid: str, request: Request):
        with scope(request, ws, project_lifecycle=True) as ctx:
            return ok(
                idempotent(ctx, request, {}, lambda: delete_project(ctx.c, ctx.actor, pid)),
                request,
            )

    @r.get(W + "/projects/{pid}/tasks")
    def project_tasks(
        ws: str,
        pid: str,
        request: Request,
        q: str | None = None,
        state: str | None = None,
        task_id: str | None = None,
        revision: int | None = None,
    ):
        with scope(request, ws, services=STUDIO) as ctx:
            if task_id:
                if ctx.actor.kind == "service":
                    rows = [
                        t
                        for t in projects.tasks(ctx.c, ctx.ws, pid)
                        if t["task_id"] == task_id and (not revision or t["revision"] == revision)
                    ]
                    return ok({"items": rows}, request)
                return ok(
                    projects.task_detail(ctx.c, ctx.ws, ctx.actor, pid, task_id, revision), request
                )
            return ok({"items": projects.tasks(ctx.c, ctx.ws, pid, q, state)}, request)

    @r.get(W + "/projects/{pid}/tasks/{task_id}")
    def project_task(
        ws: str, pid: str, task_id: str, request: Request, revision: int | None = None
    ):
        with scope(request, ws) as ctx:
            return ok(
                projects.task_detail(ctx.c, ctx.ws, ctx.actor, pid, task_id, revision), request
            )

    @r.get(W + "/projects/{pid}/exports")
    def project_exports(ws: str, pid: str, request: Request):
        with scope(request, ws) as ctx:
            return ok({"items": projects.exports(ctx.c, ctx.ws, pid)}, request)

    @r.get(W + "/projects/{pid}/selection-rules")
    def selection_rules(ws: str, pid: str, request: Request):
        with scope(request, ws, services=STUDIO) as ctx:
            return ok(projects.selection_view(ctx.c, ctx.ws, pid, ctx.actor), request)

    @r.get(W + "/projects/{pid}/selection-rules/{alias}")
    def selection_rule(ws: str, pid: str, alias: str, request: Request):
        with scope(request, ws, services=STUDIO) as ctx:
            view = projects.selection_view(ctx.c, ctx.ws, pid, ctx.actor)
            match = [a for a in view["aliases"] if a["alias"] == alias]
            require(match, "NOT_FOUND", "Alias not found")
            return ok(match[0], request)

    @r.put(W + "/projects/{pid}/evaluator-rules/{criterion}")
    def evaluator_rule(
        ws: str, pid: str, criterion: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: projects.set_evaluator_rule(
                        ctx.c, ctx.ws, ctx.actor, pid, criterion, body
                    ),
                ),
                request,
            )

    @r.post(W + "/rule-overrides", status_code=201)
    def override_request(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            require_writable_project(ctx.c, ctx.ws, body.get("project_id"))
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: projects.request_override(ctx.c, ctx.ws, ctx.actor, body),
                ),
                request,
                201,
            )

    @r.post(W + "/rule-overrides/{oid}/decision")
    def override_decision(
        ws: str, oid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: projects.decide_override(ctx.c, ctx.ws, ctx.actor, oid, body),
                ),
                request,
            )

    @r.post(W + "/rule-overrides/{oid}/remove")
    def override_remove(
        ws: str, oid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: projects.remove_override(ctx.c, ctx.ws, ctx.actor, oid),
                ),
                request,
            )

    # --- catalog: environments (read-only mirror) ----------------------------------------------------------------
    @r.get(W + "/catalog/environment-readiness")
    def environment_readiness_status(ws: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(environment_readiness.list_projects(ctx), request)

    @r.post(W + "/catalog/environment-readiness/{pid}/{vid}", status_code=202)
    def make_environment_ready(
        ws: str, request: Request, pid: str, vid: UUID, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            require(ctx.actor.profile == "admin", "FORBIDDEN", "Admin only")

            def enqueue():
                require(
                    not body,
                    "VALIDATION_FAILED",
                    "The selected environment is already in the request path",
                )
                return environment_readiness.enqueue(ctx, pid, str(vid))

            key = request.headers.get("idempotency-key")
            if key and len(key) <= 200:
                ctx.c.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    (f"environment-ready:{ctx.ws}:{ctx.actor.id}:{pid}:{vid}:{key}",),
                )
            data = idempotent(ctx, request, body, enqueue)
            return ok(data, request, 202)

    @r.get(W + "/projects/{pid}/eval-readiness")
    def eval_readiness_status(ws: str, pid: str, request: Request, dataset_id: UUID | None = None):
        with scope(request, ws) as ctx:
            return ok(eval_readiness.status(ctx, pid, dataset_id), request)

    @r.post(W + "/projects/{pid}/eval-readiness", status_code=202)
    def make_evals_ready(
        ws: str, pid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:

            def enqueue():
                require(set(body) <= {"dataset_version_id"}, "VALIDATION_FAILED",
                        "Choose a saved dataset version")
                try:
                    dataset = UUID(body["dataset_version_id"]) if body.get("dataset_version_id") else None
                except (ValueError, TypeError, AttributeError):
                    require(False, "VALIDATION_FAILED", "Choose a saved dataset version")
                return eval_readiness.enqueue(ctx, pid, dataset, latest="dataset_version_id" not in body)

            key = request.headers.get("idempotency-key")
            if key and len(key) <= 200:
                ctx.c.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    (f"eval-ready:{ctx.ws}:{ctx.actor.id}:{pid}:{key}",),
                )
            return ok(idempotent(ctx, request, body, enqueue), request, 202)

    @r.get(W + "/projects/{pid}/rule-studio")
    def rule_studio_status(ws: str, pid: str, request: Request):
        with scope(request, ws) as ctx:
            require(ctx.actor.profile in ("admin", "rl_engineer"), "FORBIDDEN", "RL Admin or RL Engineer only")
            return ok(rule_studio.status(ctx, pid), request)

    @r.post(W + "/projects/{pid}/rule-studio/{action}")
    def rule_studio_action(ws: str, pid: str, action: str, request: Request, body: dict):
        with scope(request, ws) as ctx:
            if action == "convert-fixed":
                ctx.actor.require_person()
                require(ctx.actor.profile in ("admin", "rl_engineer"), "FORBIDDEN", "RL Admin or RL Engineer only")
            else:
                require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
            key = request.headers.get("idempotency-key")
            if key and len(key) <= 200:
                ctx.c.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    (f"rule-action:{ctx.ws}:{ctx.actor.id}:{pid}:{action}:{key}",),
                )
            return ok(idempotent(ctx, request, body, lambda: rule_studio.act(
                ctx, pid, action, body, key
            )), request)

    @r.get(W + "/projects/{pid}/zen-grading")
    def zen_grading_status(ws: str, pid: str, request: Request):
        from anvil.rlgym.zen_grading import service as zen_grading

        with scope(request, ws) as ctx:
            require(ctx.actor.profile in ("admin", "rl_engineer"), "FORBIDDEN", "RL Admin or RL Engineer only")
            return ok(zen_grading.status(ctx, pid), request)

    @r.get(W + "/projects/{pid}/zen-grading/scenario-review")
    def zen_scenario_review(ws: str, pid: str, dataset_version_id: str, request: Request):
        from anvil.rlgym.zen_grading import service as zen_grading

        with scope(request, ws) as ctx:
            return ok(zen_grading.scenario_review(ctx, pid, dataset_version_id), request)

    @r.post(W + "/projects/{pid}/zen-grading/{action}")
    def zen_grading_action(ws: str, pid: str, action: str, request: Request, body: dict):
        from anvil.rlgym.zen_grading import answers
        from anvil.rlgym.zen_grading import service as zen_grading

        with scope(request, ws) as ctx:
            require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
            if action == "checks":
                return ok(idempotent(ctx, request, body, lambda: answers.run_checks(ctx, pid, body)), request)
            key = request.headers.get("idempotency-key")
            if action == "review-scenario" and key and len(key) <= 200:
                ctx.c.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    (f"scenario-review:{ctx.ws}:{ctx.actor.id}:{pid}:{key}",),
                )
            return ok(idempotent(ctx, request, body, lambda: zen_grading.act(ctx, pid, action, body)), request)

    @r.get(W + "/suite-runs/{run_id}/zen-cases")
    def zen_run_cases(ws: str, run_id: str, request: Request):
        from anvil.rlgym.zen_grading import service as zen_grading

        with scope(request, ws) as ctx:
            return ok(zen_grading.run_cases(ctx, run_id), request)

    @r.post(W + "/suite-runs/{run_id}/judged-points/sme-review", status_code=201)
    def send_judged_points(ws: str, run_id: UUID, request: Request, body: dict = Body(default_factory=dict)):
        """Send the run's judge disagreements to the project's SME reviewer as an SME review batch."""
        from anvil.rlgym.zen_grading import service as zen_grading

        with scope(request, ws) as ctx:
            return ok(idempotent(ctx, request, body, lambda: zen_grading.send_judged_to_sme(ctx, run_id)), request)

    @r.get(W + "/setup-send-backs")
    def setup_send_backs(ws: str, request: Request, after: str | None = None):
        """Authoring's safety-net pull of "Send back to Setup" messages (the RL Gym pushes them first)."""
        from anvil.rlgym.zen_grading import service as zen_grading

        with scope(request, ws, services=FORGE, people=False) as ctx:
            return ok(zen_grading.pending_send_backs(ctx.c, ctx.ws, after), request)

    @r.get(W + "/suite-runs/{run_id}/episodes/{episode_id}/zen-grading")
    def zen_episode_grading(ws: str, run_id: str, episode_id: str, request: Request):
        from anvil.rlgym.zen_grading import service as zen_grading

        with scope(request, ws) as ctx:
            return ok(zen_grading.episode_grading(ctx, run_id, episode_id), request)

    @r.get(W + "/catalog/contracts")
    def contracts(ws: str, request: Request):
        with scope(request, ws, services=STUDIO) as ctx:
            return ok(
                {
                    "items": ctx.c.execute(
                        """SELECT contract_id, count(*) versions, count(*) FILTER (WHERE state='qualified') qualified
                   FROM catalog.environment_versions GROUP BY contract_id ORDER BY contract_id"""
                    ).fetchall()
                },
                request,
            )

    @r.get(W + "/catalog/environments")
    def environments(
        ws: str,
        request: Request,
        q: str | None = None,
        state: str | None = None,
        page: int | None = None,
    ):
        with scope(request, ws, services=STUDIO) as ctx:
            sql, params = "SELECT * FROM catalog.environment_versions WHERE true", []
            if q:
                sql += " AND (id ILIKE %s OR contract_id ILIKE %s OR seed_family ILIKE %s)"
                params += [f"%{q}%"] * 3
            if state:
                sql += " AND state=%s"
                params.append(state)
            rows = ctx.c.execute(sql + " ORDER BY contract_id, version DESC", params).fetchall()
            # B: one page (searched in SQL above), the receipts read for that page only.
            out = paginate(rows, page)
            for row in out["items"]:
                _environment_extras(ctx, row)
            if "page" in out:
                out["page"]["q"] = q or None
            return ok(out, request)

    def _environment_extras(ctx, row):
        receipts = registry.latest_receipts(ctx.c, row["id"])
        row["qualification"] = receipts[0] if receipts else None
        row["receipts"] = receipts
        row["selectable"] = bool(
            row["state"] == "qualified" and (not receipts or receipts[0]["result"] == "qualified")
        )
        row["selected_by"] = ctx.c.execute(
            """SELECT p.project_id, p.name, s.kind, s.change_cause FROM projects.selection_rules s JOIN projects.projects p USING (workspace_id, project_id)
               WHERE s.workspace_id=%s AND s.valid_to IS NULL AND s.resolved_version_id=%s""",
            (ctx.ws, row["id"]),
        ).fetchall()
        row["instances"] = {
            "running": 0,
            "cost_30d_usd": None,
            "note": "Instances arrive with work package 2.7",
        }
        row["can_requalify"] = bool(
            row.get("schema_version") != registry.PROBE_SPEC
            and receipts
            and receipts[0]["result"] == "failed"
            and receipts[0]["failure_class"] == "infrastructure"
        )

    @r.get(W + "/catalog/environments/{vid}")
    def environment(ws: str, vid: str, request: Request):
        with scope(request, ws, services=STUDIO) as ctx:
            row = ctx.c.execute(
                "SELECT * FROM catalog.environment_versions WHERE id=%s", (vid,)
            ).fetchone()
            require(row, "NOT_FOUND", "Not found or no longer available")
            _environment_extras(ctx, row)
            row["inbox_items"] = inbox.list_items(ctx.c, ctx.ws, environment_version=vid)
            row["more_data_items"] = [
                i
                for i in inbox.list_items(ctx.c, ctx.ws, kind="more_data")
                if (i["evidence"] or {}).get("contract_id") in (None, row["contract_id"])
            ]
            row["used_by"] = {
                "templates": ctx.c.execute(
                    "SELECT template_id, version, name FROM catalog.template_activations WHERE workspace_id=%s AND default_bindings @> %s::jsonb",
                    (ctx.ws, json.dumps([{"contract_id": row["contract_id"]}])),
                ).fetchall(),
                "tasks_bound": sum(
                    ctx.c.execute(
                        "SELECT count(*) n FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND state='ready'",
                        (ctx.ws, p["project_id"]),
                    ).fetchone()["n"]
                    for p in row["selected_by"]
                ),
                "runs": 0,
            }
            return ok(row, request)

    @r.post(W + "/catalog/environments/{vid}/requalify")
    def requalify(ws: str, vid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            receipts = registry.latest_receipts(ctx.c, vid, 1)
            require(
                receipts and receipts[0]["failure_class"] == "infrastructure",
                "VALIDATION_FAILED",
                "Re-qualify is only for an infrastructure failure; an environment defect needs a new version from Studio",
            )

            def run():
                return registry.qualify(vid, requested_by=ctx.actor.id)

            return ok(idempotent(ctx, request, body, run), request)

    # --- inbox -----------------------------------------------------------------------------------------------------
    @r.post(W + "/inbox-items", status_code=201)
    def inbox_create(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            require_writable_project(ctx.c, ctx.ws, body.get("project_id"))
            require_writable_suite(ctx.c, ctx.ws, body.get("suite_version_id"))
            if (
                body.get("kind") == "environment_defect"
                and body.get("environment_version")
                and not body.get("evidence")
            ):
                receipts = registry.latest_receipts(ctx.c, body["environment_version"], 1)
                failed = [
                    ch
                    for ch in (receipts[0]["checks"] if receipts else [])
                    if ch.get("result") == "fail"
                ]
                body = {
                    **body,
                    "evidence": {
                        "receipt_id": receipts[0]["receipt_id"] if receipts else None,
                        "failed_checks": failed,
                        "likely_cause": failed[0].get("likely_cause") if failed else None,
                        "impact": {
                            "projects": [body.get("project_id")] if body.get("project_id") else []
                        },
                    },
                }
            return ok(
                idempotent(
                    ctx, request, body, lambda: inbox.create(ctx.c, ctx.ws, ctx.actor, body)
                ),
                request,
                201,
            )

    @r.get(W + "/inbox-items")
    def inbox_list(
        ws: str,
        request: Request,
        kind: str | None = None,
        state: str | None = None,
        template_id: str | None = None,
    ):
        with scope(request, ws) as ctx:
            return ok({"items": inbox.list_items(ctx.c, ctx.ws, kind, state, template_id)}, request)

    # --- evaluators (A-06 and Admin → Evaluators) -------------------------------------------------------------------
    @r.post(W + "/evaluators", status_code=201)
    def evaluator_create(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws, services=STUDIO, people=False) as ctx:

            def run():
                row, created = evaluators.create_from_studio(ctx.c, ctx.ws, ctx.actor, body)
                return {
                    "id": row["id"],
                    "version": row["version"],
                    "state": row["state"],
                    "config_sha256": row["config_sha256"],
                    "created": created,
                }

            return ok(idempotent(ctx, request, body, run), request, 201)

    # --- D-082: actions that make live calls run as background jobs -----------------------------------------------
    @r.post(W + "/actions", status_code=202)
    def action_start(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        from anvil.rlgym import actions

        with scope(request, ws) as ctx:
            if body.get("kind") == "rescore":
                require_writable_runs(ctx.c, ctx.ws, body.get("subject"))
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: actions.enqueue(
                        ctx.c,
                        ctx.ws,
                        ctx.actor,
                        body.get("kind"),
                        body.get("subject"),
                        body.get("params") or {},
                    ),
                ),
                request,
                202,
            )

    @r.get(W + "/actions")
    def action_list(ws: str, request: Request, subject: str | None = None):
        from anvil.rlgym import actions

        with scope(request, ws) as ctx:
            return ok({"items": actions.list_jobs(ctx.c, ctx.ws, subject)}, request)

    @r.get(W + "/actions/{job_id}")
    def action_get(ws: str, job_id: str, request: Request):
        from anvil.rlgym import actions

        with scope(request, ws) as ctx:
            return ok(actions.get_job(ctx.c, ctx.ws, job_id), request)

    @r.post(W + "/evaluators/{cid}/test")
    def evaluator_test(
        ws: str, cid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws, services=STUDIO) as ctx:
            require(
                body.get("version"), "VALIDATION_FAILED", "version is required", field="version"
            )
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: evaluators.run_known_case_tests(
                        ctx.c,
                        ctx.ws,
                        ctx.actor,
                        cid,
                        body["version"],
                        blocks=body.get("blocks"),
                        expected_values_from=body.get("expected_values_from"),
                    ),
                ),
                request,
            )

    @r.post(W + "/evaluators/{cid}/versions", status_code=201)
    def evaluator_fix(ws: str, cid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: evaluators.create_fix_version(ctx.c, ctx.ws, ctx.actor, cid, body),
                ),
                request,
                201,
            )

    @r.post(W + "/evaluators/{cid}/deprecate")
    def evaluator_deprecate(
        ws: str, cid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: evaluators.deprecate(
                        ctx.c, ctx.ws, ctx.actor, cid, body.get("version"), body.get("reason")
                    ),
                ),
                request,
            )

    @r.get(W + "/evaluators/{cid}/impact")
    def evaluator_impact(ws: str, cid: str, version: int, request: Request):
        with scope(request, ws, services=STUDIO) as ctx:
            return ok(evaluators.impact(ctx.c, ctx.ws, cid, version), request)

    @r.post(W + "/evaluators/{cid}/revoke")
    def evaluator_revoke(
        ws: str, cid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: evaluators.revoke(
                        ctx.c, ctx.ws, ctx.actor, cid, body.get("version"), body.get("reason")
                    ),
                ),
                request,
            )

    @r.get(W + "/catalog/execution-capabilities")
    def execution_capabilities(
        ws: str,
        request: Request,
        sha256: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None,
    ):
        with scope(request, ws, services=STUDIO):
            return ok(evaluators.execution_capabilities(sha256), request)

    @r.get(W + "/catalog/evaluators")
    def evaluator_list(
        ws: str,
        request: Request,
        q: str | None = None,
        state: str | None = None,
        page: int | None = None,
    ):
        with scope(request, ws, services=STUDIO) as ctx:
            # B: one page (searched by list_configurations), "used by" read for that page only.
            out = paginate(evaluators.list_configurations(ctx.c, ctx.ws, q, state), page)
            out["standard_evaluators"] = (
                standard_evaluators.cards(ctx) if ctx.actor.kind == "person" else version_registry()
            )
            if "page" in out:
                out["page"]["q"] = q or None
            for row in out["items"]:
                row["used_by"] = ctx.c.execute(
                    """SELECT p.project_id, p.name FROM projects.evaluator_selection_rules r JOIN projects.projects p USING (workspace_id, project_id)
                       WHERE r.workspace_id=%s AND r.configuration_id=%s AND r.valid_to IS NULL AND r.resolved_version=%s""",
                    (ctx.ws, row["id"], row["version"]),
                ).fetchall()
            return ok(out, request)

    @r.post(W + "/catalog/evaluators/confirm-examples")
    def confirm_evaluator_examples(ws: str, request: Request, body: dict):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
            key = request.headers.get("idempotency-key")
            if key and len(key) <= 200:
                ctx.c.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    (f"confirm-evaluator-examples:{ctx.ws}:{ctx.actor.id}:{key}",),
                )
            return ok(idempotent(ctx, request, body, lambda: standard_evaluators.confirm(ctx, body)), request)

    @r.get(W + "/catalog/evaluators/{cid}/versions/{version}")
    def evaluator_get(ws: str, cid: str, version: int, request: Request):
        with scope(request, ws, services=STUDIO) as ctx:
            row = evaluators.get_version(ctx.c, ctx.ws, cid, version)
            fw = ctx.c.execute(
                "SELECT * FROM catalog.framework_versions WHERE id=%s",
                (row["framework_version_id"],),
            ).fetchone()
            receipts = ctx.c.execute(
                """SELECT * FROM catalog.qualification_receipts WHERE workspace_id=%s AND subject_kind='evaluator_configuration' AND subject_id=%s
                   AND subject_version=%s ORDER BY issued_at DESC""",
                (ctx.ws, cid, str(version)),
            ).fetchall()
            history = ctx.c.execute(
                """SELECT version, state, state_reason, replaced_by_version, created_by, fix_of_version, fix_reason, created_at, config_sha256
                   FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s ORDER BY version""",
                (ctx.ws, cid),
            ).fetchall()
            used = ctx.c.execute(
                """SELECT p.project_id, p.name, r.kind, r.resolved_version FROM projects.evaluator_selection_rules r
                   JOIN projects.projects p USING (workspace_id, project_id) WHERE r.workspace_id=%s AND r.configuration_id=%s AND r.valid_to IS NULL""",
                (ctx.ws, cid),
            ).fetchall()
            known = {
                k: {"case_id": v.get("case_id"), "expect": v.get("expect")}
                for k, v in row["known_cases"].items()
            }
            return ok(
                {
                    **row,
                    "known_cases": known,
                    "framework": fw,
                    "receipts": receipts,
                    "history": history,
                    "used_by": used,
                    "source_template_name": evaluators.source_template_name(
                        ctx.c,
                        ctx.ws,
                        row.get("source_template_id"),
                        row.get("source_template_version"),
                    ),
                },
                request,
            )

    @r.get(W + "/evaluators/plugins")
    def plugin_list(ws: str, request: Request, all: bool = False):
        """Qualified verifier plug-in versions with their settings schema (Studio draws S7 forms from it)."""
        from anvil.rlgym.plugins import service as plugins

        with scope(request, ws, services=STUDIO) as ctx:
            return ok(
                {"items": plugins.list_plugins(ctx.c, qualified_only=not all, ws=ctx.ws)}, request
            )

    @r.post(W + "/evaluators/plugins", status_code=201)
    def plugin_install(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        from anvil.rlgym.plugins import service as plugins

        with scope(request, ws) as ctx:
            manifest = body.get("manifest") or body
            return ok(
                idempotent(ctx, request, body, lambda: plugins.install(ctx, manifest)), request, 201
            )

    @r.post(W + "/evaluators/plugins/{pid}/{version}/test")
    def plugin_test(
        ws: str, pid: str, version: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        from anvil.rlgym.plugins import service as plugins

        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: plugins.test(ctx, pid, version)), request
            )

    @r.post(W + "/evaluators/plugins/{pid}/{version}/{target}")
    def plugin_state(
        ws: str,
        pid: str,
        version: str,
        target: str,
        request: Request,
        body: dict = Body(default_factory=dict),
    ):
        """Deprecate or revoke a plug-in version (impact report: GET /frameworks/{framework_version_id}/impact)."""
        from anvil.rlgym.plugins import service as plugins

        require(target in ("deprecate", "revoke"), "NOT_FOUND", "Unknown action")
        with scope(request, ws) as ctx:
            row = plugins.get_row(ctx.c, pid, version)
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: evaluators.framework_state(
                        ctx.c,
                        ctx.ws,
                        ctx.actor,
                        row["id"],
                        "deprecated" if target == "deprecate" else "revoked",
                        body.get("reason"),
                    ),
                ),
                request,
            )

    @r.get(W + "/catalog/rubrics")
    def rubric_registry(ws: str, request: Request):
        """The rubrics a Rubric verifier block may name (Studio's validate refuses others). Mock judge locally."""
        with scope(request, ws, services=STUDIO):
            return ok({"rubrics": verifier.RUBRICS}, request)

    @r.get(W + "/catalog/frameworks")
    def framework_list(ws: str, request: Request, q: str | None = None, state: str | None = None):
        with scope(request, ws, services=STUDIO) as ctx:
            sql, params = (
                """SELECT f.*, (SELECT count(*) FROM catalog.evaluator_configurations e WHERE e.workspace_id=%s
                               AND e.framework_version_id=f.id AND e.state<>'revoked') AS configurations
                             FROM catalog.framework_versions f WHERE true""",
                [ctx.ws],
            )
            if q:
                sql += " AND (f.id ILIKE %s OR f.runtime_id ILIKE %s)"
                params += [f"%{q}%"] * 2
            if state:
                sql += " AND f.state=%s"
                params.append(state)
            return ok(
                {
                    "items": ctx.c.execute(
                        sql + " ORDER BY f.runtime_id, f.version", params
                    ).fetchall()
                },
                request,
            )

    @r.get(W + "/frameworks/{fid}/impact")
    def framework_impact(ws: str, fid: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(evaluators.framework_impact(ctx.c, ctx.ws, fid), request)

    @r.post(W + "/frameworks/{fid}/deprecate")
    def framework_deprecate(
        ws: str, fid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: evaluators.framework_state(
                        ctx.c, ctx.ws, ctx.actor, fid, "deprecated", body.get("reason")
                    ),
                ),
                request,
            )

    @r.post(W + "/frameworks/{fid}/revoke")
    def framework_revoke(
        ws: str, fid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: evaluators.framework_state(
                        ctx.c, ctx.ws, ctx.actor, fid, "revoked", body.get("reason")
                    ),
                ),
                request,
            )

    # --- templates (A-03) ------------------------------------------------------------------------------------------
    @r.post(W + "/templates/validate")
    def template_validate(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws, services=STUDIO, people=False) as ctx:
            # D-018: validate is a check that writes nothing, and its answer depends on registry state that can change
            # (a configuration qualified since). It is re-evaluated on every call, never replayed from an earlier
            # answer under the same Idempotency-Key. The header is still required, as before.
            key = request.headers.get("idempotency-key")
            if not key or len(key) > 200:
                raise GymError(
                    "IDEMPOTENCY_KEY_REQUIRED",
                    "Idempotency-Key header required (maximum 200 characters)",
                )
            return ok(jsonable_encoder(templates.validate(ctx.c, ctx.ws, body)), request)

    @r.post(W + "/templates/known-case-tests")
    def template_kct(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws, services=STUDIO, people=False) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: templates.known_case_tests(ctx.c, ctx.ws, ctx.actor, body),
                ),
                request,
            )

    @r.post(W + "/templates/activations", status_code=201)
    def template_activate(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws, services=STUDIO, people=False) as ctx:
            compiled = "bundle_sha256" in body or "metric_protocol_ref" in body
            if compiled:
                ctx.c.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"compiled-activation:{ctx.ws}:{request.headers.get('idempotency-key')}",),
                )

            def run():
                # Both activation formats share the public (workspace, template, version) identity.
                template_key = (
                    f"template-version:{ctx.ws}:{body.get('template_id')}:{body.get('version')}"
                )
                ctx.c.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (template_key,)
                )
                if compiled:
                    from anvil.rlgym.v3 import compiled_bundle

                    prior = ctx.c.execute(
                        "SELECT 1 FROM catalog.template_activations WHERE workspace_id=%s AND template_id=%s AND version::text=%s",
                        (ctx.ws, str(body.get("template_id")), str(body.get("version"))),
                    ).fetchone()
                    require(
                        not prior, "CONFLICT", "Template version already has a legacy activation"
                    )
                    return compiled_bundle.activate(ctx.c, ctx.ws, ctx.actor, body)
                prior = ctx.c.execute(
                    "SELECT 1 FROM catalog.compiled_bundles WHERE workspace_id=%s AND template_id=%s AND version::text=%s",
                    (ctx.ws, str(body.get("template_id")), str(body.get("version"))),
                ).fetchone()
                require(not prior, "CONFLICT", "Template version already has a compiled activation")
                row, created = templates.activate(ctx.c, ctx.ws, ctx.actor, body)
                return {
                    "template_id": row["template_id"],
                    "version": row["version"],
                    "state": row["state"],
                    # The test channel, when the activation is on it (absent for a release).
                    **({"channel": row["channel"]} if row.get("channel") else {}),
                    "checks": row["checks"],
                    "created": created,
                }

            return ok(idempotent(ctx, request, body, run), request, 201)

    @r.get(W + "/templates")
    def template_list(
        ws: str,
        request: Request,
        q: str | None = None,
        state: str | None = None,
        page: int | None = None,
    ):
        with scope(request, ws, services=STUDIO) as ctx:
            out = paginate(
                templates.list_templates(
                    ctx.c, ctx.ws, q, state, include_compiled=ctx.actor.kind == "person"
                ),
                page,
            )
            if "page" in out:
                out["page"]["q"] = q or None
            return ok(out, request)

    @r.get(W + "/templates/{tid}/versions/{version}")
    def template_get(ws: str, tid: str, version: int, request: Request):
        with scope(request, ws, services=STUDIO) as ctx:
            compiled = ctx.c.execute(
                """SELECT receipt, bundle_sha256, envelope, artifacts FROM catalog.compiled_bundles
                   WHERE workspace_id=%s AND template_id=%s AND version=%s""",
                (ctx.ws, tid, version),
            ).fetchone()
            if compiled:
                from anvil.rlgym.v3 import compiled_bundle

                return ok(
                    compiled["receipt"]
                    if ctx.actor.kind == "service"
                    else compiled_bundle.review_view(compiled),
                    request,
                )
            return ok(templates.get_template(ctx.c, ctx.ws, tid, version), request)

    @r.get(W + "/templates/{tid}/versions/{version}/workflow")
    def template_workflow(ws: str, tid: str, version: int, request: Request):
        with scope(request, ws) as ctx:
            return ok(templates.get_template(ctx.c, ctx.ws, tid, version)["workflow"], request)

    # --- users (2.10 subset) -------------------------------------------------------------------------------------------
    @r.get(W + "/users")
    def user_list(ws: str, request: Request):
        with scope(request, ws) as ctx:
            profile_options = C4_PROFILES if c4_oidc() else (*C4_PROFILES, "viewer")
            return ok({"items": users.list_users(ctx), "profile_options": profile_options}, request)

    @r.patch(W + "/users/{uid}")
    def user_update(ws: str, uid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: users.update_user(ctx, uid, body)), request
            )

    @r.post(W + "/users/invitations", status_code=201)
    def user_invite(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: users.invite_user(ctx, body)), request, 201
            )

    @r.post(W + "/users/{uid}/remove")
    def user_remove(ws: str, uid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: users.remove_access(ctx, uid, body)), request
            )

    @r.get(W + "/users/{uid}/history")
    def user_history(ws: str, uid: str, request: Request):
        with scope(request, ws) as ctx:
            require(ctx.actor.profile == "admin", "FORBIDDEN", "Admin only")
            return ok({"items": users.access_history(ctx, uid)}, request)

    # --- registry (Studio → RL Gym) ------------------------------------------------------------------------------------
    @r.post("/api/v1/registry-events")
    async def registry_events(request: Request):
        raw = await request.body()
        verify_signature(request.headers, raw)
        event = json.loads(raw)
        if isinstance(event, dict) and "canonical_model" in event:
            receipt = await run_in_threadpool(
                grading_link_models.receive, event, request.headers.get("Idempotency-Key")
            )
            return ok(receipt, request, 202)
        if isinstance(event, dict) and ("publication" in event or "fit_status" in event):
            receipt = await run_in_threadpool(
                registry.receive_snapshot, event, request.headers.get("Idempotency-Key")
            )
            return ok(receipt, request, 202)
        require(
            event.get("type") and isinstance(event.get("data"), dict) and "seq" in event["data"],
            "VALIDATION_FAILED",
            "CloudEvent with data.seq required",
        )
        return ok(await run_in_threadpool(registry.receive, event), request, 202)

    @r.post("/api/v1/qualifications")
    def qualification_request(request: Request, body: dict = Body(default_factory=dict)):
        require(
            service_client(request) == "studio",
            "FORBIDDEN",
            "Only Studio's registry asks for qualification",
        )
        subject = body.get("subject") or {}
        require(
            subject.get("kind") == "environment_version" and subject.get("id"),
            "VALIDATION_FAILED",
            "subject.id required",
        )
        return ok(registry.qualify(subject["id"]), request, 202)

    @r.post("/api/v1/rlgym/dispatch")
    def dispatch(request: Request):
        """Local operator hook: deliver pending outbox rows now (the background dispatcher does this every 1.5 s)."""
        require(
            service_client(request) in ("studio", "adi-forge"), "FORBIDDEN", "Client key required"
        )
        return ok({"delivered": integrations.dispatch_once()}, request)

    @r.get(W + "/selection/preview")
    def selection_preview(
        ws: str,
        request: Request,
        contract_id: str,
        kind: str,
        seed_family: str | None = None,
        pinned_version_id: str | None = None,
    ):
        with scope(request, ws) as ctx:
            pick, code, reason = selection.resolve_environment(
                ctx.c,
                {
                    "contract_id": contract_id,
                    "kind": kind,
                    "seed_family": seed_family,
                    "pinned_version_id": pinned_version_id,
                },
            )
            return ok(
                {"selects": pick["id"] if pick else None, "code": code, "reason": reason}, request
            )


    # --- custom code (M3; EVALS-DESIGN section 5) -------------------------------------------------------------------
    from anvil.rlgym.catalog import custom_code

    C = W + "/custom-evaluators"

    @r.get(C + "/needs")
    def custom_needs(ws: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(custom_code.needs(ctx), request)

    @r.post(C, status_code=201)
    def custom_create(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: custom_code.create(ctx, body)), request, 201
            )

    @r.get(C + "/{eid}")
    def custom_view(ws: str, eid: UUID, request: Request):
        with scope(request, ws) as ctx:
            return ok(custom_code.view(ctx, eid), request)

    @r.post(C + "/{eid}/redraft", status_code=202)
    def custom_redraft(
        ws: str, eid: UUID, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: custom_code.redraft(ctx, eid, body)),
                request,
                202,
            )

    @r.post(C + "/{eid}/drafts", status_code=202)
    def custom_save_edits(
        ws: str, eid: UUID, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: custom_code.save_edits(ctx, eid, body)),
                request,
                202,
            )

    @r.post(C + "/{eid}/versions/{version}/checks")
    def custom_checks(ws: str, eid: UUID, version: int, request: Request):
        with scope(request, ws) as ctx:
            return ok(custom_code.run_checks(ctx, eid, version), request)

    @r.post(C + "/{eid}/versions/{version}/approval")
    def custom_approve(
        ws: str, eid: UUID, version: int, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: custom_code.approve(ctx, eid, version)),
                request,
            )

    @r.post(C + "/{eid}/versions/{version}/code-review")
    def custom_review(
        ws: str, eid: UUID, version: int, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: custom_code.review_code(ctx, eid, version)),
                request,
            )

    @r.post(C + "/{eid}/versions/{version}/example-confirmations")
    def custom_confirmations(
        ws: str, eid: UUID, version: int, request: Request, body: dict = Body(default_factory=dict)
    ):
        # Authoring relays each SME's own confirmation, under the SME's name (as with SME review decisions).
        with scope(request, ws, services=("adi-forge",), people=False) as ctx:
            return ok(custom_code.confirm_examples(ctx, eid, version, body), request)

    @r.get(C + "/{eid}/versions/{version}/notebook.ipynb")
    def custom_notebook(ws: str, eid: UUID, version: int, request: Request):
        with scope(request, ws) as ctx:
            document = custom_code.notebook(ctx, eid, version)
        name = f"custom-evaluator-{str(eid)[:8]}-v{version}.ipynb"
        return Response(
            json.dumps(document, indent=1),
            media_type="application/x-ipynb+json",
            headers={"content-disposition": f'attachment; filename="{name}"'},
        )

    @r.post(C + "/{eid}/versions/{version}/notebook/run")
    def custom_notebook_run(
        ws: str, eid: UUID, version: int, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(custom_code.notebook_run(ctx, eid, version, body), request)

    # ---- M4: LLM judges (wording), calibration and approval. All M4 routes are in this one block. ----
    from anvil.rlgym.judge import calibration as judge_calibration
    from anvil.rlgym.judge import readiness as judge_readiness
    from anvil.rlgym.judge.families import JUDGE_FAMILIES
    from anvil.rlgym.judge.providers import live_judge

    def _judge_admin(ctx):
        ctx.actor.require_person()
        require(ctx.actor.profile == "admin", "FORBIDDEN", "Admin only")

    @r.get(W + "/judges")
    def judges_list(ws: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(judge_readiness.judges_view(ctx), request)

    @r.get(W + "/judges/{jid}")
    def judge_detail(ws: str, jid: UUID, request: Request):
        with scope(request, ws) as ctx:
            return ok(judge_readiness.judge_view(ctx, jid), request)

    @r.post(W + "/judges/{jid}/calibrations", status_code=201)
    def judge_calibrate(ws: str, jid: UUID, request: Request, body: dict = Body(...)):
        """Run calibration for one judge family (calibration calls are always on; owner, 14 Dec)."""
        with scope(request, ws) as ctx:
            _judge_admin(ctx)
            family = body.get("family")
            require(family in JUDGE_FAMILIES, "VALIDATION_FAILED", "family must be anthropic or google")
            version = ctx.c.execute(
                "SELECT * FROM catalog.judge_versions WHERE workspace_id=%s AND id=%s", (ctx.ws, jid)
            ).fetchone()
            require(version, "NOT_FOUND", "Judge version not found")

            def run():
                row = judge_calibration.calibrate(
                    ctx.c, ctx.ws, version, family, live_judge(family), ctx.actor.name
                )
                return {"id": row["id"], "passed": row["passed"], "receipt": row["receipt"]}

            return ok(idempotent(ctx, request, {"jid": str(jid), **body}, run), request, 201)

    @r.post(W + "/judges/{jid}/approve")
    def judge_approve(ws: str, jid: UUID, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            def run():
                row = judge_calibration.approve(ctx, jid)
                return {"approved_by": row["actor_name"], "at": row["created_at"]}

            return ok(idempotent(ctx, request, {"jid": str(jid)}, run), request)

    return r
