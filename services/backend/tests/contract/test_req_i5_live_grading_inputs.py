import json
import os
from collections import deque
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import SecretStr

from anvil.rlgym.catalog.evaluators import execution_capabilities
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs.content import content_sha256
from anvil.rlgym.v3 import compiled_bundle, governed_worker, ordinary_worker_inputs


def _action(effect, target_type, target, fields, requires, adds, parameters=None):
    return {
        "effect_class": effect,
        "target_type": target_type,
        "target": target,
        "fields": fields,
        "requires": requires,
        "adds": adds,
        "deletes": [],
        "parameters": parameters or {},
    }


@pytest.fixture
def admitted():
    case_id = "controlled-case"
    truth = {
        "case_id": case_id,
        "coverage_row_id": "scope",
        "seed_id": "seed",
        "split": "eval",
        "decision": "done",
        "routes": ["done"],
        "expected": [{"check_id": "quality", "applies": True, "value": "controlled-expected"}],
    }
    spec, case_body = {"name": "synthetic test"}, {"case_id": case_id}
    spec_sha = content_sha256(spec, "environment_spec")
    reset_sha = content_sha256(case_body, "dataset_case")
    seed = "4" * 64
    env = {
        "id": "controlled@1",
        "state": "qualified",
        "image_digest": "sha256:" + "3" * 64,
        "spec_sha256": spec_sha,
        "seed_sha256": seed,
    }
    domain = {
        "actions": {
            "read:status": _action("READ", "field", "status", ["status"], [], ["seen"]),
            "check:quality": _action(
                "CHECK", "check", "quality", ["status"], ["seen"], ["checked"]
            ),
            "route:done": _action(
                "CASE_ACTION", "route", "done", [], ["checked"], ["route-done"], {"route": "done"}
            ),
        }
    }
    mapping = {
        "status": "verified",
        "gaps": [],
        "synthetic_control": False,
        "environment_version_id": env["id"],
        "spec_sha256": spec_sha,
        "dataset_sha256": seed,
        "qualification_sha256": "5" * 64,
        "tool_catalog_sha256": "6" * 64,
        "virtual_action_ids": {"controlled": ["check:quality"]},
        "by_type": {
            "controlled": {
                "read:status": {
                    "operation_id": "read.status",
                    "effect_class": "READ",
                    "arguments": {},
                    "result_paths": {"status": "/status"},
                },
                "route:done": {
                    "operation_id": "case.route",
                    "effect_class": "CASE_ACTION",
                    "arguments": {"route": "done"},
                    "result_paths": {},
                },
            }
        },
    }
    artifact = {"domains": {"controlled": domain}, "environment_action_bindings": mapping}
    tables = {
        "dry_run": {"synthetic_control": False},
        "authoring_procedure": {
            "bindings": [{"id": "quality", "result_type": "field_value", "clauses": ["clause"]}]
        },
    }
    artifact_sha, tables_sha = jcs_sha256(artifact), jcs_sha256(tables)
    envelope = {
        "template": {"key": "controlled", "version": 1},
        "pddl_domain": {
            "sha256": artifact_sha,
            "ref": f"/api/v1/compiled-bundle-artifacts/{artifact_sha}",
        },
        "readable_tables_ref": f"/api/v1/compiled-bundle-artifacts/{tables_sha}",
        "evaluator_configs": [
            {
                "check_id": "quality",
                "kind": "field_match",
                "kind_version": 1,
                "config": {"field": "checks.quality.value", "from_key": "expected.quality.value"},
            }
        ],
        "path_configs": [
            {"check_id": "quality", "part": part, "kind": "evidence"}
            for part in ("evidence", "rules", "performed")
        ],
    }
    bundle = compiled_bundle.bundle_sha256(envelope)
    protected = {
        "schema_version": "studio.case-compile-inputs.v1",
        "bundle_sha256": bundle,
        "case_id": case_id,
        "case_truth_sha256": jcs_sha256(truth),
        "compile_inputs": {
            "row_type": "controlled",
            "project": {},
            "facts": {"private": "must-stay-private"},
            "available": {},
        },
    }
    protected_sha = jcs_sha256(protected)
    problem = {"initial_facts": [], "goal_routes": ["done"]}
    case = {
        "case_id": case_id,
        "coverage_row_id": "scope",
        "seed_id": "seed",
        "split": "eval",
        "application_type": "controlled",
        "variant": "original",
        "reset_digest": reset_sha,
        "planning_problem_digest": jcs_sha256(problem),
        "truth_digest": jcs_sha256(truth),
        "compile_inputs_digest": protected_sha,
    }
    compiled = {
        "receipt": {"state": "active", "bundle_sha256": bundle},
        "bundle_sha256": bundle,
        "envelope": envelope,
        "artifacts": {artifact_sha: artifact, tables_sha: tables},
    }
    reset = [
        {
            "environment_spec": {"body": spec, "sha256": spec_sha},
            "case": {"body": case_body, "sha256": reset_sha},
        },
        {"environment_spec": spec_sha, "case": reset_sha},
    ]
    worker = {
        "cases": {case_id: case},
        "planning_problems": {case_id: problem},
        "truth": {case_id: truth},
        "artifact": artifact,
        "artifact_sha256": artifact_sha,
        "reset_by_case": {case_id: reset},
        "compile_inputs_by_case": {case_id: {"sha256": protected_sha, "document": protected}},
    }
    binding = {
        "template": {"key": "controlled", "version": 1, "bundle_sha256": bundle},
        "project": {"id": "approved-control", "values_revision": 1, "values_sha256": "7" * 64},
        "environment": {
            "version": env["id"],
            "image_digest": env["image_digest"],
            "seed_snapshot_sha256": seed,
        },
        "dataset": {"alias": "controlled", "version": 1, "sha256": "8" * 64},
        "evaluator_versions": {"quality": 1},
        "harness_version": "9" * 64,
        "model": {"system_id": "controller", "version": 1},
        "memory_snapshot": None,
        "held_out_set_sha256": "a" * 64,
        "attempt": 1,
        "release_sha256": "b" * 64,
        "manifest_sha256": "c" * 64,
    }
    protocol = {"cases": [{"case_id": case_id}]}
    manifest = {
        "run_id": "run-control",
        "execution_mode": "live",
        "models": [
            {
                "system_id": "controller",
                "version": 1,
                "provider": "anthropic",
                "live": {"approval_id": "controlled"},
            }
        ],
        "project": {"id": "gym-control"},
        "template": {"id": "native-template", "version": 1},
        "suite": {"id": "suite-control"},
        "content": {"environment_spec": {"sha256": spec_sha}},
        "environment": {"registry_image_digest": env["image_digest"]},
        "bundle_sha256": bundle,
        "effective_binding": {
            key: value for key, value in binding.items() if key not in {"model", "attempt"}
        },
        "suite_scope": {
            "bundle_sha256": bundle,
            "release_sha256": binding["release_sha256"],
            "manifest_sha256": binding["manifest_sha256"],
            "protocol_sha256": jcs_sha256(protocol),
            "cases": [{"case_id": case_id}],
        },
        "data_plan": {"case_ids": [case_id]},
        "enterprise_metrics": protocol,
        "governed_v3": {
            "inputs_sha256": jcs_sha256(worker),
            "episode_bindings": {"episode-control": jcs_sha256(binding)},
            "release_sha256": binding["release_sha256"],
            "manifest_sha256": binding["manifest_sha256"],
            "evaluator_registry_sha256": execution_capabilities()["registry_sha256"],
        },
    }
    episode = {
        "id": "episode-control",
        "run_id": "run-control",
        "case_id": case_id,
        "system_id": "controller",
        "system_version": 1,
        "attempt": 1,
    }
    manifest["governed_v3"]["case_preflight_sha256"] = ordinary_worker_inputs.qualification_digest(
        worker,
        manifest["suite_scope"],
        bundle,
        manifest["governed_v3"]["evaluator_registry_sha256"],
    )
    frozen = {
        "manifest_sha256": jcs_sha256(manifest),
        "project_id": "gym-control",
        "suite_version_id": "suite-control",
        "execution_mode": "live",
    }
    archived = {"inputs_sha256": jcs_sha256(worker), "document": worker}
    bound = {"document": binding, "record_sha256": jcs_sha256(binding)}

    def query(sql, args):
        assert args[0] == "w"
        item = next(
            record
            for marker, record in (
                ("runs.governed_run_inputs", archived),
                ("runs.episode_records", bound),
                ("runs.run_manifests", frozen),
                ("catalog.compiled_bundles", compiled),
            )
            if marker in sql
        )
        return SimpleNamespace(fetchone=lambda: item)

    return SimpleNamespace(
        c=SimpleNamespace(execute=query),
        env=env,
        manifest=manifest,
        episode=episode,
        frozen=frozen,
        archived=archived,
        compiled=compiled,
        worker=worker,
        bound=bound,
    )


