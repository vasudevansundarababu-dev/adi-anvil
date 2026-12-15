"""The judge's part of eval "Make ready", and what the LLM judges page shows.

At Make ready, each wording item of the eval set gets a judge version (points from the project's confirmed Setup rule),
a calibration set per judge family written by the other family, and a labelling batch for the SME who authored the
project's tasks, pushed to Authoring. The item stays "Needs work" until both judges are calibrated and approved.
"""

import logging

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, require, system_scope
from anvil.rlgym.judge import calibration as cal
from anvil.rlgym.judge import calibration_set as sets
from anvil.rlgym.judge.families import JUDGE_FAMILIES, LABEL
from anvil.rlgym.judge.providers import configured_judges, writer_for

log = logging.getLogger(__name__)
WORDING = 13
CASES_FOR_WRITING = 8


def bank_cases(c, workspace_id, project_id, limit=CASES_FOR_WRITING):
    """Synthetic Bank cases with their facts and right answers, from the environment the project was made ready on.
    The right answers go to the writer only; the judge never sees them."""
    env = c.execute(
        """SELECT version_id, registry FROM catalog.environment_readiness_jobs WHERE workspace_id=%s AND project_id=%s
           AND state='succeeded' ORDER BY created_at DESC LIMIT 1""",
        (workspace_id, project_id),
    ).fetchone()
    require(env, "CONFLICT", "Make the environment ready first: the calibration set is written from its cases.")
    rows = integrations.registry_get(f"/versions/{env['version_id']}/cases", base=env["registry"]).get("cases") or []
    cases = []
    for row in rows[:limit]:
        case_id = row.get("case_id") or row.get("id")
        truth = integrations.studio_case_truth(env["version_id"], case_id)
        cases.append({"case_id": case_id, "facts": truth.get("facts") or truth.get("records") or {},
                      "right_answer": truth.get("expected") or truth.get("answer") or truth.get("expected_outcome")})
    require(cases, "CONFLICT", "No Synthetic Bank cases were found to write the calibration set from.")
    return cases


def writers(export_sha256=None, workspace=None):
    return {family: writer_for(family, export_sha256, workspace) for family in JUDGE_FAMILIES}


def _export(c, workspace_id, project_id, export_id):
    row = c.execute(
        """SELECT document FROM projects.v4_export_snapshots WHERE workspace_id=%s AND project_id=%s AND export_id=%s""",
        (workspace_id, project_id, export_id),
    ).fetchone()
    require(row, "NOT_FOUND", "The approved export is missing")
    document = row["document"]
    return document.get("project_id"), [t["task_id"] for t in document.get("tasks") or []]


def status_of(c, workspace_id, version):
    """One line for the readiness work list."""
    approved = c.execute("SELECT 1 FROM catalog.judge_approvals WHERE judge_version_id=%s", (version["id"],)).fetchone()
    if approved:
        return "Ready", None
    state = cal.calibration_state(c, workspace_id, version)
    waiting = []
    for family, s in state.items():
        if not s["set"]:
            waiting.append(f"no calibration set for the {LABEL[family]} judge")
        elif not s["passed"]:
            truth = cal.truths(c, workspace_id, s["set"])
            done = sum(1 for v in truth.values() if v is not None)
            waiting.append(
                f"{LABEL[family]} judge: {done} of {len(truth)} labelled" if done < len(truth)
                else f"{LABEL[family]} judge: labels done, calibration not passed yet"
            )
    return "Needs work", "; ".join(waiting) + ". Then the RL Admin approves the judge." if waiting else (
        "Calibrated. Waiting for the RL Admin's approval.")


def prepare(job, work, compiled, entries, *, cases=None, make_writers=writers, check_only=False):
    """Called from eval Make ready with the receipt's work list. Updates each wording item in place."""
    items = [i for i in work if i.get("evaluator_id") == WORDING]
    if not items:
        return
    steps = {s["name"]: s for s in compiled["template"]["steps"]}
    needs = compiled["template"].get("setup_needs") or []
    with system_scope(job["workspace_id"]) as c:
        project, tasks = _export(c, job["workspace_id"], job["project_id"], job["export_id"])
        for item in items:
            try:
                step = steps.get(item.get("step"))
                require(step, "CONFLICT", "The step is not in the verified procedure")
                points = sets.points_from_setup(step, needs, entries)
                document = sets.judge_document(job["project_id"], step["name"], points, configured_judges())
                if check_only:
                    from anvil.rlgym.plugins.contract import jcs_sha256

                    version = c.execute(
                        """SELECT * FROM catalog.judge_versions WHERE workspace_id=%s
                           AND project_id=%s AND step=%s AND sha256=%s""",
                        (job["workspace_id"], job["project_id"], step["name"], jcs_sha256(document)),
                    ).fetchone()
                    require(version, "CONFLICT", "Prepare evaluator setup before checking a dataset")
                    status, gap = status_of(c, job["workspace_id"], version)
                    item.update(status=status, gap=gap, judge_version_id=str(version["id"]),
                                judge_version=version["version"])
                    continue
                version = sets.ensure_version(c, job["workspace_id"], document, job["actor_name"])
                if not all(sets.latest_set(c, job["workspace_id"], version["id"], f) for f in JUDGE_FAMILIES):
                    source = cases if cases is not None else bank_cases(c, job["workspace_id"], job["project_id"])
                    slug = c.execute("SELECT slug FROM admin.workspaces WHERE id=%s", (job["workspace_id"],)).fetchone()
                    made = make_writers(job["export_id"], slug["slug"] if slug else None)
                    for set_row in sets.make_sets(c, job["workspace_id"], version, source, made):
                        sets.queue_labelling(c, job["workspace_id"], version, set_row, project, tasks)
                status, gap = status_of(c, job["workspace_id"], version)
                item.update(status=status, gap=gap, judge_version_id=str(version["id"]), judge_version=version["version"])
            except GymError as error:
                item.update(status="Blocked", gap=error.message)


