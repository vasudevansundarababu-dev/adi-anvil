import json
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.catalog.evaluators import execution_capabilities
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs.content import content_sha256
from anvil.rlgym.v3 import compiled_bundle, governed_worker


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
    )


def _resolve(item):
    return governed_worker.resolve_live_grading(item.c, "w", item.episode, item.manifest, item.env)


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
def test_req_i5_live_worker_uses_native_grader_and_never_final_answer_check_spoof(
    admitted, monkeypatch, recorded
):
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

    def provider(messages):
        assert "must-stay-private" not in json.dumps(messages)
        assert "case_truth_sha256" not in json.dumps(messages)
        return SimpleNamespace(text=json.dumps(responses.popleft()))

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
    mocked_grader.assert_not_called()
