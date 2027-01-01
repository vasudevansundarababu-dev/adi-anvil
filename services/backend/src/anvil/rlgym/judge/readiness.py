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
from anvil.rlgym.judge import link, writer_contract
from anvil.rlgym.judge.families import JUDGE_FAMILIES, LABEL
from anvil.rlgym.judge.providers import configured_judges, writer_for
from anvil.rlgym.plugins.contract import jcs_sha256

log = logging.getLogger(__name__)
WORDING = 13
CASES_FOR_WRITING = 8


def bank_cases(c, workspace_id, project_id, dataset_version_id=None, limit=CASES_FOR_WRITING):
    """Synthetic Bank cases with their facts and right answers. The right answers go to the writer only; the judge
    never sees them.

    With the dataset version the evals are being made ready with (D-105), the cases are that dataset's own: facts from
    the Synthetic Bank snapshot it pins, right answers from the newest case proof of that same dataset. A V4
    environment carries no cases (principle 7). The legacy environment registry is used only for legacy versions."""
    if dataset_version_id:
        return _dataset_cases(c, workspace_id, project_id, dataset_version_id, limit)
    env = c.execute(
        """SELECT version_id, registry, release_id FROM catalog.environment_readiness_jobs WHERE workspace_id=%s AND project_id=%s
           AND state='succeeded' ORDER BY created_at DESC LIMIT 1""",
        (workspace_id, project_id),
    ).fetchone()
    require(env, "CONFLICT", "Make the environment ready first: the calibration set is written from its cases.")
    require(not env["release_id"], "CONFLICT", "No usable data set for judge calibration. Make a project data set ready.")
    rows = integrations.registry_get(f"/versions/{env['version_id']}/cases", base=env["registry"]).get("cases") or []
    cases = []
    for row in rows[:limit]:
        case_id = row.get("case_id") or row.get("id")
        truth = integrations.studio_case_truth(env["version_id"], case_id)
        cases.append({"case_id": case_id, "facts": truth.get("facts") or truth.get("records") or {},
                      "right_answer": truth.get("expected") or truth.get("answer") or truth.get("expected_outcome")})
    require(cases, "CONFLICT", "No Synthetic Bank cases were found to write the calibration set from.")
    return cases


def proven_answers(c, workspace_id, project_id, data):
    """case id -> right answer, from the newest verified case proof of this exact dataset (its content hash and bank
    revision). Only proven cases with a ready right answer count."""
    rows = c.execute(
        """SELECT r.receipt, r.sha256 FROM catalog.eval_readiness_receipts r
           JOIN catalog.eval_readiness_jobs j ON j.id=r.job_id AND j.workspace_id=r.workspace_id
           WHERE j.workspace_id=%s AND j.project_id=%s AND j.dataset_version_id=%s
           ORDER BY j.created_at DESC, j.id DESC""",
        (workspace_id, project_id, data["id"]),
    ).fetchall()
    for row in rows:
        body = row["receipt"]
        proof = body.get("dataset_readiness") or body.get("case_checks")
        if (not proof or jcs_sha256(body) != row["sha256"] or jcs_sha256(proof["receipt"]) != proof["sha256"]
                or proof["receipt"].get("dataset_sha256") != data["sha256"]
                or proof["receipt"].get("bank_revision") != data["document"]["bank"]["revision"]):
            continue
        return {
            case["case_id"]: case.get("reference") or case["right_answer"]
            for case in proof["receipt"]["cases"]
            if case.get("proof_sha256") and (case.get("right_answer") or {}).get("ready")
        }
    return {}


