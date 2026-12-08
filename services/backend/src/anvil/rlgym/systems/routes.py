"""Systems routes (ARCHITECTURE 9.6, Admin: models and keys)."""

from uuid import UUID

from fastapi import APIRouter, Body, Request

from anvil.rlgym.admin import personal_tokens
from anvil.rlgym.common import idempotent, paginate, scope
from anvil.rlgym.routes import W, ok
from anvil.rlgym.systems import service


def routes():
    r = APIRouter()

    @r.get(W + "/systems")
    def systems(
        ws: str,
        request: Request,
        q: str | None = None,
        kind: str | None = None,
        status: str | None = None,
        page: int | None = None,
    ):
        with scope(request, ws) as ctx:
            out = paginate(
                service.list_systems(ctx, q, kind, status), page
            )  # B (searched by list_systems)
            if "page" in out:
                out["page"]["q"] = q or None
            return ok({**out, "live_enabled": service.live_enabled()}, request)

    # Owner, 26 Nov: pre-filled forms (suggestions only; nothing is saved). Before /systems/{sid} so it isn't a model id.
    @r.get(W + "/systems/form-defaults")
    def form_defaults(
        ws: str,
        request: Request,
        provider: str,
        model_id: str | None = None,
        max_input: int | None = None,
        max_total: int | None = None,
    ):
        from anvil.rlgym.systems import prefill

        with scope(request, ws) as ctx:
            d = prefill.model_defaults(ctx.c, ctx.ws, provider, model_id)
            if provider == "huggingface":
                d["clamp"] = prefill.clamp_output(
                    d["params"]["max_output_tokens"], max_input, max_total
                )
                d["params"]["max_output_tokens"] = d["clamp"]["max_output_tokens"]
            return ok(d, request)

    # vLLM endpoint (26 Nov): its whole context from /v1/models max_model_len, for the New-model clamp. A GET to the
    # owner's allowlisted endpoint, no inference; asleep → a clear error (Test now wakes it). Admins and RL Engineers.
    @r.get(W + "/systems/endpoint-limits")
    def endpoint_limits(ws: str, request: Request, endpoint_url: str):
        from anvil.rlgym.common import GymError

        with scope(request, ws) as ctx:
            if ctx.actor.profile not in ("admin", "rl_engineer"):
                raise GymError("FORBIDDEN", "Admins and RL Engineers read endpoint limits")
            g = service.GATEWAY_FACTORY()
            return ok(g.hf_limits({"endpoint_url": endpoint_url, "engine": "vllm"}), request)

    @r.get(W + "/live/approval-defaults")
    def approval_defaults(ws: str, request: Request, provider: str, model_id: str):
        from anvil.rlgym.systems import prefill

        with scope(request, ws):
            return ok(prefill.approval_defaults(provider, model_id), request)

    @r.post(W + "/systems", status_code=201)
    def create(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: service.create_system(ctx, body)),
                request,
                201,
            )

    @r.get(W + "/live/approvals")
    def live_approvals(
        ws: str,
        request: Request,
        q: str | None = None,
        state: str | None = None,
        page: int | None = None,
    ):
        """Live approvals with spend so far (people only). No key or secret is ever part of this. B: search by id,
        provider, model or state; filter by state (active, revoked, expired); pages of 25 when `page` is given."""
        from anvil.rlgym.live import approvals

        with scope(request, ws, services=(), people=True) as ctx:
            rows = approvals.list_all(ctx.c, ctx.ws)
            if state:
                rows = [r for r in rows if r["state"] == state]
            out = paginate(rows, page, q, ("id", "provider", "model_id", "state", "approved_by"))
            return ok({**out, "live_enabled": service.live_enabled()}, request)

    @r.post(W + "/live/approvals", status_code=201)
    def live_approve(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        from anvil.rlgym.live import approvals

        with scope(request, ws, services=(), people=True) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: approvals.create(ctx, body)), request, 201
            )

    @r.post(W + "/live/approvals/{aid}/revoke")
    def live_revoke(ws: str, aid: str, request: Request, body: dict = Body(default_factory=dict)):
        from anvil.rlgym.live import approvals

        with scope(request, ws, services=(), people=True) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: approvals.revoke(ctx, aid, body)), request
            )

    @r.get(W + "/systems/{sid}")
    def get(ws: str, sid: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(service.get_system(ctx, sid), request)

    @r.post(W + "/systems/{sid}/versions", status_code=201)
    def version(ws: str, sid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: service.new_version(ctx, sid, body)),
                request,
                201,
            )

    @r.post(W + "/systems/{sid}/versions/{v}/probe")
    def probe(ws: str, sid: str, v: int, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: service.probe_system(ctx, sid, v)), request
            )

    @r.post(W + "/systems/{sid}/disable")
    def disable(ws: str, sid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(
                    ctx,
                    request,
                    body,
                    lambda: service.set_enabled(ctx, sid, False, body.get("reason")),
                ),
                request,
            )

    @r.post(W + "/systems/{sid}/enable")
    def enable(ws: str, sid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: service.set_enabled(ctx, sid, True)), request
            )

    @r.get(W + "/hf/models/{repo:path}/revisions/latest")
    def hf_latest(ws: str, repo: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(service.hf_latest(ctx, repo), request)

    @r.get(W + "/model-sets")
    def model_sets(ws: str, request: Request):
        with scope(request, ws) as ctx:
            return ok({"items": service.list_model_sets(ctx)}, request)

    @r.post(W + "/model-sets", status_code=201)
    def save_set(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: service.save_model_set(ctx, body)),
                request,
                201,
            )

    @r.get(W + "/keys")
    def keys(
        ws: str,
        request: Request,
        provider: str | None = None,
        q: str | None = None,
        page: int | None = None,
    ):
        with scope(request, ws) as ctx:
            # B: search over the public (masked) fields only.
            out = paginate(
                service.list_keys(ctx, provider),
                page,
                q,
                ("id", "name", "provider", "status", "last4"),
            )
            return ok({**out, "live_enabled": service.live_enabled()}, request)

    @r.post(W + "/keys", status_code=201)
    def add_key(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            # The idempotency record never hashes or stores the secret, only the public response.
            public = {k: v for k, v in body.items() if k != "secret"}
            return ok(
                idempotent(ctx, request, public, lambda: service.add_key(ctx, body)), request, 201
            )

    @r.post(W + "/keys/{kid}/rotate")
    def rotate(ws: str, kid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            public = {k: v for k, v in body.items() if k != "secret"}
            return ok(
                idempotent(ctx, request, public, lambda: service.rotate_key(ctx, kid, body)),
                request,
            )

    @r.post(W + "/keys/{kid}/test")
    def test(ws: str, kid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(idempotent(ctx, request, body, lambda: service.test_key(ctx, kid)), request)

    @r.post(W + "/keys/{kid}/revoke")
    def revoke(ws: str, kid: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            return ok(
                idempotent(ctx, request, body, lambda: service.revoke_key(ctx, kid, body)), request
            )

    @r.get(W + "/personal-api-tokens")
    def personal_token_list(ws: str, request: Request):
        with scope(request, ws) as ctx:
            return ok(personal_tokens.list_tokens(ctx), request)

    @r.post(W + "/personal-api-tokens", status_code=201)
    def personal_token_issue(ws: str, request: Request, body: dict = Body(default_factory=dict)):
        with scope(request, ws) as ctx:
            response = ok(personal_tokens.issue(ctx, request, body), request, 201)
            response.headers["Cache-Control"] = "no-store"
            return response

    @r.post(W + "/personal-api-tokens/{token_id}/revoke")
    def personal_token_revoke(
        ws: str, token_id: UUID, request: Request, body: dict = Body(default_factory=dict)
    ):
        with scope(request, ws) as ctx:
            return ok(personal_tokens.revoke(ctx, request, body, token_id), request)

    return r
