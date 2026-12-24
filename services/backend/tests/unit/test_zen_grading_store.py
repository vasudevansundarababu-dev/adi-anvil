"""Deterministic grading stored per project, on a throwaway PostgreSQL (M4_GYM_SCRATCH_ADMIN_URL).

Library intake and compile, the RL Admin's approval of the sort, the fact map, the Make-evals-ready blockers,
the checks receipt that gates a suite, and one graded episode. ZEN runs in the offline verifier image.
"""

import copy
import json
import os
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb
from zen_grading_fixture import (
    CATALOG,
    FACT_MAP,
    LIBRARY,
    PLAN,
    REQUIREMENTS,
    case,
    library_v14,
    zen_available,
)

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
from anvil.rlgym.judge.providers import marker  # noqa: E402
from anvil.rlgym.zen_grading import service  # noqa: E402

ADMIN = Actor(str(uuid4()), "person", "Scratch RL Admin", "admin")
ENGINEER = Actor(str(uuid4()), "person", "Scratch RL Engineer", "rl_engineer")
SERVICE = Actor("svc", "service", "A service client", "admin")


@pytest.fixture(scope="module")
def project(scratch):
    return _seed_project()


@pytest.fixture
def private_case_project(scratch):
    return _seed_project()


def _seed_project():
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
    # The project's Setup brief arrives with its export (finding values come only from it): no library in it here.
    from anvil.rlgym.plugins.contract import jcs_sha256

    brief = {"revision": 1, "content_sha256": "a" * 64, "content": {"steps": {
        "Collect": {"meaning": "", "findingValues": ["Complete", "Incomplete"], "values": []},
        "Decide": {"meaning": "", "findingValues": ["Approve", "Refuse", "Ask"], "values": []}}}}
    document = {"project_id": str(uuid4()), "setup_brief": brief, "tasks": [
        {"task_id": "task-1", "submission_version": 2, "submission_sha256": "a" * 64,
         "steps": [{"key": "2", "name": "Decide", "rules": [{"rule_id": "R-FLAG", "version": 1}]}]}]}
    sha = jcs_sha256(document)
    with system_scope(ws) as c:
        c.execute(
            """INSERT INTO projects.project_exports(workspace_id,project_id,export_id,export_sha256,new_count,
               superseding_count,unchanged_count,receipt,receipt_sha256) VALUES (%s,%s,%s,%s,1,0,0,'{}',%s)""",
            (ws, pid, sha, sha, jcs_sha256({})))
        c.execute("INSERT INTO projects.v4_export_snapshots VALUES (%s,%s,%s,%s,'{}')", (ws, pid, sha, Jsonb(document)))
        c.execute("UPDATE projects.projects SET config=%s WHERE workspace_id=%s AND project_id=%s",
                  (Jsonb({"v4_arrival": {"export_sha256": sha}}), ws, pid))
    with system_scope(ws) as c:  # nothing is taken on arrival: the RL Admin presses Take (owner, 20 Dec)
        service.act(Ctx(c, {"id": ws}, ADMIN), pid, "take-export", {})
    return {"ws": ws, "pid": pid, "dataset": str(dataset)}


def act(project, action, body, actor=ADMIN, **kw):
    with system_scope(project["ws"]) as c:
        ctx = Ctx(c, {"id": project["ws"]}, actor)
        return service.act(ctx, project["pid"], action, body, **kw)


def status(project, actor=ADMIN):
    with system_scope(project["ws"]) as c:
        return service.status(Ctx(c, {"id": project["ws"]}, actor), project["pid"])


def test_nb_f_labels_checked_and_candidate_review_is_append_only(private_case_project, monkeypatch):
    from anvil.rlgym.catalog import bank_snapshot, datasets
    from anvil.rlgym.plugins.contract import jcs_sha256

    project = private_case_project
    bank = {datasets.SNAPSHOT_REFERENCE: "fixture", datasets.SNAPSHOT_DIGEST: "a" * 64}
    files = {"labels/labelled/fixture-cases.json": {"project": project["pid"],
             "background": {"process": "onboarding"}, "cases": [
                 {"id": "labelled-1", "facts": {"proof_age_days": 100}, "verdict": "Hold"},
             ]},
             "labels/scenarios/catalog.json": {"use_cases": {"fixture": {"scenarios": [
                 {"scenario_id": "seed", "rule_id": "R-ID-NUMBER", "rule_key": "R-ID-NUMBER@1"},
             ]}}},
             "labels/scenarios/variations.json": [
                 {"id": "candidate", "asked_for": "seed",
                  "facts": {"process": "onboarding", "proof_age_days": 100, "id_number": "fixture"}},
             ]}
    monkeypatch.setattr(bank_snapshot, "review_files", lambda _: files)
    monkeypatch.setattr(bank_snapshot, "verify", lambda *_, **__: {"cases": {}})
    document = {"bank": bank, "cases": []}
    with system_scope(project["ws"]) as c:
        dataset = c.execute(
            """INSERT INTO catalog.dataset_versions (workspace_id,project_id,version,document,sha256,saved_by,actor_name)
               VALUES (%s,%s,2,%s,%s,'fixture','Fixture') RETURNING id""",
            (project["ws"], project["pid"], Jsonb(document), jcs_sha256(document)),
        ).fetchone()["id"]
    act(project, "intake", {"library": LIBRARY, "fact_catalog": CATALOG, "requirements": REQUIREMENTS})
    saved = act(project, "plan", {"plan": PLAN})
    with system_scope(project["ws"]) as c:
        ctx = Ctx(c, {"id": project["ws"]}, ADMIN)
        checked = c.execute("SELECT report FROM catalog.zen_private_case_checks WHERE dataset_version_id=%s",
                            (dataset,)).fetchone()["report"]
        assert checked["labelled_cases"][0]["case_rules_failing"] == ["R-PROOF-AGE"]
        assert checked["variations"][0]["verdict"] == "candidate new scenario"
        view = service.scenario_review(ctx, project["pid"], str(dataset))
        assert view["variations"][0]["broken_rules"] == ["R-PROOF-AGE"]
    body = {"dataset_version_id": str(dataset), "plan_id": str(saved["id"]),
            "variation_id": "candidate", "decision": "approved"}
    assert act(project, "review-scenario", body) == {"decision": "approved"}
    with pytest.raises(GymError, match="already has a review"):
        act(project, "review-scenario", {**body, "decision": "rejected"})
    with system_scope(project["ws"]) as c:
        view = service.scenario_review(Ctx(c, {"id": project["ws"]}, ADMIN), project["pid"], str(dataset))
        assert view["variations"][0]["decision"] == "approved"
        assert view["variations"][0]["by"] == ADMIN.name


