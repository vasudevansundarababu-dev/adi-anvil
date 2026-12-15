from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb
from test_req_m4_llm_judge_store import ADMIN_URL

from anvil.rlgym.catalog import datasets, environment_readiness, eval_readiness
from anvil.rlgym.common import Actor, Ctx, system_scope
from anvil.rlgym.suites import dataset_suite

pytest_plugins = ("test_req_m4_llm_judge_store",)
pytestmark = pytest.mark.skipif(
    not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres"
)


@pytest.mark.usefixtures("scratch")
def test_req_g01_three_datasets_bind_three_suites_with_same_other_pins(monkeypatch):
    workspace, release = uuid4(), str(uuid4())
    project, environment = f"prj_{uuid4().hex}", f"fixture:{uuid4().hex}"
    actor = Actor(str(uuid4()), "person", "Scratch RL Admin", "admin")
    template = {"version": 2, "release_id": release}
    fingerprint = "b" * 64
    image_digest = f"sha256:{'c' * 64}"
    pin = {
        "template": template,
        "export_sha256": "d" * 64,
        "tasks": [{"task_id": "task", "revision": 1}],
    }
    with system_scope() as conn:
        conn.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'M5 scratch','dev')",
            (workspace, f"m5-{workspace.hex[:8]}"),
        )
        conn.execute(
            """INSERT INTO projects.projects
               (workspace_id,project_id,name,template_id,template_version,spec_sha256,
                forge_template_id,forge_version,mode,config,state)
               VALUES(%s,%s,'Fixture','fixture',2,%s,'fixture',2,'single_agent',%s,'blocked')""",
            (workspace, project, "a" * 64, Jsonb({"v4_arrival": pin})),
        )
        conn.execute(
            """INSERT INTO projects.task_imports
               (id,workspace_id,project_id,export_id,task_id,revision,title,package_ref,package_sha256,
                case_selector,actor_payload,private_payload,state)
               VALUES(%s,%s,%s,%s,'task',1,'Fixture task','test',%s,'{}','actor','private','verified')""",
            (uuid4(), workspace, project, pin["export_sha256"], "e" * 64),
        )
        conn.execute(
            """INSERT INTO catalog.environment_versions
               (id,contract_id,version,spec_sha256,image_digest,runtime_profile,
                tools,state,state_seq,schema_version,registry)
               VALUES(%s,%s,2,%s,%s,'fixture',0,'qualified',1,'adi.utility.environment.v2','http://127.0.0.1:8211')""",
            (environment, environment, "a" * 64, image_digest),
        )
    monkeypatch.setattr(datasets, "project_scope", lambda *_: (release, ["review"]))
    monkeypatch.setattr(environment_readiness, "_options", lambda *_: ([{"id": environment}], []))
    monkeypatch.setattr(environment_readiness, "_ready", lambda *_: [{"id": environment}])
    experiment_pins = []
    for revision, start in [(0, 0), (0, 2), (1, 4)]:
        rows = [
            {"case_id": f"case-{i}", "case_kind": "review", "subject_party_id": f"customer-{i}"}
            for i in range(12 + 2 * revision)
        ]
        monkeypatch.setattr(
            datasets,
            "bank_catalog",
            lambda *_: {
                "release_id": release,
                "model_ref": "fixture@1",
                "revision": revision,
                "cases": rows,
            },
        )
        with system_scope(workspace) as conn:
            ctx = Ctx(conn, {"id": workspace, "slug": "scratch"}, actor)
            saved = datasets.save(
                ctx,
                project,
                {
                    "case_ids": [row["case_id"] for row in rows[start : start + 10]],
                    "case_set_name": "Experiment",
                },
            )
            monkeypatch.setattr(
                eval_readiness,
                "status",
                lambda *_: {
                    "version": {"id": "eval-fit", "sha256": fingerprint},
                    "job": {
                        "receipt": {
                            "status": "Ready",
                            "dataset_sha256": saved["sha256"],
                            "environment_digest": image_digest,
                            "work": [],
                        }
                    },
                },
            )
            created = dataset_suite.create(ctx, project, saved["id"])
            pinned = dataset_suite.dataset_pin(conn, workspace, created["id"])
            experiment_pins.append((created, pinned["suite"], pinned["document"]))
    assert [row[0]["version"] for row in experiment_pins] == [1, 2, 3]
    assert {row[1]["template"]["version"] for row in experiment_pins} == {2}
    assert {row[1]["environment"]["image_digest"] for row in experiment_pins} == {image_digest}
    assert {row[1]["eval set"]["sha256"] for row in experiment_pins} == {fingerprint}
    assert len({tuple(case["case_id"] for case in row[2]["cases"]) for row in experiment_pins}) == 3
    assert "case-13" in {case["case_id"] for case in experiment_pins[-1][2]["cases"]}
