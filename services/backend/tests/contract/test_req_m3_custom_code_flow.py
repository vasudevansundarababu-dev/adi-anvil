"""M3 custom code end to end on a scratch database the test creates and drops.

Needs M3_GYM_SCRATCH_SERVER: a throwaway PostgreSQL server (never the build or the pilot) with roles anvil_app and
anvil_worker. The drafting models are fakes here; the sandbox is the real grading container when it is built.
"""

import os
import subprocess
from contextlib import contextmanager
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.config import ROOT
from anvil.rlgym import common, routes
from anvil.rlgym.catalog import custom_code as service
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring import custom_sandbox

PROTECTED_PORTS = {5432, 5442, 5542, 55432, 55441, 55442, 55443}
PATTERN_STEP = "Step with a pattern result"
CARD = {
    "name": "Pattern finding",
    "checks": "Whether the agent found the same pattern as the case reference.",
    "passes_when": "The agent's confirmed flag and member records equal the reference.",
    "fails_when": "The flag differs, a member is missing or extra, or there is no answer.",
    "inputs": [
        {
            "key": "expected",
            "source": "case_reference",
            "meaning": '{"confirmed": bool, "members": [id]}',
        },
        {
            "key": "actual",
            "source": "agent_output",
            "meaning": '{"confirmed": bool, "members": [id]}',
        },
    ],
    "output": "Step pass or fail, with answer credit for members.",
}
CODE = """def evaluate(inputs):
    expected = inputs["expected"]
    answer = inputs.get("actual") or {}
    confirmed = answer.get("confirmed")
    members = answer.get("members")
    if not isinstance(confirmed, bool) or not isinstance(members, (list, tuple)):
        return {"passed": False, "expected": dict(expected), "actual": None, "reason": "No usable answer.",
                "parts": {}, "answer_credit": 0}
    want, got = set(expected["members"]), set(members)
    union = want | got
    credit = len(want & got) / len(union) if union else 1
    ok = confirmed is expected["confirmed"] and want == got
    return {"passed": ok, "expected": dict(expected), "actual": {"confirmed": confirmed, "members": sorted(got)},
            "reason": "Same pattern." if ok else "Different pattern.", "parts": {}, "answer_credit": credit}
"""
SLIPPED = CODE.replace(
    'ok = confirmed is expected["confirmed"] and want == got', "ok = want <= got"
)


def vector(name, expected, actual, passes):
    return {
        "name": name,
        "inputs": {"expected": expected, "actual": actual},
        "expected_pass": passes,
        "why": name,
    }


REF = {"confirmed": True, "members": ["t1", "t2"]}
EXAMPLES = [
    vector("Same pattern", REF, {"confirmed": True, "members": ["t2", "t1"]}, True),
    vector(
        "No pattern, none found",
        {"confirmed": False, "members": []},
        {"confirmed": False, "members": []},
        True,
    ),
    vector("Missing member", REF, {"confirmed": True, "members": ["t1"]}, False),
    vector("Extra member", REF, {"confirmed": True, "members": ["t1", "t2", "t3"]}, False),
]
FAULTS = [
    vector("Empty answer", REF, {}, False),
    vector("Flag only", REF, {"confirmed": True}, False),
    vector("Right members, wrong flag", REF, {"confirmed": False, "members": ["t1", "t2"]}, False),
]


class FakeModel:
    def __init__(self, role, answers):
        self.role, self.answers, self.seen = role, answers, []

    def name(self):
        return f"fake:{self.role}"

    def complete(self, system, user):
        self.seen.append(user)
        return self.answers.pop(0)