def test_full_flow(project):
    assert status(project)["library"] is None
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
    assert "Sort" in gaps and gaps.count("Fact map") == 6, "no eval plan to check; every needed case fact unmapped (run facts are listed, not blocking)"

    saved = act(project, "plan", {"plan": PLAN})
    assert saved["version"] == 1
    with pytest.raises(GymError):  # the sort is checked automatically (owner, 20 Dec 2026): no approval click
        act(project, "approve-sort", {"plan_id": saved["id"]})
    act(project, "approve-plan", {"plan_id": saved["id"]})
    assert set(status(project)["approvals"]) == {"plan"} and status(project)["sort_check"]["passed"]

    # Associations: an existing library rule on a step, never a new or edited rule; each makes the next version
    # and needs both approvals again.
    with pytest.raises(GymError):
        act(project, "associate", {"plan_id": saved["id"], "step": "1", "rule": "R-INVENTED@1"})
    moved = act(project, "associate", {"plan_id": saved["id"], "step": "1", "rule": "R-NOT-GRADED@1"})
    assert moved["version"] == 2
    with pytest.raises(GymError):
        act(project, "associate", {"plan_id": saved["id"], "step": "2", "rule": "R-REFER@1"})  # stale version
    moved = act(project, "move", {"plan_id": moved["id"], "rule": "R-NOT-GRADED@1", "from_step": "1", "to_step": "2"})
    moved = act(project, "disassociate", {"plan_id": moved["id"], "step": "2", "rule": "R-NOT-GRADED@1"})
    seen = status(project)
    assert seen["plan_version"] == 4 and seen["plan_changed"] and seen["approvals"] == {}
    assert [c["action"] for c in seen["changes"]] == ["disassociate", "move", "associate"]
    assert all(c["actor_name"] == "Scratch RL Admin" for c in seen["changes"])
    with system_scope(project["ws"]) as c:
        names = {w["name"] for w in service.blockers(c, project["ws"], project["pid"])}
    assert "Eval plan" in names and "Sort" not in names
    act(project, "approve-plan", {"plan_id": moved["id"]})

    partial = copy.deepcopy(FACT_MAP)
    partial["facts"].pop("guardian_present")
    act(project, "fact-map", {"fact_map": partial})
    with system_scope(project["ws"]) as c:
        work = [w for w in service.blockers(c, project["ws"], project["pid"]) if w["name"] == "Fact map"]
    assert [w["field"] for w in work] == ["guardian_present"]
    assert "R-GUARDIAN@1" in work[0]["gap"], "the blocker names the rule that needs the fact"
    act(project, "fact-map", {"fact_map": FACT_MAP})
    with system_scope(project["ws"]) as c:
        assert [w for w in service.blockers(c, project["ws"], project["pid"])
                if w["name"] != "Judge calibration"] == [], "only the judge's calibration is left (tested below)"
        assert service.suite_part(c, project["ws"], project["pid"], project["dataset"])["ready"] is False

    uniform = [case(f"u{n}") for n in range(4)]
    clean = act(project, "checks", {"dataset_version_id": project["dataset"]},
                load_cases=lambda ctx, pid, ds: uniform)
    # Uniform clean cases: a dummy that always answers Approve gets the decision right on every case, so the
    # suite is blocked (owner, 20 Dec), even though the dummy passes no case in full.
    assert clean["scorable"] == 4 and clean["blocked"] is True
    assert clean["reason"] == "4 of 4 cases share one decision ('Approve'); add other outcomes through a data request."
    with system_scope(project["ws"]) as c:
        part = service.suite_part(c, project["ws"], project["pid"], project["dataset"])
    assert part["ready"] is False and "share one decision" in part["work"][0]["gap"]
    diverse = [case("d1"), case("d2", tax_id=None), case("d3", proof="2026-01-01")]
    receipt = act(project, "checks", {"dataset_version_id": project["dataset"]},
                  load_cases=lambda ctx, pid, ds: diverse)
    assert receipt["blocked"] is False
    with system_scope(project["ws"]) as c:
        part = service.suite_part(c, project["ws"], project["pid"], project["dataset"])
    assert part["ready"] is True
    class Model:
        def complete(self, system, user):
            assert "id_number" in user and "agent_flagged" not in user, "only this project's case facts are offered"
            return ('{"facts": [{"fact": "applicant_age", "value": "16", "quote": "a 16-year-old"},'
                    ' {"fact": "process", "value": "mortgage", "quote": "a mortgage"},'
                    ' {"fact": "credit_score", "value": 700, "quote": "a good credit score"}],'
                    ' "outside": ["lives with an aunt"]}')

        def record(self):
            return {"family": "mock", "model": "mock-scenario"}

    proposal = act(project, "describe-scenario", {"text": "A 16-year-old wants a mortgage; good credit score; "
                                                          "lives with an aunt."}, model=Model())
    assert proposal["facts"] == [{"fact": "applicant_age", "label": "applicant_age", "value": 16,
                                  "quote": "a 16-year-old"}]
    assert {o["quote"] for o in proposal["outside"]} == {"a mortgage", "a good credit score", "lives with an aunt"}
    sent = []
    made = act(project, "send-data-request",
               {"situations": [{"facts": [{"fact": "applicant_age", "value": 16},
                                          {"fact": "guardian_present", "value": False}],
                                "cases": 3, "case_kind": "adult", "note": "minor without a guardian",
                                "scenario_id": "scn-1"}]},
               send_request=lambda ctx, pid, body: sent.append(body) or {"id": "inbox-1"}, case_kinds=["adult"])
    assert made["requests"] == [{"inbox_id": "inbox-1", "cases": 3, "case_kind": "adult", "source": "rl_gym"}]
    assert sent[0]["count"] == 3 and "Guardian present: no" not in sent[0]["description"]
    assert "guardian_present: no" in sent[0]["description"] and "expected" not in sent[0], "no answer is typed"
    # Structured only (owner, 20 Dec): the wording never travels; the scenario's id stays as a local record.
    assert "minor without a guardian" not in sent[0]["description"] and "Described as" not in sent[0]["description"]
    with system_scope(project["ws"]) as c:
        kept = c.execute("SELECT situations FROM catalog.zen_data_requests WHERE workspace_id=%s ORDER BY created_at "
                         "DESC LIMIT 1", (project["ws"],)).fetchone()["situations"][0]
    assert "note" not in kept and kept["scenario_id"] == "scn-1"
    with pytest.raises(GymError):
        act(project, "send-data-request", {"situations": [{"facts": [{"fact": "agent_flagged", "value": True}],
                                                           "cases": 1, "case_kind": "adult"}]},
            send_request=lambda *a: {"id": "x"}, case_kinds=["adult"])

    records = {"1": {"finding": "Incomplete", "rules": {"R-ID-NUMBER": "missing_information",
                                                        "R-PROOF-AGE": "satisfied"},
                     "asked_for": ["R-ID-NUMBER"]},
               "2": {"finding": "Ask", "flagged": True, "asked_for": ["id_number"],
                     "rationale": marker("whether the reason fits") + " the ID number is missing."}}
    with system_scope(project["ws"]) as c:  # re-check B: uncalibrated judged parts block Make evals ready
        assert any(w["name"] == "Judge calibration" and "R-FLAG@1" in w["gap"]
                   for w in service.blockers(c, project["ws"], project["pid"]))
    pending = act(project, "grade", {"case": case("g0", tax_id=None), "records": records, "agent_family": "anthropic"})
    assert pending["pending_judge"] == ["2"], "no calibrated judge yet: the judged step waits"
    _calibrate(project)
    with system_scope(project["ws"]) as c:
        assert not any(w["name"] == "Judge calibration" for w in service.blockers(c, project["ws"], project["pid"]))
    graded = act(project, "grade", {"case": case("g1", tax_id=None), "records": records,
                                    "agent_family": "anthropic", "efficiency": {"cost_usd": 1.0}})
    assert graded["outcome"]["passed"] is True
    assert graded["judge_family"] != "anthropic", "no model judges its own family"
    # Review fix 2: the judged part went through the LLM-judge path, scored by the other family's (mock) judge.
    request = graded["judge_requests"][0]
    assert request["credit"] == 1 and request["scored_by"]["judge_family"] == "google"
    assert graded["pending_judge"] == []
    with system_scope(project["ws"]) as c:
        rows = c.execute("SELECT count(*) AS n FROM catalog.zen_gradings WHERE workspace_id=%s",
                         (project["ws"],)).fetchone()["n"]
        assert rows == 2
        judged = c.execute("SELECT judge_version_id, judge_family FROM catalog.judge_results WHERE workspace_id=%s",
                           (project["ws"],)).fetchall()
        assert judged and all(r["judge_family"] == "google" for r in judged), "scored with the calibrated version"
        with pytest.raises(psycopg.Error):
            c.execute("UPDATE catalog.zen_gradings SET case_id='x' WHERE workspace_id=%s", (project["ws"],))


