"""M4 on a scratch database: Make ready makes the sets, the push to Authoring, labels read back, second opinions,
calibration with the 95% gate, approval by the RL Admin, saved verdicts, re-scoring and the 20% spot-check.

The test creates its own database on the scratch server named by M4_GYM_SCRATCH_ADMIN_URL (a throwaway Postgres on
127.0.0.1, never a build or pilot port), migrates it, and drops it at the end. Mock judge and mock writer only.
"""

import hashlib
import json
import os
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb

ADMIN_URL = os.environ.get("M4_GYM_SCRATCH_ADMIN_URL")
FORBIDDEN_PORTS = {5442, 5542, 55432, 55441, 55442, 55443}
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres")


@pytest.fixture(scope="module")
def scratch():
    target = urlsplit(ADMIN_URL)
    assert target.hostname == "127.0.0.1" and target.port not in FORBIDDEN_PORTS, "scratch Postgres only"
    name = "m4_judge_" + uuid4().hex[:10]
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


from test_req_m4_llm_judge import CASES, ENTRIES, NEED, STEP  # noqa: E402

from anvil.rlgym.common import Actor, Ctx, GymError, system_scope  # noqa: E402
from anvil.rlgym.judge import calibration as cal  # noqa: E402
from anvil.rlgym.judge import calibration_set as sets  # noqa: E402
from anvil.rlgym.judge import link, readiness  # noqa: E402
from anvil.rlgym.judge.families import ANTHROPIC, GOOGLE  # noqa: E402
from anvil.rlgym.judge.providers import MockJudge, MockWriter  # noqa: E402
from anvil.rlgym.plugins.contract import jcs_sha256  # noqa: E402

WRITERS = lambda *_: {ANTHROPIC: MockWriter(GOOGLE), GOOGLE: MockWriter(ANTHROPIC)}  # noqa: E731
JUDGES = {ANTHROPIC: {"provider": "mock", "model": "mock-judge-anthropic-1", "route": "mock"},
          GOOGLE: {"provider": "mock", "model": "mock-judge-google-1", "route": "mock"}}
ADMIN = Actor(str(uuid4()), "person", "Fixture RL Admin", "admin")
ENGINEER = Actor(str(uuid4()), "person", "Fixture RL Engineer", "rl_engineer")
AUTHOR, SECOND = {"id": "sme-author", "name": "Fixture Author SME"}, {"id": "sme-second", "name": "Fixture Second SME"}


class FakeAuthoring:
    """Authoring's two calibration routes, as an in-process transport. Labels follow the designed label, except the
    items listed in `differ`, where the first SME disagrees on p1."""

    def __init__(self, designed, differ=()):
        self.designed, self.differ, self.batches, self.headers = designed, set(differ), {}, []

    def __call__(self, request):
        self.headers.append(dict(request.headers))
        if request.url.path.endswith("/approval"):
            return httpx.Response(204)
        if request.method == "POST":
            body = json.loads(request.content)
            assert request.headers["x-adi-content-sha256"] == jcs_sha256(body)
            assert request.headers["idempotency-key"] == body["batch_id"]
            self.batches[body["batch_id"]] = body
            who = SECOND if body["kind"] == "cross_check" else AUTHOR
            assert who["id"] not in body["exclude_labellers"]
            return httpx.Response(201, json={"batch_id": body["batch_id"], "assigned_to": who["name"]})
        batch = self.batches.get(request.url.path.split("/")[-2])
        if batch is None:
            return httpx.Response(200, json={"labels": []})
        who = SECOND if batch["kind"] == "cross_check" else AUTHOR
        rows = []
        for item in batch["items"]:
            labels = dict(self.designed.get(item["item_id"]) or {p["id"]: True for p in batch["points"]})
            if item["item_id"] in self.differ and batch["kind"] == "label":
                labels["p1"] = not labels["p1"]
            rows.append({"item_id": item["item_id"], "narrative_sha256": item["narrative_sha256"], "labels": labels,
                         "labeller": who, "via": "screen", "labelled_at": "2026-12-14T10:00:00Z"})
        return httpx.Response(200, json={"labels": rows})