def _dataset_cases(c, workspace_id, project_id, dataset_version_id, limit):
    from anvil.rlgym.catalog import datasets
    from anvil.rlgym.zen_grading.phase_f import calibration_cases

    data = c.execute(
        """SELECT id, document, sha256 FROM catalog.dataset_versions WHERE workspace_id=%s AND project_id=%s AND id=%s""",
        (workspace_id, project_id, dataset_version_id),
    ).fetchone()
    require(data, "NOT_FOUND", "The pinned dataset was not found")
    require(jcs_sha256(data["document"]) == data["sha256"], "HASH_MISMATCH", "Dataset content differs")
    bank = data["document"]["bank"]
    # Locked test cases are kept out of calibration writing, as they are kept out of everything shown before a run.
    locked = {case["case_id"] for case in data["document"]["cases"] if case.get("split") == "locked_test"}
    cases = calibration_cases(bank, project_id, locked)[:limit]
    if len(cases) >= limit:
        return cases
    answers = proven_answers(c, workspace_id, project_id, data)
    included = locked | {case["case_id"] for case in cases}
    for case in data["document"]["cases"]:
        if len(cases) >= limit:
            break
        if case["case_id"] in included or case["case_id"] not in answers:
            continue
        records = datasets.records(bank["release_id"], case["case_kind"], case["case_id"], bank["revision"])
        cases.append({"case_id": case["case_id"], "facts": records["records"],
                      "right_answer": answers[case["case_id"]]})
    require(cases, "CONFLICT", "No proven dataset case has a right answer yet: make evals ready again once the "
                               "dataset's cases are proven; the calibration set is written from proven right answers.")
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
    approved = cal.active_approval(c, workspace_id, version["id"])
    if approved:
        return "Ready", None
    state = cal.calibration_state(c, workspace_id, version)
    rule_only = version["document"].get("rule_only")
    if rule_only and all(line["passed"] for line in state.values()):
        return "Ready", None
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
    if waiting:
        gap = "; ".join(waiting) + "."
        return "Needs work", gap if rule_only else gap + " Then the RL Admin approves the judge."
    return "Needs work", "Calibrated. Waiting for the RL Admin's approval."


def approved_points(c, ws, project, export, sources):
    """Resolve project-scoped approvals against the verified Setup and cited steps."""
    from anvil.rlgym.catalog import rule_studio

    grouped = {}
    for row in sources:
        source = row.get("source")
        if not source:
            continue
        revision = rule_studio.latest_approval(c, ws, source["text_sha256"], project, export, judgment=True)
        if not revision or not revision["draft"].get("judge_points"):
            continue
        draft = rule_studio._validated_draft(revision["draft"])
        rule_studio._validate_judgment(draft, source["text"], row["judgment_steps"])
        require(jcs_sha256(draft["judge_points"]) == revision["decision_sha256"],
                "HASH_MISMATCH", "The approved judge points failed verification.")
        for point in draft["judge_points"]:
            if point["step"] not in row["steps"]:
                continue
            text = point["text"]
            by_text = grouped.setdefault(point["step"], {})
            criterion = by_text.setdefault(text, {
                "id": "p-" + jcs_sha256(text)[:18], "text": text, "sources": [],
            })
            criterion["sources"].append({
                "setup_field": source["setup_field"], "document": source["document"],
                "section": source["section"], "quote": point["quote"],
                "rule_ref": row["reference"], "draft_id": str(revision["id"]),
            })
    return {
        step: sorted(points.values(), key=lambda point: point["id"]) for step, points in grouped.items()
    }


def rule_refs(points):
    return {source["rule_ref"] for point in points for source in point["sources"]}


def map_judgment(mapping, grouped, fixed_refs=()):
    """Keep one evaluator 13 per step and replace the covered evaluator 1 rule references."""
    mapped = []
    for item in mapping:
        points = grouped.get(item.get("step"), [])
        refs = rule_refs(points)
        if item["evaluator_id"] == 1 and item.get("reference") in refs and item["reference"] not in fixed_refs:
            continue
        if item["evaluator_id"] == WORDING and points:
            continue
        mapped.append(item)
    for step, points in sorted(grouped.items()):
        wording = any(item["evaluator_id"] == WORDING and item.get("step") == step for item in mapping)
        mapped.append({
            "step": step, "field": "rule_refs", "reference": None,
            "evaluator_id": WORDING, "name": "LLM judge", "version": None, "evaluator_sha256": None,
            "gap": "The judge points need calibration.",
            "judge_points": points, "includes_wording": wording,
        })
    return mapped


