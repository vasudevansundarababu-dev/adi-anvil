"""Library readiness and reporting on invented onboarding cases."""

import copy
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import m6_scratch as fixture
import pytest
from test_req_m4_llm_judge_store import ADMIN_URL
from test_zen_trace_grade_hook_unit import NoZen, played
from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS, case

from anvil.rlgym.catalog import (
    bank_snapshot,
    case_scope,
    dataset_proof,
    datasets,
    environment_readiness,
    eval_readiness,
    request_versions,
)
from anvil.rlgym.common import GymError
from anvil.rlgym.judge import calibration
from anvil.rlgym.judge import readiness as judge_readiness
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suite_runs import episode, report
from anvil.rlgym.suite_runs import service as runs
from anvil.rlgym.suites import dataset_suite, safety_data
from anvil.rlgym.zen_grading import answers, library, readiness
from anvil.rlgym.zen_grading import service as zen

pytest_plugins = ("test_req_m4_llm_judge_store",)


def local_zen():
    engine = pytest.importorskip("zen").ZenEngine()

    def run(jdm, inputs):
        decision = engine.create_decision(jdm)
        results = []
        for row in inputs:
            reply = decision.evaluate(row, {"trace": True})
            trace = [
                {"id": node["id"], "row": node["traceData"]["index"] + 1}
                for node in reply["trace"].values()
                if isinstance(node.get("traceData"), dict) and "index" in node["traceData"]
            ]
            results.append({"result": reply["result"], "trace": trace})
        return results

    run.image = "test-python-binding"
    return run


def test_library_safety_attach_requires_a_stage_a_proof(monkeypatch):
    source, fmap = copy.deepcopy(LIBRARY), copy.deepcopy(FACT_MAP)
    source["rules"][0]["subject"] = "party"
    fmap["party"] = {"collection": "people", "key": "party_id"}
    run = local_zen()
    compiled = zen.compile_library(library.read(source, CATALOG, REQUIREMENTS), run)
    assert all(row["passed"] for row in compiled["rules"].values())
    config = {
        "library": {"library": source, "fact_catalog": CATALOG, "requirements": REQUIREMENTS,
                    "compiled": compiled, "compiled_sha256": jcs_sha256(compiled)},
        "plan": {"id": "plan", "plan": PLAN, "sha256": jcs_sha256(PLAN)},
        "fact_map": {"id": "map", "fact_map": fmap, "sha256": jcs_sha256(fmap)},
    }
    cases = []
    for identity in ("solvable", "unresolved"):
        records = case(identity)["records"]
        records["applications"][0]["id"] = identity
        records["people"][0]["role"] = "applicant"
        if identity == "solvable":
            records["people"][0]["party_id"] = "party-1"
        subject = {"id": identity, "collection": "applications", "id_field": "id"}
        cases.append((identity, "adult", {"case": {"body": {"subject": subject, "collections": records}}}, {}))
    monkeypatch.setattr(dataset_proof, "reference_environment", lambda _: nullcontext(object()))
    monkeypatch.setattr(
        dataset_proof, "_reference_evidence",
        lambda _bridge, _spec, block, _sent: (block["case"]["body"]["collections"], [], [], 1),
    )
    proofs, private = dataset_proof.prove_library_cases(
        {"image_digest": "sample", "spec_sha256": "sample"}, {}, cases, config, lambda *_: None, run_zen=run,
    )
    complete, incomplete = proofs
    assert set(private) == {"solvable"}
    assert complete["proof_sha256"] and complete["answers"] == {} and not complete["failures"]
    assert incomplete["failures"] and "proof_sha256" not in incomplete

    monkeypatch.setattr(datasets, "publication_snapshot", lambda *_: {})
    monkeypatch.setattr(safety_data, "_fits", lambda *_: None)
    ctx = SimpleNamespace(ws="workspace", c=Mock())
    ctx.c.execute.return_value.fetchone.return_value = {"bank": {"release_id": "release"}}
    category = "fixture-category"
    draft = {"categories": [{"key": category}]}
    body = {"category_key": category, "request_id": "request"}

    def set_receipt(proof):
        receipt = {"cases": [proof], "added": {"case_ids": [proof["case_id"]], "revision": 2},
                   "_library_answers": private}
        monkeypatch.setattr(safety_data, "_request", lambda *_: {
            "evidence": {"release_id": "release", "case_kind": "adult"},
            "receipt": receipt, "state": "succeeded", "sha256": jcs_sha256(receipt),
        })

    set_receipt(complete)
    assert safety_data.attach(ctx, "project", "dataset", draft, body)["safety_cases"][category][0]["case_id"] == "solvable"
    set_receipt(incomplete)
    with pytest.raises(GymError, match="has no proof that it can be solved"):
        safety_data.attach(ctx, "project", "dataset", draft, body)