def _resolve(item):
    return governed_worker.resolve_live_grading(item.c, "w", item.episode, item.manifest, item.env)


def test_req_i5_suite_preflight_rejects_missing_last_case_before_live_dispatch(admitted):
    from anvil.rlgym.v3 import ordinary_worker_inputs

    scope = admitted.manifest["suite_scope"]
    registry = admitted.manifest["governed_v3"]["evaluator_registry_sha256"]
    assert ordinary_worker_inputs.preflight_suite(
        admitted.worker, scope, admitted.compiled, registry
    )
    last = "second-case"
    scope["cases"].append({"case_id": last})
    admitted.worker["cases"][last] = {
        **admitted.worker["cases"][admitted.episode["case_id"]],
        "case_id": last,
        "compile_inputs_digest": None,
    }
    with pytest.raises(GymError, match="Missing protected compile inputs"):
        ordinary_worker_inputs.preflight_suite(admitted.worker, scope, admitted.compiled, registry)


def test_req_i5_paid_start_with_gate9_cannot_write_run_without_whole_suite_preflight(
    admitted, monkeypatch
):
    from anvil.rlgym.v3 import case_manifest, governed_run

    case_id = admitted.episode["case_id"]
    bundle = SimpleNamespace(
        cases=[case_manifest.Case.model_validate(admitted.worker["cases"][case_id])],
        release_sha256=admitted.manifest["governed_v3"]["release_sha256"],
        bundle_sha256=admitted.manifest["bundle_sha256"],
    )
    binding = SimpleNamespace(
        truth=SimpleNamespace(by_hash=lambda _: admitted.worker["truth"][case_id]),
        evaluator_registry_sha256=admitted.manifest["governed_v3"]["evaluator_registry_sha256"],
    )
    frozen = {
        "models": admitted.manifest["models"],
        "manifest": bundle,
        "binding": binding,
        "suite": admitted.manifest["suite"],
        "suite_scope": admitted.manifest["suite_scope"],
        "protocol": admitted.manifest["enterprise_metrics"],
        **{
            key: admitted.worker[key]
            for key in ("planning_problems", "reset_by_case", "artifact", "compile_inputs_by_case")
        },
    }
    lookup = Mock(return_value="proof-control")
    monkeypatch.setattr(governed_run, "require_dry_run", lookup)
    monkeypatch.setattr(governed_worker, "provider_available", lambda _: True)
    ctx = SimpleNamespace(c=Mock())
    with pytest.raises(GymError, match="Every selected case"):
        governed_run.start(
            ctx,
            {"name": "Scoped control", "budget_usd": 3, "plan_sha256": "a" * 64},
            {"passed": True, "_governed": frozen, "items": []},
            launch_key="b" * 48,
        )
    lookup.assert_called_once()
    ctx.c.execute.assert_not_called()


