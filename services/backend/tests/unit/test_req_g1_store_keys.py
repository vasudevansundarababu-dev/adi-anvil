"""G1 keys (owner, 20 Dec 2026): a live call takes its key from RL Gym → Admin → Keys (the encrypted workspace store).

Scratch Postgres (M4_GYM_SCRATCH_ADMIN_URL), a temporary key store and a fake provider transport: no network. The
secret below is a made-up test value; no real key is read, set or sent anywhere.
"""

import json
from uuid import uuid4

import pytest
from test_req_m4_llm_judge_store import ADMIN_URL

pytest_plugins = ("test_req_m4_llm_judge_store",)
pytestmark = pytest.mark.skipif(
    not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres"
)

import httpx  # noqa: E402
import m6_scratch as fx  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402
from test_req_g1_live_suite_runs import JUDGES, FakeModel, _approve, _preview, _start  # noqa: E402

from anvil import workspace_secrets  # noqa: E402
from anvil.rlgym.common import GymError  # noqa: E402
from anvil.rlgym.judge import providers  # noqa: E402
from anvil.rlgym.live import gateway  # noqa: E402
from anvil.rlgym.suite_runs import service as suite_runs  # noqa: E402
from anvil.rlgym.systems import service as systems  # noqa: E402
from anvil.rlgym.v3 import eval_plan  # noqa: E402

MODEL = "claude-fixture-agent-1"


@pytest.fixture(autouse=True)
def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _attempt: False)
    tmp_path.chmod(0o700)
    monkeypatch.setattr(workspace_secrets, "ROOT", tmp_path)  # a throwaway encrypted store
    monkeypatch.setattr(workspace_secrets, "CLOUD", False)
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    # No start-up key anywhere: only the store can supply one.
    monkeypatch.setattr(gateway, "key_source", lambda _name: (False, "secret_missing"))
    monkeypatch.setattr(providers, "configured_judges", lambda: JUDGES)


def _secret():
    return "sk-ant-fixture-" + uuid4().hex  # made up for this test


def _add_key(project, secret):
    with fx.ctx_for(project["workspace"]) as ctx:
        return systems.add_key(ctx, {"provider": "anthropic", "name": f"Bench {uuid4().hex[:4]}", "secret": secret})


def _register(project, key_id):
    system_id = f"fx-store-{uuid4().hex[:6]}"
    with fx.ctx_for(project["workspace"]) as ctx:
        if key_id.startswith("key-fx-"):
            ctx.c.execute(
                """INSERT INTO systems.provider_keys(id,workspace_id,provider,name,kind,scope,is_default,secret_ref,
                   last4,status,rotated_by) VALUES (%s,%s,'anthropic','Scratch, no secret','none','workspace_default',
                   false,'fixture:no-secret','none','untested','fixture') ON CONFLICT DO NOTHING""",
                (key_id, ctx.ws),
            )
        ctx.c.execute(
            """INSERT INTO systems.systems(workspace_id,system_id,name,kind,setup_state,synthetic)
               VALUES (%s,%s,'Fixture store model','frontier','ready',false)""", (ctx.ws, system_id))
        ctx.c.execute(
            """INSERT INTO systems.system_versions(workspace_id,system_id,version,kind,provider,model_id,key_id,serving,
               params,limits,config_sha256,created_by) VALUES (%s,%s,1,'frontier','anthropic',%s,%s,%s,%s,%s,%s,'fx')""",
            (ctx.ws, system_id, MODEL, key_id, Jsonb({"mode": "provider_api"}),
             Jsonb({"max_output_tokens": 512, "temperature": 0}),
             Jsonb({"rpm": 60000, "spend_per_episode_usd": 0.5}), uuid4().hex + uuid4().hex),
        )
    return {"system_id": system_id, "version": 1}


class Recording(FakeModel):
    """The fake provider, also keeping the key header each request carried."""

    def __init__(self, procedure):
        super().__init__(procedure)
        self.keys = []

    def __call__(self, request):
        self.keys.append(request.headers.get("x-api-key"))
        return super().__call__(request)


def _project(monkeypatch):
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    fx.use_fixture_runtime(monkeypatch, procedure)
    return procedure, project


