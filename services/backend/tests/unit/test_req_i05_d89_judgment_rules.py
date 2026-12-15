import hashlib
from uuid import uuid4

import httpx
import m6_scratch as fx
import pytest
from test_req_m4_llm_judge import CASES
from test_req_m4_llm_judge_store import ADMIN_URL, AUTHOR, JUDGES, WRITERS, FakeAuthoring

from anvil.rlgym.catalog import datasets, eval_readiness, rule_studio
from anvil.rlgym.common import GymError
from anvil.rlgym.judge import calibration, calibration_set, link, readiness
from anvil.rlgym.judge.families import ANTHROPIC, GOOGLE
from anvil.rlgym.judge.providers import MockJudge
from anvil.rlgym.suite_runs import pdf, report
from anvil.rlgym.suite_runs import service as runs
from anvil.rlgym.suites import dataset_suite
from anvil.rlgym.v3 import eval_plan

pytest_plugins = ("test_req_m4_llm_judge_store",)

RULE = "explain-review"
POLICY = "Explain which facts support the decision and which rule applies."
STEP = "Write the summary"
POINTS = [
    {"step": STEP, "text": point["text"], "quote": POLICY}
    for point in fx.JUDGE_POINTS
]
DRAFT = {"jdm": None, "missing": None, "assumptions": [], "highlights": [], "examples": []}


def test_req_i4_d89_validates_each_judge_point_against_the_policy_and_cited_steps():
    steps = [{"name": STEP}, {"name": "Decide"}]
    decision = rule_studio._validated_draft({**DRAFT, "judge_points": [
        POINTS[0], {**POINTS[1], "step": "Decide"},
    ]})
    rule_studio._validate_judgment(decision, POLICY, steps)
    for invalid in ([], POINTS, [{**POINTS[0], "step": "Other"}]):
        with pytest.raises(GymError, match="List distinct judge points"):
            rule_studio._validate_judgment({"judge_points": invalid}, POLICY, steps)
    with pytest.raises(GymError, match="Judge point 2: quote not found in the policy"):
        rule_studio._validate_judgment({
            "judge_points": [POINTS[0], {**POINTS[1], "step": "Decide", "quote": "Invented policy"}],
        }, POLICY, steps)


def test_req_i5_d96_accepts_the_same_grounded_quote_as_authoring():
    policy = 'Review required when:\n* **The reviewer** checks `record_id`\n  against “open”.\n- Keep the result.'
    quote = 'The reviewer checks record_id against "open". Keep the result.'
    rule_studio._validate_judgment(
        {"judge_points": [{**POINTS[0], "quote": quote}]}, policy, [{"name": STEP}],
    )


