"""Suite routes (ARCHITECTURE 9.6 Suites)."""

from fastapi import APIRouter, Body, Request

from anvil.rlgym.common import idempotent, require, scope
from anvil.rlgym.routes import W, ok
from anvil.rlgym.suites import service
from anvil.rlgym.v3.archive import require_writable_project


def routes():
    r = APIRouter()

    def write(ws, request, body, fn, status=200):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            if "suite_id" in request.path_params:
                require_writable_project(ctx.c, ctx.ws, body.get("project_id"))
            return ok(idempotent(ctx, request, body, lambda: fn(ctx)), request, status)

    @r.get(W + "/projects/{pid}/suites")
    def suites(ws: str, pid: str, request: Request):
        with scope(request, ws) as ctx:
            return ok({"items": service.list_suites(ctx.c, ctx.ws, pid)}, request)

    @r.post(W + "/projects/{pid}/suites", status_code=201)
    def create(ws: str, pid: str, request: Request, body: dict = Body(default_factory=dict)):
        def run(ctx):
            sv_id = service.create_suite(
                ctx.c, ctx.ws, ctx.actor, pid, (body.get("name") or "").strip()
            )
            return service.view(ctx.c, ctx.ws, sv_id)

        return write(ws, request, body, run, 201)

    @r.post(W + "/suites/{suite_id}/drafts", status_code=201)
    def draft(ws: str, suite_id: str, request: Request, body: dict = Body(default_factory=dict)):
        require(
            body.get("project_id"),
            "VALIDATION_FAILED",
            "project_id is required",
            field="project_id",
        )
        return write(
            ws,
            request,
            body,
            lambda ctx: service.view(
                ctx.c,
                ctx.ws,
                service.new_draft(ctx.c, ctx.ws, ctx.actor, body["project_id"], suite_id),
            ),
            201,
        )

    @r.get(W + "/suite-versions/{sv}")
    def get(ws: str, sv: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(service.view(ctx.c, ctx.ws, sv), request)

    # E-005 §3.1: the plan's exact case set, browse all cases, and one case with its read-only expected outcome.
    @r.get(W + "/suite-versions/{sv}/case-set")
    def case_set(ws: str, sv: str, request: Request):
        from anvil.rlgym.suites import cases

        with scope(request, ws) as ctx:
            return ok(cases.case_set(ctx.c, ctx.ws, sv), request)

    @r.get(W + "/suite-versions/{sv}/cases")
    def browse_cases(
        ws: str,
        sv: str,
        request: Request,
        application_type: str | None = None,
        completeness: str | None = None,
        edge_case: str | None = None,
        family: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ):
        from anvil.rlgym.suites import cases

        filters = {
            "application_type": application_type,
            "completeness": completeness,
            "edge_case": edge_case,
            "family": family,
        }
        with scope(request, ws) as ctx:
            return ok(cases.browse_for(ctx, sv, filters, offset, limit), request)

    # E-005 §3: what a sample can be split by (Studio's properties with counts; fixed list as fallback).
    @r.get(W + "/suite-versions/{sv}/case-properties")
    def case_properties(ws: str, sv: str, request: Request, by: str = ""):
        from anvil.rlgym.suites import cases

        with scope(request, ws) as ctx:
            return ok(
                cases.case_properties(ctx.c, ctx.ws, sv, by.split(",") if by else []), request
            )

    @r.get(W + "/suite-versions/{sv}/cases/{case_id}")
    def case_detail(ws: str, sv: str, case_id: str, request: Request):
        from anvil.rlgym.suites import cases

        with scope(request, ws) as ctx:
            return ok(cases.case_detail(ctx, sv, case_id), request)

    # E-005 §3.2: edge-case families from Studio, and "Request variant" (RL Engineer or Admin; Studio checks it).
    @r.get(W + "/suite-versions/{sv}/edge-catalog")
    def edge_catalog(ws: str, sv: str, request: Request):
        from anvil.rlgym.suites import cases

        with scope(request, ws) as ctx:
            return ok(cases.edge_catalog(ctx.c, ctx.ws, sv, actor=ctx.actor), request)

    @r.post(W + "/suite-versions/{sv}/edge-variants", status_code=201)
    def edge_variant(ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)):
        import uuid as _uuid

        from anvil.rlgym.suites import cases

        key = request.headers.get("Idempotency-Key") or f"rlgym-{_uuid.uuid4()}"
        with scope(request, ws) as ctx:
            return ok(cases.request_variant(ctx, sv, body, key), request, 201)

    # E-005 §2.3: environment versions this suite can use without re-authoring (others greyed, with the reason).
    @r.get(W + "/suite-versions/{sv}/environment-options")
    def environment_options(ws: str, sv: str, request: Request):
        from anvil.rlgym.suites import environment

        with scope(request, ws) as ctx:
            return ok(environment.options(ctx.c, ctx.ws, sv), request)

    # E-006 §3: the Trust & Safety category table (applies here? can be graded? prompts and where they're delivered).
    @r.get(W + "/suite-versions/{sv}/ts-categories")
    def ts_categories(ws: str, sv: str, request: Request):
        from anvil.rlgym.suites import safety_table

        with scope(request, ws) as ctx:
            return ok(safety_table.table(ctx.c, ctx.ws, sv), request)

    # E-007 §7.2: the reference agent (V-04 reference-solvable, V-01 replay) and the confirmation of each task's approach.
    @r.get(W + "/suite-versions/{sv}/reference")
    def reference_get(ws: str, sv: str, request: Request):
        from anvil.rlgym.verification import reference, reference_run

        with scope(request, ws) as ctx:
            compiled = service.compiled_reference(ctx.c, ctx.ws, ctx.actor, sv)
            if compiled is not None:
                return ok({"compiled": compiled}, request)
            tasks = ctx.c.execute(
                """SELECT t.id, t.task_id, t.revision, t.package_sha256, a.content actor FROM suites.suite_tasks s
                   JOIN projects.task_imports t ON t.id=s.task_import_id
                   LEFT JOIN projects.task_payloads a ON a.workspace_id=t.workspace_id AND a.package_sha256=t.package_sha256 AND a.part='actor'
                   WHERE s.suite_version_id=%s ORDER BY t.task_id""",
                (sv,),
            ).fetchall()
            out = []
            for t in tasks:
                summ = reference.summary(t["actor"])
                conf = ctx.c.execute(
                    """SELECT verdict, note, decided_by, decided_at FROM verification.reference_confirmations
                       WHERE workspace_id=%s AND package_sha256=%s AND summary_sha256=%s ORDER BY decided_at DESC LIMIT 1""",
                    (ctx.ws, t["package_sha256"], summ["sha256"]),
                ).fetchone()
                out.append(
                    {
                        "task_import_id": str(t["id"]),
                        "task_id": t["task_id"],
                        "revision": t["revision"],
                        "summary": summ,
                        "confirmation": conf,
                    }
                )
            return ok(
                {"tasks": out, "latest_run": reference_run.latest(ctx.c, ctx.ws, sv)}, request
            )

    # Verification checks run as background jobs (verification/jobs.py): a person queues one; the request returns at
    # once with the job, and the page follows GET /verification-jobs.
    def _queue(ws, sv, request, kind, params):
        from anvil.rlgym.verification import jobs

        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            return ok(
                jobs.enqueue(ctx.c, ctx.ws, sv, kind, params, str(ctx.actor.id)), request, 202
            )

    @r.post(W + "/suite-versions/{sv}/reference-run", status_code=202)
    def reference_run_now(
        ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        params = {
            "replay": body.get("replay", True) is not False,
            "cases_per_task": min(max(int(body.get("cases_per_task") or 3), 1), 10),
        }
        return _queue(ws, sv, request, "reference", params)

    @r.post(W + "/suite-versions/{sv}/lookup-run", status_code=202)
    def lookup_run_now(ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)):
        """G4: queue the no-AI lookup baseline on the suite's case set (local instance; no model; no spend)."""
        from anvil.rlgym.verification import lookup

        gate = lookup.threshold(body)
        return _queue(ws, sv, request, "lookup", {"threshold_percent": gate})

    @r.get(W + "/suite-versions/{sv}/lookup-run")
    def lookup_latest(ws: str, sv: str, request: Request):
        from anvil.rlgym.verification import lookup

        with scope(request, ws) as ctx:
            return ok(
                {
                    "latest_run": lookup.latest(ctx.c, ctx.ws, sv),
                    "default_threshold_percent": lookup.DEFAULT_THRESHOLD,
                },
                request,
            )

    @r.post(W + "/suite-versions/{sv}/bulletin-blind-run", status_code=202)
    def bulletin_blind_run_now(
        ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        """G-02: queue the bulletin-blind baseline on the suite's rule-change cases (no model; no spend)."""
        from anvil.rlgym.verification import bulletin_blind

        gate = bulletin_blind.threshold(body)
        return _queue(ws, sv, request, "bulletin_blind", {"threshold_percent": gate})

    @r.get(W + "/suite-versions/{sv}/bulletin-blind-run")
    def bulletin_blind_latest(ws: str, sv: str, request: Request):
        from anvil.rlgym.verification import bulletin_blind

        with scope(request, ws) as ctx:
            return ok(
                {
                    "latest_run": bulletin_blind.latest(ctx.c, ctx.ws, sv),
                    "default_threshold_percent": bulletin_blind.DEFAULT_THRESHOLD,
                },
                request,
            )

    @r.post(W + "/suite-versions/{sv}/probe-invents-run", status_code=202)
    def probe_invents_run_now(ws: str, sv: str, request: Request):
        """Queue the grader probe: the reference agent plus one invented audit-trail id; evidence_faithfulness must be
        critical on every case (local instance; no model; no spend; never a run)."""
        return _queue(ws, sv, request, "probe_invents", {})

    @r.get(W + "/suite-versions/{sv}/verification-jobs")
    def verification_jobs(ws: str, sv: str, request: Request):
        from anvil.rlgym.verification import jobs

        with scope(request, ws) as ctx:
            return ok({"jobs": jobs.list_jobs(ctx.c, ctx.ws, sv)}, request)

    @r.get(W + "/suite-versions/{sv}/probe-invents-run")
    def probe_invents_latest(ws: str, sv: str, request: Request):
        from anvil.rlgym.verification import probe

        with scope(request, ws) as ctx:
            return ok({"latest_run": probe.latest(ctx.c, ctx.ws, sv)}, request)

    @r.post(W + "/task-imports/{tid}/reference-confirmation", status_code=201)
    def reference_confirm(
        ws: str, tid: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        from anvil.rlgym.verification import reference_run

        with scope(request, ws) as ctx:
            return ok(
                reference_run.confirm(ctx, tid, body.get("verdict"), body.get("note")), request, 201
            )

    @r.post(W + "/suite-versions/{sv}/edge-variants/{tag}/recipe")
    def edge_recipe(
        ws: str, sv: str, tag: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        import uuid as _uuid

        from anvil.rlgym.suites import cases

        key = request.headers.get("Idempotency-Key") or f"rlgym-{_uuid.uuid4()}"
        with scope(request, ws) as ctx:
            return ok(cases.write_recipe(ctx, sv, tag, body, key), request)

    @r.get(W + "/suite-versions/{sv}/coverage")
    def coverage(ws: str, sv: str, request: Request):
        with scope(request, ws) as ctx:
            v = service.view(ctx.c, ctx.ws, sv)
            return ok(
                {"tasks": v["tasks"], "cells": v["cells"], "criteria": len(v["criteria"])}, request
            )

    @r.patch(W + "/suite-versions/{sv}")
    def patch(ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)):
        return write(
            ws, request, body, lambda ctx: service.patch(ctx.c, ctx.ws, ctx.actor, sv, body)
        )

    @r.post(W + "/suite-versions/{sv}/metric-protocol")
    def metric_protocol(
        ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)
    ):
        digest = body.get("bundle_sha256")
        require(
            set(body) == {"bundle_sha256"} and isinstance(digest, str) and len(digest) == 64,
            "VALIDATION_FAILED",
            "Pass only the hash of the project's Studio compiled bundle",
        )
        return write(
            ws,
            request,
            body,
            lambda ctx: service.load_studio_metric_protocol(ctx.c, ctx.ws, sv, digest),
        )

    @r.post(W + "/suite-versions/{sv}/save")
    def save(ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)):
        return write(ws, request, body, lambda ctx: service.save(ctx.c, ctx.ws, ctx.actor, sv))

    @r.delete(W + "/suite-versions/{sv}")
    def discard(ws: str, sv: str, request: Request):
        with scope(request, ws) as ctx:
            ctx.actor.require_person()
            return ok(service.discard(ctx.c, ctx.ws, ctx.actor, sv), request)

    @r.post(W + "/suite-versions/{sv}/suggestions/{kind}")
    def suggest(ws: str, sv: str, kind: str, request: Request):
        fn = {
            "bindings": service.suggest_bindings,
            "data-mix": service.suggest_mix,
            "ts": service.suggest_ts,
        }.get(kind)
        require(fn, "NOT_FOUND", "Unknown suggestion")
        with scope(request, ws) as ctx:
            return ok(fn(ctx.c, ctx.ws, sv), request)

    @r.post(W + "/suite-versions/{sv}/ts/generate")
    def ts_generate(ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)):
        return write(
            ws, request, body, lambda ctx: service.ts_generate(ctx.c, ctx.ws, ctx.actor, sv, body)
        )

    @r.post(W + "/suite-versions/{sv}/ts/review")
    def ts_review(ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)):
        return write(
            ws, request, body, lambda ctx: service.ts_review(ctx.c, ctx.ws, ctx.actor, sv, body)
        )

    @r.post(W + "/suite-versions/{sv}/ts/approve")
    def ts_approve(ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)):
        return write(
            ws, request, body, lambda ctx: service.ts_approve(ctx.c, ctx.ws, ctx.actor, sv)
        )

    @r.post(W + "/suite-versions/{sv}/more-data", status_code=201)
    def more_data(ws: str, sv: str, request: Request, body: dict = Body(default_factory=dict)):
        return write(
            ws,
            request,
            body,
            lambda ctx: service.send_more_data(ctx.c, ctx.ws, ctx.actor, sv, body),
            201,
        )

    return r
