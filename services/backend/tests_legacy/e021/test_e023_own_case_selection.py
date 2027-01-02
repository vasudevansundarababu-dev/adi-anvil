"""E-023 (owner, 2 Dec 2026: "a task is the job and the cases are the queue") on a disposable, fully migrated PostgreSQL
(never the stack's), migrated to 089: a task brings its queue of cases, each with its variation; a suite's data plan runs
every case or, for a pilot, the first N of each variation or listed case ids. The import keeps each case's variation on
the task's selector, the checklist checks the selection against the suite's tasks, the case set (admission's selection)
takes exactly those (task, case) pairs, and a plan without a selection keeps the hash it had.
Run as test_e021_content_store.py says (E021_DB=1). Synthetic content only."""

import os
import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_e021_export_v2 import (  # noqa: F401 (fixtures)
    FORGE,
    activate,
    app,
    case,
    export,
    owner,
    task_entry,
    ws,
)
from test_e021_per_task_suite import _no_catalog

from anvil.rlgym.common import GymError
from anvil.rlgym.projects import service as projects
from anvil.rlgym.suites import cases as suite_cases
from anvil.rlgym.suites import service as suites

ADMIN = FORGE.__class__("admin-1-test", "person", "Admin One", "admin", True)
QUEUE = [
    ("D-01", "document"),
    ("L-01", "late_receipt"),
    ("L-02", "late_receipt"),
    ("W-01", "wrong_route"),
]


@pytest.fixture
def job_suite(ws, owner, monkeypatch):  # noqa: F811
    """A project with a job task (its queue of four cases over three variations) and a task imported the old way (C-01
    and C-02, no variation), and a draft suite of both on a shared-engine version."""
    t = activate(ws)
    pid = "prj_" + uuid.uuid4().hex[:12]
    second = {
        "problem": {
            "title": "Investigate INV-102 (Next Bank India)",
            "scenario": "A second escalated pattern.",
        }
    }
    job = task_entry(
        owner,
        pid,
        "india",
        "Asia/Kolkata",
        "Next Bank India",
        cases=[case(cid, variant=v) for cid, v in QUEUE],
    )
    old = task_entry(owner, pid, "india", "Asia/Kolkata", "Next Bank India", sections=second)
    with app(ws) as c:
        got = projects.receive_export(c, ws, FORGE, pid, export(pid, t, [job, old]))
        c.commit()
        assert got["new"] == 2 and got["blocked"] == []
        imports = c.execute(
            """SELECT id, task_id, case_selector FROM projects.task_imports WHERE workspace_id=%s
                               AND project_id=%s""",
            (ws, pid),
        ).fetchall()
    vid = f"it-e023-shared-{uuid.uuid4().hex[:8]}@1"
    sv = uuid.uuid4()
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as o:
        o.execute(
            """INSERT INTO catalog.environment_versions(id,contract_id,version,spec_sha256,image_digest,seed_ref,seed_sha256,
                 seed_family,runtime_profile,tools,image_recipe,state,state_seq,registry)
               VALUES(%s,%s,1,%s,%s,'test-cases@1',%s,'test','openenv',2,%s,'qualified',1,'http://127.0.0.1:65530')""",
            (
                vid,
                vid.split("@")[0],
                "d" * 64,
                "sha256:" + "7" * 64,
                "c" * 64,
                Jsonb({"kind": "studio-openenv", "image_ref": "engine:1"}),
            ),
        )
        o.execute(
            "INSERT INTO suites.suites(workspace_id,project_id,suite_id,name,created_by) VALUES(%s,%s,'s1','S','t')",
            (ws, pid),
        )
        o.execute(
            """INSERT INTO suites.suite_versions(id,workspace_id,project_id,suite_id,name,state,planned_on_env_version,
                       created_by) VALUES(%s,%s,%s,'s1','S','draft',%s,'t')""",
            (sv, ws, pid, vid),
        )
        for i in imports:
            o.execute(
                "INSERT INTO suites.suite_tasks(suite_version_id,workspace_id,task_import_id) VALUES(%s,%s,%s)",
                (sv, ws, i["id"]),
            )
        o.execute(
            """INSERT INTO suites.data_plans(suite_version_id,workspace_id,sample_size,stratify_by,completeness_quotas,
                       sampling_seed,missing_policy) VALUES(%s,%s,12,%s,%s,7,'use_available')""",
            (sv, ws, ["application_type"], Jsonb({"complete": 100})),
        )
    _no_catalog(monkeypatch)
    by_vars = {bool(i["case_selector"].get("case_variants")): i["task_id"] for i in imports}
    return {"ws": ws, "pid": pid, "sv": str(sv), "job": by_vars[True], "old": by_vars[False]}