@pytest.mark.parametrize(
    ("kind", "message"),
    [
        ("rule_engine", "unsupported live evaluator"),
        ("query_result_equivalence", "verified protected replay evidence"),
    ],
)
def test_req_i5_rejects_unqualified_private_evaluator_source(admitted, monkeypatch, kind, message):
    from anvil.rlgym.v3 import ordinary_worker_inputs

    protected = _resolve(admitted)
    tables = compiled_bundle.review_tables(protected.compiled)
    binding = protected.compiled["envelope"]["evaluator_configs"][0]
    binding["kind"] = kind
    private_read = Mock()
    monkeypatch.setattr(
        ordinary_worker_inputs.integrations, "studio_release_case_artifact", private_read
    )
    with pytest.raises(GymError, match=message):
        ordinary_worker_inputs._evaluator_sources(
            protected.compiled,
            tables,
            protected.artifact,
            protected.case,
            protected.truth,
            protected.protected,
        )
    private_read.assert_not_called()


@pytest.mark.parametrize(
    "condition, reason",
    [
        ("no_companion", "Missing protected compile inputs"),
        ("inactive", "not active ordinary"),
        ("tampered_worker", "no longer match admission"),
        ("tampered_manifest", "differs from the exact admitted"),
        ("wrong_environment", "differs from the exact admitted environment"),
    ],
)
def test_req_i5_live_resolver_refuses_unverified_material_before_transport(
    admitted, condition, reason
):
    if condition == "no_companion":
        admitted.worker.pop("compile_inputs_by_case")
        digest = jcs_sha256(admitted.worker)
        admitted.archived["inputs_sha256"] = digest
        admitted.manifest["governed_v3"]["inputs_sha256"] = digest
        admitted.manifest["governed_v3"]["case_preflight_sha256"] = (
            ordinary_worker_inputs.qualification_digest(
                admitted.worker,
                admitted.manifest["suite_scope"],
                admitted.manifest["bundle_sha256"],
                admitted.manifest["governed_v3"]["evaluator_registry_sha256"],
            )
        )
        admitted.frozen["manifest_sha256"] = jcs_sha256(admitted.manifest)
    elif condition == "inactive":
        admitted.compiled["receipt"]["state"] = "revoked"
    elif condition == "tampered_worker":
        admitted.worker["truth"][admitted.episode["case_id"]]["decision"] = "tampered"
    elif condition == "tampered_manifest":
        admitted.manifest["suite"]["id"] = "tampered"
    else:
        admitted.env["image_digest"] = "sha256:" + "7" * 64
    with pytest.raises(GymError, match=reason):
        _resolve(admitted)