def _document(project, step, needs, entries, item):
    points = item.get("judge_points") or []
    rule_only = bool(points)
    if not points:
        points = sets.points_from_setup(step, needs, entries)
    elif item["includes_wording"]:
        refs = rule_refs(points)
        remaining = [ref for ref in step.get("rule_refs", []) if ref not in refs]
        if remaining:
            rule_only = False
            points = [*sets.points_from_setup({**step, "rule_refs": remaining}, needs, entries), *points]
    if item.get("judge_points"):
        require(len(points) <= 40 and len({point["id"] for point in points}) == len(points),
                "CONFLICT", "Calibration needs at most 40 distinct points per step.")
    sets.point_ids(points)
    document = sets.judge_document(project, step["name"], points, configured_judges())
    if item.get("judge_points"):
        document.update(name=f"Rule judgments: {step['name']}", rule_only=rule_only)
    return document


def _version_for(c, ws, document):
    return c.execute(
        """SELECT * FROM catalog.judge_versions WHERE workspace_id=%s
           AND project_id=%s AND step=%s AND sha256=%s""",
        (ws, document["project_id"], document["step"], jcs_sha256(document)),
    ).fetchone()


def _calibrated_points(document, state):
    rates = {
        family: line["calibration"]["receipt"]["points"] if line["calibration"] else {}
        for family, line in state.items()
    }
    minimum = document["settings"]["agreement_required"]
    return {
        point["id"] for point in document["points"]
        if all(rates[family].get(point["id"], {}).get("rate", 0) >= minimum for family in JUDGE_FAMILIES)
    }


def rule_calibration(ctx, project, export, sources, judgments, *, pin=None):
    """Read the calibration for the points shown in Rule Studio."""
    from anvil.rlgym.catalog import eval_readiness
    from anvil.rlgym.zen_grading import readiness as library

    if library.applies(ctx.c, ctx.ws, project):
        return

    compiled, entries = eval_readiness.verified_snapshot(ctx.c, ctx.ws, project, export)
    base = eval_readiness._eval_set(pin or eval_readiness._project(ctx, project))
    grouped = approved_points(ctx.c, ctx.ws, project, export, sources)
    mapped = map_judgment(base["mapping"] if base else [], grouped)
    template = compiled["template"]
    steps = {step["name"]: step for step in template["steps"]}
    for item in mapped:
        if not item.get("judge_points"):
            continue
        try:
            document = _document(project, steps[item["step"]], template["setup_needs"], entries, item)
        except GymError:
            continue
        if version := _version_for(ctx.c, ctx.ws, document):
            calibrated = _calibrated_points(document, cal.calibration_state(ctx.c, ctx.ws, version))
            covered = {
                (ref, point["text"]) for point in item["judge_points"] if point["id"] in calibrated
                for ref in rule_refs([point])
            }
            for ref, points in judgments.items():
                for point in points:
                    if point["step"] == item["step"] and (ref, point["text"]) in covered:
                        point["calibration"] = "Calibrated"