def _arrive(project, pid, document, take=True):
    """An export arrives (record, snapshot, the project's pin), then the RL Admin presses Take, or (take=False) it
    is read on arrival as the arrival worker does (service.on_arrival)."""
    from anvil.rlgym.plugins.contract import jcs_sha256

    sha = jcs_sha256(document)
    with system_scope(project["ws"]) as c:
        c.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,config,state) VALUES (%s,%s,'Export project','fixture',1,%s,
               'fixture',1,'single_agent','{}','blocked') ON CONFLICT DO NOTHING""",
            (project["ws"], pid, "0" * 64))
        c.execute(
            """INSERT INTO projects.project_exports(workspace_id,project_id,export_id,export_sha256,new_count,
               superseding_count,unchanged_count,receipt,receipt_sha256) VALUES (%s,%s,%s,%s,1,0,0,'{}',%s)""",
            (project["ws"], pid, sha, sha, jcs_sha256({})))
        c.execute("INSERT INTO projects.v4_export_snapshots VALUES (%s,%s,%s,%s,'{}')",
                  (project["ws"], pid, sha, Jsonb(document)))
        c.execute("UPDATE projects.projects SET config=%s WHERE workspace_id=%s AND project_id=%s",
                  (Jsonb({"v4_arrival": {"export_sha256": sha}}), project["ws"], pid))
    if not take:
        with system_scope(project["ws"]) as c:
            return service.on_arrival(c, {"id": project["ws"]}, pid, document, sha)
    with system_scope(project["ws"]) as c:
        before = service.export_summary(c, project["ws"], pid)
    assert before["arrived"] == sha and before.get("taken") != sha, "an export naming no exporter is not read alone"
    return act({"ws": project["ws"], "pid": pid}, "take-export", {})


BRIEF = {"revision": 2, "content_sha256": "b" * 64, "confirmed": {"by": "Fixture PM"}, "content": {
    "steps": {"Collect": {"meaning": "Gather what the rules need.", "findingValues": ["Complete", "Incomplete"],
                          "values": [{"name": "Proof of address valid for", "value": "60", "unit": "days"}]},
              "Decide": {"meaning": "", "findingValues": ["Approve", "Refuse"], "values": []}},
    "routing": {"timeZone": "America/Chicago"}}}
ASKS = [{"schema_version": "adi.forge.coverage-situation.v1", "task_id": "t-1", "situation": 1, "cases": 2,
         "facts": [{"fact": "guardian_present", "value": True}]}]


def test_export_arrival_takes_library_brief_and_requests(project):
    """On the RL Admin's Take, the project takes its library, Setup brief and the SME's data requests from the arrived
    export: no upload, and all under the RL Admin's name."""
    other = {"id": project["ws"], "pid": "prj_zenexport"}
    unknown = {**library_v14(), "fact_catalog": "unknown.facts@1"}
    got = _arrive(project, other["pid"], {"rule_library": {"library": unknown}, "setup_brief": BRIEF, "tasks": []})
    assert got["library"] == "refused" and "unknown.facts@1" in got["message"], "a fact catalog the RL Gym lacks"
    with system_scope(project["ws"]) as c:
        c.execute("SELECT 1")  # the arrival itself stands; only grading's part waits
    seen = status({"ws": project["ws"], "pid": other["pid"]})
    assert seen["library"] is None and seen["export"]["result"]["library"] == "refused"

    # The catalog is the bank's: once given with any project's library (test_full_flow), the export's library reads.
    got = _arrive(project, other["pid"], {"rule_library": {"library": library_v14(), "sha256": "x"},
                                           "setup_brief": BRIEF, "data_requests": ASKS, "tasks": []})
    assert got["library"] == "read" and got["passed"] == got["tables"] == 5 and got["data_requests"] == 1
    mine = {"ws": project["ws"], "pid": other["pid"]}
    seen = status(mine)
    assert seen["library"]["added_by"] == "Scratch RL Admin" and seen["export"]["current"]
    assert seen["export"]["brief"]["time_zone"] == "America/Chicago"

    act(mine, "plan", {"plan": PLAN})
    seen = status(mine)
    assert seen["steps"][0]["brief"]["meaning"] == "Gather what the rules need."
    # Finding values come only from the brief: the upload's "Ask" is not in it, so it is left to choose.
    assert seen["steps"][1]["finding"]["rules"][0]["value"] is None
    assert any("Step 2" in p and "to be chosen" in p for p in seen["finding_problems"])
    request = seen["export_requests"][0]
    assert request["problems"] == [] and request["sent"] is False

    # A Setup value named from the brief is copied when the map is saved; the calendar takes the brief's time zone.
    fmap = copy.deepcopy(FACT_MAP)
    fmap["facts"]["proof_age_days"] = {"from": "setup", "named": "Proof of address valid for"}
    saved = act(mine, "fact-map", {"fact_map": fmap})
    assert set(saved["from_setup_brief"]) == {"proof_age_days", "calendar.time_zone"}
    with system_scope(project["ws"]) as c:
        stored = service._state(c, project["ws"], other["pid"])["fact_map"]["fact_map"]
    assert stored["facts"]["proof_age_days"]["value"] == 60 and stored["calendar"]["time_zone"] == "America/Chicago"
    with pytest.raises(GymError):
        act(mine, "fact-map", {"fact_map": {**fmap, "facts": {**fmap["facts"], "applicant_age": {
            "from": "setup", "named": "Not in the brief"}}}})

    # The RL Admin sends the SME's request on; Data Studio's request says it came from Authoring.
    sent = []
    act(mine, "send-data-request", {"situations": [{**request, "case_kind": "adult", "source": "authoring"}]},
        send_request=lambda ctx, pid, body: sent.append(body) or {"id": "inbox-a"}, case_kinds=["adult"])
    assert sent[0]["description"].startswith("From Authoring") and sent[0]["count"] == 2
    assert status(mine)["export_requests"][0]["sent"] is True

    # A newer export with a changed library: read again, the eval plan carried to it as the next version, unapproved.
    changed = library_v14()
    changed["rules"][0]["versions"][0]["text"] = "Fixture rule text, revised."
    plan_before = status(mine)["plan_version"]
    got = _arrive(project, other["pid"], {"rule_library": {"library": changed}, "setup_brief": BRIEF, "tasks": []})
    assert got["library"] == "read" and got["plan"]["carried"] and got["plan"]["version"] == plan_before + 1
    seen = status(mine)
    assert seen["plan_version"] == plan_before + 1 and seen["approvals"] == {}

    # The RL Admin can take the same export again: nothing new is read.
    again = act(mine, "take-export", {})
    assert again["library"] == "unchanged"