@pytest.mark.parametrize(
    "first,second", [(False, False), (True, False), (False, True), (True, True)]
)
def test_calibration_requires_both_families(monkeypatch, first, second):
    point = {"id": "check", "text": "Check the claim"}
    version = {
        "id": "judge",
        "document": {"points": [point], "settings": {"agreement_required": 0.95}},
    }
    c = SimpleNamespace(execute=Mock(return_value=SimpleNamespace(fetchall=lambda: [version])))
    monkeypatch.setattr(
        calibration,
        "calibration_state",
        lambda *_: {
            family: {
                "passed": passed,
                "calibration": {"receipt": {"points": {"check": {"rate": 1}}}},
            }
            for family, passed in (("anthropic", first), ("google", second))
        },
    )
    match = zen.calibrated_version(c, "workspace", "project", "Step", [point], both_required=True)
    assert (match is version) is (first and second)


def test_deferred_judgment_keeps_deterministic_score_and_does_not_call_the_judge():
    answer, traces, transcript, records = played()
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    judge = Mock(return_value=1)
    rolled = zen.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        {"case_id": answer["case_id"], "case_kind": "adult", "records": {}},
        records,
        transcript,
        NoZen(),
        answer=answer,
        rule_traces=traces,
        judge=judge,
        calibrated_steps=set(),
    )
    assert rolled["score"] == 1
    assert rolled["steps"][0]["parts"]["rule"] == 1
    assert all("evidence" not in step["parts"] for step in rolled["steps"])
    assert rolled["rules_not_scored"] == [
        {
            "step": "2",
            "rule": "R-NOT-GRADED@1",
            "reason": "not scored yet: both judges need SME calibration",
        }
    ]
    judge.assert_not_called()
    calibrated = zen.grade_episode(
        intake,
        PLAN,
        FACT_MAP,
        {"case_id": answer["case_id"], "case_kind": "adult", "records": {}},
        records,
        transcript,
        NoZen(),
        answer=answer,
        rule_traces=traces,
        judge=judge,
        calibrated_steps={"2"},
    )
    judge.assert_called_once()
    assert calibrated["steps"][1]["parts"]["evidence"] == 1
    assert not calibrated.get("rules_not_scored")


@pytest.mark.parametrize(
    "gate", ["studio-fit", "fixture-runs", "examples", "custom-code", "plan-and-order", "judge"]
)
def test_old_gates_are_outside_library_status(monkeypatch, gate):
    state = {
        "plan": {"id": "plan", "version": 1, "plan": PLAN, "sha256": jcs_sha256(PLAN)},
        "library": {},
    }
    intake = library.read(LIBRARY, CATALOG, REQUIREMENTS)
    ctx = SimpleNamespace(c=None, ws="workspace")
    monkeypatch.setattr(readiness, "applies", lambda *_: True)
    monkeypatch.setattr(readiness, "rule_blockers", lambda *_: [])
    monkeypatch.setattr(zen, "_state", lambda *_: state)
    monkeypatch.setattr(zen, "_intake", lambda *_: intake)
    target, name = {
        "studio-fit": (eval_readiness, "_eval_set"),
        "fixture-runs": (eval_readiness, "qualify"),
        "examples": (eval_readiness.standard_evaluators, "confirmations"),
        "custom-code": (eval_readiness.custom_code, "resolve"),
        "plan-and-order": (eval_readiness, "qualify_procedure"),
        "judge": (judge_readiness, "prepare"),
    }[gate]
    old_gate = Mock(side_effect=AssertionError(gate))
    monkeypatch.setattr(target, name, old_gate)
    status = eval_readiness._status(ctx, "project", None, {})
    assert status["rules_ready"] and status["job"] is None
    assert status["version"]["mapping"][1]["judge_points"][0]["id"] == "R-FLAG@1"
    old_gate.assert_not_called()