def _plan(c, sv_id):
    return c.execute(
        "SELECT * FROM suites.data_plans WHERE suite_version_id=%s", (sv_id,)
    ).fetchone()


def _item(c, w, sv_id):
    sv = c.execute("SELECT * FROM suites.suite_versions WHERE id=%s", (sv_id,)).fetchone()
    return next((i for i in suites.checklist(c, w, sv)["items"] if i["key"] == "own_cases"), None)


def _pairs(c, w, sv_id):
    return [
        (x["task"]["task_id"], x["case_id"]) for x in suite_cases.case_set(c, w, sv_id)["cases"]
    ]


def test_metric_protocol_survives_other_draft_edits_and_is_hashed(job_suite):
    w, sv_id = job_suite["ws"], job_suite["sv"]
    with app(w) as c:
        env = c.execute(
            "SELECT planned_on_env_version v FROM suites.suite_versions WHERE id=%s", (sv_id,)
        ).fetchone()["v"]
        original = suites._content(c, sv_id)
        protocol = {
            "schema_id": "rlgym.enterprise-metrics.v1",
            "scope": "pilot",
            "environment_version": env,
            "authoring_coverage_sha256": "a" * 64,
            "studio_evidence_sha256": "b" * 64,
            "cases": [{"task_id": job_suite["job"], "revision": 1, "case_id": "D-01", "depth": 3}],
        }
        suites.patch(c, w, ADMIN, sv_id, {"data_plan": {"enterprise_metrics": protocol}})
        assert suites._content(c, sv_id)["plan"] == {
            **original["plan"],
            "enterprise_metrics": protocol,
        }
        suites.patch(c, w, ADMIN, sv_id, {"data_plan": {"sample_size": 6}})
        assert suites.view(c, w, sv_id)["plan"]["enterprise_metrics"] == protocol
        suites.patch(c, w, ADMIN, sv_id, {"data_plan": {"enterprise_metrics": None}})
        assert "enterprise_metrics" not in suites._content(c, sv_id)["plan"]


def test_the_import_keeps_each_cases_variation_on_the_selector_only(job_suite):
    with app(job_suite["ws"]) as c:
        rows = {
            r["task_id"]: r["case_selector"]
            for r in c.execute(
                "SELECT task_id, case_selector FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s",
                (job_suite["ws"], job_suite["pid"]),
            ).fetchall()
        }
    job, old = rows[job_suite["job"]], rows[job_suite["old"]]
    assert job["case_ids"] == [cid for cid, _ in QUEUE] and job["case_variants"] == dict(QUEUE)
    # A task whose cases name no variation has no `case_variants` (its selector reads as before).
    assert "case_variants" not in old and old["case_ids"] == ["C-01", "C-02"]


