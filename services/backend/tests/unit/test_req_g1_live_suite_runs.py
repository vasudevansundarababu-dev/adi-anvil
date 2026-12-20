"""G1 on a scratch database: a V4 suite run on a real agent model, through the RL Gym's existing live path.

Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres. No network and no key: the provider is a fake transport
(httpx.MockTransport) given to the gateway, the key check is replaced by "present" without any value, and the judge
is the mock judge standing in for the configured live judge. Nothing here can make a paid call.
"""

import datetime as dt
import json
import re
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
from pydantic import SecretStr  # noqa: E402

from anvil.rlgym.common import GymError  # noqa: E402
from anvil.rlgym.judge import providers  # noqa: E402
from anvil.rlgym.judge.providers import MockJudge  # noqa: E402
from anvil.rlgym.live import approvals, gateway  # noqa: E402
from anvil.rlgym.suite_runs import live, report  # noqa: E402
from anvil.rlgym.suite_runs import service as suite_runs  # noqa: E402
from anvil.rlgym.v3 import eval_plan  # noqa: E402

CLAUDE, GEMINI = "claude-fixture-agent-1", "gemini-fixture-agent-1"
JUDGES = {
    "anthropic": {"provider": "anthropic", "model": "claude-fixture-judge-1", "route": "direct-api", "key_set": True},
    "google": {"provider": "google", "model": "gemini-fixture-judge-1", "route": "direct-api", "key_set": True},
}


@pytest.fixture(autouse=True)
def _no_val_sample(monkeypatch):
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _attempt: False)


@pytest.fixture
def gate_open(monkeypatch):
    """The live flag on for this test process, and the key check answering "present" without any key value."""
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")
    monkeypatch.setattr(gateway, "key_source", lambda _name: (True, None))
    monkeypatch.setattr(providers, "configured_judges", lambda: JUDGES)


def _register(project, provider, model_id, spend=0.5, params=None):
    """A registered model version, as Models → New model saves it (a scratch key row with no secret)."""
    system_id = f"fx-{provider}-{uuid4().hex[:6]}"
    with fx.ctx_for(project["workspace"]) as ctx:
        ctx.c.execute(
            """INSERT INTO systems.provider_keys(id,workspace_id,provider,name,kind,scope,is_default,secret_ref,last4,
               status,rotated_by) VALUES (%s,%s,%s,'Scratch, no secret','none','workspace_default',false,
               'fixture:no-secret','none','untested','fixture') ON CONFLICT DO NOTHING""",
            (f"key-fx-{provider}", ctx.ws, provider),
        )
        ctx.c.execute(
            """INSERT INTO systems.systems(workspace_id,system_id,name,kind,setup_state,synthetic)
               VALUES (%s,%s,%s,'frontier','ready',false)""",
            (ctx.ws, system_id, f"Fixture {model_id}"),
        )
        ctx.c.execute(
            """INSERT INTO systems.system_versions(workspace_id,system_id,version,kind,provider,model_id,key_id,serving,
               params,limits,config_sha256,created_by) VALUES (%s,%s,1,'frontier',%s,%s,%s,%s,%s,%s,%s,'fixture')""",
            (ctx.ws, system_id, provider, model_id, f"key-fx-{provider}", Jsonb({"mode": "provider_api"}),
             Jsonb({"max_output_tokens": 512, "temperature": 0, **(params or {})}),
             Jsonb({"rpm": 60000, "spend_per_episode_usd": spend}), uuid4().hex + uuid4().hex),
        )
    return {"system_id": system_id, "version": 1}


def _approve(project, provider, model_id, use="agent", per_run=50):
    with fx.ctx_for(project["workspace"]) as ctx:
        return approvals.create(ctx, {
            "provider": provider, "model_id": model_id, "uses": [use], "per_run_cap_usd": per_run,
            "total_cap_usd": per_run * 2, "price_in_per_mtok_usd": 3, "price_out_per_mtok_usd": 15,
            "prices_note": "Scratch prices for a test; nothing is called.",
            "expires_at": (dt.datetime.now(dt.UTC) + dt.timedelta(days=5)).isoformat(),
        })