def check_approved(c, job, work, compiled, entries):
    """Check the exact judge configuration without preparing versions or labelling work."""
    steps = {step["name"]: step for step in compiled["template"]["steps"]}
    needs = compiled["template"].get("setup_needs") or []
    workspace = job["workspace_id"]
    for item in work:
        if item.get("evaluator_id") != WORDING:
            continue
        try:
            step = steps.get(item.get("step"))
            require(step, "CONFLICT", "The step is not in the verified procedure")
            document = _document(job["project_id"], step, needs, entries, item)
            version = _version_for(c, workspace, document)
            require(version, "CONFLICT", "Prepare evaluator setup before checking a dataset")
            status, gap = status_of(c, workspace, version)
            if item.get("judge_points"):
                state = cal.calibration_state(c, workspace, version)
                calibrated = _calibrated_points(document, state)
                waiting = [point["text"] for point in document["points"] if point["id"] not in calibrated]
                item["waiting_points"] = waiting
                if waiting or not all(line["passed"] for line in state.values()):
                    status, gap = "Needs work", "The judge's point calibration and planted checks must pass."
                item["judge_sha256"] = version["sha256"]
            item.update(status=status, gap=gap, judge_version_id=str(version["id"]), judge_version=version["version"])
        except GymError as error:
            item.update(status="Blocked", gap=error.message)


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
                document = _document(job["project_id"], step, needs, entries, item)
                judgment = bool(item.get("judge_points"))
                if check_only and not judgment:
                    version = _version_for(c, job["workspace_id"], document)
                    require(version, "CONFLICT", "Prepare evaluator setup before checking a dataset")
                    status, gap = status_of(c, job["workspace_id"], version)
                    item.update(status=status, gap=gap, judge_version_id=str(version["id"]),
                                judge_version=version["version"])
                    continue
                with c.transaction():
                    version = sets.ensure_version(c, job["workspace_id"], document, job["actor_name"])
                    cal.lock_version(c, version["id"])
                    if any(sets.needs_writing(sets.latest_set(c, job["workspace_id"], version["id"], f))
                           for f in JUDGE_FAMILIES):
                        source = cases if cases is not None else bank_cases(
                            c, job["workspace_id"], job["project_id"], job.get("dataset_version_id"))
                        decisions = writer_contract.records_decisions(step, document["points"])
                        source = [{**case, "step": step["name"], "records_decisions": decisions} for case in source]
                        slug = c.execute("SELECT slug FROM admin.workspaces WHERE id=%s", (job["workspace_id"],)).fetchone()
                        made = make_writers(job["export_id"], slug["slug"] if slug else None)
                        for set_row in sets.make_sets(c, job["workspace_id"], version, source, made):
                            sets.queue_labelling(c, job["workspace_id"], version, set_row, project, tasks)
                    link.requeue_refused(c, job["workspace_id"], version["id"])
                if judgment:
                    state = cal.calibration_state(c, job["workspace_id"], version)
                    calibrated = _calibrated_points(document, state)
                    waiting = [point["text"] for point in document["points"] if point["id"] not in calibrated]
                    item["waiting_points"] = waiting
                    if waiting:
                        status, gap = "Needs work", "Waiting for calibration at 95% on every point."
                    elif not all(line["passed"] for line in state.values()):
                        status, gap = "Needs work", "The judge's planted fault checks must also pass."
                    elif not document["rule_only"]:
                        status, gap = status_of(c, job["workspace_id"], version)
                    else:
                        status, gap = "Ready", None
                    item["judge_sha256"] = version["sha256"]
                else:
                    status, gap = status_of(c, job["workspace_id"], version)
                item.update(status=status, gap=gap, judge_version_id=str(version["id"]), judge_version=version["version"])
            except GymError as error:
                item.update(status="Blocked", gap=error.message)
                if item.get("judge_points"):
                    item["waiting_points"] = [point["text"] for point in item["judge_points"]]


def judges_view(ctx):
    """The LLM judges page: one row per judge version, newest first, with its calibration and approval state."""
    rows = ctx.c.execute(
        """SELECT v.*, p.name AS project_name
           FROM catalog.judge_versions v JOIN projects.projects p ON p.workspace_id=v.workspace_id AND p.project_id=v.project_id
           WHERE v.workspace_id=%s ORDER BY v.created_at DESC""",
        (ctx.ws,),
    ).fetchall()
    return {"judges": configured_judges(), "items": [_summary(ctx.c, ctx.ws, v) for v in rows]}


def _summary(c, ws, v):
    state = cal.calibration_state(c, ws, v)
    status, gap = status_of(c, ws, v)
    approved = cal.active_approval(c, ws, v["id"])
    return {
        "id": str(v["id"]), "name": v["document"]["name"], "project_id": v["project_id"], "project_name": v["project_name"],
        "step": v["step"], "version": v["version"], "status": status, "gap": gap,
        "approved_by": approved["actor_name"] if approved else None, "approved_at": approved["created_at"] if approved else None,
        "calibration": {
            f: ({p: r["rate"] for p, r in s["calibration"]["receipt"]["points"].items()} if s["calibration"] else None)
            for f, s in state.items()
        },
    }