@pytest.fixture
def scratch(monkeypatch):
    server = os.environ.get("M3_GYM_SCRATCH_SERVER")
    if not server:
        pytest.skip("Requires a throwaway PostgreSQL server in M3_GYM_SCRATCH_SERVER")
    target = urlsplit(server)
    assert target.hostname == "127.0.0.1" and target.port not in PROTECTED_PORTS
    name = f"m3_scratch_{uuid4().hex[:10]}"
    admin = psycopg.connect(server, autocommit=True)
    admin.execute(f"CREATE DATABASE {name}")
    dsn = target._replace(path=f"/{name}").geturl()
    try:
        with psycopg.connect(dsn, autocommit=True) as c:
            c.execute("CREATE SCHEMA anvil")
        env = {
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", ""),
            "ANVIL_ENV": "local",
            "WEB_ORIGIN": "http://127.0.0.1:3202",
            "MIGRATION_DATABASE_URL": dsn,
            "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
        }
        subprocess.run(
            [os.path.join(os.path.dirname(os.sys.executable), "alembic"), "upgrade", "head"],
            cwd=ROOT / "services/backend",
            env=env,
            check=True,
            capture_output=True,
        )

        def connect():
            connection = psycopg.connect(dsn, row_factory=dict_row)
            connection.execute("SET ROLE anvil_app")
            return connection

        monkeypatch.setattr(common, "_connect", connect)
        yield dsn
    finally:
        admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        admin.close()


