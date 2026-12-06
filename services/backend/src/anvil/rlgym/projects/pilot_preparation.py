"""Prepare the exact eight-case pilot from an authenticated Authoring v2 export."""

from pydantic import ValidationError

from anvil.rlgym.common import Actor, Ctx, GymError, require
from anvil.rlgym.enterprise_metrics import Profile, grader_receipts, readiness
from anvil.rlgym.projects.export_v2 import environment_version_id
from anvil.rlgym.runs.content import content_sha256
from anvil.rlgym.runs.sampling import chosen_case_ids
from anvil.rlgym.runs.service import _resolve_rubric_graders
from anvil.rlgym.scoring import s7
from anvil.rlgym.suites import service as suites


def prepare(c, ws, project_id, activation, entries, raw):
    try:
        profile = Profile.model_validate(raw)
    except ValidationError:
        return {
            "status": "blocked",
            "message": "The export does not contain a valid enterprise metrics protocol.",
        }
    try:
        with c.transaction():
            version = _prepare(c, ws, project_id, activation, entries, profile, raw)
    except GymError as exc:
        return {"status": "blocked", "message": str(exc)}
    return {"status": "prepared", "suite_version_id": str(version)}


def _prepare(c, ws, project_id, activation, entries, profile, raw):
    tasks = {(case.task_id, case.revision) for case in profile.cases}
    case_ids = [case.case_id for case in profile.cases]
    require(
        profile.scope == "pilot" and len(tasks) == 1 and len(set(case_ids)) == len(case_ids) == 8,
        "VALIDATION_FAILED",
        "The pilot needs eight distinct cases from one approved task revision.",
    )
    task_key = next(iter(tasks))
    entry = next(
        (item for item in entries if (item["task_id"], item["revision"]) == task_key), None
    )
    require(
        entry and environment_version_id(entry["pins"]) == profile.environment_version,
        "VALIDATION_FAILED",
        "The pilot task revision and Studio environment must match this export.",
    )
    ready = suites._ready_tasks(c, ws, project_id)
    require(
        len(ready) == 1
        and (ready[0]["task_id"], ready[0]["revision"]) == task_key
        and set(case_ids) <= set(ready[0]["case_selector"].get("case_ids", [])),
        "VALIDATION_FAILED",
        "The project needs the pilot task ready with all eight approved cases.",
    )

    actor = Actor("rlgym", "system", "RL Gym")
    project = suites._project(c, ws, project_id)
    rubric = entry["rubric"]["body"]
    scoring, _ = s7.profile(rubric)
    require(
        scoring and scoring.get("source") == "rubric",
        "VALIDATION_FAILED",
        "The pilot needs a readable approved rubric.",
    )
    scoring, reason = _resolve_rubric_graders(
        Ctx(c, {"id": ws}, actor), project, scoring, activation, rubric=rubric
    )
    require(
        scoring,
        "VALIDATION_FAILED",
        f"Bind the pilot rubric to qualified graders before Re-export. {reason}",
    )
    specs = [
        {
            "system_id": "pilot",
            "kind": "standard",
            "attempt": 1,
            "task": ready[0],
            "case": {"case_id": case_id},
        }
        for case_id in case_ids
    ]
    _, gaps = readiness(
        profile,
        specs,
        {
            case.key: grader_receipts(
                scoring["graders"],
                case.case_id,
                (entry.get("diagnostic_references") or {}).get(case.case_id) or (),
            )
            for case in profile.cases
        },
    )
    require(
        not gaps,
        "VALIDATION_FAILED",
        "The pilot metrics reference checks without matching grader receipts.",
    )

    rules = suites._project_rules(c, ws, project_id)
    require(
        len(rules) == 1,
        "VALIDATION_FAILED",
        "Automatic pilot preparation needs one environment binding.",
    )
    binding = {
        "alias": rules[0]["alias"],
        "rule_kind": "pinned",
        "pinned_version_id": profile.environment_version,
        "reason": "Approved Authoring pilot export",
    }
    plan = {"own_cases": {"case_ids": case_ids}, "enterprise_metrics": raw}
    require(
        set(chosen_case_ids(ready[0], plan)) == set(case_ids),
        "VALIDATION_FAILED",
        "The suite case selector must resolve to the exact eight approved cases.",
    )
    name = f"Authoring pilot {content_sha256(raw)[:32]}"
    suite_id = name.lower().replace(" ", "-")
    existing = c.execute(
        """SELECT id FROM suites.suite_versions WHERE workspace_id=%s AND project_id=%s AND suite_id=%s
           ORDER BY CASE WHEN state = 'saved' THEN 0 ELSE 1 END, version DESC NULLS LAST LIMIT 1""",
        (ws, project_id, suite_id),
    ).fetchone()
    if existing:
        version = existing["id"]
        view = suites.view(c, ws, version)
    else:
        version = suites.create_suite(c, ws, actor, project_id, name, from_default=False)
        view = suites.patch(c, ws, actor, version, {"bindings": [binding], "data_plan": plan})

    tasks = c.execute(
        "SELECT task_import_id FROM suites.suite_tasks WHERE suite_version_id=%s", (version,)
    ).fetchall()
    require(
        [row["task_import_id"] for row in tasks] == [ready[0]["id"]]
        and all(view["plan"].get(key) == value for key, value in plan.items())
        and len(view["bindings"]) == 1
        and all(
            view["bindings"][0][key] == binding[key]
            for key in ("alias", "rule_kind", "pinned_version_id")
        )
        and view["bindings"][0]["binds_now"] == profile.environment_version
        and view["ts"]
        and not view["ts"]["enabled"]
        and not view["library"]["pinned"],
        "CONFLICT",
        "The existing Authoring pilot suite differs from the approved export.",
    )
    return version
