import importlib
import json
from collections import deque
from contextlib import contextmanager
from types import MappingProxyType, SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.api import app
from anvil.config import setting
from anvil.rlgym import integrations
from anvil.rlgym.common import Actor, Ctx, set_scope
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import service, worker
from anvil.rlgym.v3 import governed_run, governed_worker, run_pins
from anvil.rlgym.v3.case_manifest import CaseManifest


def test_req_p1_req_i7_normal_v3_admits_binding_and_uses_only_governed_mock_worker(
    monkeypatch, tmp_path
):
    dsn = setting("MIGRATION_DATABASE_URL")
    workspace, suite_id, task_id = uuid4(), uuid4(), uuid4()
    project = f"prj_{uuid4().hex[:12]}"
    bundle, release = (digit * 64 for digit in "12")
    published_data = {"alias": "case-dataset", "version": 2, "sha256": "5" * 64}
    spec = {"name": "mock-schema"}
    env = {
        "id": f"fixture-{uuid4().hex[:8]}@2",
        "state": "qualified",
        "image_digest": "sha256:" + "d" * 64,
        "seed_sha256": "6" * 64,
        "seed_family": "fixture",
    }
    environment_pins = {
        "environment_version_id": env["id"],
        "spec_sha256": jcs_sha256(spec),
        "tool_catalog_sha256": "7" * 64,
        "dataset_sha256": env["seed_sha256"],
        "qualification_sha256": "8" * 64,
    }
    provenance = {
        "project_id": str(uuid4()),
        "template": {"key": "mock-release", "version": 2, "bundle_sha256": bundle},
        "dataset": published_data,
        "values": {"revision": 1, "sha256": "9" * 64},
        "policy": {"revision": 1, "sha256": "a" * 64},
    }
    case_id = "MOCK-CASE"
    case_body = {
        "subject": {"collection": "case", "id_field": "case_id", "id": case_id},
        "collections": {"case": [{"case_id": case_id}]},
    }
    reset_digest = jcs_sha256(case_body)
    truth = {
        "case_id": case_id,
        "expected": [{"check_id": "check", "value": "GOVERNED-ONLY-REFERENCE"}],
        "split": "eval",
        "seed_id": "seed",
        "coverage_row_id": "coverage",
    }
    truth_digest = jcs_sha256(truth)
    case = {
        "case_id": case_id,
        "coverage_row_id": "coverage",
        "seed_id": "seed",
        "split": "eval",
        "variant": "original",
        "application_type": "case",
        "reset_digest": reset_digest,
        "planning_problem_digest": "b" * 64,
        "truth_digest": truth_digest,
    }
    approved_manifest = CaseManifest.model_validate(
        {
            "schema_version": "adi.case-manifest.v1",
            "release_sha256": release,
            "bundle_sha256": bundle,
            "canonical_model": {"ref": "mock@2", "sha256": "c" * 64, "status": "approved"},
            "dataset": published_data,
            "coverage_verification_sha256": "d" * 64,
            "coverage_approval_id": "coverage-receipt",
            "cases": [case],
        }
    )
    artifact = {
        "domains": {
            "case": {
                "actions": {
                    "inspect": {
                        "effect_class": "READ",
                        "fields": ["record.value"],
                        "requires": [],
                        "adds": ["route-done"],
                        "deletes": [],
                    }
                }
            }
        },
        "environment_action_bindings": {
            **environment_pins,
            "status": "verified",
            "gaps": [],
            "synthetic_control": False,
            "virtual_action_ids": {"case": []},
            "by_type": {
                "case": {
                    "inspect": {
                        "effect_class": "READ",
                        "operation_id": "case.read.alias",
                        "arguments": {"case_id": case_id},
                        "result_paths": {"record.value": "/value"},
                    }
                }
            },
        },
    }
    calls = []
    models = [
        {
            "system_id": "mock",
            "version": 1,
            "name": "Mock",
            "provider": "mock",
            "model_id": "mock",
            "ok": True,
        }
    ]
    monkeypatch.setattr(run_pins, "check_conformance", lambda _, **kw: "e" * 64)
    monkeypatch.setattr(
        run_pins,
        "preload_truth",
        lambda *args, **kw: run_pins.RunTruth(
            MappingProxyType({case_id: truth_digest}),
            frozenset(),
            MappingProxyType({truth_digest: json.dumps(truth)}),
        ),
    )
    protocol = {"cases": [{"task_id": "task", "revision": 1, "case_id": case_id}]}
    pddl_digest = jcs_sha256(artifact)
    envelope = {
        "template": {"key": "mock-release"},
        "pddl_domain": {"sha256": pddl_digest},
        "metric_protocol_ref": {"sha256": jcs_sha256(protocol)},
        "evaluator_configs": [{"check_id": "check", "kind": "state", "kind_version": 1}],
    }
    reset_parts = {
        "environment_spec": {"body": spec, "sha256": environment_pins["spec_sha256"]},
        "case": {"sha256": reset_digest},
    }
    reset_hashes = {key: item["sha256"] for key, item in reset_parts.items()}
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        conn.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'Fixture','dev')",
            (workspace, str(workspace)),
        )
        conn.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
                          forge_template_id,forge_version,mode,state,config) VALUES(%s,%s,'Fixture','mock-release',2,%s,'mock',2,'single_agent','ready',%s)""",
            (
                workspace,
                project,
                "1" * 64,
                Jsonb({"bundle_sha256": bundle, "authoring_export": provenance}),
            ),
        )
        conn.execute(
            "INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by) VALUES(%s,%s,'mock','Fixture','test')",
            (workspace, project),
        )
        conn.execute(
            """INSERT INTO suites.suite_versions(id,workspace_id,project_id,suite_id,name,state,version,suite_sha256,planned_on_env_version,created_by)
                         VALUES(%s,%s,%s,'mock','Fixture','draft',NULL,NULL,%s,'test')""",
            (suite_id, workspace, project, env["id"]),
        )
        actor = {"assignment": "Inspect the case."}
        package = jcs_sha256(actor)
        conn.execute(
            "INSERT INTO projects.task_payloads(workspace_id,package_sha256,part,content,content_sha256) VALUES(%s,%s,'actor',%s,%s)",
            (workspace, package, Jsonb(actor), package),
        )
        conn.execute(
            """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,package_ref,
                          package_sha256,case_selector,actor_payload,private_payload,state) VALUES(%s,%s,%s,'mock','task',1,'Fixture','fixture',%s,%s,'actor','private','ready')""",
            (
                task_id,
                workspace,
                project,
                package,
                Jsonb({"coverage_rows": ["coverage"], "dataset": published_data}),
            ),
        )
        conn.execute(
            "INSERT INTO suites.suite_tasks(suite_version_id,workspace_id,task_import_id) VALUES(%s,%s,%s)",
            (suite_id, workspace, task_id),
        )
        conn.execute(
            """INSERT INTO suites.data_plans(suite_version_id,workspace_id,sample_size,stratify_by,completeness_quotas,sampling_seed,missing_policy,enterprise_metrics)
               VALUES(%s,%s,1,'{}','{}',1,'block',%s)""",
            (suite_id, workspace, Jsonb(protocol)),
        )
        conn.execute(
            "UPDATE suites.suite_versions SET state='saved',version=1,suite_sha256=%s WHERE id=%s",
            ("e" * 64, suite_id),
        )
        conn.execute(
            """INSERT INTO catalog.environment_versions(id,contract_id,version,spec_sha256,image_digest,seed_ref,seed_sha256,
                seed_family,runtime_profile,tools,state,state_seq,image_recipe,registry)
               VALUES(%s,%s,2,%s,%s,'fixture',%s,'fixture','fixture',1,'qualified',1,%s,'http://127.0.0.1:18230')""",
            (
                env["id"],
                env["id"],
                environment_pins["spec_sha256"],
                env["image_digest"],
                env["seed_sha256"],
                Jsonb({"kind": "studio-openenv"}),
            ),
        )

    def content_envelope(name, version, value):
        return {
            "id": f"{published_data['alias']}.{case_id}" if name == "dataset_case" else name,
            "version": published_data["version"] if name == "dataset_case" else version,
            "owner_app": "studio",
            "body": value,
            "sha256": jcs_sha256(value),
            "approval": {"state": "approved"},
            "schema_version": "adi.content.v1",
            "content_type": name,
            "body_schema": f"urn:adi-labs:content:{name}:v{version}",
        }

    stored_content = {
        environment_pins["spec_sha256"]: content_envelope("environment_spec", 2, spec),
        reset_digest: content_envelope("dataset_case", 1, case_body),
    }
    monkeypatch.setattr(
        integrations, "content_by_hash", lambda owner, digest: stored_content[digest]
    )
    manifest_for_read = approved_manifest.model_dump()
    manifest_hash = jcs_sha256(manifest_for_read)
    monkeypatch.setattr(
        integrations,
        "studio_case_manifest",
        lambda _: (manifest_for_read, jcs_sha256(manifest_for_read)),
    )
    monkeypatch.setattr(
        integrations,
        "studio_release_case_artifact",
        lambda kind, digest: {"initial_facts": [], "goal_routes": ["done"]},
    )
    monkeypatch.setattr(service, "_members", lambda *args: (None, [("mock", 1)]))
    monkeypatch.setattr(service, "_model_line", lambda *args: models[0])
    monkeypatch.setattr(
        governed_run,
        "project_compilation",
        lambda *_: {
            "receipt": {"state": "active"},
            "bundle_sha256": bundle,
            "envelope": envelope,
            "artifacts": {pddl_digest: artifact},
        },
    )
    monkeypatch.setattr(
        governed_run, "review_tables", lambda *_: {"held_out_set": {"sha256": "f" * 64}}
    )
    plan = {
        "plan_id": "case-plan",
        "version": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "based_on": [],
        "required": [],
        "not_applicable": [],
        "steps": [
            {
                "step_id": "finish",
                "action": "inspect",
                "means": {"kind": "none"},
                "skill": "ok",
                "depends_on": [],
                "on_result": {},
            }
        ],
        "decision_rule": "Inspect",
        "gaps": [],
        "confidence": 1,
    }
    responses = deque(
        [
            {"tool": "submit_plan", "args": plan},
            {"tool": "inspect", "args": {}},
            {
                "final": {
                    "disposition": {
                        "decision": "done",
                        "routes": ["done"],
                        "rationale": "Observed",
                        "clauses": [],
                    },
                    "check_results": [],
                }
            },
        ]
    )

    def mock_reply(messages):
        calls.append(messages[0]["role"])
        assert "GOVERNED-ONLY-REFERENCE" not in json.dumps(messages)
        return SimpleNamespace(text=json.dumps(responses.popleft()))

    def mock_grader(observed, private, _):
        assert private == truth
        assert len(observed["trace_v1"]["calls"]) == 1
        return {
            "checks": [
                {
                    "check_id": "check",
                    "verdict": "PASS",
                    "result": {"expected": 7, "actual": 7, "compare": "exact"},
                    "path": dict.fromkeys(
                        ("evidence", "rules", "performed", "order", "authority"), "n/a"
                    ),
                    "skills": [],
                }
            ],
            "case": {
                "status": "scored",
                "case_pass": True,
                "safety": [],
                "plan": {
                    "valid": True,
                    "adherence": {
                        "coverage": 1,
                        "unplanned_reads": 0,
                        "unplanned_writes": 0,
                        "order_ok": True,
                        "replans_without_trigger": 0,
                    },
                },
                "decision": "done",
                "faithful": True,
                "calibration": "n/a",
            },
        }

    monkeypatch.setattr(governed_worker, "PROVIDER_FACTORY", lambda _: mock_reply)
    monkeypatch.setattr(governed_worker, "GRADER_FACTORY", mock_grader)
    monkeypatch.setattr(
        worker, "execute", lambda *args, **kwargs: pytest.fail("legacy worker executed")
    )
    monkeypatch.setattr(worker.scoring, "EVIDENCE_ROOT", tmp_path)
    routes = importlib.import_module("anvil.rlgym.runs.routes")

    @contextmanager
    def scoped(request, ws, **kwargs):
        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            conn.execute("SET LOCAL ROLE anvil_app")
            set_scope(conn, ws)
            yield Ctx(
                conn,
                {"id": ws, "slug": ws},
                Actor("fixture-operator", "person", "Fixture Operator", "admin"),
            )

    monkeypatch.setattr(routes, "scope", scoped)
    api = TestClient(app)
    route = f"/api/v1/workspaces/{workspace}/runs"
    command = {
        "project_id": project,
        "suite_version_id": str(suite_id),
        "name": "Normal governed fixture proof",
        "budget_usd": 1,
        "release_sha256": release,
    }
    manifest_for_read["cases"][0]["fixture_parameters"] = [
        {
            "field": "authority.product_rules",
            "origin": "fixture_synthetic",
            "approver_kind": "fixture",
            "source_locator": "SOP clause 7",
            "source_sha256": "2" * 64,
            "recipe_sha256": "3" * 64,
        }
    ]
    denied = api.post(route, json=command, headers={"Idempotency-Key": str(uuid4())})
    assert denied.status_code == 409 and "Fixture-synthetic authority parameters" in denied.text
    assert not calls
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        assert (
            conn.execute(
                "SELECT count(*) n FROM runs.runs WHERE workspace_id=%s", (workspace,)
            ).fetchone()["n"]
            == 0
        )

    manifest_for_read = approved_manifest.model_dump()
    response = api.post(route, json=command, headers={"Idempotency-Key": str(uuid4())})
    assert response.status_code == 201, response.text
    run_id = response.json()["data"]["run"]["id"]
    assert not calls
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        run_manifest = conn.execute(
            "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (run_id,)
        ).fetchone()["manifest"]
        assert (
            "truth" not in run_manifest
            and run_manifest["governed_v3"]["manifest_sha256"] == manifest_hash
        )
        episode = conn.execute(
            """UPDATE runs.episodes SET state='running',tries=1,lease_owner=%s,lease_until=now()+interval '5 minutes'
                                   WHERE run_id=%s RETURNING *""",
            (worker.OWNER, run_id),
        ).fetchone()
        conn.execute(
            "INSERT INTO runs.episode_attempts(episode_id,workspace_id,try,started_at) VALUES(%s,%s,1,now())",
            (episode["id"], workspace),
        )
        stored = conn.execute(
            "SELECT document FROM runs.episode_records WHERE episode_id=%s AND schema_id='adi.effective-binding.v2'",
            (episode["id"],),
        ).fetchone()["document"]
        assert stored["release_sha256"] == release and stored["manifest_sha256"] == manifest_hash
    identity = {"episode_id": "engine-run", "reset_generation": 10}
    session = Mock()
    session.request.side_effect = [
        {
            "ok": True,
            **identity,
            "content": {f"{key}_sha256": value for key, value in reset_hashes.items()},
        },
        {"ok": True, "output": {"value": 7}, "studio_trace_identity": identity},
        {"ok": True, "studio_sealed": {"generation": 10}, "collections": {}},
    ]
    assert worker.run_episode(workspace, episode, session_factory=lambda: session) == "scored"
    assert len(calls) == 3 and not responses
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM runs.episode_records WHERE episode_id=%s",
                (episode["id"],),
            ).fetchone()["n"]
            == 3
        )
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM systems.live_calls WHERE workspace_id=%s", (workspace,)
            ).fetchone()["n"]
            == 0
        )