def test_finding_values_from_the_brief_and_send_back_to_setup(project):
    """Owner, 20 Dec: finding values are chosen only from the Setup brief; "Send back to Setup" is pushed to Authoring
    under the RL Admin's name and answered by the corrected export, which makes the next plan version."""
    from anvil.rlgym.zen_grading.service import pending_send_backs

    mine = {"ws": project["ws"], "pid": "prj_zenexport"}
    seen = status(mine)
    with pytest.raises(GymError) as refused:
        act(mine, "approve-plan", {"plan_id": seen["plan_id"]})
    assert "to be chosen" in refused.value.message
    with pytest.raises(GymError):  # nothing typed: only the brief's values
        act(mine, "finding", {"plan_id": seen["plan_id"], "step": "2", "values": ["Ask", "Refuse"], "otherwise": "Approve"})
    with pytest.raises(GymError) as unused:  # every value the brief lists must be assigned to a result
        act(mine, "finding", {"plan_id": seen["plan_id"], "step": "2", "values": ["Approve", "Approve"],
                              "otherwise": "Approve"})
    assert "Refuse" in unused.value.message
    with pytest.raises(GymError):  # an added row is a rule result, nothing else
        act(mine, "finding", {"plan_id": seen["plan_id"], "step": "2", "values": ["Refuse", "Refuse"],
                              "otherwise": "Approve", "added": [{"status": "anything", "value": "Refuse"}]})
    chosen = act(mine, "finding", {"plan_id": seen["plan_id"], "step": "2", "values": ["Refuse", "Refuse"],
                                   "otherwise": "Approve"})
    assigned = status(mine)["plan"]["steps"][1]["finding"]["assigned"]
    assert {a["value"] for a in assigned} == {"Refuse", "Approve"} and all(a["by"] == "Scratch RL Admin" and a["at"]
                                                                           for a in assigned)
    assert chosen["version"] == seen["plan_version"] + 1 and status(mine)["finding_problems"] == []
    act(mine, "approve-plan", {"plan_id": chosen["id"]})

    with pytest.raises(GymError):
        act(mine, "send-back", {"reason": "x", "items": [{"part": "meaning", "step_key": "9"}]})
    with pytest.raises(GymError):
        act(mine, "send-back", {"reason": " ", "items": [{"part": "meaning", "step_key": "1"}]})
    with pytest.raises(GymError):
        act(mine, "send-back", {"reason": "x", "items": [{"part": "everything", "step_key": "1"}]})
    sent = act(mine, "send-back", {"reason": "Step 2 needs an 'Ask' value.", "items": [
        {"part": "finding_values", "step_key": "2", "note": "Ask"}, {"part": "meaning", "step_key": "2"}]})
    with system_scope(project["ws"]) as c:
        row = c.execute("SELECT * FROM infra.outbox WHERE topic='forge.setup_send_back' AND key=%s",
                        (sent["send_back_id"],)).fetchone()
        pulled = pending_send_backs(c, project["ws"])
    body = row["payload"]["data"]
    assert row["destination"] == "forge" and body["schema_version"] == "adi.rlgym.setup-send-back.v1"
    # The shape agreed with Authoring (20 Dec), and nothing else.
    assert set(body) == {"schema_version", "send_back_id", "export_sha256", "workspace", "requested_by", "reason",
                         "items", "_sha256"}
    assert body["requested_by"] == {"name": "Scratch RL Admin", "role": "rl_admin"}
    assert body["items"][0] == {"step_key": "2", "step_name": "Decide", "part": "finding_values", "note": "Ask"}
    assert [b["send_back_id"] for b in pulled["items"]] == [sent["send_back_id"]], "the safety-net pull"
    line = status(mine)["send_backs"][0]
    assert line["state"] == "waiting" and line["delivery"] == "queued" and line["authoring_url"] is None

    # Authoring's reply on delivery is kept once; the RL Gym links to the send-back on Authoring's Setup screen.
    from anvil.rlgym.zen_grading.service import authoring_link, keep_send_back_reply

    with system_scope(project["ws"]) as c:
        keep_send_back_reply(c, project["ws"], sent["send_back_id"],
                             {"id": "a1", "project_id": "p1", "setup_url": "/projects/p1?tab=setup&send_back=a1"})
        keep_send_back_reply(c, project["ws"], sent["send_back_id"], {"setup_url": "/other"})  # first reply stays
    assert status(mine)["send_backs"][0]["authoring_url"].endswith("/projects/p1?tab=setup&send_back=a1")
    assert authoring_link({"setup_url": "https://elsewhere.example/x"}) is None
    assert authoring_link({"setup_url": "//elsewhere.example/x"}) is None

    # A later Setup revision that does not name it answers nothing.
    later = copy.deepcopy(BRIEF)
    later["revision"] = 3
    assert "answered" not in _arrive(project, mine["pid"], {"setup_brief": later, "tasks": [], "x": 0})
    assert status(mine)["send_backs"][0]["state"] == "waiting"

    # The PM corrects Setup; the export whose brief addresses it answers it and the plan moves to its next version.
    before = status(mine)["plan_version"]
    corrected = copy.deepcopy(BRIEF)
    corrected["revision"] = 4
    corrected["addresses_send_backs"] = [sent["send_back_id"]]
    corrected["content"]["steps"]["Decide"]["findingValues"] = ["Approve", "Refuse", "Ask"]
    got = _arrive(project, mine["pid"], {"setup_brief": corrected, "tasks": [], "x": 1})
    assert got["answered"] == [sent["send_back_id"]] and got["plan_to_brief"]["version"] == before + 1
    seen = status(mine)
    assert seen["send_backs"][0]["state"] == "answered" and seen["approvals"] == {}
    # The corrected brief adds "Ask" to step 2: it has no result yet, so approval waits until it is assigned.
    assert any("Ask has no result assigned" in p for p in seen["finding_problems"])
    added = act(mine, "finding", {"plan_id": seen["plan_id"], "step": "2", "values": ["Refuse", "Refuse"],
                                  "otherwise": "Approve",
                                  "added": [{"status": "missing_information", "scope": "case", "value": "Ask"}]})
    seen = status(mine)
    assert seen["finding_problems"] == [] and seen["plan_version"] == added["version"]
    assert seen["plan"]["steps"][1]["finding"]["rules"][-1] == {
        "when": [{"status": "missing_information", "scope": "case"}], "value": "Ask"}
    # The same revision arriving again answers nothing new.
    again = _arrive(project, mine["pid"], {"setup_brief": corrected, "tasks": [], "x": 2})
    assert "answered" not in again