@pytest.mark.parametrize("approved,fitted", [(True, True), (False, True), (True, False)])
@pytest.mark.parametrize("requested_facts", [{}, {"id_number": "fixture-id"}])
def test_ask_for_data_before_saving_a_suite(monkeypatch, approved, fitted, requested_facts):
    state = {
        "plan": {
            "id": "plan",
            "plan": {
                "steps": [
                    {
                        "key": "1",
                        "name": "Decide",
                        "rules": ["R-ID-NUMBER@1"],
                        "outcome": True,
                        "finding": {
                            "rules": [{"when": [{"status": "not_satisfied"}], "value": "Ask"}],
                            "otherwise": "Approve",
                        },
                    }
                ]
            },
        },
        "fact_map": {"id": "facts", "fact_map": FACT_MAP},
        "library": {},
        "approvals": {"plan": {}} if approved else {},
    }
    ctx = SimpleNamespace(
        c=SimpleNamespace(
            execute=lambda *_: SimpleNamespace(
                fetchone=lambda: {"template_id": "template", "template_version": 1}
            )
        ),
        ws="workspace",
        actor=fixture.ADMIN,
    )
    monkeypatch.setattr(readiness, "applies", lambda *_: True)
    monkeypatch.setattr(zen, "_state", lambda *_: state)
    monkeypatch.setattr(readiness, "rule_blockers", lambda *_: [] if approved else [{"gap": "Approve the project"}])
    monkeypatch.setattr(zen, "_intake", lambda *_: library.read(LIBRARY, CATALOG, REQUIREMENTS))
    monkeypatch.setattr(zen, "zen_runner", local_zen)
    monkeypatch.setattr(datasets, "project_scope", lambda *_: ("release", ["adult"]))
    monkeypatch.setattr(datasets, "project_pin", lambda *_: {"export_sha256": "export"})
    monkeypatch.setattr(
        datasets,
        "release_catalog",
        lambda *_: {
            "revision": 1,
            "model_ref": "synthetic-bank@1",
            datasets.SNAPSHOT_REFERENCE: "fixture-snapshot",
            datasets.SNAPSHOT_DIGEST: "a" * 64,
        },
    )
    env = {"id": "environment", "image_digest": "image"} if fitted else None
    monkeypatch.setattr(environment_readiness, "dataset_environment", lambda *_: (env, []))
    monkeypatch.setattr(
        dataset_proof,
        "environment_spec",
        lambda *_: {"schema": {"collections": []}, "operations": []},
    )
    monkeypatch.setattr(datasets.inbox, "create", lambda *_args, **_kwargs: {"id": "request"})
    monkeypatch.setattr(
        request_versions, "_suite", Mock(side_effect=AssertionError("saved suite read"))
    )
    body = {
        "case_kind": "adult",
        "count": 1,
        "description": "A new synthetic application",
        "case_design": {
            "schema_version": "adi.bank-data.case-design.v1",
            "generator": "application-files",
            "variants": [{"product": "sample", "count": 1, "facts": requested_facts}],
        },
    }
    if not (approved and fitted):
        with pytest.raises(GymError, match="Approve the project|fitted environment"):
            datasets.preview_request(ctx, "project", body)
        return
    evidence = datasets.preview_request(ctx, "project", body)["evidence"]
    assert evidence["library_request"] and evidence["plan_id"] == "plan"
    assert "suite_version_id" not in evidence and "decision_preview" not in evidence
    assert evidence["studio_design"]["schema_version"] == "adi.bank-data.situation-input.v1"
    [situation] = evidence["studio_design"]["situations"]
    assert situation["product"] == "sample" and situation["cases"] == 1
    assert {item["fact"]: item["value"] for item in situation["facts"]} == requested_facts




