"""Signed v2 export to an isolated pilot draft, without dispatch."""

import copy
import os
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_e021_export_v2 import ADMIN, FORGE, activate, app, case, export, task_entry
from test_e021_export_v2 import owner as owner
from test_e021_export_v2 import ws as ws
from test_e021_grader_evaluators import STUDIO, body
from test_e021_per_task_suite import _no_catalog

from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import GymError, sha
from anvil.rlgym.projects import export_v2
from anvil.rlgym.projects import service as projects
from anvil.rlgym.suites import service as suites


def _signed(project, template, entry, protocol):
    payload = export(project, template, [entry])
    payload["pilot_protocol"] = protocol
    payload["export_sha256"] = export_v2.export_sha256(payload)
    return payload


def _bind_graders(c, ws, project):
    output = {"final_output": {"decision": "escalate"}, "transcript": [], "snapshots": {"end": {}}}
    known = {
        "allowed": {"evidence": output, "reference": {"decision": "escalate"}, "expect": "pass"},
        "disallowed": {"evidence": output, "reference": {"decision": "close"}, "expect": "fail"},
        "missing_evidence": {"evidence": output, "reference": {}, "expect": "blocked"},
    }
    for criterion in ("decision", "routing", "missed_routing"):
        config = (
            body(criterion, "field_match", {"field": "decision"}, known)
            if criterion == "decision"
            else body(criterion)
        )
        cfg, _ = evaluators.create_from_studio(c, ws, STUDIO, config)
        result = evaluators.run_known_case_tests(c, ws, STUDIO, cfg["id"], cfg["version"])
        assert result["state"] == "qualified"
        projects.set_evaluator_rule(
            c,
            ws,
            ADMIN,
            project,
            criterion,
            {"kind": "latest_qualified", "configuration_id": cfg["id"], "reason": "Fixture"},
        )


def test_export_prepares_only_one_exact_pilot_draft(ws, owner, monkeypatch):
    _no_catalog(monkeypatch)
    project = "prj_" + uuid.uuid4().hex[:12]
    environment = f"pilot-test-{uuid.uuid4().hex[:8]}"
    version = f"{environment}@1"
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as migration:
        migration.execute(
            """INSERT INTO catalog.environment_versions(id,contract_id,version,spec_sha256,image_digest,seed_ref,
                 seed_sha256,seed_family,runtime_profile,tools,image_recipe,state,state_seq,registry)
               VALUES(%s,%s,1,%s,%s,'test-cases@1',%s,'test','openenv',2,%s,'qualified',1,'http://127.0.0.1:9')""",
            (
                version,
                environment,
                "d" * 64,
                "sha256:" + "7" * 64,
                "c" * 64,
                Jsonb({"kind": "studio-openenv", "image_ref": "engine:1"}),
            ),
        )
    template = activate(
        ws,
        bindings=[
            {
                "alias": "environment",
                "contract_id": environment,
                "rule": {"kind": "pinned", "pinned_version_id": version},
            },
        ],
    )
    cases = [f"C-{index:02}" for index in range(1, 10)]
    entry = task_entry(
        owner, project, "test", "America/Chicago", "Test Bank", cases=[case(cid) for cid in cases]
    )
    entry["pins"]["environment"] = {"id": environment, "version": 1}
    task_id = entry["task"]["id"]
    protocol = {
        "schema_id": "rlgym.enterprise-metrics.v1",
        "scope": "pilot",
        "environment_version": version,
        "authoring_coverage_sha256": "a" * 64,
        "studio_evidence_sha256": "b" * 64,
        "cases": [
            {
                "task_id": task_id,
                "revision": 1,
                "case_id": cid,
                "first_action": True,
                "checks": {"E08": [{"criterion": "decision", "block": "decision:field_match"}]},
            }
            for cid in cases[:8]
        ],
    }
    with app(ws) as c:
        prior = projects.receive_export(c, ws, FORGE, project, export(project, template, [entry]))
        assert prior["blocked"] == [] and "pilot_preparation" not in prior

        blocked_export = _signed(project, template, entry, protocol)
        blocked = projects.receive_export(c, ws, FORGE, project, blocked_export)
        assert blocked["unchanged"] == 1 and blocked["pilot_preparation"]["status"] == "blocked"
        assert "qualified graders" in blocked["pilot_preparation"]["message"]
        _bind_graders(c, ws, project)
        assert projects.receive_export(c, ws, FORGE, project, blocked_export) == {
            **blocked,
            "replayed": True,
        }

        bad = copy.deepcopy(protocol)
        bad["cases"][0]["checks"]["E08"][0]["block"] = "decision:trace"
        invalid = projects.receive_export(
            c, ws, FORGE, project, _signed(project, template, entry, bad)
        )
        assert invalid["pilot_preparation"]["status"] == "blocked"
        count = c.execute(
            "SELECT count(*) AS n FROM suites.suites WHERE project_id=%s AND NOT is_default",
            (project,),
        ).fetchone()
        assert count["n"] == 0

        success = _signed(project, template, entry, protocol)
        tampered = copy.deepcopy(success)
        tampered["pilot_protocol"]["studio_evidence_sha256"] = "c" * 64
        with pytest.raises(GymError, match="export_sha256 does not match"):
            projects.receive_export(c, ws, FORGE, project, tampered)

        receipt = projects.receive_export(c, ws, FORGE, project, success)
        receipt_hash = receipt["receipt_sha256"]
        assert receipt_hash == sha(
            {key: value for key, value in receipt.items() if key != "receipt_sha256"}
        )
        assert receipt["default_suite_version"] == prior["default_suite_version"]
        preparation = receipt["pilot_preparation"]
        assert preparation["status"] == "prepared", preparation
        sv = preparation["suite_version_id"]
        view = suites.view(c, ws, sv)
        assert view["state"] == "draft" and not view["ts"]["enabled"]
        assert view["bindings"][0]["binds_now"] == version
        assert view["plan"]["own_cases"] == {"case_ids": cases[:8]}
        assert view["plan"]["enterprise_metrics"] == protocol
        assert view["tasks"]["own_selected"] == {task_id: 8}
        assert projects.receive_export(c, ws, FORGE, project, success) == {
            **receipt,
            "replayed": True,
        }
        assert (
            projects.receive_export(
                c, ws, FORGE, project, _signed(project, template, entry, protocol)
            )["pilot_preparation"]
            == preparation
        )
        assert (
            c.execute(
                "SELECT count(*) AS n FROM runs.runs WHERE workspace_id=%s", (ws,)
            ).fetchone()["n"]
            == 0
        )

        suites.patch(c, ws, ADMIN, sv, {"data_plan": {"own_cases": {"case_ids": cases[1:]}}})
        modified = projects.receive_export(
            c, ws, FORGE, project, _signed(project, template, entry, protocol)
        )
        assert modified["pilot_preparation"]["status"] == "blocked"
        assert suites.view(c, ws, sv)["plan"]["own_cases"] == {"case_ids": cases[1:]}