# --- review fixes 2, 3, 9 and the run's official result -----------------------------------------------------------

def _calibrate(project):
    """The judged part's judge version for step "Decide", approved after the SME's calibration (fixture: the
    calibration itself is the judge module's own, tested there)."""
    from anvil.rlgym.judge import calibration_set as sets

    with system_scope(project["ws"]) as c:
        state = service._state(c, project["ws"], project["pid"])
        rules = {r.key: r for r in service._intake(state["library"]).rules}
        points = service.judged_points(state["plan"]["plan"], rules)["2"]
        document = sets.judge_document(project["pid"], "Decide", [{"id": p["id"], "text": p["text"]} for p in points],
                                       {"anthropic": {"provider": "mock", "model": "m-a", "route": "mock"},
                                        "google": {"provider": "mock", "model": "m-g", "route": "mock"}})
        version = sets.ensure_version(c, project["ws"], document, "Scratch RL Admin")
        c.execute("""INSERT INTO catalog.judge_approvals (judge_version_id,workspace_id,actor_id,actor_name,receipt)
                     VALUES (%s,%s,'x','Scratch RL Admin','{}') ON CONFLICT DO NOTHING""", (version["id"], project["ws"]))
        return version

RECORDS = {"1": {"finding": "Incomplete", "rules": {"R-ID-NUMBER": "missing_information", "R-PROOF-AGE": "satisfied"},
                 "asked_for": ["R-ID-NUMBER"]},
           "2": {"finding": "Ask", "flagged": True, "asked_for": ["id_number"],
                 "rationale": marker("whether the reason fits") + " the ID number is missing."}}


def _run_fixture(project, monkeypatch):
    with system_scope(project["ws"]) as c:
        state = service._state(c, project["ws"], project["pid"])
    pin = {"plan_id": str(state["plan"]["id"]), "fact_map_id": str(state["fact_map"]["id"])}
    monkeypatch.setattr(service, "library_pin", lambda c, ws, suite: pin)
    run = {"suite_version_id": str(uuid4()), "project_id": project["pid"],
           "pins": {"cases": [], "bank": {"release_id": "r"}}}
    return pin, run


def _run_result(project, run, episode, base, records=RECORDS, family="anthropic", clients=None, version=1):
    from anvil.rlgym.suite_runs import service as suite_runs

    with system_scope(project["ws"]) as c:
        return service.run_result(Ctx(c, {"id": project["ws"]}, None), run, episode, {"outputs": records}, base, family,
                                  clients or suite_runs.judge_clients(), suite_runs.MOCK_JUDGES, version=version,
                                  load_case=lambda pinned: case(pinned["case_id"], tax_id=None))


def test_library_grading_is_the_runs_official_result(project, monkeypatch):
    """The run's result is the library grading: steps by name, outcome and process from the same step rows, efficiency
    beside them; the eval set's critical failures stand; it is kept once per episode and version (fix 9)."""
    _calibrate(project)
    pin, run = _run_fixture(project, monkeypatch)
    episode = {"id": uuid4(), "case_id": "r1", "case_kind": "adult"}
    base = {"outcome": {"critical_failures": [], "finished": True}, "checks": {"end_state": {"ok": True}},
            "judge_efficiency": {}}
    got = _run_result(project, run, episode, base)
    assert [r["step"] for r in got["rows"]] == ["Collect", "Decide"]
    assert all(r["evaluators"] == ["library_rules"] for r in got["rows"])
    assert got["outcome"]["passed"] is True and got["outcome"]["score"] == pytest.approx(
        sum(r["credit"] for r in got["rows"]) / sum(r["available"] for r in got["rows"])), "outcome and process tally"
    assert got["checks"]["library"]["plan_id"] == pin["plan_id"] and got["checks"]["end_state"] == {"ok": True}
    assert next(r for r in got["rows"] if r["step"] == "Decide")["scored_by"]["judge_family"] == "google"
    again = _run_result(project, run, episode, base)  # a second writer (the page, or a retry) finds the first row
    assert again["outcome"] == got["outcome"]
    with system_scope(project["ws"]) as c:
        n = c.execute("SELECT count(*) AS n FROM catalog.zen_gradings WHERE episode_ref=%s",
                      (str(episode["id"]),)).fetchone()["n"]
    assert n == 1
    critical = _run_result(project, run, {**episode, "id": uuid4()},
                           {**base, "outcome": {"critical_failures": [3], "finished": True}})
    assert critical["outcome"]["passed"] is False and critical["outcome"]["score"] == 0
    assert _run_result(project, run, episode, {**base, "error": {"cause": "x"}}) is None, "an errored case is kept as is"