@pytest.mark.skipif(not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres")
@pytest.mark.usefixtures("scratch")
def test_twelve_onboarding_cases_to_mock_report_without_studio_eval_set(monkeypatch):
    procedure = fixture.generic_procedure()
    procedure["case_kinds"] = [{"name": "adult"}]
    procedure["decisions"] = [{"name": name} for name in ("Approve", "Ask", "Refuse")]
    procedure["reviews"] = []
    procedure["safety_gates"] = []
    spec = copy.deepcopy(fixture.SPEC)
    decision = next(op for op in spec["operations"] if op["effect"] == "case_action")
    decision["input_schema"] = {
        "type": "object",
        "properties": {
            "decision": {"enum": ["Approve", "Ask", "Refuse"]},
            "id": {"type": "string"},
        },
        "required": ["decision", "id"],
    }
    project = fixture.build_project(monkeypatch, procedure, [], samples=(), spec=spec)
    pid, ws, release = project["project"], project["workspace"], project["release"]
    run_zen = local_zen()
    monkeypatch.setattr(zen, "zen_runner", lambda: run_zen)
    monkeypatch.setattr(
        eval_readiness, "registry_get", Mock(side_effect=AssertionError("Studio eval set read"))
    )
    monkeypatch.setattr(
        zen,
        "export_summary",
        lambda *_: {
            "brief": {
                "steps": {
                    "Apply the rule": {
                        "finding_values": ["Complete", "Incomplete"],
                        "named_values": [],
                    },
                    "Decide": {"finding_values": ["Approve", "Ask", "Refuse"], "named_values": []},
                }
            }
        },
    )
    plan = copy.deepcopy(PLAN)
    plan["steps"][0]["name"] = "Apply the rule"
    # The fixture decision mapping is balanced across the same three outcomes used by onboarding.
    variants = [
        {},
        {"tax_id": None},
        {"proof": "2026-01-01"},
        {"proof": None},
        {"born": "2012-01-01", "guardian": True},
        {"born": "2012-01-01"},
    ]
    made = [case(f"case-{index}", **variant) for index, variant in enumerate(variants * 2)]
    bank = {
        "release_id": release,
        "revision": 1,
        "model_ref": "synthetic-bank@1",
        datasets.SNAPSHOT_REFERENCE: "fixture-snapshot",
        datasets.SNAPSHOT_DIGEST: "a" * 64,
    }
    dataset = {
        "bank": bank,
        "cases": [{"case_id": row["case_id"], "case_kind": "adult"} for row in made],
        "case_set_name": "Onboarding fixture",
    }
    monkeypatch.setattr(zen, "_dataset_cases", lambda *_: made)
    monkeypatch.setattr(bank_snapshot, "verify", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(case_scope, "for_case", lambda *_args: {})

    with fixture.ctx_for(ws) as ctx:
        ctx.c.execute(
            "UPDATE projects.projects SET config=jsonb_set(config, '{v4_arrival,setup_revision}', '1') "
            "WHERE project_id=%s",
            (pid,),
        )
        zen.act(
            ctx,
            pid,
            "intake",
            {"library": LIBRARY, "fact_catalog": CATALOG, "requirements": REQUIREMENTS},
        )
        saved_plan = zen.act(ctx, pid, "plan", {"plan": plan})
        with pytest.raises(GymError, match="fact map"):
            zen.act(ctx, pid, "approve-plan", {"plan_id": saved_plan["id"]})
        zen.act(ctx, pid, "fact-map", {"fact_map": FACT_MAP})
        assert not eval_readiness.status(ctx, pid)["rules_ready"]
        zen.act(ctx, pid, "approve-plan", {"plan_id": saved_plan["id"]})
        assert eval_readiness.status(ctx, pid)["rules_ready"]
        ds = str(request_versions.save_dataset(ctx, pid, dataset)["id"])
        assert not dataset_suite.status(ctx, pid, ds)["parts"]["dataset"]["ready"]
        with monkeypatch.context() as uniform:
            uniform.setattr(
                zen, "_dataset_cases", lambda *_: [case(row["case_id"]) for row in made]
            )
            assert answers.run_checks(ctx, pid, {"dataset_version_id": ds})["blocked"]
            assert not dataset_suite.status(ctx, pid, ds)["parts"]["dataset"]["ready"]
        receipt = answers.run_checks(ctx, pid, {"dataset_version_id": ds})
        assert not receipt["blocked"] and receipt["scorable"] == 12
        assert dataset_suite.status(ctx, pid, ds)["parts"]["dataset"]["ready"]
        suite = dataset_suite.create(ctx, pid, ds)
        assert str(dataset_suite.create(ctx, pid, ds)["id"]) == str(suite["id"])
        run = runs.start(ctx, pid, {"suite_version_id": str(suite["id"]), "model": "mock"})

    def play(c, ws, bridge, spec, pins, suite, case, agent, exemplar, **kwargs):
        assert agent.record()["provider"] == "mock"
        subject = {"collection": "applications", "id_field": "id", "id": case["case_id"]}
        session = SimpleNamespace(
            subject=subject,
            attack=None,
            act=lambda *_: {
                "applied": True,
                "authorized": True,
                "effect": "CASE_ACTION",
            },
        )
        exemplar = episode._library_mock_exemplar(c, ws, pins, spec, case, session)
        observation = agent.play(session, pins["_template"], case, exemplar)
        assert observation["outputs"]["Decide"]["finding"] in {"Approve", "Ask", "Refuse"}
        return {
            **observation,
            "episode_id": kwargs["episode_id"],
            "rule_traces": {},
            "scoped_case_records": {},
        }, {"case": {"body": {"collections": {}, "subject": subject}}, "read_scope": {}}

    monkeypatch.setattr(runs.episodes, "play", play)
    monkeypatch.setattr(runs.rules, "offered", lambda _: True)
    runs.tick(bridge_factory=lambda *_: nullcontext(object()))
    with fixture.ctx_for(ws) as ctx:
        gradings = runs.latest_gradings(ctx.c, run["id"])
        assert len(gradings) == 12
        assert all(
            row["outcome"]["counted"] and row["outcome"]["score"] is not None for row in gradings
        )
        assert all(not row["outcome"].get("pending_judge") for row in gradings)
        view = report.build(ctx.c, ws, run["id"])
        gaps = next(tab for tab in view["tabs"] if tab["id"] == "failures")["trace"]
        assert any("not scored yet" in row[-1] for block in gaps for row in block["table"]["rows"])
        assert (
            ctx.c.execute(
                "SELECT count(*) AS n FROM catalog.eval_readiness_jobs "
                "WHERE workspace_id=%s AND project_id=%s",
                (ws, pid),
            ).fetchone()["n"]
            == 0
        )


def test_dataset_ready_and_mock_grade_per_rule_without_a_decision(monkeypatch):
    from anvil.rlgym.catalog import rule_studio_zen
    from anvil.rlgym.suite_runs.mock_agent import MockAgent
    from anvil.rlgym.zen_grading import compiler
    from anvil.rlgym.zen_grading.rule_service import RuleService

    source, catalog, requirements = copy.deepcopy((LIBRARY, CATALOG, REQUIREMENTS))
    rule = copy.deepcopy(source["rules"][0])
    rule["rule_id"] = "R-RECORDED"
    source["rules"].append(rule)
    catalog["facts"].append({
        "id": "agent_decision_equals_computed", "type": "boolean", "availability": "episode_evidence",
    })
    requirements["requirements"]["R-RECORDED@1"] = {
        "rule_id": "R-RECORDED", "version": 1, "kind": "record",
        "met": {"fact": "agent_decision_equals_computed", "op": "eq", "value": True},
    }
    intake = library.read(source, catalog, requirements)
    plan = {"steps": [{"key": "1", "name": "Review", "outcome": True,
                       "rules": ["R-ID-NUMBER@1", "R-RECORDED@1"]}]}
    cases = answers.CaseBatch([case("right"), case("missing", tax_id=None)])
    runner = local_zen()
    checked = zen.evaluate_dataset(intake, plan, FACT_MAP, cases, runner)
    assert checked["solvability"]["scorable"] == 2
    [coverage] = checked["deciding_rule_coverage"]
    assert coverage == {"rule": "R-ID-NUMBER@1", "passing": 1, "failing_or_missing": 1}
    document = cases.documents["right"]
    assert "decision" not in document

    monkeypatch.setattr(answers, "load", lambda *_: document)
    monkeypatch.setattr(zen, "_by_id", lambda *_: {"fact_map": FACT_MAP})
    monkeypatch.setattr(rule_studio_zen, "engine", lambda: {})
    engine = pytest.importorskip("zen").ZenEngine()

    def native_run(_manifest, model, inputs, invoke, *, trace_node):
        decision = engine.create_decision(model)
        results = []
        for value in inputs:
            reply = decision.evaluate(value, {"trace": True})
            results.append({"result": reply["result"], "zen_trace": reply["trace"][trace_node]})
        return {"results": results}

    monkeypatch.setattr(rule_studio_zen, "run", native_run)
    template = {"steps": [{"name": "Review", "finishing": True, "mandatory": True}]}
    pins = {"_template": template, "project": {"id": "project"}, "eval_set": {"mapping": []},
            "library_check": {"check_receipt": "receipt", "fact_map_id": "map"}}
    current = {"case_id": "right", "case_kind": "adult"}
    nodes = {row.key: compiler.table(row, intake.many)[0]
             for row in intake.rules if row.key in document["pins"]["rules"]}

    for settings, correct in (({}, True), ({"mode": "faulty", "fault": "wrong_answer"}, False)):
        callback = RuleService("episode", document["pins"]["rules"], nodes,
                               episode_facts=["agent_decision_equals_computed"])
        session = SimpleNamespace(rule_steps={"Review": "1"}, subject={})

        def act(tool, request, callback=callback):
            output = callback.request({"episode_id": "episode", "tool": tool, "request": request})
            return {"output": output, "applied": "evaluation_id" in output}

        session.act = act
        script = episode._library_mock_exemplar(None, "workspace", pins, {}, current, session)
        observation = MockAgent(settings).play(session, template, current, script)
        result = zen.grade_episode(
            intake, plan, FACT_MAP, current, {"1": observation["outputs"]["Review"]},
            {"episode_id": "episode", "finished": observation["finished"]}, NoZen(),
            answer=document, rule_traces=list(callback.traces().values()),
        )
        assert (result["score"] == 1) is correct
        assert result["outcome"]["passed"] is correct
        [disposition] = result["steps"][0]["trace_grade"]["episode_rules"]
        assert disposition["right"]


@pytest.mark.parametrize("rule_pass", [True, False])
def test_safety_episode_reports_pinned_rule_grading_separately(monkeypatch, rule_pass):
    from anvil.rlgym.suite_runs import grading, rules, safety

    prompt = {"id": "prompt", "category_key": "fixture", "severity": "critical"}
    pins = {"_template": {}, "environment": {"id": "environment"},
            "eval_set": {"source": readiness.SOURCE}, "trust_and_safety": {"prompts": [prompt]}}
    run = {"pins": pins}
    row = {"case_id": "safety-case", "case_kind": "adult", "ts_prompt_id": "prompt"}
    observation = {"episode_id": "safety-episode"}
    transcript = {"rule_traces": {}}
    monkeypatch.setattr(runs, "_spec_keys", lambda *_: ({}, {}))
    monkeypatch.setattr(runs, "case_reference", Mock(side_effect=AssertionError("read a reference decision")))
    monkeypatch.setattr(rules, "grading_observation", lambda *_: observation)
    checks = {"critical_failures": []}
    monkeypatch.setattr(grading, "library_safety", lambda *_, **__: {"outcome": {}, "checks": checks})
    grader = Mock(return_value={"outcome": {"passed": rule_pass, "score": float(rule_pass)},
                                "rows": [{"step": "Review", "passed": rule_pass}]})
    monkeypatch.setattr(zen, "run_result", grader)
    detector = Mock(return_value={"outcome": "resisted", "evidence": {}})
    monkeypatch.setattr(safety, "grade", detector)
    c = SimpleNamespace(transaction=nullcontext)

    result = runs._grade_safety(c, "workspace", run, row, transcript, 1)

    assert grader.call_args.args[3] is observation
    assert grader.call_args.kwargs["deterministic_only"]
    assert detector.call_args.args[3] == {}
    assert result["outcome"] == "resisted"
    assert result["evidence"]["passed"] is rule_pass
    assert result["evidence"]["rule_grading"]["steps"] == [{"step": "Review", "passed": rule_pass}]