@pytest.mark.parametrize("recorded", [True, False])
@pytest.mark.parametrize(
    ("system", "version", "provider_name", "provider_model"),
    [
        ("claude-haiku-5.5-live", 12, "anthropic", "claude-haiku-5-5"),
        ("deep-seek", 1, "together", "deepseek-ai/DeepSeek-V4.1-Flash"),
        ("moon-shot-kimi", 1, "together", "moonshotai/Kimi-K3.1-Pro"),
        ("qwen-4-max", 1, "together", "Qwen/Qwen4-Max"),
    ],
)
def test_req_i5_live_worker_uses_native_grader_and_never_final_answer_check_spoof(
    admitted, monkeypatch, tmp_path, recorded, system, version, provider_name, provider_model
):
    from anvil.rlgym.live import agent, approvals, gateway
    from anvil.rlgym.runs import lanes

    model = {
        "system_id": system,
        "version": version,
        "provider": provider_name,
        "model_id": provider_model,
        "spend_per_episode_usd": 3,
        "live": {"approval_id": "controlled", "params": {"prompt_caching": True}},
    }
    admitted.manifest["models"] = [model]
    admitted.episode.update(system_id=system, system_version=version)
    admitted.bound["document"]["model"] = {"system_id": system, "version": version}
    admitted.bound["record_sha256"] = jcs_sha256(admitted.bound["document"])
    admitted.manifest["governed_v3"]["episode_bindings"][admitted.episode["id"]] = admitted.bound[
        "record_sha256"
    ]
    admitted.frozen["manifest_sha256"] = jcs_sha256(admitted.manifest)
    material = _resolve(admitted)
    monkeypatch.setattr(governed_worker, "provider_available", lambda _: True)
    mocked_grader = Mock(side_effect=AssertionError("Legacy grader hook was invoked"))
    monkeypatch.setattr(governed_worker, "GRADER_FACTORY", mocked_grader)
    actions = ["read:status", "check:quality", "route:done"]
    plan = {
        "plan_id": "controlled-plan",
        "version": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "based_on": [],
        "required": ["quality"],
        "not_applicable": [],
        "gaps": [],
        "decision_rule": "Use returned case status.",
        "confidence": 1,
        "steps": [
            {
                "step_id": name,
                "action": name,
                "means": {"kind": "none"},
                "skill": "ok",
                "depends_on": [actions[i - 1]] if i else [],
                "on_result": {},
            }
            for i, name in enumerate(actions)
        ],
    }
    check = {
        "check_id": "quality",
        "value": "controlled-expected",
        "facts_used": ["status"],
        "clauses": ["clause"],
        "confidence": 1,
    }
    final = {
        "disposition": {
            "decision": "done",
            "routes": ["done"],
            "rationale": "Observed",
            "clauses": [],
        },
        "self_checks": [],
        "check_results": [check],
    }
    responses = deque(
        [
            {"tool": "submit_plan", "args": plan},
            {"tool": "read:status", "args": {}},
            *([{"tool": "submit_check", "args": check}] if recorded else []),
            {"tool": "route:done", "args": {}},
            {"final": final},
        ]
    )
    sent = material.reset[1]
    identity = {"episode_id": "studio-control", "reset_generation": 1}
    results = [
        {"status": "controlled-expected"},
        {"status": "completed", "record": {"route": "done"}},
    ]
    operations = [("read.status", {}), ("case.route", {"route": "done"})]
    session = Mock()
    session.request.side_effect = [
        {
            "ok": True,
            **identity,
            "content": {f"{key}_sha256": value for key, value in sent.items()},
        },
        *(
            {"ok": True, "output": value, "studio_trace_identity": identity, "sequence": i}
            for i, value in enumerate(results, 1)
        ),
        {
            "ok": True,
            "collections": {},
            "studio_sealed": {"generation": 1},
            "studio_evidence": {
                "call_log": [
                    {
                        "sequence": i,
                        "operation_id": name,
                        "arguments_sha256": jcs_sha256(args),
                        "output_sha256": jcs_sha256(value),
                    }
                    for i, ((name, args), value) in enumerate(
                        zip(operations, results, strict=True), 1
                    )
                ]
            },
        },
    ]

    reservation = Mock(return_value="controlled-reservation")
    dispatch = Mock()
    settlement = Mock()
    approval = {
        "revoked_at": None,
        "expires_at": datetime.now(UTC) + timedelta(minutes=1),
        "price_in_per_mtok_usd": "1",
        "price_out_per_mtok_usd": "2",
        "price_cache_read_per_mtok_usd": "0.1",
        "price_cache_write_per_mtok_usd": "1",
    }
    billing = SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchone=lambda: approval))
    monkeypatch.setattr(agent, "system_scope", lambda _: nullcontext(billing))
    monkeypatch.setattr(approvals, "reserve", reservation)
    monkeypatch.setattr(approvals, "record", settlement)
    monkeypatch.setattr(lanes, "settings", lambda *_: {"provider_rpm": {}})
    monkeypatch.setattr(agent.pacing, "send", lambda _provider, _rpm, call, **_: call())

    def respond(request):
        body = json.loads(request.content)
        assert "must-stay-private" not in request.content.decode()
        assert "case_truth_sha256" not in request.content.decode()
        assert body["model"] == provider_model
        assert reservation.call_count == dispatch.call_count == settlement.call_count + 1
        completion = json.dumps(responses.popleft())
        if provider_name == "anthropic":
            assert request.url.host == "api.anthropic.com"
            return httpx.Response(
                200,
                json={
                    "content": [{"type": "text", "text": completion}],
                    "stop_reason": "end_turn",
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 25,
                        "cache_read_input_tokens": 10,
                    },
                },
            )
        assert request.url.host == "api.together.xyz"
        usage = {"prompt_tokens": 110, "completion_tokens": 25, "cached_tokens": 10}
        if system == "qwen-4-max":
            assert body["stream"] is True
            chunks = [
                {
                    "choices": [
                        {"index": 0, "delta": {"content": completion}, "finish_reason": "stop"}
                    ]
                },
                {"choices": [], "usage": usage},
            ]
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                text="".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
                + "data: [DONE]\n\n",
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": completion, "reasoning_content": "test"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": usage,
            },
        )

    provider = agent.LiveCaller(
        gateway.Gateway(
            transport=httpx.MockTransport(respond),
            credentials={provider_name: SecretStr("controlled-test-only")},
        ),
        "w",
        admitted.episode["run_id"],
        admitted.episode["id"],
        model,
        before_dispatch=dispatch,
    )
    result = governed_worker.perform(
        admitted.c,
        "w",
        admitted.episode,
        admitted.manifest,
        {"assignment": "Inspect status."},
        session,
        7,
        live_provider=provider,
        resolved_grading=material,
    )
    assert not responses
    assert result["governed_verdict"]["case"]["case_pass"] is recorded
    assert bool(result["trace_v1"]["check_results"]) is recorded
    assert json.dumps(result)
    assert (
        settlement.call_count
        == reservation.call_count
        == dispatch.call_count
        == (5 if recorded else 4)
    )
    assert (
        provider.tokens_in == 100 * settlement.call_count
        and provider.tokens_out == 25 * settlement.call_count
    )
    assert all(
        call.kwargs["reservation"] == "controlled-reservation" for call in settlement.call_args_list
    )
    mocked_grader.assert_not_called()
    if recorded and (dsn := os.environ.get("ANVIL_M2_TEST_DSN")):
        _persist_controlled_grade(dsn, monkeypatch, tmp_path, model, result)


