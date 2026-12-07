import json
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from anvil.api import app
from anvil.config import ROOT, setting
from anvil.rlgym.common import GymError, set_scope
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import episode_records as records
from anvil.rlgym.v3 import governed_worker


def _new_episode(c, ws, suite, task, run, episode):
    c.execute(
        """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,
               spec_sha256,forge_template_id,forge_version,mode,state,test_only)
           VALUES (%s,'prj_fixture','Fixture','template',3,%s,'forge',1,'single_agent','ready',true)""",
        (ws, "a" * 64),
    )
    c.execute(
        """INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by)
           VALUES (%s,'prj_fixture','fixture','Fixture','test')""",
        (ws,),
    )
    c.execute(
        """INSERT INTO suites.suite_versions(id,workspace_id,project_id,suite_id,name,state,version,
                suite_sha256,planned_on_env_version,created_by)
           VALUES (%s,%s,'prj_fixture','fixture','Fixture','saved',1,%s,'fixture@1','test')""",
        (suite, ws, "b" * 64),
    )
    c.execute(
        """INSERT INTO projects.task_imports(id,workspace_id,project_id,export_id,task_id,revision,title,
                package_ref,package_sha256,case_selector,actor_payload,private_payload,state)
           VALUES (%s,%s,'prj_fixture','export','task',1,'Fixture','fixture',%s,'{}','actor','private','ready')""",
        (task, ws, "c" * 64),
    )
    c.execute(
        """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,
                execution_mode,state,created_by)
           VALUES (%s,%s,'prj_fixture','Fixture',%s,'[]',1,1,'controlled_mock','completed','test')""",
        (run, ws, suite),
    )
    c.execute(
        """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,case_id,
                application_type,completeness,edge_cases,system_id,system_version,attempt,state)
           VALUES (%s,%s,%s,'case',%s,'task',1,'fixture-case','fixture','complete','{}','scripted',1,1,'scored')""",
        (episode, run, ws, task),
    )


def test_req_i7_episode_records_are_schema_checked_scoped_and_readable_by_run_and_hash(monkeypatch):
    ws, other, suite, task = (uuid4() for _ in range(4))
    run, slug, other_slug = f"run-{uuid4().int}", f"records-{ws.hex}", f"records-{other.hex}"
    episode = run + "-case"
    folder = ROOT / "contracts/studio-v3/fixtures/v3/aml-uc1"
    digest = "b" * 64
    documents = {
        records.TRACE: json.loads((folder / "trace.pass.json").read_bytes()),
        records.VERDICT: json.loads((folder / "verdict.pass.expected.json").read_bytes()),
        records.BINDING: {
            "template": {"key": "fixture", "version": 3, "bundle_sha256": digest},
            "project": {"id": "prj_fixture", "values_revision": 1, "values_sha256": digest},
            "environment": {
                "version": "fixture@1",
                "image_digest": f"sha256:{digest}",
                "seed_snapshot_sha256": digest,
            },
            "dataset": {"alias": "fixture", "version": 1, "sha256": digest},
            "evaluator_versions": {"state": 1},
            "harness_version": 1,
            "model": {"system_id": "scripted", "version": 1},
            "memory_snapshot": None,
            "held_out_set_sha256": digest,
            "attempt": 1,
        },
    }
    dsn = setting("MIGRATION_DATABASE_URL")
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        for ident, name in [(ws, slug), (other, other_slug)]:
            c.execute(
                "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Fixture','dev')",
                (ident, name),
            )
        _new_episode(c, ws, suite, task, run, episode)
        c.execute("SET LOCAL ROLE anvil_app")
        set_scope(c, ws)
        with pytest.raises(GymError, match="Invalid episode document"):
            records.store(c, ws, episode, {records.BINDING: {}})
        qualified = SimpleNamespace(
            for_episode=lambda system, version, attempt: documents[records.BINDING],
            truth=SimpleNamespace(case_digests={"fixture-case": "a" * 64}),
        )
        binding_pins = records.store_admission_bindings(c, ws, run, qualified)
        episode_row = {"id": episode, "system_id": "scripted", "system_version": 1, "attempt": 1}
        assert (
            records.bound_episode(c, ws, episode_row, binding_pins[episode])
            == documents[records.BINDING]
        )
        with pytest.raises(GymError, match="does not describe this model"):
            records.bound_episode(c, ws, {**episode_row, "attempt": 2}, binding_pins[episode])
        worker_episode = {**episode_row, "case_id": "fixture-case"}

        def mocked_execute(session, provider, *, binding, case_id):
            assert binding == documents[records.BINDING] and case_id == "fixture-case"
            assert provider() == "mocked-provider"
            return {"trace_v1": documents[records.TRACE]}

        monkeypatch.setattr(governed_worker, "execute", mocked_execute)
        governed_worker.execute_pinned(
            c, ws, worker_episode, binding_pins[episode], None, lambda: "mocked-provider"
        )
        records.store(c, ws, episode, documents)
        records.store(c, ws, episode, documents)
        with pytest.raises(GymError, match="Episode record is immutable"):
            records.store(
                c, ws, episode, {records.BINDING: {**documents[records.BINDING], "attempt": 2}}
            )

    token = uuid4().hex
    monkeypatch.setenv("RLGYM_STUDIO_CLIENT_KEY", token)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}
    base = f"/api/v1/workspaces/{slug}"
    run_path = f"{base}/runs/{run}/episode-records"
    assert client.get(run_path).status_code == 401
    response = client.get(run_path, params={"episode_id": episode}, headers=headers)
    assert response.status_code == 200
    item = response.json()["data"]["episodes"][0]
    assert item["episode_id"] == episode and item["unavailable"] == {}
    for schema, body in documents.items():
        digest = jcs_sha256(body)
        projected = {"schema_id": schema, "sha256": digest, "document": body}
        assert item["records"][schema] == projected
        path = f"/episode-records/by-hash/{digest}"
        assert client.get(base + path, headers=headers).json()["data"] == projected
        assert (
            client.get(f"/api/v1/workspaces/{other_slug}" + path, headers=headers).status_code
            == 404
        )
