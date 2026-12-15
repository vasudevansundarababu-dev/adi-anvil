from contextlib import contextmanager
from uuid import uuid4

import m6_scratch as fx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from test_req_d98_case_reference import SPEC, _prover
from test_req_m4_llm_judge_store import ADMIN_URL, ENGINEER

from anvil.rlgym import routes
from anvil.rlgym.catalog import dataset_proof, datasets, rule_studio, rule_studio_zen
from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.judge.readiness import approved_points, map_judgment
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content
from anvil.rlgym.suite_runs import grading, reasons
from anvil.rlgym.suite_runs.mock_agent import MockAgent

pytest_plugins = ("test_req_m4_llm_judge_store",)

TARGET = "review-decision"
STEP = "Decide"
POLICY = "Refer when the threshold rule establishes a high amount."


def table(field, match, output, yes, no):
    return {"nodes": [
        {"id": "in", "type": "inputNode", "name": "Facts", "position": {"x": 0, "y": 0}},
        {"id": "table", "type": "decisionTableNode", "name": "Threshold", "position": {"x": 1, "y": 0}, "content": {
            "hitPolicy": "first",
            "inputs": [{"id": "i", "name": "Fact", "field": field}],
            "outputs": [{"id": "o", "name": "Answer", "field": output}],
            "rules": [{"_id": "yes", "i": match, "o": yes}, {"_id": "no", "i": "", "o": no}],
        }},
        {"id": "out", "type": "outputNode", "name": "Answer", "position": {"x": 2, "y": 0}},
    ], "edges": [{"id": "a", "sourceId": "in", "targetId": "table", "type": "edge"},
                 {"id": "b", "sourceId": "table", "targetId": "out", "type": "edge"}]}


def draft(graph=None, examples=None, **extra):
    return {"jdm": graph, "assumptions": [], "highlights": [], "examples": examples or [], "missing": None, **extra}