def test_undecided_judge_leaves_the_step_pending_then_completes(project, monkeypatch):
    """Fix 2: while the judge has not answered (here: it fails), the step is pending the judge with its other parts
    scored; a later grading version completes it. A judge whose runs disagree also leaves it pending (the SME decides)."""
    from anvil.rlgym.judge.providers import MockJudge
    from anvil.rlgym.suite_runs import service as suite_runs

    class Down(MockJudge):
        def complete(self, system, user):
            raise RuntimeError("the judge is not reachable")

    _calibrate(project)
    _, run = _run_fixture(project, monkeypatch)
    episode = {"id": uuid4(), "case_id": "p1", "case_kind": "adult"}
    base = {"outcome": {"critical_failures": [], "finished": True}, "checks": {}}
    records = {**RECORDS, "2": {**RECORDS["2"], "rationale": RECORDS["2"]["rationale"] + " Second attempt."}}
    down = {family: Down(family) for family in suite_runs.MOCK_JUDGES}
    pending = _run_result(project, run, episode, base, records=records, clients=down)
    assert pending["outcome"]["pending_judge"] == ["2"]
    assert pending["checks"]["library"]["pending_judge"] == ["2"]
    done = _run_result(project, run, episode, base, records=records, version=2)
    assert "pending_judge" not in done["outcome"] and done["outcome"]["passed"] is True
    with system_scope(project["ws"]) as c:
        versions = [r["grading_version"] for r in c.execute(
            "SELECT grading_version FROM catalog.zen_gradings WHERE episode_ref=%s ORDER BY grading_version",
            (str(episode["id"]),)).fetchall()]
    assert versions == [1, 2]
    unstable = {family: MockJudge(family, unstable=True) for family in suite_runs.MOCK_JUDGES}
    other = {**RECORDS, "2": {**RECORDS["2"], "rationale": RECORDS["2"]["rationale"] + " Third."}}
    disagree = _run_result(project, run, {**episode, "id": uuid4()}, base, records=other, clients=unstable)
    assert disagree["outcome"]["pending_judge"] == ["2"], "the judge's runs disagree: pending, the SME decides"


def test_constant_answer_limit_comes_from_the_scoring_profile(project):
    """Fix 3: the limit is the suite's scoring profile's (50%), never typed per run of the checks."""
    from anvil.rlgym.suite_runs import profile

    assert profile.DEFAULT["constant_answer_limit"] == 0.5
    assert service.constant_answer_limit() == ({"id": "default", "version": 1}, 0.5)
    with pytest.raises(GymError) as refused:
        act(project, "checks", {"dataset_version_id": project["dataset"], "constant_answer_limit": 0.9},
            load_cases=lambda *a: [])
    assert "scoring profile" in refused.value.message
    assert status(project)["constant_answer_limit"] == 0.5


def test_a_case_waiting_for_the_judge_is_pending_not_passed(project, monkeypatch):
    """Re-check A: a judged part the judge has not answered makes the case pending: not passed, not counted, and the
    step row says so. A judge answering "not met" fails the step (it is not pending)."""
    from anvil.rlgym.judge.providers import MockJudge
    from anvil.rlgym.suite_runs import service as suite_runs

    class Down(MockJudge):
        def complete(self, system, user):
            raise RuntimeError("the judge is not reachable")

    _calibrate(project)
    _, run = _run_fixture(project, monkeypatch)
    base = {"outcome": {"critical_failures": [], "finished": True}, "checks": {}}
    fresh = {**RECORDS, "2": {**RECORDS["2"], "rationale": RECORDS["2"]["rationale"] + " Not judged before."}}
    got = _run_result(project, run, {"id": uuid4(), "case_id": "w1", "case_kind": "adult"}, base, records=fresh,
                      clients={f: Down(f) for f in suite_runs.MOCK_JUDGES})
    assert got["outcome"]["passed"] is False and got["outcome"]["counted"] is False and got["outcome"]["score"] is None
    assert [r["pending_judge"] for r in got["rows"]] == [False, True]
    unmet = {**RECORDS, "2": {**RECORDS["2"], "rationale": "No reason given."}}
    failed = _run_result(project, run, {"id": uuid4(), "case_id": "w2", "case_kind": "adult"}, base, records=unmet)
    assert failed["outcome"]["counted"] is True and failed["outcome"]["passed"] is False
    assert failed["outcome"]["score"] < 1 and not any(r["pending_judge"] for r in failed["rows"])


def _real_run(project):
    """A run and one played episode of it, as the run worker stores them (scratch rows)."""
    with system_scope(project["ws"]) as c:
        c.execute("""INSERT INTO suites.suites (workspace_id,project_id,suite_id,name,created_by)
                     VALUES (%s,%s,'benchmark','Benchmark','x') ON CONFLICT DO NOTHING""", (project["ws"], project["pid"]))
        suite = c.execute(
            """INSERT INTO suites.suite_versions (id,workspace_id,project_id,suite_id,version,name,state,suite_sha256,
                 planned_on_env_version,created_by) VALUES (%s,%s,%s,'benchmark',
                 (SELECT coalesce(max(version),0)+1 FROM suites.suite_versions WHERE workspace_id=%s),'v','saved',%s,
                 'env','x') RETURNING id""",
            (uuid4(), project["ws"], project["pid"], project["ws"], "0" * 64)).fetchone()["id"]
        number = c.execute("SELECT coalesce(max(number),0)+1 AS n FROM results.v4_runs WHERE workspace_id=%s",
                           (project["ws"],)).fetchone()["n"]
        run = c.execute(
            """INSERT INTO results.v4_runs (workspace_id,project_id,suite_version_id,number,pins,pins_sha256,agent,judge,
                 attempts,state,started_by,started_by_name) VALUES (%s,%s,%s,%s,%s,%s,%s,'{}',1,'graded','x','X')
               RETURNING *""",
            (project["ws"], project["pid"], suite, number,
             Jsonb({"cases": [], "bank": {"release_id": "r"}, "scoring_profile": {"id": "default", "version": 1},
                    "_template": {"steps": []}}), "0" * 64, Jsonb({"config": {"family": "anthropic"}}))).fetchone()
        episode = c.execute(
            """INSERT INTO results.v4_episodes (run_id,workspace_id,case_id,case_kind,attempt,state,observation)
               VALUES (%s,%s,'s1','adult',1,'played',%s) RETURNING *""",
            (run["id"], project["ws"], Jsonb({"outputs": RECORDS}))).fetchone()
    return run, episode