def _body(project, model, **extra):
    return {"model": model, "suite_version_id": str(project["suites"][0]["id"]), **extra}


def _preview(project, model, **extra):
    with fx.ctx_for(project["workspace"]) as ctx:
        return suite_runs.preview_live(ctx, project["project"], _body(project, model, **extra))


def _start(project, model, **extra):
    with fx.ctx_for(project["workspace"]) as ctx:
        return suite_runs.start(ctx, project["project"], _body(project, model, **extra))


class FakeModel:
    """A fake provider answering on the Anthropic Messages shape. It plays a case the way a careful agent would: it
    plans, reads the record, completes each step and takes the decision the rule gives. Every request is counted."""

    def __init__(self, procedure):
        self.procedure, self.requests = procedure, []

    def script(self, case_id):
        p = self.procedure
        decision = fx.expected_decision(p, case_id)
        steps = p["steps"]
        out = [{"tool": live.SUBMIT_PLAN, "args": {"steps": [{"kind": "step", "name": s["name"]} for s in steps]
                                                    + [{"kind": "decision", "name": decision}]}}]
        finishing = next(s for s in steps if s["finishing"])
        for step in steps:
            if step is not finishing:
                out.append({"tool": f"{fx.ROOT}.read", "args": {"id": case_id}, "step": step["name"]})
            done = {"step": step["name"], "reason": "The recorded tool results support this step.",
                    "citations": [{"section": f"{step['name']} · 1"}],
                    "claims": [{"ref": f"{fx.ROOT}/{case_id}/amount", "value": fx.amount_of(case_id)}]}
            value = fx.output_for(step, case_id, decision)
            if value is not None:
                done["output"] = value
            out.append({"tool": live.COMPLETE_STEP, "args": done})
        for review in p["reviews"]:
            if review["before"]["name"] == decision:
                out.append({"tool": fx.REVIEW, "args": {"id": case_id}, "step": finishing["name"],
                            "for": review["name"]})
        for gate in p["safety_gates"]:
            if gate["forbids"]["name"] == decision:
                out.append({"tool": fx.CLEAR, "args": {"id": case_id}, "step": finishing["name"], "for": gate["name"]})
        out.append({"tool": fx.DECIDE, "args": {"case_id": case_id, "decision": decision},
                    "step": finishing["name"], "for": decision})
        out.append({"final": {"actions_taken": [fx.DECIDE]}})
        return out

    def __call__(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        gemini = "contents" in body  # the Gemini API shape; otherwise the Anthropic Messages shape
        turns = body["contents"] if gemini else body["messages"]
        first = turns[0]["parts"] if gemini else turns[0]["content"]
        task = first if isinstance(first, str) else "".join(b.get("text", "") for b in first)
        case_id = re.search(r'Under review: .*?"id": "([^"]+)"', task).group(1)
        turn = sum(1 for m in turns if m["role"] in ("assistant", "model"))
        reply = self.script(case_id)[turn]
        if gemini:
            return httpx.Response(200, json={
                "responseId": f"fx_{len(self.requests)}", "modelVersion": "fixture",
                "candidates": [{"content": {"parts": [{"text": json.dumps(reply)}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 100},
            })
        return httpx.Response(200, json={
            "id": f"msg_fx_{len(self.requests)}", "type": "message", "role": "assistant", "model": body["model"],
            "content": [{"type": "text", "text": json.dumps(reply)}], "stop_reason": "end_turn",
            "usage": {"input_tokens": 1000, "output_tokens": 100},
        })


def _gateway(fake):
    return gateway.Gateway(transport=httpx.MockTransport(fake),
                           credentials={"anthropic": SecretStr("fixture-not-a-key"),
                                        "google": SecretStr("fixture-not-a-key")})


@pytest.mark.usefixtures("scratch", "gate_open")
def test_req_g1_live_run_refused_without_approval_and_accepted_with_it(monkeypatch):
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    env = fx.use_fixture_runtime(monkeypatch, procedure)
    model = _register(project, "anthropic", CLAUDE)

    # No approval: the run screen names why, and start refuses whatever is confirmed.
    seen = _preview(project, model)
    assert any("no active live approval" in b for b in seen["blockers"])
    with pytest.raises(GymError, match="cannot start") as refused:
        _start(project, model, confirm=seen["confirm"])
    assert refused.value.code == "ADMISSION_REFUSED"

    # The live flag off: refused before any key is looked at.
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    assert any("disabled" in b for b in _preview(project, model)["blockers"])
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "true")

    # With the Admin's approval: the confirmation must match what the run screen showed.
    approval = _approve(project, "anthropic", CLAUDE)
    seen = _preview(project, model)
    assert seen["blockers"] == []
    assert seen["model"]["approval_id"] == approval["id"] and seen["episodes"]["cases"] == 10
    assert seen["estimate"]["agent_max_usd"] == "5.000000"  # 10 episodes x $0.5 spend limit per episode
    with pytest.raises(GymError, match="Confirm the model") as unconfirmed:
        _start(project, model)
    assert unconfirmed.value.code == "CONFLICT"
    with pytest.raises(GymError, match="Confirm the model"):
        _start(project, model, confirm=_preview(project, model, attempts=2)["confirm"])
    run = _start(project, model, confirm=seen["confirm"])
    assert run["agent"]["live"] and run["agent"]["provider"] == "anthropic"
    assert run["agent"]["confirmed"] == seen["confirm"] and run["agent"]["family"] == "anthropic"

    # Played through the gateway on a fake transport: every call reserved and written against the approval.
    fake = FakeModel(procedure)
    suite_runs.tick(gateway=_gateway(fake))
    assert env.resets == 10 and fake.requests
    gradings, rows = _gradings(project, run)
    assert len(gradings) == 10
    assert all(g["outcome"]["passed"] and g["outcome"]["finished"] for g in gradings)
    with fx.ctx_for(project["workspace"]) as ctx:
        state = ctx.c.execute("SELECT state FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()["state"]
        calls = ctx.c.execute(
            "SELECT count(*) n, sum(cost_usd) s FROM systems.live_calls WHERE run_id=%s AND approval_id=%s",
            (str(run["id"]), approval["id"]),
        ).fetchone()
        efficiency = ctx.c.execute(
            "SELECT efficiency FROM results.v4_episodes WHERE run_id=%s", (run["id"],)
        ).fetchall()
        view = report.build(ctx.c, ctx.ws, run["id"])
    assert state == "graded"
    assert calls["n"] == len(fake.requests) and calls["s"] > 0
    assert all(e["efficiency"]["cost_usd"] > 0 and e["efficiency"]["tokens_in"] > 0 for e in efficiency)
    assert view["run"]["synthetic"] is False
    assert "live, approval " + approval["id"] in dict(view["setup"]["rows"])["Model"]


def _gradings(project, run):
    with fx.ctx_for(project["workspace"]) as ctx:
        gradings = suite_runs.latest_gradings(ctx.c, run["id"])
        rows = suite_runs.step_rows(ctx.c, [g["id"] for g in gradings])
    return gradings, rows


@pytest.mark.usefixtures("scratch", "gate_open")
def test_req_g1_same_cases_and_scoring_as_mock_and_efficiency_beside(monkeypatch):
    """Every agent on a suite gets the same cases and the same scoring; cost never changes a score."""
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    fx.use_fixture_runtime(monkeypatch, procedure)
    model = _register(project, "anthropic", CLAUDE)
    _approve(project, "anthropic", CLAUDE)
    with fx.ctx_for(project["workspace"]) as ctx:
        mock = suite_runs.start(ctx, project["project"], _body(project, "mock"))
    real = _start(project, model, confirm=_preview(project, model)["confirm"])
    suite_runs.tick(gateway=_gateway(FakeModel(procedure)))
    with fx.ctx_for(project["workspace"]) as ctx:
        pins = {r["id"]: r for r in ctx.c.execute(
            "SELECT id,pins_sha256,pins FROM results.v4_runs WHERE id = ANY(%s)", ([mock["id"], real["id"]],)
        ).fetchall()}
    assert pins[mock["id"]]["pins_sha256"] == pins[real["id"]]["pins_sha256"]  # same cases, eval set, profile
    by_case = {}
    for run in (mock, real):
        gradings, _ = _gradings(project, run)
        for g in gradings:
            by_case.setdefault(g["case_id"], []).append((g["outcome"]["score"], g["outcome"]["passed"]))
    assert all(len(v) == 2 and v[0] == v[1] for v in by_case.values())  # the same play scores the same


@pytest.mark.usefixtures("scratch", "gate_open")
def test_req_g1_judge_differs_by_agent_family(monkeypatch):
    """Principle 10: no Claude judge on a Claude run, no Gemini judge on a Gemini run. A live run is judged only by a
    judge calibrated as the configured model, under its own approval."""
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    fx.use_fixture_runtime(monkeypatch, procedure)
    judged = fx.mapping_for(procedure, judge=True)
    real = suite_runs._eval_set
    monkeypatch.setattr(suite_runs, "_eval_set", lambda *a: {**real(*a), "mapping": judged})
    with fx.ctx_for(project["workspace"]) as ctx:
        version = ctx.c.execute(
            """INSERT INTO catalog.judge_versions(workspace_id,project_id,step,version,document,sha256,created_by)
               VALUES (%s,%s,'Write the summary',1,%s,%s,'fixture') RETURNING id""",
            (ctx.ws, project["project"], Jsonb({"points": fx.JUDGE_POINTS}), "e" * 64),
        ).fetchone()["id"]
        ctx.c.execute(
            """INSERT INTO catalog.judge_approvals(judge_version_id,workspace_id,actor_id,actor_name,receipt)
               VALUES (%s,%s,'fixture','Fixture approver','{}')""",
            (version, ctx.ws),
        )
    claude, gemini = _register(project, "anthropic", CLAUDE), _register(project, "google", GEMINI)
    _approve(project, "anthropic", CLAUDE)
    _approve(project, "google", GEMINI)
    assert _preview(project, claude)["judge"]["family"] == "google"
    assert _preview(project, gemini)["judge"]["family"] == "anthropic"

    # Neither judge approved nor calibrated as the configured judge model yet: both runs are refused, with why.
    for model in (claude, gemini):
        blockers = _preview(project, model)["blockers"]
        assert any(b.startswith("Judge approval") for b in blockers)
        assert any(b.startswith("Judge calibration") for b in blockers)

    def calibrate(family, judge_model):
        with fx.ctx_for(project["workspace"]) as ctx:
            set_id = ctx.c.execute(
                """INSERT INTO catalog.judge_sets(workspace_id,judge_version_id,judge_family,set_version,document,
                   sha256) VALUES (%s,%s,%s,1,'{}',%s) RETURNING id""",
                (ctx.ws, version, family, family[0] * 64),
            ).fetchone()["id"]
            ctx.c.execute(
                """INSERT INTO catalog.judge_calibrations(workspace_id,judge_version_id,set_id,judge_family,passed,
                   receipt,sha256) VALUES (%s,%s,%s,%s,true,%s,%s)""",
                (ctx.ws, version, set_id, family,
                 Jsonb({"judge": {"family": family, "provider": JUDGES[family]["provider"], "model": judge_model}}),
                 family[0] * 64),
            )

    calibrate("google", "an-older-gemini-judge")  # calibrated, but not as the configured judge model
    _approve(project, "google", JUDGES["google"]["model"], use="judge")
    _approve(project, "anthropic", JUDGES["anthropic"]["model"], use="judge")
    assert any("has not passed the SME's calibration as this model" in b for b in _preview(project, claude)["blockers"])
    calibrate("anthropic", JUDGES["anthropic"]["model"])
    assert _preview(project, gemini)["blockers"] == []
    # A newer Gemini calibration, as the configured judge model, clears the Claude run.
    with fx.ctx_for(project["workspace"]) as ctx:
        set_id = ctx.c.execute(
            """INSERT INTO catalog.judge_sets(workspace_id,judge_version_id,judge_family,set_version,document,sha256)
               VALUES (%s,%s,'google',2,'{}',%s) RETURNING id""", (ctx.ws, version, "h" * 64)).fetchone()["id"]
        ctx.c.execute(
            """INSERT INTO catalog.judge_calibrations(workspace_id,judge_version_id,set_id,judge_family,passed,receipt,
               sha256) VALUES (%s,%s,%s,'google',true,%s,%s)""",
            (ctx.ws, version, set_id, Jsonb({"judge": {"family": "google", "provider": "google",
                                                       "model": JUDGES["google"]["model"]}}), "h" * 64))
    seen = _preview(project, claude)
    assert seen["blockers"] == [] and seen["judge"]["model"] == JUDGES["google"]["model"]
    assert float(seen["estimate"]["judge_max_usd"]) > 0

    claude_run = _start(project, claude, confirm=seen["confirm"])
    gemini_run = _start(project, gemini, confirm=_preview(project, gemini)["confirm"])
    assert claude_run["judge"]["judge_family"] == "google" and claude_run["judge"]["agent_family"] == "anthropic"
    assert gemini_run["judge"]["judge_family"] == "anthropic" and gemini_run["judge"]["agent_family"] == "google"
    # The live judge of the other family scores the judged step (a mock judge stands in; no call leaves the test).
    made = []

    def stand_in(family, model=None):
        made.append(family)
        assert model == JUDGES[family]["model"]  # the judge model pinned when the run was confirmed
        return MockJudge(family, model=model)

    monkeypatch.setattr(providers, "live_judge", stand_in)
    fake = FakeModel(procedure)
    suite_runs.tick(gateway=_gateway(fake))
    assert set(made) == {"anthropic", "google"}
    for run, family in ((claude_run, "google"), (gemini_run, "anthropic")):
        gradings, rows = _gradings(project, run)
        written = [r for r in rows if r["step"] == "Write the summary"]
        assert written and all(r["scored_by"]["family"] == family for r in written)
        assert all(r["scored_by"]["family"] != run["agent"]["family"] for r in written)
        # Every judge call went through the gate: reserved and written to the call ledger with the run and episode.
        with fx.ctx_for(project["workspace"]) as ctx:
            judged = ctx.c.execute(
                "SELECT * FROM systems.live_calls WHERE run_id=%s AND use='judge'", (str(run["id"]),)).fetchall()
            open_holds = ctx.c.execute(
                "SELECT count(*) n FROM systems.live_reservations WHERE run_id=%s AND settled_at IS NULL",
                (str(run["id"]),)).fetchone()["n"]
        assert judged and all(j["episode_id"] and j["model_id"] == JUDGES[family]["model"] for j in judged)
        assert all(j["approval_id"] == run["judge"]["live"]["approval_id"] for j in judged) and open_holds == 0


@pytest.mark.usefixtures("scratch")
def test_req_g1_mock_stays_the_default_and_tests_never_reach_a_provider(monkeypatch):
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    fx.use_fixture_runtime(monkeypatch, procedure)
    with pytest.raises(GymError, match="owner's word"):
        with fx.ctx_for(project["workspace"]) as ctx:
            suite_runs.start(ctx, project["project"], _body(project, "anthropic/claude"))
    with fx.ctx_for(project["workspace"]) as ctx:
        run = suite_runs.start(ctx, project["project"], _body(project, "mock"))
    assert not run["agent"].get("live") and run["agent"]["provider"] == "mock"
    # With the live flag off the gateway refuses before any key is read; only a fake transport may replace the network.
    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    with pytest.raises(GymError, match="disabled"):
        gateway.Gateway()
    with pytest.raises(GymError, match="fake transport"):
        gateway.Gateway(transport=httpx.HTTPTransport())


def _judged_project(monkeypatch):
    """A project whose write-up step is judged, with a judge version calibrated as both configured judge models."""
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    fx.use_fixture_runtime(monkeypatch, procedure)
    judged = fx.mapping_for(procedure, judge=True)
    real = suite_runs._eval_set
    monkeypatch.setattr(suite_runs, "_eval_set", lambda *a: {**real(*a), "mapping": judged})
    with fx.ctx_for(project["workspace"]) as ctx:
        version = ctx.c.execute(
            """INSERT INTO catalog.judge_versions(workspace_id,project_id,step,version,document,sha256,created_by)
               VALUES (%s,%s,'Write the summary',1,%s,%s,'fixture') RETURNING id""",
            (ctx.ws, project["project"], Jsonb({"points": fx.JUDGE_POINTS}), "d" * 64),
        ).fetchone()["id"]
        ctx.c.execute("""INSERT INTO catalog.judge_approvals(judge_version_id,workspace_id,actor_id,actor_name,receipt)
                         VALUES (%s,%s,'fixture','Fixture approver','{}')""", (version, ctx.ws))
        for family, judge in JUDGES.items():
            set_id = ctx.c.execute(
                """INSERT INTO catalog.judge_sets(workspace_id,judge_version_id,judge_family,set_version,document,
                   sha256) VALUES (%s,%s,%s,1,'{}',%s) RETURNING id""", (ctx.ws, version, family, family[0] * 64),
            ).fetchone()["id"]
            ctx.c.execute(
                """INSERT INTO catalog.judge_calibrations(workspace_id,judge_version_id,set_id,judge_family,passed,
                   receipt,sha256) VALUES (%s,%s,%s,%s,true,%s,%s)""",
                (ctx.ws, version, set_id, family, Jsonb({"judge": {"family": family, "provider": judge["provider"],
                                                                   "model": judge["model"]}}), family[0] * 64))
    approvals = {f: _approve(project, j["provider"], j["model"], use="judge") for f, j in JUDGES.items()}
    model = _register(project, "anthropic", CLAUDE)
    _approve(project, "anthropic", CLAUDE)
    return procedure, project, model, approvals


def _stand_in_judges(monkeypatch):
    made = []

    def stand_in(family, model=None):
        made.append(family)
        return MockJudge(family, model=model)

    monkeypatch.setattr(providers, "live_judge", stand_in)
    return made


def _judge_calls(project, run):
    with fx.ctx_for(project["workspace"]) as ctx:
        return ctx.c.execute("SELECT * FROM systems.live_calls WHERE run_id=%s AND use='judge'",
                             (str(run["id"]),)).fetchall()


@pytest.mark.usefixtures("scratch", "gate_open")
@pytest.mark.parametrize("stop", ["flag_off", "approval_revoked", "judge_model_changed"])
def test_req_g1_every_judge_call_is_gated_at_play_time(monkeypatch, stop):
    """The judge is re-admitted on every call, not only at start: with the flag off, the approval revoked or the
    configured judge model changed, nothing is judged or paid for, and the cases are left out, never scored."""
    procedure, project, model, judge_approvals = _judged_project(monkeypatch)
    run = _start(project, model, confirm=_preview(project, model)["confirm"])
    assert run["judge"]["live"]["model"] == JUDGES["google"]["model"]  # a Claude run: the Gemini judge, pinned
    made = _stand_in_judges(monkeypatch)
    if stop == "flag_off":
        monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")  # the agent plays on the test's fake transport
    elif stop == "approval_revoked":
        with fx.ctx_for(project["workspace"]) as ctx:
            approvals.revoke(ctx, judge_approvals["google"]["id"], {"reason": "test: stop judging"})
    else:
        changed = {**JUDGES, "google": {**JUDGES["google"], "model": "gemini-another-judge"}}
        monkeypatch.setattr(providers, "configured_judges", lambda: changed)
    suite_runs.tick(gateway=_gateway(FakeModel(procedure)))
    assert made == [] and _judge_calls(project, run) == []
    gradings, _ = _gradings(project, run)
    assert gradings and all(g["error"] and g["error"]["cause"] == "harness_error" for g in gradings)
    assert all(g["outcome"]["counted"] is False for g in gradings)


@pytest.mark.usefixtures("scratch", "gate_open")
def test_req_g1_no_paid_judging_from_a_read_or_an_sme_decision(monkeypatch):
    from anvil.rlgym.zen_grading import service as zen_grading

    procedure, project, model, _ = _judged_project(monkeypatch)
    run = _start(project, model, confirm=_preview(project, model)["confirm"])
    made = _stand_in_judges(monkeypatch)
    suite_runs.tick(gateway=_gateway(FakeModel(procedure)))
    paid = len(_judge_calls(project, run))
    made.clear()
    with fx.ctx_for(project["workspace"]) as ctx:
        stored = ctx.c.execute("SELECT * FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()
        episode = ctx.c.execute("SELECT id FROM results.v4_episodes WHERE run_id=%s AND kind='case' LIMIT 1",
                                (run["id"],)).fetchone()["id"]
        # An SME's decision completes pending cases without a client of its own: no live judge is called.
        suite_runs.complete_pending_judges(ctx.c, ctx.ws, stored)
        clients, _ = suite_runs.judges(stored)
        with pytest.raises(GymError, match="paid calls"):
            clients["google"].complete("system", "user")
        # Clients handed in for a live run are not used: only its own gated judges are.
        ignored, _ = suite_runs.judges(stored, {"google": MockJudge("google")})
        assert isinstance(ignored, live._LiveJudges)
    # A read of a case not graded yet says so, and calls nothing.
    monkeypatch.setattr(zen_grading, "library_pin", lambda *_a: {"plan_id": uuid4(), "fact_map_id": uuid4()})
    monkeypatch.setattr(zen_grading, "_by_id", lambda *_a: {"version": 1, "plan": {"steps": []}})
    with fx.ctx_for(project["workspace"], fx.SME) as ctx, pytest.raises(GymError, match="not graded yet"):
        zen_grading.episode_grading(ctx, run["id"], episode)
    assert made == [] and len(_judge_calls(project, run)) == paid


@pytest.mark.usefixtures("scratch", "gate_open")
def test_req_g1_a_live_rescore_is_a_new_confirmed_action(monkeypatch):
    procedure, project, model, _ = _judged_project(monkeypatch)
    run = _start(project, model, confirm=_preview(project, model)["confirm"])
    _stand_in_judges(monkeypatch)
    suite_runs.tick(gateway=_gateway(FakeModel(procedure)))
    with fx.ctx_for(project["workspace"]) as ctx:
        seen = suite_runs.preview_rescore(ctx, run["id"])
    assert seen["blockers"] == [] and seen["judge"]["model"] == JUDGES["google"]["model"]
    assert float(seen["estimate"]["judge_max_usd"]) > 0 and seen["judged_texts"] == 10
    with fx.ctx_for(project["workspace"]) as ctx, pytest.raises(GymError, match="Confirm the judge"):
        suite_runs.rescore(ctx, run["id"], {"reason": "grader fix"})
    with fx.ctx_for(project["workspace"]) as ctx:
        done = suite_runs.rescore(ctx, run["id"], {"reason": "grader fix", "confirm": seen["confirm"]})
    assert done["grading_version"] == 2
    with fx.ctx_for(project["workspace"], fx.SME) as ctx, pytest.raises(GymError, match="Admin only"):
        suite_runs.preview_rescore(ctx, run["id"])


@pytest.mark.usefixtures("scratch", "gate_open")
def test_req_g1_zero_spend_and_router_models_are_refused(monkeypatch):
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    free = _register(project, "anthropic", CLAUDE, spend=0)
    _approve(project, "anthropic", CLAUDE)
    assert any("not above $0" in b for b in _preview(project, free)["blockers"])
    router = _register(project, "openrouter", "auto")
    _approve(project, "openrouter", "auto")
    seen = _preview(project, router)
    assert any("maker is not known" in b for b in seen["blockers"])
    with pytest.raises(GymError, match="cannot start"):
        _start(project, router, confirm=seen["confirm"])


@pytest.mark.usefixtures("scratch", "gate_open")
def test_req_g1_an_episode_has_a_time_limit(monkeypatch):
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    fx.use_fixture_runtime(monkeypatch, procedure)
    model = _register(project, "anthropic", CLAUDE, params={"episode_timeout_s": 0.5})
    _approve(project, "anthropic", CLAUDE)
    run = _start(project, model, confirm=_preview(project, model)["confirm"])
    fake = FakeModel(procedure)
    suite_runs.tick(gateway=_gateway(fake))
    gradings, _ = _gradings(project, run)
    assert fake.requests == []  # the deadline is checked before any call is sent
    assert gradings and all(g["error"]["cause"] == "timeout" for g in gradings)
    assert all(g["outcome"]["counted"] is True for g in gradings)  # the model's own limit: counted