@pytest.mark.usefixtures("scratch")
def test_req_g1_the_store_key_is_the_one_sent_and_never_leaks(monkeypatch, caplog):
    caplog.set_level("DEBUG")
    procedure, project = _project(monkeypatch)
    secret = _secret()
    key = _add_key(project, secret)
    assert secret not in json.dumps(key, default=str)  # the screen gets the last four only
    model = _register(project, key["id"])
    approval = _approve(project, "anthropic", MODEL)
    seen = _preview(project, model)
    assert seen["blockers"] == []
    run = _start(project, model, confirm=seen["confirm"])
    fake = Recording(procedure)
    suite_runs.tick(gateway=gateway.Gateway(transport=httpx.MockTransport(fake)))  # no credentials: the store's
    assert fake.keys and set(fake.keys) == {secret}
    with fx.ctx_for(project["workspace"]) as ctx:
        calls = ctx.c.execute("SELECT * FROM systems.live_calls WHERE run_id=%s", (str(run["id"]),)).fetchall()
        episodes = ctx.c.execute("SELECT * FROM results.v4_episodes WHERE run_id=%s", (run["id"],)).fetchall()
        stored = ctx.c.execute("SELECT * FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()
        summary = suite_runs.get_run(ctx, run["id"])
        audit = ctx.c.execute("SELECT * FROM admin.audit_events WHERE workspace_id=%s", (ctx.ws,)).fetchall()
    assert len(calls) == len(fake.keys) and all(c["approval_id"] == approval["id"] for c in calls)
    assert all(e["state"] == "played" for e in episodes)
    assert any(a["action"] == "key.added" for a in audit)
    for blob in (calls, episodes, stored, summary, run, seen, audit, caplog.text):
        assert secret not in json.dumps(blob, default=str)


@pytest.mark.usefixtures("scratch")
def test_req_g1_a_revoked_key_is_refused_before_any_call(monkeypatch):
    procedure, project = _project(monkeypatch)
    key = _add_key(project, _secret())
    model = _register(project, key["id"])
    _approve(project, "anthropic", MODEL)
    with fx.ctx_for(project["workspace"]) as ctx:
        ctx.c.execute("UPDATE systems.provider_keys SET status='revoked', is_default=false WHERE id=%s", (key["id"],))
    assert any("revoked" in b for b in _preview(project, model)["blockers"])
    fake = Recording(procedure)
    gw = gateway.Gateway(transport=httpx.MockTransport(fake)).use_store(project["workspace"],
                                                                         {"anthropic": key["id"]})
    with pytest.raises(GymError) as refused:
        gw.complete("anthropic", MODEL, [{"role": "user", "content": "hello"}])
    assert refused.value.code == "KEY_REVOKED" and fake.requests == []


@pytest.mark.usefixtures("scratch")
def test_req_g1_no_key_anywhere_is_a_clear_refusal_before_any_call(monkeypatch):
    procedure, project = _project(monkeypatch)
    model = _register(project, "key-fx-anthropic")  # a key row with no secret, and no default key in the store
    _approve(project, "anthropic", MODEL)
    blockers = _preview(project, model)["blockers"]
    assert any("no anthropic key in Admin → Keys" in b for b in blockers)
    fake = Recording(procedure)
    gw = gateway.Gateway(transport=httpx.MockTransport(fake)).use_store(project["workspace"],
                                                                         {"anthropic": "key-fx-anthropic"})
    with pytest.raises(GymError, match="add one in Admin → Keys") as refused:
        gw.complete("anthropic", MODEL, [{"role": "user", "content": "hello"}])
    assert refused.value.code == "KEY_MISSING" and fake.requests == []


@pytest.mark.usefixtures("scratch")
def test_req_g1_key_test_uses_the_same_lookup(monkeypatch):
    _, project = _project(monkeypatch)
    secret = _secret()
    key = _add_key(project, secret)
    _approve(project, "anthropic", MODEL, use="key_test")
    sent = []

    def provider(request):
        sent.append(request.headers.get("x-api-key"))
        return httpx.Response(200, json={"data": [{"id": MODEL}]})

    monkeypatch.setattr(systems, "GATEWAY_FACTORY", lambda: gateway.Gateway(transport=httpx.MockTransport(provider)))
    with fx.ctx_for(project["workspace"]) as ctx:
        tested = systems.test_key(ctx, key["id"])
    assert sent == [secret] and tested["status"] == "valid"
    assert secret not in json.dumps(tested, default=str)
