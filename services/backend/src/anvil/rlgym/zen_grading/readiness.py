"""Readiness gates and derived eval sets for projects with a library eval plan."""

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import service as zen

SOURCE = "library"


def applies(c, ws, project):
    return bool(
        c.execute(
            "SELECT 1 FROM catalog.zen_plans WHERE workspace_id=%s AND project_id=%s LIMIT 1",
            (ws, project),
        ).fetchone()
    )


def rule_blockers(c, ws, project, state, *, approving=False, brief=None):
    work = zen.blockers(c, ws, project, with_judge=False, state=state, approving=approving, brief=brief) or []
    if not state or not state["fact_map"]:
        work.append({"name": "Fact map", "gap": "Save the project's fact map."})
    return work


def require_rules(ctx, project, state=None):
    state = state or zen._state(ctx.c, ctx.ws, project)
    work = rule_blockers(ctx.c, ctx.ws, project, state)
    require(
        state and state["plan"] and not work,
        "CONFLICT",
        " ".join(row["gap"] for row in work) or "Approve the project's eval plan.",
    )
    return state


def prepare_calibration(ctx, project):
    from anvil.rlgym.catalog import eval_readiness
    from anvil.rlgym.judge import readiness as judge
    from anvil.rlgym.zen_grading import answers

    state = require_rules(ctx, project)
    arrival = eval_readiness._arrived_pin(ctx, project)
    export = arrival["export_sha256"]
    compiled, entries = eval_readiness.verified_snapshot(ctx.c, ctx.ws, project, export)
    items = zen.judged_items(ctx.c, ctx.ws, project)
    if not items:
        return {"work": []}
    data, proof, eligible = _calibration_dataset(ctx, project, state, arrival)
    source = {**data["document"], "cases": eligible[:judge.CASES_FOR_WRITING]}
    cases = [{
        "case_id": case["case_id"],
        "facts": case["records"],
        "right_answer": answers.load(ctx.c, ctx.ws, project, proof["check_receipt"], case["case_id"]),
    } for case in zen.read_dataset_cases(ctx, project, source)]
    judge.prepare(
        {
            "workspace_id": ctx.ws,
            "project_id": project,
            "export_id": export,
            "actor_name": ctx.actor.name,
            "dataset_version_id": str(data["id"]),
        },
        items,
        compiled,
        entries,
        cases=cases,
    )
    count = len(data["document"]["cases"])
    return {"work": items, "dataset": {"version": data["version"], "count": count}}


def _calibration_dataset(ctx, project, state, arrival):
    """Use the newest run-ready project dataset with at least one non-locked case."""
    rows = ctx.c.execute(
        """SELECT id,version,sha256,document FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s AND document->'bank'->>'release_id'=%s
           ORDER BY version DESC""",
        (ctx.ws, project, arrival["template"]["release_id"]),
    ).fetchall()
    for data in rows:
        if jcs_sha256(data["document"]) != data["sha256"]:
            continue
        eligible = [case for case in data["document"]["cases"] if case.get("split") != "locked_test"]
        if eligible:
            check = dataset_part(ctx.c, ctx.ws, project, data, state, arrival)
            if check["ready"]:
                return data, check["pin"], eligible
    require(False, "CONFLICT",
            "No usable data set for judge calibration. Make a project data set ready with at least one case outside the locked test split.")


def derived_set(plan_row, intake):
    plan = plan_row["plan"]
    points = zen.judged_points(plan, {**intake.guidance, **{rule.key: rule for rule in intake.rules}})
    mapping = [
        {
            "step": step.get("name") or str(step["key"]),
            "step_key": str(step["key"]),
            "rules": list(step.get("rules", [])),
            "judge_points": points.get(str(step["key"]), []),
            "evaluator_id": None,
        }
        for step in plan["steps"]
    ]
    pin = {
        "source": SOURCE,
        "id": str(plan_row["id"]),
        "plan_version": plan_row["version"],
        "plan_sha256": plan_row["sha256"].strip(),
    }
    return {**pin, "sha256": jcs_sha256([pin, mapping]), "mapping": mapping}


def is_derived(pins):
    return (pins.get("eval_set") or {}).get("source") == SOURCE


def judge_selection(c, ws, pins, *, family=None, model=None):
    """Return calibrated judge pins and the steps still missing calibration."""
    project = pins["project"]["id"]
    fmap = zen._by_id(c, ws, "zen_fact_maps", pins["library_check"]["fact_map_id"])
    plan = zen._by_id(c, ws, "zen_plans", pins["library_check"]["plan_id"])
    lib = zen._by_id(c, ws, "zen_libraries", plan["library_id"])
    gaps = zen.known_gap_rules(zen._intake(lib), fmap["fact_map"])
    versions, uncalibrated = {}, []
    for item in pins["eval_set"]["mapping"]:
        points = [point for point in item["judge_points"] if point["rule"] not in gaps]
        if not points:
            continue
        version = None
        if family is None or model:
            version = zen.calibrated_version(
                c, ws, project, item["step"], points, both_required=True, family=family, model=model
            )
        if version:
            versions[item["step_key"]] = {
                "id": str(version["id"]),
                "sha256": version["sha256"].strip(),
            }
        else:
            uncalibrated.append(item["step"])
    return versions, uncalibrated


def dataset_part(c, ws, project, data, state, arrival):
    part = zen.suite_part(c, ws, project, data["id"]) if data and state and state["plan"] else None
    if not part or not part["ready"]:
        return part or {
            "ready": False,
            "work": [{"gap": "Choose a dataset and make its case answers."}],
        }
    pin = part["pin"]
    receipt = zen._by_id(c, ws, "zen_check_receipts", pin["check_receipt"])
    expected = receipt["receipt"].get("expected", {})
    cases = {case["case_id"] for case in data["document"]["cases"]}
    from anvil.rlgym.zen_grading import answers

    required_pins = {
        "dataset_version": str(data["id"]),
        "snapshot_sha256": data["document"]["bank"].get("snapshot_manifest_sha256"),
        "template_release": arrival["template"]["release_id"],
        "eval_plan": pin["plan_id"],
        "setup_version": str(arrival.get("setup_revision")),
    }

    def ready_case(case):
        answer = answers.load(c, ws, project, pin["check_receipt"], case)
        return bool(
            answer
            and answer.get("proof", {}).get("solvable")
            and all(answer["pins"].get(key) == value for key, value in required_pins.items())
        )

    if not (
        state["fact_map"]
        and pin["fact_map_id"] == str(state["fact_map"]["id"])
        and jcs_sha256(receipt["receipt"]) == pin["sha256"]
        and cases
        and cases == expected.keys()
        and receipt["receipt"]["solvability"]["scorable"] == len(cases)
        and all(not case.get("fact_errors") for case in expected.values())
        and all(ready_case(case) for case in sorted(cases))
    ):
        return {
            "ready": False,
            "work": [{"gap": "Make a complete set of answers for the current fact map."}],
        }
    return part
