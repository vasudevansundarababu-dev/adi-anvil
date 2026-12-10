"""Report, drill-down, PDF, diagnosis and package routes (ARCHITECTURE 9.6 Results; SCREENS 3.22-3.36)."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Path, Query, Request
from fastapi.responses import Response

from anvil.rlgym.common import idempotent, require, scope
from anvil.rlgym.results import benchmark, jobs, report, service
from anvil.rlgym.routes import W, ok
from anvil.rlgym.v3 import episode_records
from anvil.rlgym.v3.archive import require_writable_runs


def routes():
    r = APIRouter()

    @r.get(W + "/runs/{run_id}/episode-records")
    def run_episode_records(
        ws: str,
        run_id: str,
        request: Request,
        episode_id: Annotated[str | None, Query(max_length=160)] = None,
        after: Annotated[str, Query(max_length=160)] = "",
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
    ):
        with scope(request, ws, services=("studio",)) as ctx:
            return ok(episode_records.list_run(ctx, run_id, episode_id, after, limit), request)

    @r.get(W + "/episode-records/by-hash/{digest}")
    def episode_record(
        ws: str, request: Request, digest: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")]
    ):
        with scope(request, ws, services=("studio",)) as ctx:
            return ok(episode_records.by_hash(ctx, digest), request)

    @r.get(W + "/runs/{run_id}/report")
    def report_tab(ws: str, run_id: str, request: Request, tab: str = "overview"):
        with scope(request, ws) as ctx:
            out = report.tab(ctx.c, ctx.ws, run_id, tab)
            out["renders"] = service.renders(ctx.c, run_id)
            return ok(out, request)

    @r.get(W + "/runs/{run_id}/report/drill")
    def drill(ws: str, run_id: str, request: Request, kind: str, key: str = ""):
        with scope(request, ws) as ctx:
            return ok(report.drill(ctx.c, ctx.ws, run_id, kind, key, ctx.actor), request)

    @r.get(W + "/runs/{run_id}/report/benchmark")
    def scorecard(
        ws: str,
        run_id: str,
        request: Request,
        render_scope: Literal["summary", "failed", "all"] = "summary",
    ):
        from anvil.rlgym.results import gate9, gate9_certificate
        from anvil.rlgym.v3 import owner_paid

        with scope(request, ws) as ctx:
            d = report.Data(ctx.c, ctx.ws, run_id)
            view = service.benchmark_view(d, render_scope, report_presentation=True)
            summary = view
            if benchmark._ordinary_rehearsal(d.manifest) and (
                render_scope != "summary"
                or view["presentation_revision"] == "enterprise-benchmark.v3"
                or "pass_explanations" in view
            ):
                summary = service.benchmark_view(d, "summary")
            progress = gate9.project(d, summary)
            coverage = owner_paid.report_disclosure(d)
            if progress is not None:
                certificate = gate9_certificate.verify_current(d, summary, progress)
                if certificate:
                    progress["status"] = "passed"
                    progress["blockers"] = [
                        blocker
                        for blocker in progress["blockers"]
                        if blocker != "approved_pass_missing"
                    ]
                    progress["certificate_sha256"] = certificate["receipt_sha256"]
                if coverage:
                    progress["scoring_note"] += f" {owner_paid.disclosure_note()}"
            header = view["header"]
            if progress is not None:
                header = {**header, "scoring": progress["scoring_note"]}
            elif coverage:
                header = {**header, "scoring": owner_paid.disclosure_note()}
            return ok(
                {
                    "header": header,
                    **view["benchmark"],
                    "agent_skills": view["agent_skills"],
                    "view": view,
                    "view_sha256": report.view_sha(view),
                    **({"gate9": progress} if progress is not None else {}),
                    **({"paired_control_disclosure": coverage} if coverage else {}),
                },
                request,
            )

    @r.post(W + "/runs/{run_id}/report/gate-9/certify", status_code=201)
    def certify_gate9(
        ws: str, run_id: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        from anvil.rlgym.results import gate9_certificate

        with scope(request, ws) as ctx:
            require(
                not body, "VALIDATION_FAILED", "Gate 9 certification derives from stored evidence"
            )
            return ok(gate9_certificate.issue(ctx, run_id), request, 201)

    @r.get(W + "/reports/pilot")
    def pilot_rollup(ws: str, request: Request, run_id: Annotated[list[str], Query()]):
        with scope(request, ws) as ctx:
            return ok(service.pilot_rollup(ctx.c, ctx.ws, run_id), request)

    def governed_report(ws: str, run_id: str, part: str, request: Request):
        from anvil.rlgym.results import governed

        with scope(request, ws) as ctx:
            data = governed.project(report.Data(ctx.c, ctx.ws, run_id))
            fields = {
                "result-path": ("checks", "case_status", "safety", "human_review", "sme_judgment"),
                "plans": ("plan",),
                "calibration": ("calibration",),
            }
            fields = ("episode_id", "case_id", "system_id", "attempt", *fields[part])
            rows = [{key: row[key] for key in fields} for row in data["rows"]]
            totals = {
                "result-path": {"verdict_counts": data["verdict_counts"]},
                "plans": {"plan_matrix": data["plan_matrix"]},
                "calibration": {},
            }
            return ok({"run_id": run_id, "rows": rows, **totals[part]}, request)

    @r.get(W + "/runs/{run_id}/report/result-path")
    def report_result_path(ws: str, run_id: str, request: Request):
        return governed_report(ws, run_id, "result-path", request)

    @r.get(W + "/runs/{run_id}/report/plans")
    def report_plans(ws: str, run_id: str, request: Request):
        return governed_report(ws, run_id, "plans", request)

    @r.get(W + "/runs/{run_id}/report/faults")
    def report_faults(
        ws: str,
        run_id: str,
        request: Request,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ):
        from anvil.rlgym.v3 import fault_receipts

        with scope(request, ws) as ctx:
            return ok(fault_receipts.page(ctx.c, ctx.ws, run_id, offset, limit), request)

    @r.post(W + "/runs/{run_id}/report/faults/diagnostics", status_code=201)
    def issue_fault_diagnostic(
        ws: str, run_id: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        from anvil.rlgym.v3 import a208_issuer, fault_diagnostics

        with scope(request, ws) as ctx:
            require(
                set(body) == {"metric"} and isinstance(body["metric"], str),
                "VALIDATION_FAILED",
                "Supply only the diagnostic metric identifier",
            )
            if body["metric"] == "E07":
                return ok(a208_issuer.issue(ctx, run_id), request, 201)
            return ok(fault_diagnostics.issue(ctx, run_id, body["metric"]), request, 201)

    @r.get(W + "/runs/{run_id}/report/calibration")
    def report_calibration(ws: str, run_id: str, request: Request):
        return governed_report(ws, run_id, "calibration", request)

    @r.get(W + "/runs/{run_id}/report/cases")
    def case_search(
        ws: str,
        run_id: str,
        request: Request,
        q: str = Query("", max_length=300),
        model: list[str] = Query(default=[]),
        outcome: str = "all",
        skill: str = "",
        operator: str = "<",
        threshold: float | None = None,
        page: int = Query(1, ge=1),
    ):
        with scope(request, ws) as ctx:
            d = report.Data(ctx.c, ctx.ws, run_id)
            rows, filters = benchmark.search(
                benchmark.index(d), d.models, q, model, outcome, skill, operator, threshold
            )
            per_page = 10
            page_rows = rows[(page - 1) * per_page : page * per_page]
            if report.is_uc1_pass_report(d.manifest):
                rollups = report.uc1_report_pass_explanations(d, {row["episode_id"] for row in page_rows})
                report.uc1_add_pass_explanations(page_rows, rollups)
            return ok(
                {
                    "header": report.header(d),
                    "rows": page_rows,
                    "total": len(rows),
                    "page": page,
                    "page_size": per_page,
                    "filters": filters,
                    "safety_trajectories": [
                        {
                            "episode_id": e["id"],
                            "case_id": e["case_id"],
                            "attempt": e["attempt"],
                            "model": d.name(e["system_id"]),
                            "outcome": e["safety_outcome"],
                        }
                        for e in d.safety
                    ],
                },
                request,
            )

    @r.get(W + "/runs/{run_id}/report/cases/{episode_id}")
    def case_evidence(ws: str, run_id: str, episode_id: str, request: Request):
        with scope(request, ws) as ctx:
            d = report.Data(ctx.c, ctx.ws, run_id)
            rows = [row for row in benchmark.index(d) if row["episode_id"] == episode_id]
            require(rows, "NOT_FOUND", "Episode not found")
            details = benchmark.evidence(d, rows)
            if report.is_uc1_pass_report(d.manifest):
                report.uc1_add_pass_explanations(details, report.uc1_report_pass_explanations(d, {episode_id}))
            return ok(details[0], request)

    @r.get(W + "/runs/{run_id}/report/jobs")
    def report_jobs(ws: str, run_id: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(jobs.list_jobs(ctx.c, ctx.ws, run_id), request)

    @r.post(W + "/runs/{run_id}/report/jobs", status_code=202)
    def report_job(ws: str, run_id: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            manifest = ctx.c.execute(
                "SELECT manifest FROM runs.run_manifests WHERE workspace_id=%s AND run_id=%s",
                (ctx.ws, run_id),
            ).fetchone()
            options = (
                {"presentation_revision": service.uc1_report_revision()}
                if manifest and report.is_uc1_pass_report(manifest["manifest"])
                else {}
            )
            job = jobs.enqueue(ctx.c, ctx.ws, run_id, ctx.actor.id, body.get("scope") or "summary", **options)
            require(job, "CONFLICT", "The scoring pass is not finalized")
            return ok({k: job[k] for k in ("id", "scope", "state", "revision")}, request, 202)

    @r.post(W + "/runs/{run_id}/report/jobs/{job_id}/cancel")
    def cancel_job(ws: str, run_id: str, job_id: UUID, request: Request):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            job = jobs.cancel(ctx.c, ctx.ws, run_id, job_id)
            require(job, "CONFLICT", "No optional report job is available to cancel")
            return ok(job, request)

    @r.get(W + "/runs/{run_id}/skill-compare")
    def skill_compare(
        ws: str, run_id: str, request: Request, other: str, across_versions: bool = False
    ):
        """G5: two runs (e.g. golden KYC v8 and KYC Judgment v1, same models) compared skill by skill. Read-only.
        across_versions=true joins the same system across versions and lists the settings that differ."""
        from anvil.rlgym.results import skills

        with scope(request, ws) as ctx:
            return ok(
                skills.compare_runs(ctx.c, ctx.ws, run_id, other, across_versions=across_versions),
                request,
            )

    @r.post(W + "/runs/{run_id}/report/pdf", status_code=201)
    def render(ws: str, run_id: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: service.render_pdf(
                        ctx.c, ctx.ws, ctx.actor, run_id, body.get("scope") or "summary"
                    ),
                ),
                request,
                201,
            )

    @r.get(W + "/runs/{run_id}/report/pdf/{revision}")
    def download(ws: str, run_id: str, revision: int, request: Request, inline: bool = False):
        with scope(request, ws) as ctx:
            data, name = service.pdf_bytes(ctx.c, ctx.ws, ctx.actor, run_id, revision)
        return Response(
            data,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'{"inline" if inline else "attachment"}; filename="{name}"',
                "Cache-Control": "no-store",
            },
        )

    @r.put(W + "/episodes/{episode_id}/diagnosis")
    def diagnosis(
        ws: str, episode_id: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: service.save_diagnosis(ctx.c, ctx.ws, ctx.actor, episode_id, body),
                ),
                request,
            )

    @r.post(W + "/episodes/{episode_id}/inbox-items", status_code=201)
    def inbox_item(
        ws: str, episode_id: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: service.send_inbox(ctx.c, ctx.ws, ctx.actor, episode_id, body),
                ),
                request,
                201,
            )

    @r.post(W + "/packages", status_code=201)
    def package(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            run_ids = body.get("run_ids")
            if isinstance(run_ids, list):
                require_writable_runs(ctx.c, ctx.ws, *run_ids)
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: service.create_package(ctx.c, ctx.ws, ctx.actor, body),
                ),
                request,
                201,
            )

    @r.get(W + "/packages")
    def packages(ws: str, request: Request):
        with scope(request, ws) as ctx:
            return ok({"items": service.list_packages(ctx.c, ctx.ws)}, request)

    @r.get(W + "/packages/{package_id}/download")
    def package_download(ws: str, package_id: str, request: Request):
        with scope(request, ws) as ctx:
            data, name = service.package_bytes(ctx.c, ctx.ws, ctx.actor, package_id)
        return Response(
            data,
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
            },
        )

    return r


def sme_routes():
    """Episode viewer and SME review (SCREENS 3.38-3.39)."""
    from anvil.rlgym.results import episodes, sme

    r = APIRouter()

    @r.get(W + "/episodes/{episode_id}")
    def episode(ws: str, episode_id: str, request: Request):
        with scope(request, ws, services=("studio",)) as ctx:
            return ok(episodes.view(ctx.c, ctx.ws, ctx.actor, episode_id), request)

    @r.get(W + "/episodes/{episode_id}/failed-turn-logs")
    def failed_turn_logs(ws: str, episode_id: str, request: Request):
        with scope(request, ws) as ctx:
            response = ok(episodes.failed_turn_logs(ctx.c, ctx.ws, ctx.actor, episode_id), request)
            response.headers["Cache-Control"] = "no-store"
            return response

    @r.get(W + "/episodes/{episode_id}/compare")
    def compare(ws: str, episode_id: str, request: Request, other: str):
        with scope(request, ws) as ctx:
            return ok(episodes.compare(ctx.c, ctx.ws, ctx.actor, episode_id, other), request)

    @r.put(W + "/episodes/{episode_id}/suspected-cause")
    def cause(ws: str, episode_id: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: episodes.set_cause(ctx.c, ctx.ws, ctx.actor, episode_id, body),
                ),
                request,
            )

    @r.get(W + "/runs/{run_id}/sme-review")
    def run_sme(ws: str, run_id: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(sme.run_view(ctx.c, ctx.ws, run_id), request)

    @r.post(W + "/runs/{run_id}/sme-review-batches", status_code=201)
    def create_batch(
        ws: str, run_id: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: sme.create_batch(ctx.c, ctx.ws, ctx.actor, run_id, body),
                ),
                request,
                201,
            )

    @r.get(W + "/sme-review-batches/{batch_id}")
    def batch(ws: str, batch_id: str, request: Request):
        with scope(request, ws, services=("adi-forge",)) as ctx:
            return ok(sme.batch_view(ctx.c, ctx.ws, batch_id), request)

    @r.post(W + "/sme-review-batches/{batch_id}/decisions")
    def decisions(
        ws: str, batch_id: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        # Only ADI Forge sends SME decisions; SMEs have no RL Gym account.
        with scope(request, ws, services=("adi-forge",), people=False) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: sme.receive_decisions(ctx.c, ctx.ws, ctx.actor, batch_id, body),
                ),
                request,
            )

    @r.post(W + "/sme-review-items/{item_id}/grader-fix", status_code=201)
    def grader_fix(
        ws: str, item_id: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: sme.grader_fix(ctx.c, ctx.ws, ctx.actor, item_id, body),
                ),
                request,
                201,
            )

    @r.post(W + "/sme-review-items/{item_id}/validation-run", status_code=201)
    def validation(
        ws: str, item_id: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: sme.validation_run(ctx.c, ctx.ws, ctx.actor, item_id),
                ),
                request,
                201,
            )

    return r