AUTHORING = Actor("adi-forge", "service", "adi-forge")


def _pending_case(project, monkeypatch, clients, note):
    """A played episode whose judged point the judge could not decide (graded and stored as the run worker does)."""
    from anvil.rlgym.suite_runs import service as suite_runs

    _calibrate(project)
    _run_fixture(project, monkeypatch)
    run, episode = _real_run(project)
    records = {**RECORDS, "2": {**RECORDS["2"], "rationale": RECORDS["2"]["rationale"] + " " + note}}
    with system_scope(project["ws"]) as c:
        c.execute("UPDATE results.v4_episodes SET observation=%s WHERE id=%s", (Jsonb({"outputs": records}),
                                                                               episode["id"]))
        episode = c.execute("SELECT * FROM results.v4_episodes WHERE id=%s", (episode["id"],)).fetchone()
        monkeypatch.setattr(service, "_bank_case", lambda release, pinned: case(pinned["case_id"], tax_id=None))
        base = {"outcome": {"critical_failures": [], "finished": True, "counted": True}, "checks": {}}
        first = suite_runs._library_result(c, project["ws"], run, episode, episode["observation"], base, "anthropic",
                                           clients, 1)
        suite_runs._store(c, project["ws"], run, episode, 1, first, {}, "x")
    return run, episode, first


def test_judge_disagreements_go_to_the_sme_through_the_review_batch(project, monkeypatch):
    """Coordinator, 20 Dec: an undecided judged point becomes an item (kind judged_point) of an SME review batch, sent
    the existing way; the SME decides met or not_met in Authoring; the decision comes back on the batch's decisions
    route, and the case is completed as the next grading version (no re-score). No direct settle exists."""
    from anvil.rlgym.judge.providers import MockJudge
    from anvil.rlgym.results import sme
    from anvil.rlgym.suite_runs import service as suite_runs

    unstable = {f: MockJudge(f, unstable=True) for f in suite_runs.MOCK_JUDGES}
    run, episode, first = _pending_case(project, monkeypatch, unstable, "Batch case.")
    with system_scope(project["ws"]) as c:
        row = c.execute("SELECT * FROM results.v4_step_results WHERE episode_id=%s AND step='Decide'",
                        (episode["id"],)).fetchone()
        kept = c.execute("SELECT result FROM catalog.zen_gradings WHERE episode_ref=%s",
                         (str(episode["id"]),)).fetchone()["result"]
    assert first["outcome"]["pending_judge"] == ["2"] and row["pending_judge"] is True, "stored on the step row"
    assert kept["score"] is None and kept["outcome"]["passed"] is False, "no score while waiting"

    with pytest.raises(GymError) as viewer:
        with system_scope(project["ws"]) as c:
            service.send_judged_to_sme(Ctx(c, {"id": project["ws"]}, Actor("v", "person", "Viewer", "viewer")),
                                       run["id"])
    assert viewer.value.code == "FORBIDDEN"
    with system_scope(project["ws"]) as c:
        made = service.send_judged_to_sme(Ctx(c, {"id": project["ws"]}, ADMIN), run["id"])
        batch_id = made["batch_id"]
        pushed = c.execute("SELECT payload FROM infra.outbox WHERE topic='forge.run_review' AND key=%s",
                           (batch_id,)).fetchone()["payload"]["data"]
        assert service.judged_points_waiting(c, project["ws"], run) == [], "a point is sent once"
    item_id = f"{episode['id']}:2:R-FLAG@1"
    assert made["items"] == 1 and pushed["schema"] == "rlgym.sme-review-package.v1"
    assert pushed["_path"].endswith("/run-reviews") and pushed["tasks"][0]["task_id"] == "task-1"
    sent_item = pushed["tasks"][0]["episodes"][0]
    assert sent_item["item_id"] == item_id and sent_item["kind"] == "judged_point"
    assert sent_item["judged_point"] == {"step_key": "2", "step_name": "Decide", "rule_id": "R-FLAG", "version": 1,
                                         "point": "whether the reason fits",
                                         "agent_text": RECORDS["2"]["rationale"] + " Batch case."}
    assert "expected" not in json.dumps(pushed), "no answer is sent"

    decision = {"item_id": item_id, "decision": "met", "verdict": "met", "criterion_id": "R-FLAG@1",
                "rationale": "The reason fits.", "decided_by": "Scratch SME Reviewer"}
    body = {"schema": "rlgym.sme-decisions.v1", "decisions": [decision]}
    with pytest.raises(GymError):  # not sent yet
        with system_scope(project["ws"]) as c:
            sme.receive_decisions(c, project["ws"], AUTHORING, batch_id, body)
    with system_scope(project["ws"]) as c:
        sme.sent(c, project["ws"], batch_id, {"forge_batch_ref": "fb-1"})
    for bad in ({**decision, "decision": "agent_failure", "verdict": None}, {**decision, "criterion_id": "R-X@1"},
                {**decision, "verdict": "not_met"}, {**decision, "rationale": " "}):
        with pytest.raises(GymError):
            with system_scope(project["ws"]) as c:
                sme.receive_decisions(c, project["ws"], AUTHORING, batch_id, {**body, "decisions": [bad]})
    with system_scope(project["ws"]) as c:
        got = sme.receive_decisions(c, project["ws"], AUTHORING, batch_id, body)
        latest = suite_runs.latest_gradings(c, run["id"])[0]
        who = c.execute("SELECT actor_id, actor_name, met FROM catalog.zen_judge_settlements WHERE episode_id=%s",
                        (episode["id"],)).fetchone()
        state = c.execute("SELECT state FROM results.sme_review_batches WHERE id=%s", (batch_id,)).fetchone()["state"]
    assert got == {"batch_id": batch_id, "state": "decided", "cases_completed": 1}
    assert latest["grading_version"] == 2 and latest["outcome"]["counted"] is True and latest["outcome"]["passed"]
    assert who["met"] is True and who["actor_name"] == "Scratch SME Reviewer (SME reviewer, in Authoring)"
    assert state == "decided"
    with pytest.raises(GymError):  # each decision is final
        with system_scope(project["ws"]) as c:
            sme.receive_decisions(c, project["ws"], AUTHORING, batch_id,
                                  {**body, "decisions": [{**decision, "decision": "not_met", "verdict": "not_met"}]})