@pytest.mark.skipif(not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres")
@pytest.mark.usefixtures("scratch")
def test_req_i4_req_i05_d89_rule_approval_calibration_suite_and_report(monkeypatch, tmp_path):
    procedure = fx.generic_procedure()
    step = next(step for step in procedure["steps"] if step["name"] == STEP)
    step["rule_refs"].append(RULE)
    mapping = fx.mapping_for(procedure, judge=True)
    mapping.append({
        "step": STEP, "field": "rule_refs", "reference": RULE,
        "evaluator_id": 1, "version": None, "name": None, "gap": "Convert the rule.",
        "evaluator_sha256": None,
    })
    project = fx.build_project(
        monkeypatch, procedure, mapping, samples=(), extra_rules={"explanation": (RULE, POLICY)},
    )
    ws, pid = project["workspace"], project["project"]
    roster = [{"case_id": f"case-{i}", "case_kind": fx.ROOT, "subject_party_id": f"customer-{i}"}
              for i in range(2, 12)]
    monkeypatch.setattr(datasets, "bank_catalog", lambda *_: {
        "release_id": project["release"], "model_ref": "fixture@1", "revision": 0, "cases": roster,
    })
    monkeypatch.setattr(readiness, "configured_judges", lambda: JUDGES)
    monkeypatch.setattr(readiness, "bank_cases", lambda *_: CASES)
    prepare = readiness.prepare
    monkeypatch.setattr(readiness, "prepare", lambda *args, **kwargs: prepare(
        *args, **kwargs, make_writers=WRITERS,
    ))
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _: False)

    draft = {**DRAFT, "missing": "The required source field is unavailable."}
    received = []

    def draft_peer(path, body, key, timeout):
        assert path == "rule-drafts"
        assert timeout > 2 * 120
        assert body["steps"] == [{"name": STEP, "result_kind": "write_up"}]
        assert body["text"] == POLICY
        received.append(body)
        return {"draft": draft}

    monkeypatch.setattr(rule_studio, "_authoring_post", draft_peer)

    def rule(ctx):
        current = rule_studio.status(ctx, pid)
        row = next(row for row in current["rules"] if row["reference"] == RULE)
        body = {"kind": RULE, "export_sha256": current["export_sha256"],
                "revision": str(row["revision"]["id"]) if row["revision"] else None}
        return row, body

    def act(action):
        with fx.ctx_for(ws) as ctx:
            _, body = rule(ctx)
            return rule_studio.act(ctx, pid, action, body, str(uuid4()))

    def rejected_draft(*_args):
        raise GymError("CONTENT_BLOCKED", "Authoring: Judge point 2: quote not found in the policy.")

    monkeypatch.setattr(rule_studio, "_authoring_post", rejected_draft)
    act("convert")
    rule_studio.tick()
    with fx.ctx_for(ws) as ctx:
        failed, _ = rule(ctx)
        assert failed["status"] == "Blocked"
        assert failed["gap"] == failed["revision"]["receipt"]["reason"]
        assert failed["gap"] == "Authoring: Judge point 2: quote not found in the policy."
        assert failed["revision"]["draft"] == {}

    monkeypatch.setattr(rule_studio, "_authoring_post", draft_peer)
    act("convert")
    rule_studio.tick()
    with fx.ctx_for(ws) as ctx:
        row, _ = rule(ctx)
        assert row["status"] == "Blocked" and "source field" in row["gap"]
    draft = {**DRAFT, "judge_points": []}
    act("convert")
    rule_studio.tick()
    with pytest.raises(GymError, match="must pass"):
        act("approve")

    draft = {**DRAFT, "judge_points": POINTS}
    act("convert")
    rule_studio.tick()
    with fx.ctx_for(ws) as ctx:
        row, _ = rule(ctx)
        assert row["status"] == "Judged by the LLM judge"
        assert row["judge_points"] == [{**point, "calibration": "Waiting for labels"} for point in POINTS]
    act("approve")
    assert len(received) == 3

    with fx.ctx_for(ws) as ctx:
        data = datasets.save(ctx, pid, {"case_ids": [row["case_id"] for row in roster], "case_set_name": "Judgment"})
    dataset_id = data["id"]

    def make_ready():
        with fx.ctx_for(ws) as ctx:
            eval_readiness.enqueue(ctx, pid, dataset_id)
        eval_readiness.tick(dataset_only=True)
        with fx.ctx_for(ws) as ctx:
            status = eval_readiness.status(ctx, pid, dataset_id)
            item, = [item for item in status["version"]["mapping"] if item["evaluator_id"] == 13]
            assert item["step"] == STEP
            assert all(row.get("reference") != RULE for row in status["version"]["mapping"])
            return status["job"]["receipt"], item

    receipt, item = make_ready()
    assert receipt["status"] == "Blocked" and set(item["waiting_points"]) == {p["text"] for p in POINTS}
    assert receipt["dataset_readiness"]
    with fx.ctx_for(ws) as ctx:
        version = ctx.c.execute("SELECT * FROM catalog.judge_versions WHERE id=%s",
                                (item["judge_version_id"],)).fetchone()
        sets = {family: calibration_set.latest_set(ctx.c, ws, version["id"], family)
                for family in (ANTHROPIC, GOOGLE)}
        batches = ctx.c.execute("SELECT * FROM catalog.judge_batches WHERE workspace_id=%s", (ws,)).fetchall()
        assert len(batches) == 2
        assert all(batch["request"]["task_ids"] == [project["task"]] for batch in batches)
        assert all(batch["request"]["project_id"] == project["authoring_project"] for batch in batches)
    designed = {i["item_id"]: i["designed"] for one in sets.values() for i in one["document"]["items"]}
    fake = FakeAuthoring(designed)
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:62260")
    monkeypatch.setenv("RLGYM_AUTHORING_ANVIL_KEY", "c4-anvil-export-" + "a" * 64)
    link.tick(httpx.MockTransport(fake))
    with fx.ctx_for(ws) as ctx:
        delivery = ctx.c.execute("SELECT delivery FROM catalog.judge_batches WHERE workspace_id=%s", (ws,)).fetchall()
        assert all(row["delivery"]["assigned_to"] == AUTHOR["name"] for row in delivery)
        assert calibration.calibrate(ctx.c, ws, version, ANTHROPIC, MockJudge(ANTHROPIC), ctx.actor.name)["passed"]
        target = version["document"]["points"][0]
        exam = next(i for i in sets[GOOGLE]["document"]["items"]
                    if i["split"] == "exam" and i["designed"][target["id"]])
        flip = {(hashlib.sha256(exam["narrative"].encode()).hexdigest()[:12], target["id"])}
        bad = MockJudge(GOOGLE, model="mock-judge-flawed", flip=flip)
        failed = calibration.calibrate(ctx.c, ws, version, GOOGLE, bad, ctx.actor.name)
        assert failed["receipt"]["points"][target["id"]]["rate"] < 0.95
    receipt, item = make_ready()
    assert receipt["status"] == "Blocked" and item["waiting_points"] == [target["text"]]
    with fx.ctx_for(ws) as ctx:
        assert calibration.calibrate(ctx.c, ws, version, GOOGLE, MockJudge(GOOGLE), ctx.actor.name)["passed"]
    receipt, item = make_ready()
    assert receipt["status"] == item["status"] == "Ready" and item["waiting_points"] == []
    with fx.ctx_for(ws) as ctx:
        assert {p["calibration"] for p in rule(ctx)[0]["judge_points"]} == {"Calibrated"}
        assert ctx.c.execute("SELECT count(*) n FROM catalog.judge_batches WHERE workspace_id=%s",
                             (ws,)).fetchone()["n"] == 2
        suite = dataset_suite.create(ctx, pid, dataset_id)
    monkeypatch.setattr(readiness, "configured_judges", lambda: {
        **JUDGES, GOOGLE: {**JUDGES[GOOGLE], "model": "mock-judge-google-2"},
    })
    replacement, newer = make_ready()
    assert replacement["status"] == "Blocked" and newer["judge_version_id"] != str(version["id"])
    with fx.ctx_for(ws) as ctx:
        run = runs.start(ctx, pid, {"model": "mock", "suite_version_id": str(suite["id"]),
                                    "mock": {"mode": "scripted", "family": ANTHROPIC}})
        assert run["judge"]["judge_family"] == GOOGLE
        assert run["judge"]["versions"][STEP]["id"] == str(version["id"])
    fx.use_fixture_runtime(monkeypatch, procedure)
    runs.tick()
    with fx.ctx_for(ws) as ctx:
        view = report.build(ctx.c, ws, run["id"])
        gradings = runs.latest_gradings(ctx.c, run["id"])
        steps = runs.step_rows(ctx.c, [item["id"] for item in gradings])
    assert sum(row["credit"] for row in steps) == pytest.approx(
        sum(skill["credit"] for row in steps for skill in row["skills"].values())
    )
    assert view["headline"]["automatic"]["passed"] == 10
    process = next(tab for tab in view["tabs"] if tab["id"] == "process")
    judged = process["judgment"]["table"]["rows"]
    assert len(judged) == 20
    assert {(row[2], row[3], row[4], row[5]) for row in judged} == {
        (STEP, RULE, point["text"], "Met") for point in POINTS
    }
    html = pdf.html(view)
    assert "Rule judgments by step" in html
    (tmp_path / "judgment-report.html").write_text(html, encoding="utf-8")