def judge_view(ctx, version_id):
    """One judge version in full: card, setup (pinned prompt and models), sets, batches, calibrations, approval."""
    v = ctx.c.execute(
        """SELECT v.*, p.name AS project_name
           FROM catalog.judge_versions v JOIN projects.projects p ON p.workspace_id=v.workspace_id AND p.project_id=v.project_id
           WHERE v.workspace_id=%s AND v.id=%s""",
        (ctx.ws, version_id),
    ).fetchone()
    require(v, "NOT_FOUND", "Judge version not found")
    state = cal.calibration_state(ctx.c, ctx.ws, v, pinned=False)
    approval = cal.active_approval(ctx.c, ctx.ws, v["id"])
    labels_changed = False
    can_approve = True
    sets_out = {}
    for family, s in state.items():
        if not s["set"]:
            sets_out[family] = None
            can_approve = False
            continue
        truth, revisions, differ = cal.label_snapshot(ctx.c, ctx.ws, s["set"])
        pin = (approval["receipt"].get(family) or {}) if approval else {}
        current = s["calibration"]
        can_approve &= bool(s["passed"] and current["receipt"].get("label_revisions") == revisions)
        doc = s["set"]["document"]
        set_ids = cal.set_ids(ctx.c, ctx.ws, s["set"])
        batches = ctx.c.execute(
            """SELECT id, kind, state, attempts, last_error, delivery, created_at, jsonb_array_length(request->'items') AS items
               FROM catalog.judge_batches WHERE workspace_id=%s AND set_id = ANY(%s) ORDER BY created_at""",
            (ctx.ws, set_ids),
        ).fetchall()
        if approval:
            if "label_revisions" in pin:
                # Existing approvals can contain second-opinion pins. The historical receipt stays intact.
                cross_checks = {str(batch["id"]) for batch in batches if batch["kind"] == "cross_check"}
                labels_changed |= [r for r in pin["label_revisions"] if r["batch_id"] not in cross_checks] != revisions
            labels_changed |= bool(ctx.c.execute(
                """SELECT 1 FROM catalog.judge_labels l JOIN catalog.judge_batches b ON b.id=l.batch_id
                   WHERE l.workspace_id=%s AND b.set_id = ANY(%s) AND l.revision>1
                     AND b.kind<>'cross_check' AND l.labelled_at>%s LIMIT 1""",
                (ctx.ws, set_ids, approval["created_at"]),
            ).fetchone())
        sets_out[family] = {
            "id": str(s["set"]["id"]), "version": s["set"]["set_version"], "writer": doc["writer"],
            "items": len(doc["items"]), "labelled": sum(1 for t in truth.values() if t is not None),
            "tuning": sum(1 for i in doc["items"] if i["split"] == "tuning"),
            "exam": sum(1 for i in doc["items"] if i["split"] == "exam"),
            "differ": differ,
            "replaces": sets.first_set_version(s["set"]) - 1 or None,
            "dropped": [row["reason"] for row in (doc.get("writing") or {}).get("dropped", [])],
            "batches": batches,
        }
    history = ctx.c.execute(
        """SELECT cal.id,s.judge_family AS family,s.set_version AS version,cal.created_at,cal.passed,
                  cal.receipt->'points' AS points
           FROM catalog.judge_sets s
           JOIN catalog.judge_calibrations cal ON cal.set_id=s.id AND cal.workspace_id=s.workspace_id
           WHERE s.workspace_id=%s AND s.judge_version_id=%s
           ORDER BY s.set_version DESC,cal.created_at DESC""",
        (ctx.ws, v["id"]),
    ).fetchall() if any(s and s["replaces"] for s in sets_out.values()) else []
    history = [row for row in history if sets_out.get(row["family"])
               and row["version"] <= (sets_out[row["family"]]["replaces"] or 0)]
    status, gap = status_of(ctx.c, ctx.ws, v)
    return {
        "id": str(v["id"]), "version": v["version"], "sha256": v["sha256"], "project_id": v["project_id"],
        "project_name": v["project_name"], "document": v["document"], "status": status, "gap": gap,
        "approved_by": approval["actor_name"] if approval else None, "approved_at": approval["created_at"] if approval else None,
        "labels_changed_after_approval": labels_changed,
        "can_approve": can_approve and (not approval or labels_changed),
        "sets": sets_out,
        "superseded_calibrations": history,
        "calibrations": {f: (s["calibration"]["receipt"] if s["calibration"] else None) for f, s in state.items()},
    }
