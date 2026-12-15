"""M4 proof on a scratch database, for any template design file with a written step: Make ready's judge step makes the
judge version and both calibration sets from the step's cited Setup rule, and queues one labelling batch per set.

Run with M4_GYM_SCRATCH_ADMIN_URL (a throwaway Postgres), M4_DESIGN_FILE (a template v4 design file) and
M4_SETUP_RULE_TEXT (the text of the rule section a bank would confirm in Setup; scratch only). M4_PROOF_OUT, when set,
receives the batches exactly as they are sent to Authoring, so the Authoring scratch test can take them in. Mock writers
only. Nothing here names a template, project or person.
"""

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb

DESIGN = os.environ.get("M4_DESIGN_FILE")
RULE_TEXT = os.environ.get("M4_SETUP_RULE_TEXT")
pytestmark = pytest.mark.skipif(
    not (os.environ.get("M4_GYM_SCRATCH_ADMIN_URL") and DESIGN and RULE_TEXT),
    reason="Set M4_GYM_SCRATCH_ADMIN_URL, M4_DESIGN_FILE and M4_SETUP_RULE_TEXT",
)

from test_req_m4_llm_judge_store import JUDGES, WRITERS, scratch  # noqa: E402,F401

from anvil.rlgym.common import system_scope  # noqa: E402
from anvil.rlgym.judge import calibration_set as sets  # noqa: E402
from anvil.rlgym.judge import readiness  # noqa: E402
from anvil.rlgym.judge.families import ANTHROPIC, GOOGLE  # noqa: E402
from anvil.rlgym.plugins.contract import jcs_sha256  # noqa: E402

# Scratch cases with facts and a right answer; in the build they come from the environment's Synthetic Bank cases.
CASES = [{"case_id": f"scratch-{n}", "facts": {"amount": 2500 * n, "booked_days_apart": n}, "right_answer": "file"}
         for n in range(1, 9)]


def test_req_m4_a_design_files_written_step_gets_its_sets_and_labelling_batches(scratch):  # noqa: F811
    design = json.loads(Path(DESIGN).read_text())
    written = [s for s in design["steps"] if s.get("result_kind") == "write_up"]
    assert written, "the design file has no written step"
    step = written[0]
    needs = design["setup_needs"]
    rule_need = next(n for n in needs if n.get("kind") == "rule" and n.get("rule_ref") in step["rule_refs"])
    entries = {rule_need["id"]: {"declaration": jcs_sha256(rule_need), "value": {
        "section_or_clause": "1", "document": {"name": "Scratch bank policy", "sections": [{"number": "1", "text": RULE_TEXT}]}}}}

    ws, pid = uuid4(), "prj_m4proof"
    authoring_project, task_ids = str(uuid4()), sorted(str(uuid4()) for _ in range(3))
    with system_scope() as c:
        c.execute("INSERT INTO admin.workspaces (id,slug,name,tier) VALUES (%s,%s,'M4 proof','dev')", (ws, "m4p-" + uuid4().hex[:8]))
        c.execute(
            """INSERT INTO projects.projects(workspace_id,project_id,name,template_id,template_version,spec_sha256,
               forge_template_id,forge_version,mode,config,state) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'single_agent',%s,'blocked')""",
            (ws, pid, design["template"]["title"], design["template"]["key"], design["template"]["version"], "0" * 64,
             design["template"]["key"], design["template"]["version"], Jsonb({"v4_arrival": {"export_sha256": "e" * 64}})),
        )
        c.execute(
            """INSERT INTO projects.project_exports(workspace_id,project_id,export_id,export_sha256,new_count,
               superseding_count,unchanged_count,receipt,receipt_sha256) VALUES (%s,%s,%s,%s,0,0,0,'{}',%s)""",
            (ws, pid, "e" * 64, "e" * 64, jcs_sha256({})),
        )
        c.execute("INSERT INTO projects.v4_export_snapshots VALUES (%s,%s,%s,%s,%s)",
                  (ws, pid, "e" * 64, Jsonb({"project_id": authoring_project, "tasks": [{"task_id": t} for t in task_ids]}), Jsonb({})))

    job = {"workspace_id": ws, "project_id": pid, "export_id": "e" * 64, "actor_name": "Scratch RL Admin"}
    work = [{"evaluator_id": 13, "step": step["name"], "field": "result_kind", "status": "Blocked", "gap": ""}]
    from unittest.mock import patch

    with patch.object(readiness, "configured_judges", return_value=JUDGES):
        readiness.prepare(job, work, {"template": {"steps": design["steps"], "setup_needs": needs}}, entries,
                          cases=CASES, make_writers=WRITERS)
    item = work[0]
    assert item["status"] == "Needs work" and item["judge_version"] == 1, item

    with system_scope(ws) as c:
        version = c.execute("SELECT * FROM catalog.judge_versions WHERE id=%s", (item["judge_version_id"],)).fetchone()
        set_rows = {f: sets.latest_set(c, ws, version["id"], f) for f in (ANTHROPIC, GOOGLE)}
        batches = c.execute("SELECT * FROM catalog.judge_batches WHERE workspace_id=%s ORDER BY created_at", (ws,)).fetchall()
    assert version["document"]["step"] == step["name"]
    assert [p["text"] for p in version["document"]["points"]] and all(p["source"]["setup_field"] == rule_need["id"] for p in version["document"]["points"])
    for family, row in set_rows.items():
        doc = row["document"]
        assert doc["writer"]["family"] != family
        assert 30 <= len(doc["items"]) <= 50
        assert sum(1 for i in doc["items"] if i["split"] == "tuning") < sum(1 for i in doc["items"] if i["split"] == "exam")
    assert len(batches) == 2 and all(b["kind"] == "label" and b["state"] == "pending" for b in batches)
    for b in batches:
        assert b["request"]["project_id"] == authoring_project and b["request"]["task_ids"] == task_ids
        assert "designed" not in json.dumps(b["request"]) and "split" not in json.dumps(b["request"])

    out = os.environ.get("M4_PROOF_OUT")
    if out:
        Path(out).write_text(json.dumps({
            "step": step["name"], "points": version["document"]["points"],
            "sets": {f: {"version": r["set_version"], "items": len(r["document"]["items"]), "writer": r["document"]["writer"],
                         "tuning": sum(1 for i in r["document"]["items"] if i["split"] == "tuning")} for f, r in set_rows.items()},
            "batches": [{"id": str(b["id"]), "request": b["request"], "content_sha256": jcs_sha256(b["request"])} for b in batches],
        }, indent=1, default=str))
