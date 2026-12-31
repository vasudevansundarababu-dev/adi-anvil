"""Suite routes (ARCHITECTURE 9.6 Suites)."""

from fastapi import APIRouter, Request

from anvil.rlgym.common import idempotent, scope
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



    @r.get(W + "/suite-versions/{sv}/coverage")
    def coverage(ws: str, sv: str, request: Request):
        with scope(request, ws) as ctx:
            v = service.view(ctx.c, ctx.ws, sv)
            return ok(
                {"tasks": v["tasks"], "cells": v["cells"], "criteria": len(v["criteria"])}, request
            )










    return r
