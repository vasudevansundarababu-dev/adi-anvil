"""Run routes (ARCHITECTURE 9.6 Runs; SCREENS 3.17-3.21). Studio's Human Review preview reads runs through the same
read endpoints with its client key; it can never start, cancel or re-score."""

from fastapi import APIRouter, Body, Request

from anvil.rlgym.common import idempotent, scope
from anvil.rlgym.routes import W, ok
from anvil.rlgym.runs import service

READERS = ("studio",)


def routes():
    r = APIRouter()

    @r.get(W + "/runs")
    def runs(
        ws: str,
        request: Request,
        state: str | None = None,
        q: str | None = None,
        project: str | None = None,
    ):
        with scope(request, ws, services=READERS) as ctx:
            return ok({"items": service.list_runs(ctx, state, q, project)}, request)

    @r.get(W + "/runs/{run_id}")
    def run(ws: str, run_id: str, request: Request):
        with scope(request, ws, services=READERS) as ctx:
            return ok(service.get_run(ctx, run_id), request)

    # E-007 phase 1 (shadow): the run's verification report (reports only; blocks nothing).
    @r.get(W + "/runs/{run_id}/verification")
    def verification_get(ws: str, run_id: str, request: Request):
        from anvil.rlgym.verification import service as verification

        with scope(request, ws, services=READERS) as ctx:
            service._run(ctx, run_id)  # the same access check as the run page
            return ok({"report": verification.latest(ctx.c, ctx.ws, run_id)}, request)

    @r.get(W + "/runs/{run_id}/episodes")
    def episodes(
        ws: str,
        run_id: str,
        request: Request,
        system: str | None = None,
        state: str | None = None,
        kind: str | None = None,
        verdict: str | None = None,
        stratum: str | None = None,
        q: str | None = None,
        page: int = 1,
        size: int = 50,
    ):
        with scope(request, ws, services=READERS) as ctx:
            return ok(
                service.episodes(ctx, run_id, system, state, kind, verdict, stratum, q, page, size),
                request,
            )

    @r.get(W + "/runner-settings")
    def runner_settings(ws: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(service.runner_settings(ctx), request)

    @r.patch(W + "/runner-settings")
    def set_runner_settings(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: service.set_runner_settings(ctx, body)),
                request,
            )

    return r
