"""E-020 / E-022 on a disposable, fully migrated PostgreSQL (never the stack's): a suite whose every task brings its own
cases and library revision, on Studio's shared engine. Studio, 30 Nov: a shared-engine version's registry answers 422 on
its case routes (its cases come per task, by hash), and it lists no library revisions per version. So:
- the suite's case set and admission's selection never read the environment's case catalog;
- the edge-case catalog isn't read (nothing is sampled);
- the library item is "pinned by each task", as admission decides; a suite pin is refused, and one left from before is
  the problem to remove.
Run as test_e021_content_store.py says (E021_DB=1). Synthetic content only."""

import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_e021_export_v2 import (  # noqa: F401 (fixtures)
    FORGE,
    activate,
    app,
    export,
    owner,
    task_entry,
    ws,
)

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError
from anvil.rlgym.projects import service as projects
from anvil.rlgym.runs import service as runs
from anvil.rlgym.suites import cases as suite_cases
from anvil.rlgym.suites import service as suites

ADMIN = FORGE.__class__("admin-1-test", "person", "Admin One", "admin", True)


def _no_catalog(monkeypatch):
    """Studio's registry for a shared-engine version: its case routes answer 422; reading them is a defect here."""

    def registry_get(path, *a, **k):
        if "/cases" in path or "edge-case-catalog" in path:
            raise AssertionError(f"read the catalog: {path}")
        raise GymError("NOT_FOUND", "Not in the registry")

    monkeypatch.setattr(integrations, "registry_get", registry_get)


@pytest.fixture
def suite(ws, owner, monkeypatch):  # noqa: F811
    """A project with two v2 tasks (each with its own cases C-01 and C-02, and its own library revision), and a draft
    suite version of both, planned on a mirrored environment version."""
    t = activate(ws)
    pid = "prj_" + uuid.uuid4().hex[:12]
    second = {
        "problem": {
            "title": "Investigate INV-102 (Next Bank India)",
            "scenario": "A second escalated pattern.",
        }
    }
    body = export(
        pid,
        t,
        [
            task_entry(owner, pid, "india", "Asia/Kolkata", "Next Bank India"),
            task_entry(owner, pid, "india", "Asia/Kolkata", "Next Bank India", sections=second),
        ],
    )
    with app(ws) as c:
        got = projects.receive_export(c, ws, FORGE, pid, body)
        c.commit()
        assert got["new"] == 2 and got["blocked"] == []
        imports = c.execute(
            "SELECT id FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s",
            (ws, pid),
        ).fetchall()
    vid = f"it-e022-shared-{uuid.uuid4().hex[:8]}@1"
    sv = uuid.uuid4()
    with psycopg.connect(__import__("os").environ["MIGRATION_DATABASE_URL"], autocommit=True) as o:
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
    return {"ws": ws, "pid": pid, "sv": str(sv), "vid": vid}


def test_the_case_set_is_each_tasks_own_cases_and_the_catalog_is_never_read(suite):
    with app(suite["ws"]) as c:
        got = suite_cases.case_set(c, suite["ws"], suite["sv"])
        # Two tasks, each with its own C-01 and C-02: four (task, case) pairs, each naming its Studio dataset case.
        assert len(got["cases"]) == 4 and got["every_case_matches_a_task"]
        assert sorted(x["case_id"] for x in got["cases"]) == ["C-01", "C-01", "C-02", "C-02"]
        assert len({(x["task"]["task_id"], x["case_id"]) for x in got["cases"]}) == 4
        assert all(x["case_ref"]["dataset_alias"] == "aml-cases" for x in got["cases"])
        # Nothing is sampled, so no edge-case minimum applies, and Studio's edge-case catalog isn't read.
        cat = suite_cases.edge_catalog(c, suite["ws"], suite["sv"])
        assert cat["per_task"] is True and cat["families"] == []


def test_admission_reads_no_catalog_when_every_task_brings_its_own_cases(suite):
    tasks = [{"task_id": "a", "case_selector": {"case_ids": ["C-01"]}}]
    assert runs.catalog_cases({"id": suite["vid"]}, tasks) == []
    # A task that samples catalog cases (KYC) still reads the catalog.
    with pytest.raises(AssertionError, match="read the catalog"):
        runs.catalog_cases(
            {"id": suite["vid"]},
            [*tasks, {"task_id": "k", "case_selector": {"application_types": ["x"]}}],
        )