def test_a_pilot_runs_only_the_selected_cases_and_the_checklist_checks_them(job_suite):
    w, sv_id, job, old = job_suite["ws"], job_suite["sv"], job_suite["job"], job_suite["old"]
    with app(w) as c:
        # Before: every case each task brings, and no checklist item.
        assert _plan(c, sv_id)["own_cases"] is None and _item(c, w, sv_id) is None
        every = _pairs(c, w, sv_id)
        assert sorted(every) == sorted(
            [(job, cid) for cid, _ in QUEUE] + [(old, "C-01"), (old, "C-02")]
        )
        view = suites.view(c, w, sv_id)
        assert view["tasks"]["own_variations"] == {job: 3}
        assert view["tasks"]["own_selected"] == {job: 4, old: 2}

        # The first case of each variation: the job task's D-01, L-01 and W-01; the old task names no variation, so the
        # checklist says to import it again (its cases count as one variation meanwhile).
        suites.patch(c, w, ADMIN, sv_id, {"data_plan": {"own_cases": {"per_variant": 1}}})
        assert _plan(c, sv_id)["own_cases"] == {"per_variant": 1}
        assert sorted(_pairs(c, w, sv_id)) == sorted(
            [(job, "D-01"), (job, "L-01"), (job, "W-01"), (old, "C-01")]
        )
        item = _item(c, w, sv_id)
        assert (
            item["ok"] is False and item["label"] == "Own cases: the first 1 case of each variation"
        )
        assert item["detail"] == (
            f"Cases per variation needs each case's variation, and these tasks' cases name none: "
            f"{old} (import them again from Authoring)"
        )
        assert suites.view(c, w, sv_id)["tasks"]["own_selected"] == {job: 3, old: 1}

        # Listed case ids (ignoring case) from both tasks: ready.
        suites.patch(
            c, w, ADMIN, sv_id, {"data_plan": {"own_cases": {"case_ids": ["l-02", "D-01", "C-02"]}}}
        )
        assert sorted(_pairs(c, w, sv_id)) == sorted([(job, "D-01"), (job, "L-02"), (old, "C-02")])
        assert _item(c, w, sv_id) == {
            "key": "own_cases",
            "ok": True,
            "label": "Own cases: 3 listed cases",
            "detail": None,
        }

        # Another data plan edit keeps the selection.
        suites.patch(c, w, ADMIN, sv_id, {"data_plan": {"sample_size": 5}})
        assert _plan(c, sv_id)["own_cases"] == {"case_ids": ["l-02", "D-01", "C-02"]}

        # A case no task brings is named.
        suites.patch(
            c, w, ADMIN, sv_id, {"data_plan": {"own_cases": {"case_ids": ["D-01", "Z-99"]}}}
        )
        item = _item(c, w, sv_id)
        assert item["ok"] is False and item["detail"] == "No task of this suite brings case Z-99"
        c.commit()

        # A selection the RL Gym doesn't read is refused, and the saved one stays.
        with pytest.raises(GymError) as e:
            suites.patch(c, w, ADMIN, sv_id, {"data_plan": {"own_cases": {"per_variant": 0}}})
        assert e.value.code == "VALIDATION_FAILED" and e.value.details == {"field": "own_cases"}
        c.rollback()
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (w,))
        assert _plan(c, sv_id)["own_cases"] == {"case_ids": ["D-01", "Z-99"]}

        # Back to every case: NULL again, and the checklist item goes.
        suites.patch(c, w, ADMIN, sv_id, {"data_plan": {"own_cases": None}})
        assert _plan(c, sv_id)["own_cases"] is None and _item(c, w, sv_id) is None
        assert sorted(_pairs(c, w, sv_id)) == sorted(every)
        c.rollback()


def test_a_plan_without_a_selection_hashes_as_before(job_suite):
    w, sv_id = job_suite["ws"], job_suite["sv"]
    six = {
        "sample_size",
        "stratify_by",
        "completeness_quotas",
        "required_edges",
        "sampling_seed",
        "missing_policy",
    }
    with app(w) as c:
        assert set(suites.plan_content(_plan(c, sv_id))) == six
        suites.patch(c, w, ADMIN, sv_id, {"data_plan": {"own_cases": {"per_variant": 2}}})
        assert suites.plan_content(_plan(c, sv_id)) == {
            **{k: _plan(c, sv_id)[k] for k in six},
            "own_cases": {"per_variant": 2},
        }
        c.rollback()


def test_the_database_keeps_the_selection_an_object(job_suite):
    with psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], autocommit=True) as o:
        col = o.execute("""SELECT data_type, is_nullable FROM information_schema.columns WHERE table_schema='suites'
                           AND table_name='data_plans' AND column_name='own_cases'""").fetchone()
        assert col == ("jsonb", "YES")
        with pytest.raises(psycopg.errors.CheckViolation):
            o.execute(
                "UPDATE suites.data_plans SET own_cases='[1]'::jsonb WHERE suite_version_id=%s",
                (job_suite["sv"],),
            )