@pytest.fixture(scope="module")
def project(scratch):
    return scratch_project()


def scratch_project():
    ws = uuid4()
    pid = "prj_m4scratch"
    document = {"project_id": "authoring-project-1", "tasks": [{"task_id": "task-b"}, {"task_id": "task-a"}]}
    with system_scope() as c:
        c.execute("INSERT INTO admin.workspaces (id,slug,name,tier) VALUES (%s,%s,'M4 scratch','dev')",
                  (ws, "m4-" + uuid4().hex[:8]))
        c.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,config,state) VALUES (%s,%s,'Fixture project','fixture',1,%s,
               'fixture',1,'single_agent',%s,'blocked')""",
            (ws, pid, "0" * 64, Jsonb({"v4_arrival": {"export_sha256": "e" * 64}})),
        )
        c.execute(
            """INSERT INTO projects.project_exports(workspace_id,project_id,export_id,export_sha256,new_count,
               superseding_count,unchanged_count,receipt,receipt_sha256) VALUES (%s,%s,%s,%s,0,0,0,'{}',%s)""",
            (ws, pid, "e" * 64, "e" * 64, jcs_sha256({})),
        )
        c.execute("INSERT INTO projects.v4_export_snapshots VALUES (%s,%s,%s,%s,%s)",
                  (ws, pid, "e" * 64, Jsonb(document), Jsonb({})))
    return {"ws": ws, "pid": pid}


def make_ready(project, step=STEP, entries=ENTRIES, judge_points=None):
    job = {"workspace_id": project["ws"], "project_id": project["pid"], "export_id": "e" * 64,
           "actor_name": "Fixture RL Admin"}
    work = [{"evaluator_id": 13, "step": step["name"], "field": "result_kind", "status": "Blocked",
             "gap": "Calibrate the wording judge."}]
    if judge_points:
        work[0].update(judge_points=judge_points, includes_wording=False)
    compiled = {"template": {"steps": [step], "setup_needs": [NEED]}}
    from unittest.mock import patch

    with patch.object(readiness, "configured_judges", return_value=JUDGES):
        readiness.prepare(job, work, compiled, entries, cases=CASES, make_writers=WRITERS)
    return work[0]


def test_prepare_resends_two_refused_batches_with_same_ids_and_hashes(scratch, monkeypatch):
    project = scratch_project()
    monkeypatch.setattr(link, "all_workspaces", lambda _: [{"id": project["ws"]}])
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:8212")
    monkeypatch.setenv("RLGYM_AUTHORING_ANVIL_KEY", "fixture")
    point_id = "R-Decision_Rule.Citation@2"
    step = {**STEP, "name": "Check the rule citation"}
    points = [{"id": point_id, "text": "The narrative cites its decision rule."}]
    original = make_ready(project, step, judge_points=points)

    accepted = False
    posts = {}

    def authoring(request):
        if request.method == "GET":
            return httpx.Response(200, json={"labels": []})
        batch_id = request.headers["idempotency-key"]
        body = json.loads(request.content)
        assert body["points"] == points
        assert body["batch_id"] == batch_id
        digest = request.headers["x-adi-content-sha256"]
        assert digest == jcs_sha256(body)
        posts.setdefault(batch_id, []).append((digest, request.content))
        if not accepted:
            return httpx.Response(400, json={"error": "VALIDATION_FAILED"})
        return httpx.Response(201, json={"batch_id": batch_id, "assigned_to": "Fixture SME"})

    def batches():
        with system_scope(project["ws"]) as c:
            return c.execute(
                """SELECT b.* FROM catalog.judge_batches b JOIN catalog.judge_sets s ON s.id=b.set_id
                   WHERE b.workspace_id=%s AND s.judge_version_id=%s ORDER BY b.id""",
                (project["ws"], original["judge_version_id"]),
            ).fetchall()

    transport = httpx.MockTransport(authoring)
    link.tick(transport)
    refused = batches()
    assert len(refused) == 2 and all(b["state"] == "refused" for b in refused)
    link.tick(transport)
    assert all(len(attempts) == 1 for attempts in posts.values())

    accepted = True
    for _ in range(2):
        assert make_ready(project, step, judge_points=points)["judge_version_id"] == original["judge_version_id"]
    link.tick(transport)
    make_ready(project, step, judge_points=points)
    link.tick(transport)
    delivered = batches()
    assert len(delivered) == 2 and all(b["state"] == "delivered" for b in delivered)
    for old, new in zip(refused, delivered, strict=True):
        assert (old["id"], old["request"], old["request_sha256"]) == (new["id"], new["request"], new["request_sha256"])
        attempts = posts[str(old["id"])]
        assert len(attempts) == 2 and attempts[0] == attempts[1]


def deliver_and_read(project, fake):
    transport = httpx.MockTransport(fake)
    os.environ.update(RLGYM_FORGE_URL="http://127.0.0.1:19142", RLGYM_AUTHORING_ANVIL_KEY="c4-anvil-export-" + "a" * 64)
    link.tick(transport)
    link.tick(transport)  # second opinions go out on the next tick, and their labels come back on the one after
    link.tick(transport)


def test_req_m4_make_ready_through_calibration_and_approval(project):
    item = make_ready(project)
    assert item["status"] == "Needs work" and item["judge_version"] == 1
    assert "0 of" in item["gap"] and "RL Admin approves" in item["gap"]
    with system_scope(project["ws"]) as c:
        version = c.execute("SELECT * FROM catalog.judge_versions WHERE id=%s", (item["judge_version_id"],)).fetchone()
        set_rows = {f: sets.latest_set(c, project["ws"], version["id"], f) for f in (ANTHROPIC, GOOGLE)}
        batches = c.execute("SELECT * FROM catalog.judge_batches WHERE workspace_id=%s", (project["ws"],)).fetchall()
    assert set_rows[ANTHROPIC]["document"]["writer"]["family"] == GOOGLE
    assert set_rows[GOOGLE]["document"]["writer"]["family"] == ANTHROPIC
    assert len(batches) == 2 and {b["kind"] for b in batches} == {"label"}
    assert batches[0]["request"]["project_id"] == "authoring-project-1"
    assert batches[0]["request"]["task_ids"] == ["task-a", "task-b"]
    # Make ready again changes nothing: the same version and the same sets.
    assert make_ready(project)["judge_version_id"] == item["judge_version_id"]

    designed = {i["item_id"]: i["designed"] for f in set_rows.values() for i in f["document"]["items"]}
    differ = [i["item_id"] for i in set_rows[ANTHROPIC]["document"]["items"][:2]]
    fake = FakeAuthoring(designed, differ)
    deliver_and_read(project, fake)
    assert fake.headers[0]["authorization"] == "Bearer c4-anvil-export-" + "a" * 64
    kinds = [b["kind"] for b in fake.batches.values()]
    assert kinds.count("label") == 2
    second_opinions = [b for b in fake.batches.values() if b["kind"] == "cross_check"]
    assert len(second_opinions) == 4  # two narratives in each judge's set
    assert {b["items"][0]["item_id"] for b in second_opinions} == set(differ)
    for second in (b for b in fake.batches.values() if b["kind"] == "cross_check"):
        assert len(second["items"]) == 1 and second["exclude_labellers"] == ["sme-author"]

    with system_scope(project["ws"]) as c:
        truth = cal.truths(c, project["ws"], set_rows[ANTHROPIC])
        assert all(v is not None for v in truth.values())
        assert truth[differ[0]] == designed[differ[0]]  # designed and second author outvote the first label
        ctx = Ctx(c, {"id": project["ws"]}, ADMIN)
        with pytest.raises(GymError, match="Not yet"):
            cal.approve(ctx, version["id"])
        with pytest.raises(GymError, match="not from the family"):
            cal.calibrate(c, project["ws"], version, ANTHROPIC, MockJudge(GOOGLE), "Fixture RL Admin")
        ok_a = cal.calibrate(c, project["ws"], version, ANTHROPIC, MockJudge(ANTHROPIC), "Fixture RL Admin")
        assert ok_a["passed"], ok_a["receipt"]
        assert all(r["rate"] >= 0.95 for r in ok_a["receipt"]["points"].values())
        assert ok_a["receipt"]["set"]["exam_items"] == sum(
            1 for i in set_rows[ANTHROPIC]["document"]["items"] if i["split"] == "exam")
        # A judge that is wrong on p2 for three exam narratives falls below 95% on p2 only, and is not approvable.
        exam = [i for i in set_rows[GOOGLE]["document"]["items"] if i["split"] == "exam"][:3]
        flips = {(hashlib.sha256(i["narrative"].encode()).hexdigest()[:12], "p2") for i in exam}
        bad = cal.calibrate(c, project["ws"], version, GOOGLE, MockJudge(GOOGLE, model="mock-judge-google-flawed", flip=flips), "Fixture RL Admin")
        assert not bad["passed"]
        assert not bad["receipt"]["points"]["p2"]["ok"] and bad["receipt"]["points"]["p1"]["ok"]
        with pytest.raises(GymError, match="Gemini judge"):
            cal.approve(ctx, version["id"])
        good = cal.calibrate(c, project["ws"], version, GOOGLE, MockJudge(GOOGLE), "Fixture RL Admin")
        assert good["passed"]
        with pytest.raises(GymError, match="Admin only"):
            cal.approve(Ctx(c, {"id": project["ws"]}, ENGINEER), version["id"])
        approved = cal.approve(ctx, version["id"])
        assert approved["actor_name"] == "Fixture RL Admin"
        assert c.execute("SELECT count(*) n FROM admin.audit_events WHERE action='judge.approve'").fetchone()["n"] == 1
    assert make_ready(project)["status"] == "Ready"


def test_req_m4_saved_verdicts_are_never_paid_for_twice(project):
    with system_scope(project["ws"]) as c:
        version = c.execute("SELECT * FROM catalog.judge_versions WHERE workspace_id=%s AND version=1",
                            (project["ws"],)).fetchone()
        client = MockJudge(ANTHROPIC)
        text = "A narrative to judge."
        from anvil.rlgym.judge.service import judge

        first = judge(c, project["ws"], text, version["document"]["points"], client)
        again = judge(c, project["ws"], text, version["document"]["points"], client)
        assert client.calls == 3 and not first["reused"] and again["reused"]
        assert first["judge"] == {"family": ANTHROPIC, "provider": "mock", "model": "mock-judge-anthropic-1", "route": "mock"}
        other = judge(c, project["ws"], text, version["document"]["points"], MockJudge(ANTHROPIC, model="mock-judge-2"))
        assert not other["reused"]  # a different model is a different fingerprint
        with pytest.raises(psycopg.errors.RaiseException):
            c.execute("UPDATE catalog.judge_verdicts SET document='{}' WHERE fingerprint=%s", (first["fingerprint"],))


def test_req_m4_new_version_recalibrates_rescores_and_spot_checks(project):
    clients = {ANTHROPIC: MockJudge(ANTHROPIC), GOOGLE: MockJudge(GOOGLE)}
    with system_scope(project["ws"]) as c:
        v1 = c.execute("SELECT * FROM catalog.judge_versions WHERE workspace_id=%s AND version=1", (project["ws"],)).fetchone()
        pts = v1["document"]["points"]
        writer = MockWriter(GOOGLE)
        for n in range(10):
            text = writer.write(CASES[n % len(CASES)], pts[: 1 + n % 4], [])
            family = (ANTHROPIC, GOOGLE, "openai")[n % 3]
            row = cal.score_step(c, project["ws"], v1, {"run_id": "run-1", "case_id": f"case-{n}", "step": STEP["name"]},
                                 text, family, clients, JUDGES)
            assert row["judge_family"] == (GOOGLE if family == ANTHROPIC else ANTHROPIC)
            assert row["result"]["scored_by"]["family"] == row["judge_family"]
        batches = cal.spot_check(c, project["ws"], v1, "run-1", "authoring-project-1", ["task-a"], seed=7)
        picked = sum(len(b["request"]["items"]) for b in batches)
        assert picked == 2  # 20% of 10, at random (seed recorded)
        assert batches[0]["request"]["spot_check"]["seed"] == 7
        assert "designed" not in json.dumps(batches[0]["request"])

    # The SME disagrees with the judge on p1 of every spot-checked narrative: they join the set; calibrate again.
    class SpotAuthoring(FakeAuthoring):
        def __call__(self, request):
            if request.method == "GET":
                batch = self.batches.get(request.url.path.split("/")[-2])
                if batch and batch["kind"] == "spot_check":
                    rows = []
                    with system_scope(project["ws"]) as c2:
                        for item in batch["items"]:
                            res = c2.execute("SELECT result FROM catalog.judge_results WHERE id=%s", (item["item_id"][2:],)).fetchone()
                            labels = {p: v["met"] for p, v in res["result"]["actual"].items()}
                            labels["p1"] = not labels["p1"]
                            rows.append({"item_id": item["item_id"], "narrative_sha256": item["narrative_sha256"],
                                         "labels": labels, "labeller": AUTHOR, "labelled_at": "2026-12-14T11:00:00Z"})
                    return httpx.Response(200, json={"labels": rows})
            return super().__call__(request)

    deliver_and_read(project, SpotAuthoring({}))
    with system_scope(project["ws"]) as c:
        before = cal.calibration_state(c, project["ws"], v1)
        made = cal.fold_spot_checks(c, project["ws"], v1)
        assert sum(len([i for i in m["document"]["items"] if i["origin"] == "spot_check"]) for m in made) == 2
        after = cal.calibration_state(c, project["ws"], v1, pinned=False)
        changed = [m["judge_family"] for m in made]
        assert all(before[f]["passed"] and not after[f]["passed"] for f in changed)

        # A change to the points is a new version, which must be calibrated again; stored results are re-scored.
        doc2 = sets.judge_document(project["pid"], STEP["name"], pts[:3], JUDGES)
        v2 = sets.ensure_version(c, project["ws"], doc2, "Fixture RL Admin")
        assert v2["version"] == 2
        status, gap = readiness.status_of(c, project["ws"], v2)
        assert status == "Needs work" and "no calibration set" in gap
        rescored = cal.rescore(c, project["ws"], v2, clients, JUDGES)
        assert len(rescored) == 10 and all(r["kind"] == "rescore" for r in rescored)
        assert all(set(r["result"]["actual"]) == {"p1", "p2", "p3"} for r in rescored)
        kept = c.execute("SELECT count(*) n FROM catalog.judge_results WHERE judge_version_id=%s", (v1["id"],)).fetchone()
        assert kept["n"] == 10


def test_req_m4_registry_rows_carry_their_family_in_sql_and_python(project):
    from anvil.rlgym.judge.families import maker_family

    cases = [("anthropic", "claude-sonnet-5-5"), ("vertex", "claude-opus-5-5"), ("google", "gemini-3.5-pro"),
             ("huggingface", "google/gemma-3-27b"), ("openai", "o3-mini"), ("huggingface", "meta-llama/Llama-3.1-8B"),
             ("huggingface", "Qwen/Qwen3-8B"), ("mistral", "mistral-large"), ("mock", "mock-agent"), ("", "")]
    with system_scope() as c:
        for provider, model in cases:
            sql = c.execute("SELECT systems.maker_family(%s,%s) f", (provider, model)).fetchone()["f"]
            assert sql == maker_family(provider, model), (provider, model)
        column = c.execute("""SELECT 1 FROM information_schema.columns WHERE table_schema='systems'
                              AND table_name='system_versions' AND column_name='maker_family'""").fetchone()
        assert column