def test_the_library_is_pinned_by_each_task_and_a_suite_pin_is_refused(suite, monkeypatch):
    w, sv_id = suite["ws"], suite["sv"]
    with app(w) as c:
        sv = c.execute("SELECT * FROM suites.suite_versions WHERE id=%s", (sv_id,)).fetchone()
        own = suites.own_library_pins(c, sv_id)
        assert len(own) == 2 and {o["pin"]["id"] for o in own} == {"plx-india"}
        state = suites.library_state(c, w, sv)
        assert (
            state["problem"] is None
            and [o["label"] for o in state["own"]]
            == ["Revision 4 · " + own[0]["pin"]["sha256"][:12]] * 2
        )
        item = next(
            i for i in suites.checklist(c, w, sv)["items"] if i["key"] == "library_revision"
        )
        assert item == {
            "key": "library_revision",
            "ok": True,
            "label": "Library revision pinned by each task",
            "detail": None,
        }
        # The suite can't pin a revision of its own.
        with pytest.raises(GymError) as e:
            suites._set_library_pin(c, w, ADMIN, sv, {"revision_id": "plx-x-r1"})
        assert e.value.code == "VALIDATION_FAILED" and "each pin their own" in e.value.message
        c.rollback()
        # A pin left from before is the problem to remove (as admission refuses it).
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (w,))
        c.execute(
            """INSERT INTO suites.suite_library_pins(suite_version_id,workspace_id,revision_id,number,sha256,
                       pinned_by) VALUES(%s,%s,'plx-old',3,%s,'t')""",
            (sv_id, w, "a" * 64),
        )
        item = next(
            i for i in suites.checklist(c, w, sv)["items"] if i["key"] == "library_revision"
        )
        assert item["ok"] is False and item["detail"] == suites.OWN_LIBRARY_PINNED
        # An environment that takes no library at reset, or one project's, is named as admission names it.
        c.execute("DELETE FROM suites.suite_library_pins WHERE suite_version_id=%s", (sv_id,))
        for accepts, says in (
            (None, "loads none at reset"),
            ({"project_id": "prj_x", "format": "f"}, "names a project"),
        ):
            monkeypatch.setattr(
                suites,
                "_bound_env",
                lambda *a, _acc=accepts: {"id": suite["vid"], "accepts_library": _acc or {}},
            )
            assert says in suites.library_state(c, w, sv)["problem"]
        c.rollback()


# The summary Studio's registry mirrors for a shared-engine version (aml-uc2-test-env@4, 1 Dec 2026): not a catalog
# (`total`, top-level `edge_cases`, no `cases` and no `dimensions`).
STUDIO_SUMMARY = {
    "total": 0,
    "edge_cases": {"india_case": 3, "urgent_referral": 1},
    "completeness": {},
    "application_type": {},
}


def test_an_export_bound_to_a_shared_engine_makes_its_default_suite_without_reading_a_catalog(
    ws,  # noqa: F811
    owner,  # noqa: F811
    monkeypatch,
):
    """The rehearsal's UC2 India re-export (1 Dec, request 7ced6ffb…) answered 500: the export makes the project's default
    suite, and its plan was sized from the bound version's case catalog. A shared engine's mirrored summary has no
    `cases`, so the size read `catalog["cases"]` raised KeyError, rolling the whole export back. Now a suite whose every
    task brings its own cases reads no catalog (no sizing, no cells, no edge counts), and the suite page and a data plan
    edit read none either. The registry's case routes raise here (Studio answers 422): reading them is the defect."""
    key = f"it-e022-engine-{uuid.uuid4().hex[:8]}"
    vid = f"{key}@1"
    with psycopg.connect(__import__("os").environ["MIGRATION_DATABASE_URL"], autocommit=True) as o:
        o.execute(
            """INSERT INTO catalog.environment_versions(id,contract_id,version,spec_sha256,image_digest,seed_ref,seed_sha256,
                 seed_family,runtime_profile,tools,image_recipe,state,state_seq,registry,case_catalog)
               VALUES(%s,%s,1,%s,%s,'test-cases@1',%s,'test','openenv',2,%s,'qualified',1,'http://127.0.0.1:65530',%s)""",
            (
                vid,
                key,
                "d" * 64,
                "sha256:" + "7" * 64,
                "c" * 64,
                Jsonb({"kind": "studio-openenv", "image_ref": "engine:1"}),
                Jsonb(STUDIO_SUMMARY),
            ),
        )
    t = activate(ws, bindings=[{"alias": "engine", "contract_id": key, "rule": {"kind": "latest"}}])
    pid = "prj_" + uuid.uuid4().hex[:12]
    _no_catalog(monkeypatch)
    with app(ws) as c:
        got = projects.receive_export(
            c,
            ws,
            FORGE,
            pid,
            export(pid, t, [task_entry(owner, pid, "india", "Asia/Kolkata", "Next Bank India")]),
        )
        c.commit()
    assert got["new"] == 1
    with app(ws) as c:
        rule = c.execute(
            """SELECT resolved_version_id FROM projects.selection_rules WHERE workspace_id=%s AND project_id=%s
                            AND valid_to IS NULL""",
            (ws, pid),
        ).fetchone()
        assert rule["resolved_version_id"] == vid
        sv = c.execute(
            """SELECT v.* FROM suites.suite_versions v JOIN suites.suites s USING (workspace_id, project_id, suite_id)
                          WHERE v.workspace_id=%s AND v.project_id=%s AND s.is_default ORDER BY v.created_at DESC LIMIT 1""",
            (ws, pid),
        ).fetchone()
        assert sv and sv["planned_on_env_version"] == vid
        assert suites.per_task(c, sv["id"]) is True
        plan = c.execute(
            "SELECT * FROM suites.data_plans WHERE suite_version_id=%s", (sv["id"],)
        ).fetchone()
        assert plan["sample_size"] == suites.DEFAULT_PLAN["sample_size"]  # nothing sized it
        assert (
            c.execute(
                "SELECT count(*) n FROM suites.data_plan_cells WHERE suite_version_id=%s",
                (sv["id"],),
            ).fetchone()["n"]
            == 0
        )
        # The suite page and a data plan edit read no catalog either; "suggest a mix" refuses (nothing to mix).
        view = suites.view(c, ws, str(sv["id"]))
        assert view["edge_catalog"] == []
        if sv["state"] == "draft":
            suites.patch(c, ws, ADMIN, str(sv["id"]), {"data_plan": {"sample_size": 5}})
        with pytest.raises(GymError) as e:
            suites.suggest_mix(c, ws, str(sv["id"]))
        assert e.value.code == "VALIDATION_FAILED"
