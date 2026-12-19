"""Deterministic grading stored per project, on a throwaway PostgreSQL (M4_GYM_SCRATCH_ADMIN_URL).

Library intake and compile, the RL Admin's approval of the sort, the fact map, the Make-evals-ready blockers,
the checks receipt that gates a suite, and one graded episode. ZEN runs in the offline verifier image.
"""

import copy
import os
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb
from zen_grading_fixture import CATALOG, FACT_MAP, LIBRARY, PLAN, REQUIREMENTS, case, zen_available

ADMIN_URL = os.environ.get("M4_GYM_SCRATCH_ADMIN_URL")
FORBIDDEN_PORTS = {5442, 5542, 55432, 55441, 55442, 55443}
pytestmark = [
    pytest.mark.skipif(not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres"),
    pytest.mark.skipif(not zen_available(), reason="The offline ZEN verifier image is not built here"),
]


@pytest.fixture(scope="module")
def scratch():
    target = urlsplit(ADMIN_URL)
    assert target.hostname == "127.0.0.1" and target.port not in FORBIDDEN_PORTS, "scratch Postgres only"
    name = "zen_grading_" + uuid4().hex[:10]
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute(f"CREATE DATABASE {name}")
    url = ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    with psycopg.connect(url, autocommit=True) as c:
        for statement in ("CREATE ROLE anvil_app", "CREATE ROLE anvil_worker"):
            try:
                c.execute(statement)
            except psycopg.errors.DuplicateObject:
                pass
        c.execute("CREATE SCHEMA anvil")
    saved = {k: os.environ.get(k) for k in ("DATABASE_URL", "MIGRATION_DATABASE_URL")}
    os.environ["DATABASE_URL"] = os.environ["MIGRATION_DATABASE_URL"] = url
    from alembic import command
    from alembic.config import Config

    from anvil.config import ROOT

    command.upgrade(Config(str(ROOT / "services/backend/alembic.ini")), "head")
    yield url
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    with psycopg.connect(ADMIN_URL, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


from anvil.rlgym.common import Actor, Ctx, GymError, system_scope  # noqa: E402
from anvil.rlgym.zen_grading import service  # noqa: E402

ADMIN = Actor(str(uuid4()), "person", "Scratch RL Admin", "admin")
ENGINEER = Actor(str(uuid4()), "person", "Scratch RL Engineer", "rl_engineer")
SERVICE = Actor("svc", "service", "A service client", "admin")


@pytest.fixture(scope="module")
def project(scratch):
    ws = uuid4()
    pid = "prj_zenscratch"
    with system_scope() as c:
        c.execute("INSERT INTO admin.workspaces (id,slug,name,tier) VALUES (%s,%s,'Zen scratch','dev')",
                  (ws, "zen-" + uuid4().hex[:8]))
        c.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,config,state) VALUES (%s,%s,'Fixture project','fixture',1,%s,
               'fixture',1,'single_agent',%s,'blocked')""",
            (ws, pid, "0" * 64, Jsonb({})),
        )
        dataset = c.execute(
            """INSERT INTO catalog.dataset_versions (workspace_id,project_id,version,document,sha256,saved_by,
               actor_name) VALUES (%s,%s,1,%s,%s,'x','Fixture') RETURNING id""",
            (ws, pid, Jsonb({"cases": []}), "d" * 64),
        ).fetchone()["id"]
    return {"ws": ws, "pid": pid, "dataset": str(dataset)}


def act(project, action, body, actor=ADMIN, **kw):
    with system_scope(project["ws"]) as c:
        ctx = Ctx(c, {"id": project["ws"]}, actor)
        return service.act(ctx, project["pid"], action, body, **kw)


def status(project, actor=ADMIN):
    with system_scope(project["ws"]) as c:
        return service.status(Ctx(c, {"id": project["ws"]}, actor), project["pid"])


def test_full_flow(project):
    assert status(project) == {"library": None}
    with system_scope(project["ws"]) as c:
        assert service.blockers(c, project["ws"], project["pid"]) is None, "no library, no new blocker"

    with pytest.raises(GymError):
        act(project, "intake", {"library": LIBRARY, "fact_catalog": CATALOG}, actor=ENGINEER)
    with pytest.raises(GymError):
        act(project, "intake", {"library": LIBRARY, "fact_catalog": CATALOG}, actor=SERVICE)
    with pytest.raises(GymError) as refused:
        act(project, "intake", {"library": LIBRARY, "fact_catalog": CATALOG})
    assert "companion requirements" in refused.value.message

    read = act(project, "intake", {"library": LIBRARY, "fact_catalog": CATALOG, "requirements": REQUIREMENTS})
    assert read["graded"] == read["passed"] == read["tables"] == 5
    seen = status(project)
    assert seen["compile"]["passed"] == 5 and seen["library"]["added_by"] == "Scratch RL Admin"
    assert {line["fact"] for line in seen["facts"]} >= {"id_number", "agent_flagged"}

    with system_scope(project["ws"]) as c:
        gaps = [w["name"] for w in service.blockers(c, project["ws"], project["pid"])]
    assert "Sort" in gaps and gaps.count("Fact map") == 8, "no sort approved; every needed fact unmapped"

    saved = act(project, "plan", {"plan": PLAN})
    with pytest.raises(GymError):
        act(project, "approve-sort", {"plan_id": str(uuid4())})
    act(project, "approve-sort", {"plan_id": saved["id"]})
    assert status(project)["approval"]["by"] == "Scratch RL Admin"

    partial = copy.deepcopy(FACT_MAP)
    partial["facts"].pop("guardian_present")
    act(project, "fact-map", {"fact_map": partial})
    with system_scope(project["ws"]) as c:
        work = service.blockers(c, project["ws"], project["pid"])
    assert [w["field"] for w in work] == ["guardian_present"]
    assert "R-GUARDIAN@1" in work[0]["gap"], "the blocker names the rule that needs the fact"
    act(project, "fact-map", {"fact_map": FACT_MAP})
    with system_scope(project["ws"]) as c:
        assert service.blockers(c, project["ws"], project["pid"]) == []
        assert service.suite_part(c, project["ws"], project["pid"], project["dataset"])["ready"] is False

    uniform = [case(f"u{n}") for n in range(4)]
    clean = act(project, "checks", {"dataset_version_id": project["dataset"]},
                load_cases=lambda ctx, pid, ds: uniform)
    # Uniform clean cases: Approve is always right, but the dummy still fails the record rule it never does, so
    # it does not pass; the blocking path itself is covered in test_zen_grading_unit.
    assert clean["scorable"] == 4 and clean["blocked"] is False
    diverse = [case("d1"), case("d2", tax_id=None), case("d3", proof="2026-01-01")]
    receipt = act(project, "checks", {"dataset_version_id": project["dataset"], "constant_answer_limit": 0.5},
                  load_cases=lambda ctx, pid, ds: diverse)
    assert receipt["blocked"] is False
    with system_scope(project["ws"]) as c:
        part = service.suite_part(c, project["ws"], project["pid"], project["dataset"])
    assert part["ready"] is True
    records = {"1": {"finding": "Incomplete", "rules": {"R-ID-NUMBER": "missing_information",
                                                        "R-PROOF-AGE": "satisfied"},
                     "asked_for": ["R-ID-NUMBER"]},
               "2": {"finding": "Ask", "flagged": True, "asked_for": ["id_number"]}}
    graded = act(project, "grade", {"case": case("g1", tax_id=None), "records": records,
                                    "agent_family": "anthropic", "efficiency": {"cost_usd": 1.0}})
    assert graded["outcome"]["passed"] is True
    assert graded["judge_family"] != "anthropic", "no model judges its own family"
    with system_scope(project["ws"]) as c:
        rows = c.execute("SELECT count(*) AS n FROM catalog.zen_gradings WHERE workspace_id=%s",
                         (project["ws"],)).fetchone()["n"]
        assert rows == 1
        with pytest.raises(psycopg.Error):
            c.execute("UPDATE catalog.zen_gradings SET case_id='x' WHERE workspace_id=%s", (project["ws"],))