def judges_view(ctx):
    """The LLM judges page: one row per judge version, newest first, with its calibration and approval state."""
    rows = ctx.c.execute(
        """SELECT v.*, p.name AS project_name, a.actor_name AS approved_by, a.created_at AS approved_at
           FROM catalog.judge_versions v JOIN projects.projects p ON p.workspace_id=v.workspace_id AND p.project_id=v.project_id
           LEFT JOIN catalog.judge_approvals a ON a.judge_version_id=v.id
           WHERE v.workspace_id=%s ORDER BY v.created_at DESC""",
        (ctx.ws,),
    ).fetchall()
    return {"judges": configured_judges(), "items": [_summary(ctx.c, ctx.ws, v) for v in rows]}


def _summary(c, ws, v):
    state = cal.calibration_state(c, ws, v)
    status, gap = status_of(c, ws, v)
    return {
        "id": str(v["id"]), "name": v["document"]["name"], "project_id": v["project_id"], "project_name": v["project_name"],
        "step": v["step"], "version": v["version"], "status": status, "gap": gap,
        "approved_by": v["approved_by"], "approved_at": v["approved_at"],
        "calibration": {
            f: ({p: r["rate"] for p, r in s["calibration"]["receipt"]["points"].items()} if s["calibration"] else None)
            for f, s in state.items()
        },
    }


def judge_view(ctx, version_id):
    """One judge version in full: card, setup (pinned prompt and models), sets, batches, calibrations, approval."""
    v = ctx.c.execute(
        """SELECT v.*, p.name AS project_name, a.actor_name AS approved_by, a.created_at AS approved_at
           FROM catalog.judge_versions v JOIN projects.projects p ON p.workspace_id=v.workspace_id AND p.project_id=v.project_id
           LEFT JOIN catalog.judge_approvals a ON a.judge_version_id=v.id WHERE v.workspace_id=%s AND v.id=%s""",
        (ctx.ws, version_id),
    ).fetchone()
    require(v, "NOT_FOUND", "Judge version not found")
    state = cal.calibration_state(ctx.c, ctx.ws, v)
    sets_out = {}
    for family, s in state.items():
        if not s["set"]:
            sets_out[family] = None
            continue
        truth = cal.truths(ctx.c, ctx.ws, s["set"])
        doc = s["set"]["document"]
        batches = ctx.c.execute(
            """SELECT id, kind, state, attempts, last_error, delivery, created_at, jsonb_array_length(request->'items') AS items
               FROM catalog.judge_batches WHERE workspace_id=%s AND set_id=%s ORDER BY created_at""",
            (ctx.ws, s["set"]["id"]),
        ).fetchall()
        sets_out[family] = {
            "id": str(s["set"]["id"]), "version": s["set"]["set_version"], "writer": doc["writer"],
            "items": len(doc["items"]), "labelled": sum(1 for t in truth.values() if t is not None),
            "tuning": sum(1 for i in doc["items"] if i["split"] == "tuning"),
            "exam": sum(1 for i in doc["items"] if i["split"] == "exam"),
            "differ": len(cal.cross_checks_needed(ctx.c, ctx.ws, s["set"])),
            "batches": batches,
        }
    status, gap = status_of(ctx.c, ctx.ws, v)
    return {
        "id": str(v["id"]), "version": v["version"], "sha256": v["sha256"], "project_id": v["project_id"],
        "project_name": v["project_name"], "document": v["document"], "status": status, "gap": gap,
        "approved_by": v["approved_by"], "approved_at": v["approved_at"],
        "sets": sets_out,
        "calibrations": {f: (s["calibration"]["receipt"] if s["calibration"] else None) for f, s in state.items()},
    }
