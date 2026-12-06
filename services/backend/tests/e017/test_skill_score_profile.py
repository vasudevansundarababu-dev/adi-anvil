from uuid import uuid4

from conftest import seed_run
from psycopg.types.json import Jsonb

from anvil.rlgym.common import system_scope
from anvil.rlgym.results import skills
from anvil.rlgym.scoring import service as scoring


def test_pass_persists_admission_lookup_and_distinct_scored_cases(owner, ws):
    case_ids = [f"c{i}" for i in range(10)]
    run_id = seed_run(
        owner, ws, models=[("model", "mock")], cases=case_ids, attempts=2, laned=False
    )
    suite_id = owner.execute(
        "SELECT suite_version_id FROM runs.runs WHERE id=%s", (run_id,)
    ).fetchone()["suite_version_id"]
    manifest = {
        "environment": {"version_id": "test-env@1"},
        "suite": {"id": str(suite_id)},
        "models": [{"system_id": "model", "version": 1, "name": "Model"}],
        "tasks": [
            {
                "task_id": "t1",
                "revision": 1,
                "scoring": {
                    "source": "rubric",
                    "skills": {"decision": "decisioning"},
                },
            }
        ],
    }

    def publish_lookup(case_ids):
        lookup_id = f"lb-{uuid4().hex[:12]}"
        report = {
            "environment": "test-env@1",
            "cases": [
                {"task_id": "t1", "case_id": cid, "decision_right": False} for cid in case_ids
            ],
        }
        owner.execute(
            """INSERT INTO verification.lookup_runs(id,workspace_id,suite_version_id,report,report_sha256,requested_by)
               VALUES(%s,%s,%s,%s,%s,'test')""",
            (lookup_id, ws, suite_id, Jsonb(report), "a" * 64),
        )
        return lookup_id

    original = publish_lookup(case_ids)
    with system_scope(ws) as c:
        manifest["skill_scoring"] = skills.freeze(c, ws, manifest)
        assert manifest["skill_scoring"]["lookup_run"] == original
        scoring_pass = scoring.create_pass(c, ws, run_id, "initial", [], "test")

    publish_lookup(case_ids[:3])
    owner.execute("UPDATE runs.episodes SET state='scored' WHERE run_id=%s", (run_id,))
    owner.execute(
        """INSERT INTO scoring.criterion_receipts(episode_id,pass_id,workspace_id,criterion_id,configuration_id,
                configuration_version,verdict,points,weight,evidence_refs,detail,receipt_sha256)
           SELECT id,%s,workspace_id,'decision','grader',1,'pass',1,25,'[]','[]',%s
           FROM runs.episodes WHERE run_id=%s""",
        (scoring_pass["id"], "b" * 64, run_id),
    )
    with system_scope(ws) as c:
        scoring.finish_pass(c, ws, run_id, 1, manifest)
        finished = scoring.latest_pass(c, run_id)
    assert finished["finished_at"]
    stored = finished["skill_profile"]
    assert stored["lookup_run"] == original and stored["discriminating_cases"] == 10
    assert stored["profile"]["model@1"]["decisioning"] == {
        "value": 100.0,
        "measured": True,
        "n": 10,
        "checks": 20,
        "excluded_checks": {},
    }