def seed(dsn):
    ws, project = str(uuid4()), f"prj_{uuid4().hex[:12]}"
    slug = f"m3-{uuid4().hex[:8]}"
    template = {
        "steps": [
            {
                "name": "Read the records",
                "result_kind": "data_read",
                "parts": ["evidence"],
                "reads": [],
            },
            {
                "name": PATTERN_STEP,
                "result_kind": "pattern",
                "parts": ["evidence", "rule"],
                "reads": ["record.id", "record.amount"],
            },
        ]
    }
    handoff = {"release": {"revision": "rev-1"}, "compiled": {"template": template}}
    document = {"setup": {"entries": {}}, "template": {"release_digest": jcs_sha256(handoff)}}
    export = jcs_sha256(document)
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        c.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES (%s,%s,'Scratch','dev')",
            (ws, slug),
        )
        c.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,config,state)
               VALUES (%s,%s,'Scratch project','fixture',1,%s,'fixture',1,'single_agent',%s,'blocked')""",
            (
                ws,
                project,
                "a" * 64,
                Jsonb({"v4_arrival": {"template": {}, "export_sha256": export}}),
            ),
        )
        c.execute(
            """INSERT INTO projects.project_exports(workspace_id,project_id,export_id,export_sha256,new_count,
               superseding_count,unchanged_count,receipt,receipt_sha256) VALUES (%s,%s,%s,%s,0,0,0,%s,%s)""",
            (ws, project, export, export, Jsonb({}), jcs_sha256({})),
        )
        c.execute(
            "INSERT INTO projects.v4_export_snapshots VALUES (%s,%s,%s,%s,%s)",
            (ws, project, export, Jsonb(document), Jsonb({"handoff": handoff})),
        )
        job = c.execute(
            """INSERT INTO catalog.eval_readiness_jobs(workspace_id,project_id,actor_id,actor_name,export_id,eval_set,
               state) VALUES (%s,%s,'a','Fixture Admin',%s,%s,'succeeded') RETURNING id""",
            (
                ws,
                project,
                export,
                Jsonb({"id": "set-1", "revision_id": "rev-1", "sha256": "b" * 64}),
            ),
        ).fetchone()
        receipt = {
            "status": "Blocked",
            "work": [
                {
                    "step": PATTERN_STEP,
                    "field": "result_kind",
                    "evaluator_id": 15,
                    "status": "Blocked",
                    "gap": "Define a custom evaluator for the pattern.",
                }
            ],
        }
        c.execute(
            "INSERT INTO catalog.eval_readiness_receipts VALUES (%s,%s,%s,%s)",
            (job["id"], ws, Jsonb(receipt), jcs_sha256(receipt)),
        )
    return ws, slug, project


def test_req_m3_draft_check_people_steps_and_notebook(scratch, monkeypatch):
    ws, slug, project = seed(scratch)
    admin = common.Actor(str(uuid4()), "person", "Fixture Admin", "admin")
    second = common.Actor(str(uuid4()), "person", "Fixture Engineer", "rl_engineer")
    authoring = common.Actor("adi-forge", "service", "adi-forge")
    who = {"actor": admin}

    @contextmanager
    def scope(_request, slug_, services=(), people=True):
        actor = who["actor"]
        if actor.kind == "service":
            assert actor.id in services
        else:
            assert people
        with common.system_scope(ws) as c:
            yield common.Ctx(c, {"id": ws, "slug": slug_}, actor)

    monkeypatch.setattr(routes, "scope", scope)
    if not custom_sandbox.image_id():
        from tests.unit.test_req_m3_custom_code import local_harness

        monkeypatch.setattr(service, "sandbox", local_harness)
    explain_ok = {"steps": [{"text": "Compares the flag and members.", "matches_card": True}]}
    explain_slip = {
        "steps": [
            {
                "text": "Passes when the answer contains the members.",
                "matches_card": False,
                "difference": "The card needs equal members and the same flag.",
            }
        ]
    }
    fakes = {
        "card": FakeModel("card", [CARD]),
        "code": FakeModel("code", [{"code": SLIPPED}, {"code": CODE}]),
        "explain": FakeModel("explain", [explain_slip, explain_ok, explain_ok]),
        "examples": FakeModel("examples", [{"examples": EXAMPLES, "faults": FAULTS}]),
    }
    calls = {"n": 0}

    def models():
        calls["n"] += 1
        if calls["n"] == 1:
            raise common.GymError("CONFLICT", "The Google sign-in needs renewing.")
        return fakes

    monkeypatch.setattr(service, "models", models)
    app = FastAPI()
    app.include_router(routes.routes())

    @app.exception_handler(common.GymError)
    async def gym_error(_request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse({"message": exc.message}, status_code=exc.status)

    client = TestClient(app)
    base = f"/api/v1/workspaces/{slug}/custom-evaluators"

    def post(path, body=None):
        return client.post(base + path, json=body or {}, headers={"Idempotency-Key": str(uuid4())})

    needs = client.get(base + "/needs").json()["data"]["items"]
    assert [(n["step"], n["status"]) for n in needs] == [(PATTERN_STEP, "Not drafted")]
    who["actor"] = second
    assert client.get(base + "/needs").status_code == 403
    who["actor"] = admin
    created = post("", {"project_id": project, "step": PATTERN_STEP, "field": "result_kind"})
    assert created.status_code == 201, created.json()
    eid = created.json()["data"]["id"]
    assert client.get(f"{base}/{eid}").json()["data"]["summary"]["status"] == "Drafting"
    service.tick()
    failed = client.get(f"{base}/{eid}").json()["data"]
    assert failed["summary"]["status"] == "Draft failed" and "renewing" in failed["job"]["error"]
    assert post(f"/{eid}/redraft").status_code == 202
    service.tick()

    page = client.get(f"{base}/{eid}").json()["data"]
    assert page["job"]["state"] == "succeeded", page["job"]
    assert post(f"/{eid}/redraft").status_code == 422
    v1 = page["versions"][0]
    assert v1["models"] == {
        "card": "fake:card",
        "code": "fake:code",
        "explain": "fake:explain",
        "examples": "fake:examples",
    }
    assert not v1["explanation"][0]["matches_card"]
    assert "def evaluate" not in fakes["examples"].seen[0]
    assert v1["check"]["receipt"]["contract"]["passed"]
    assert not v1["check"]["receipt"]["examples_pass"]
    assert v1["readiness"]["status"] == "Needs work"
    assert "code" not in v1["examples_package"] and "check" not in v1["examples_package"]
    assert post(f"/{eid}/versions/1/approval").status_code == 409

    assert post(f"/{eid}/redraft", {"from_version": 1}).status_code == 202
    service.tick()
    page = client.get(f"{base}/{eid}").json()["data"]
    v2 = page["versions"][1]
    assert v2["origin"] == "code_redraft" and v2["based_on"] == 1 and v2["card"] == CARD
    assert v2["check"]["receipt"]["passed"], v2["check"]["receipt"]
    assert v2["readiness"]["status"] == "Awaiting approval"
    assert "The SME has confirmed 0 of 4 expected results." in v2["readiness"]["missing"]

    refused = post(f"/{eid}/versions/2/approval")
    assert refused.status_code == 409 and "SME" in refused.json()["message"]
    sha = v2["sha256"]
    confirm = {
        "schema": service.CONFIRMATIONS,
        "version_sha256": sha,
        "sme": {"id": "s1", "name": "Fixture SME"},
    }
    items = [{"item": n, "expected_pass": e["expected_pass"]} for n, e in enumerate(EXAMPLES, 1)]
    with pytest.raises(AssertionError):  # a person, even an Admin, cannot use the SME's route
        post(f"/{eid}/versions/2/example-confirmations", {**confirm, "confirmations": items})
    who["actor"] = authoring
    stale = post(
        f"/{eid}/versions/2/example-confirmations",
        {**confirm, "version_sha256": "0" * 64, "confirmations": items},
    )
    assert stale.status_code == 409
    saved = post(f"/{eid}/versions/2/example-confirmations", {**confirm, "confirmations": items})
    assert saved.json()["data"] == {"saved": 4}
    who["actor"] = admin
    assert client.get(f"{base}/{eid}").json()["data"]["versions"][1]["readiness"]["missing"] == []

    assert post(f"/{eid}/versions/2/code-review").status_code == 409
    assert post(f"/{eid}/versions/2/approval").status_code == 200
    assert post(f"/{eid}/versions/2/code-review").status_code == 403
    who["actor"] = second
    assert post(f"/{eid}/versions/2/code-review").status_code == 200
    who["actor"] = admin
    page = client.get(f"{base}/{eid}").json()["data"]
    state = page["versions"][1]["readiness"]
    assert (state["status"], state["approved_by"], state["reviewed_by"]) == (
        "Approved",
        "Fixture Admin",
        "Fixture Engineer",
    )

    work = [{"step": PATTERN_STEP, "field": "result_kind", "evaluator_id": 15, "status": "Blocked"}]
    qualifications = {}
    service.resolve(ws, "rev-1", work, qualifications)
    assert work == [] and list(qualifications.values())[0]["passed"]

    notebook = client.get(f"{base}/{eid}/versions/2/notebook.ipynb")
    assert notebook.headers["content-disposition"].endswith('-v2.ipynb"')
    assert len(notebook.json()["cells"]) == 6
    run = f"/{eid}/versions/2/notebook/run"
    assert "Contract OK" in " ".join(post(run, {"cell": "check"}).json()["data"]["lines"])
    assert post(run, {"cell": "examples"}).json()["data"]["lines"][0] == "4 of 4 passed."
    assert post(run, {"cell": "faults"}).json()["data"]["lines"][0] == "3 of 3 caught."
    tried = post(run, {"cell": "try", "inputs": EXAMPLES[2]["inputs"]}).json()["data"]
    assert tried["result"]["passed"] is False and tried["result"]["answer_credit"] == 0.5
    edited = post(run, {"cell": "examples", "code": SLIPPED}).json()["data"]
    assert edited["lines"][0] != "4 of 4 passed."

    assert (
        post(
            f"/{eid}/drafts", {"from_version": 2, "code": CODE.replace("Same pattern.", "Same.")}
        ).status_code
        == 202
    )
    service.tick()
    page = client.get(f"{base}/{eid}").json()["data"]
    v3 = page["versions"][2]
    assert v3["origin"] == "notebook_edit" and v3["models"]["code"] == "edited by Fixture Admin"
    assert v3["readiness"]["status"] == "Awaiting approval" and v3["readiness"]["confirmed"] == 0
    assert page["versions"][1]["readiness"]["status"] == "Approved"
    with psycopg.connect(scratch) as c, pytest.raises(psycopg.errors.RaiseException):
        c.execute("UPDATE catalog.custom_evaluator_versions SET code='x' WHERE version=2")