@pytest.mark.skipif(not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres")
@pytest.mark.usefixtures("scratch")
def test_req_i4_req_i5_d100_fixed_route_reasoning_and_chained_case_proof(monkeypatch):
    procedure = fx.generic_procedure()
    procedure["steps"][0]["reads"] = [f"{fx.ROOT}.id", f"{fx.ROOT}.amount"]
    procedure["steps"][-1]["rule_refs"] = [TARGET]
    mapping = fx.mapping_for(procedure)
    mapping.append({
        "step": STEP, "field": "rule_refs", "reference": TARGET, "evaluator_id": 1,
        "version": None, "name": None, "gap": "Convert the rule.", "evaluator_sha256": None,
    })
    project = fx.build_project(monkeypatch, procedure, mapping, samples=(), spec=SPEC, prover=_prover,
                               extra_rules={"decision": (TARGET, POLICY)})
    ws, pid = project["workspace"], project["project"]
    actor = fx.ADMIN
    monkeypatch.setattr(rule_studio, "_progress", lambda *_: None)

    @contextmanager
    def scope(*_):
        with fx.ctx_for(ws, actor) as ctx:
            yield ctx

    app = FastAPI()
    monkeypatch.setattr(routes, "scope", scope)
    app.include_router(routes.routes())

    @app.exception_handler(GymError)
    async def errors(_request, error):
        return JSONResponse({"message": error.message, "code": error.code}, status_code=error.status)

    client = TestClient(app)
    path = f"/api/v1/workspaces/scratch/projects/{pid}/rule-studio"

    def current(ref):
        response = client.get(path)
        assert response.is_success, response.text
        data = response.json()["data"]
        row = next(rule for rule in data["rules"] if rule["reference"] == ref)
        return row, {"revision": row["revision"]["id"] if row["revision"] else None,
                     "export_sha256": data["export_sha256"], "kind": ref}

    def post(action, body, key=None):
        return client.post(f"{path}/{action}", json=body, headers={"Idempotency-Key": key or str(uuid4())})

    def run(_, graph, inputs, **_kwargs):
        table_content = next(node["content"] for node in graph["nodes"] if node["type"] == "decisionTableNode")
        field = table_content["inputs"][0]["field"]
        if field == "amount":
            values = [{"high": item["amount"] >= 10} for item in inputs]
        else:
            alias, output = field.split(".")
            values = [{"disposition": "refer" if item[alias][output] else "close"} for item in inputs]
        return {"results": [{"result": value, "trace": [{"row": 1}]} for value in values]}

    monkeypatch.setattr(rule_studio_zen, "run", run)
    received = []
    reply = draft(judge_points=[{"step": STEP, "text": "Explains why referral is required.", "quote": POLICY}])

    def peer(path, body, _key, _timeout):
        assert path == "rule-drafts"
        received.append(body)
        return {"draft": reply}

    monkeypatch.setattr(rule_studio, "_authoring_post", peer)
    assert post("convert", current(TARGET)[1]).is_success
    rule_studio.tick()
    assert post("approve", current(TARGET)[1]).is_success

    _, body = current(TARGET)
    for blocked in (Actor(str(uuid4()), "person", "Viewer", "viewer"), Actor("peer", "service", "Peer", "admin")):
        actor = blocked
        assert post("convert-fixed", body).status_code == 403
    actor = ENGINEER
    reply = draft(missing_facts=[{"fact": "The threshold check's answer", "rule": fx.RULE},
                                {"fact": "The verified review date", "rule": None}])
    key = str(uuid4())
    queued = post("convert-fixed", body, key)
    assert queued.is_success, queued.text
    assert post("convert-fixed", body, key).json()["data"] == queued.json()["data"]
    rule_studio.tick()
    blocked, body = current(TARGET)
    assert blocked["status"] == "Blocked"
    assert blocked["revision"]["actor_name"] == ENGINEER.name
    assert blocked["revision"]["receipt"]["missing_facts"] == reply["missing_facts"]
    assert blocked["judge_points"]
    assert received[-1]["fixed_only"] is True
    assert received[-1]["rules_to_fix"] == [fx.RULE]

    actor = fx.ADMIN
    assert post("approve", body).status_code == 409
    upstream = table("amount", ">= 10", "high", "true", "false")
    reply = draft(upstream, [
        {"name": str(value), "input": {"amount": value}, "expected": {"high": value >= 10}}
        for value in (9, 10, 11)
    ])
    assert post("convert-fixed", current(fx.RULE)[1]).is_success
    rule_studio.tick()
    assert post("approve", current(fx.RULE)[1]).is_success

    alias = "rule_" + jcs_sha256(fx.RULE)[:16]
    downstream = table(f"{alias}.high", "true", "disposition", '"refer"', '"close"')
    reply = draft(downstream, [
        {"name": name, "input": {alias: {"high": high}}, "expected": {"disposition": result}}
        for name, high, result in (("low", False, "close"), ("at", True, "refer"), ("high", True, "refer"))
    ])
    assert post("convert-fixed", current(TARGET)[1]).is_success
    rule_studio.tick()
    row, body = current(TARGET)
    assert row["status"] == "Awaiting approval", row.get("gap")
    assert row["judge_points"] and row["judged_reasoning"] and not row["fixed_outcome"]
    assert row["rule_inputs"] == {alias: fx.RULE}
    assert received[-1]["fact_shape"][alias] == {"high": "boolean"}
    assert post("approve", body).is_success
    approved, _ = current(TARGET)
    assert approved["status"] == "Ready, reused"
    assert approved["fixed_outcome"] and approved["judged_reasoning"]

    with fx.ctx_for(ws) as ctx:
        export, sources = rule_studio.sources(ctx, pid)
        points = approved_points(ctx.c, ws, pid, export, sources)
        assert points[STEP][0]["text"] == "Explains why referral is required."
        combined = map_judgment(mapping, points, {TARGET})
        assert any(row["evaluator_id"] == 1 and row.get("reference") == TARGET for row in combined)
        assert any(row["evaluator_id"] == 13 and row["step"] == STEP for row in combined)
        _, rules, gaps, scopes = dataset_proof.rules(ctx, pid, judgment_refs=set())
        assert not gaps
        answers, failed = dataset_proof._evaluate(rules[TARGET], {"low": {"amount": 9}, "high": {"amount": 10}}, ctx=ctx)
        assert not failed
        assert answers["low"]["answer"] == {"disposition": "close"}
        assert answers["high"]["answer"] == {"disposition": "refer"}
        assert answers["high"]["facts_sha256"] == jcs_sha256({f"{alias}.high": True})
        fixed = rules[TARGET][0]
        assert rule_studio.grade_registered(ctx.c, ws, fixed, {"amount": 10}, "refer")["passed"]
        assert not rule_studio.grade_registered(ctx.c, ws, fixed, {"amount": 10}, "close")["passed"]
        environment = {"id": project["environment"], "image_digest": SPEC["deployment"]["image_digest"],
                       "version": 1, "spec_sha256": jcs_sha256(SPEC)}
        inputs = []
        for identity in ("case-3", "case-10"):
            payload = datasets.records(project["release"], fx.ROOT, identity, 0)
            inputs.append((identity, fx.ROOT, *content.dataset_reset(environment, SPEC, payload, identity, 1, 0)))
        compiled, _ = rule_studio.eval_readiness.verified_snapshot(ctx.c, ws, pid, export)
        proof = dataset_proof.prove_cases(
            environment, SPEC, inputs, rules, gaps, scopes,
            procedure=dataset_proof.procedure_for(compiled, combined, sources, rules, ()), ctx=ctx,
        )
        assert all(row.get("proof_sha256") for row in proof), proof
        assert [row["reference"]["exemplar"]["decision"]["name"] for row in proof] == ["close", "refer"]


def test_req_i5_d101_seals_reasons_and_judges_only_the_stated_reason():
    class Session:
        def act(self, *_):
            return {"applied": True}

    step = {"name": STEP, "finishing": True, "mandatory": True, "parts": ["rule"]}
    template = {"steps": [step], "decisions": [{"name": "close"}, {"name": "refer"}]}
    case = {"case_id": "fixture", "case_kind": "review"}
    point = "Explains the referral"
    exemplar = {"steps": {STEP: {"output": "refer"}}, "judge": {STEP: [point]},
                "decision": {"name": "refer", "operation_id": "decide"}}
    mapping = [{"step": STEP, "evaluator_id": 13, "judge_points": [{
        "id": "p-1", "text": point, "sources": [{"rule_ref": TARGET}],
    }]}]
    dispatches = []

    def judge(name, text, *, context):
        dispatches.append((name, text, context))
        return {"passed": True, "parts": {}, "judge_usage": {"judge_cost_usd": 0.02}}

    for config, output in (({"mode": "scripted"}, "refer"), ({"mode": "faulty", "fault": "wrong_answer"}, "close")):
        transcript = MockAgent(config).play(Session(), template, case, exemplar)
        transcript["reasons"][STEP] += " long explanation" * reasons.STEP_REASON_MAX_CHARACTERS
        reasons.seal(transcript)
        captured = transcript["reasons"][STEP]
        assert transcript["outputs"][STEP] == output
        assert captured["shortened"]
        assert len(captured["text"]) == reasons.STEP_REASON_MAX_CHARACTERS
        assert transcript["efficiency"]["reason_characters"] == len(captured["text"])
        efficiency = {}
        extra, _, _ = grading.judge_results(mapping, transcript, judge, {STEP: step}, efficiency)
        assert extra[STEP][0]["passed"]
        assert dispatches[-1] == (STEP, captured["text"], f'"{output}"')
        assert efficiency == {"judge_cost_usd": 0.02}

    transcript = MockAgent({"mode": "faulty", "fault": "not_finished"}).play(Session(), template, case, exemplar)
    reasons.seal(transcript)
    assert not transcript["reasons"]
    extra, _, _ = grading.judge_results(mapping, transcript, judge, {STEP: step}, {})
    assert extra[STEP][0]["reason"] == "No reasoning given."
    assert not extra[STEP][0]["passed"]
    assert len(dispatches) == 2