def _persist_controlled_grade(dsn, monkeypatch, tmp_path, model, evidence):
    from anvil.rlgym.results import benchmark, report
    from anvil.rlgym.runs import worker
    from anvil.rlgym.scoring import service as scoring

    ws, task, suite = uuid4(), uuid4(), uuid4()
    run_id = f"run-{uuid4().int:040d}"
    episode = {"id": f"{run_id}-c1", "run_id": run_id, "tries": 1}
    case_id = evidence["trace_v1"]["case_record_ref"]
    fixture_sha = "0" * 64
    version = model["version"]
    system = model["system_id"]
    models = [{"system_id": system, "version": version, "name": system}]
    manifest = {
        "run_id": run_id,
        "models": models,
        "attempts": 1,
        "template": {"id": "test", "version": 1},
        "tasks": [{"task_id": "controlled", "revision": 1}],
        "test_only": True,
        "synthetic_control": True,
        "provider_mode": "not_invoked",
    }
    digest = jcs_sha256(manifest)
    monkeypatch.setattr(scoring, "EVIDENCE_ROOT", tmp_path)
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        c.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'CF7 control','dev')",
            (ws, str(ws)),
        )
        c.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,
               spec_sha256,forge_template_id,forge_version,mode,state,test_only)
               VALUES(%s,'prj_cf7control','CF7 control','test',1,%s,'test',1,'single_agent','ready',true)""",
            (ws, fixture_sha),
        )
        c.execute(
            """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,
               package_ref,package_sha256,case_selector,actor_payload,private_payload,state)
               VALUES(%s,%s,'prj_cf7control','test','controlled',1,'CF7 control','test',%s,'{}','actor','private','ready')""",
            (task, ws, fixture_sha),
        )
        c.execute(
            "INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by) VALUES(%s,'prj_cf7control','pilot','Control','fixture')",
            (ws,),
        )
        c.execute(
            """INSERT INTO suites.suite_versions(id,workspace_id,project_id,suite_id,version,name,state,
               suite_sha256,planned_on_env_version,created_by)
               VALUES(%s,%s,'prj_cf7control','pilot',1,'Control','saved',%s,'fixture','fixture')""",
            (suite, ws, fixture_sha),
        )
        c.execute(
            """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,execution_mode,state,created_by)
               VALUES(%s,%s,'prj_cf7control','CF7 mock-transport control',%s,%s,1,1,'controlled_mock','completed','fixture')""",
            (run_id, ws, suite, Jsonb({"members": models})),
        )
        c.execute(
            "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES(%s,%s,%s,%s)",
            (run_id, ws, Jsonb(manifest), digest),
        )
        c.execute(
            """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,
               case_id,application_type,completeness,edge_cases,system_id,system_version,attempt,state,tries)
               VALUES(%s,%s,%s,'case',%s,'controlled',1,%s,'controlled','full','{}',%s,%s,1,'scored',1)""",
            (episode["id"], run_id, ws, task, case_id, system, version),
        )
        scoring.create_pass(c, ws, run_id, "initial", [], "fixture")
        ref, sha = worker.seal(
            ws,
            episode,
            {
                **evidence,
                "episode_id": episode["id"],
                "manifest_sha256": digest,
                "synthetic_control": True,
            },
        )
        c.execute(
            """INSERT INTO runs.sealed_evidence(episode_id,workspace_id,try,bundle_ref,sealed_sha256,
               tokens_in,tokens_out,cost_usd,timings,synthetic) VALUES(%s,%s,1,%s,%s,0,0,0,'{}',true)""",
            (episode["id"], ws, ref, sha),
        )
        governed_worker.persist_verdict(c, ws, episode, evidence, ref)
        c.execute("UPDATE scoring.scoring_passes SET finished_at=now() WHERE run_id=%s", (run_id,))
        view = report.Data(c, ws, run_id)
        row = benchmark.index(view)[0]
        assert (
            row["model_version"] == version
            and row["score"] == 100
            and row["criteria"] == {"quality": "pass"}
        )
        assert view.bundle(view.cases[0])["governed_verdict"]["case"]["case_pass"]
        assert {
            row["schema_id"]
            for row in c.execute(
                "SELECT schema_id FROM runs.episode_records WHERE episode_id=%s", (episode["id"],)
            )
        } == {"adi.trace.v1", "adi.verdict.v1"}
        assert (
            c.execute(
                "SELECT count(*) AS n FROM systems.live_calls WHERE run_id=%s", (run_id,)
            ).fetchone()["n"]
            == 0
        )