def test_only_points_the_judge_left_undecided_go_to_the_sme(project, monkeypatch):
    """A step waiting because the judge did not answer at all is the judge's to score: nothing goes to the SME."""
    from anvil.rlgym.judge.providers import MockJudge
    from anvil.rlgym.suite_runs import service as suite_runs

    class Down(MockJudge):
        def complete(self, system, user):
            raise RuntimeError("the judge is not reachable")

    run, _, first = _pending_case(project, monkeypatch, {f: Down(f) for f in suite_runs.MOCK_JUDGES}, "Down case.")
    assert first["outcome"]["pending_judge"] == ["2"]
    with system_scope(project["ws"]) as c:
        assert service.judged_points_waiting(c, project["ws"], run) == []
        with pytest.raises(GymError) as refused:
            service.send_judged_to_sme(Ctx(c, {"id": project["ws"]}, ADMIN), run["id"])
    assert "No judged point" in refused.value.message


def test_a_library_grading_error_fails_only_its_case(project, monkeypatch):
    """Re-check D: one case the library cannot grade is "could not grade" (not counted), with the reason; the run goes on."""
    from anvil.rlgym.suite_runs import service as suite_runs

    run, episode = _real_run(project)

    def broken(*a, **k):
        raise GymError("CONTENT_BLOCKED", "ZEN refused the tables")

    monkeypatch.setattr(service, "run_result", broken)
    with system_scope(project["ws"]) as c:
        got = suite_runs._library_result(c, project["ws"], run, episode, {}, {"outcome": {}}, "anthropic", {}, 1)
    assert got["error"]["cause"] == "harness_error" and "ZEN refused the tables" in got["error"]["message"]
    assert got["outcome"]["counted"] is False


def test_judged_parts_join_make_ready_as_judge_items(project):
    """Re-check B: the plan's judged rule parts become LLM-judge items with judge points, the shape the eval set's
    own calibration path (judge.readiness.prepare) takes: one rule-only judge document per step."""
    from anvil.rlgym.judge import readiness

    with system_scope(project["ws"]) as c:
        items = service.judged_items(c, project["ws"], project["pid"])
    assert [(i["step"], i["evaluator_id"], [p["id"] for p in i["judge_points"]]) for i in items] == [
        ("Decide", 13, ["R-FLAG@1"])]
    assert items[0]["judge_points"][0]["text"] == "whether the reason fits"
    document = readiness._document(project["pid"], {"name": "Decide", "rule_refs": []}, [], {}, items[0])
    assert document["rule_only"] is True and [p["id"] for p in document["points"]] == ["R-FLAG@1"]
    assert readiness.rule_refs(items[0]["judge_points"]) == {"R-FLAG@1"}


def test_the_export_is_read_on_arrival_under_the_exporter_with_its_catalog_map_and_sort(project, monkeypatch):
    """Owner, 20 Dec 2026: no Take button. On arrival the export's library, its fact catalog and fact map, the eval plan
    from the SME's step associations, the Setup brief and the data requests are read, under the person who pressed
    Export in Authoring. The sort is checked automatically; approving the eval plan stays the RL Admin's."""
    from anvil.rlgym.plugins.contract import jcs_sha256

    pid = "prj_zenarrival"
    catalog = copy.deepcopy(CATALOG)
    catalog["owner"] = {"kind": "project_scope", "id": "arrival"}  # not the catalog uploaded before
    fmap = copy.deepcopy(FACT_MAP)
    fmap["catalog"] = {"facts_sha256": jcs_sha256({f["id"]: f for f in catalog["facts"] if f["id"] in fmap["facts"]})}
    steps = [{"key": "1", "name": "Collect", "rules": [{"rule_id": "R-ID-NUMBER", "version": 1},
                                                        {"rule_id": "R-PROOF-AGE", "version": 1},
                                                        {"rule_id": "R-GUARDIAN", "version": 1}]},
             {"key": "2", "name": "Decide", "rules": [{"rule_id": "R-FLAG", "version": 1},
                                                       {"rule_id": "R-REFER", "version": 1}]}]
    document = {"rule_library": {"library": library_v14(), "sha256": "x",
                                 "catalog": {"name": "fixture.facts@1", "sha256": jcs_sha256(catalog), "document": catalog},
                                 "fact_map": {"sha256": jcs_sha256(fmap), "map": fmap}},
                "setup_brief": BRIEF, "data_requests": ASKS, "tasks": [{"task_id": "t-1", "steps": steps}],
                "exported_by": {"id": "authoring-user-7", "name": "Fixture PM"}}
    monkeypatch.setattr(service, "_outcome_step", lambda ctx, project: "Decide")
    got = _arrive(project, pid, document, take=False)
    assert got["library"] == "read" and got["catalog"] == {"from": "export", "sha256": jcs_sha256(catalog)}
    assert got["fact_map"]["saved"] and got["sort"]["made"] and got["sort"]["passed"]
    seen = status({"ws": project["ws"], "pid": pid})
    assert seen["export"]["by"] == "Fixture PM" and seen["library"]["added_by"] == "Fixture PM"
    assert [s["rules"] for s in seen["steps"]] == [["R-ID-NUMBER@1", "R-PROOF-AGE@1", "R-GUARDIAN@1"],
                                                   ["R-FLAG@1", "R-REFER@1"]]
    assert seen["sort_check"]["passed"] and seen["approvals"] == {}, "the eval plan still waits for the RL Admin"
    with system_scope(project["ws"]) as c:
        names = {w["name"] for w in service.blockers(c, project["ws"], pid, with_judge=False)}
        stored = service._state(c, project["ws"], pid)
    assert "Sort" not in names and "Eval plan" in names
    assert stored["fact_map"]["fact_map"]["facts"]["id_number"] == FACT_MAP["facts"]["id_number"]
    assert stored["fact_map"]["actor_name"] == "Fixture PM"

    # A catalog that does not match its hash is never used; nothing is read from that export.
    bad = copy.deepcopy(document)
    bad["rule_library"]["catalog"]["sha256"] = "0" * 64
    bad["setup_brief"] = {**BRIEF, "revision": 3}
    got = _arrive(project, pid, bad, take=False)
    assert got["library"] == "refused" and "does not match its SHA-256" in got["message"]

    # An export that names no exporter is not read on arrival: the RL Admin reads it.
    anonymous = {k: v for k, v in document.items() if k != "exported_by"}
    anonymous["setup_brief"] = {**BRIEF, "revision": 4}
    assert _arrive(project, pid, anonymous, take=False) is None
