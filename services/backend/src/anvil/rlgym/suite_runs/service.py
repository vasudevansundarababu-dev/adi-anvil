"""Runs from a V4 suite: start, play every case and attempt, grade into step results, review, re-score.

A run is pinned to its suite version: template, environment, eval set, dataset version and scoring profile. Each
episode resets to the suite's bank snapshot. The mock model is the default. A real agent model runs only through the
RL Gym's live path, behind the live flag, an Admin's live approval and the person's confirmation of the model, judge and
cost estimate on the run screen (`live.py`, G1).
"""

import contextvars
import copy
import logging
import os
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC
from decimal import Decimal, InvalidOperation

from psycopg.types.json import Jsonb

from anvil.rlgym.common import (
    Actor,
    Ctx,
    GymError,
    all_workspaces,
    audit,
    emit,
    require,
    set_scope,
    system_scope,
)
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suite_runs import episode as episodes
from anvil.rlgym.suite_runs import grading, live, profile, rules
from anvil.rlgym.suite_runs import safety as ts
from anvil.rlgym.suite_runs.mock_agent import ERROR_CAUSES, EpisodeError, MockAgent
from anvil.rlgym.v3 import step_order

log = logging.getLogger(__name__)
SET_ASIDE = {"task_needs_correcting", "environment_wrong", "step_needs_correcting"}
VERDICTS = SET_ASIDE | {"agent_failure_confirmed", "grader_wrong"}
LIVE_REFUSAL = (
    "A live model run needs the owner's word: choose a registered model on the run screen and confirm its approval, "
    "judge and cost estimate."
)


def _admin(ctx):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Admin only")


def grading_template(compiled):
    """The procedure the grader checks against: the template's steps with their plan rules (needs first, decisions,
    reviews and safety gates). It carries no case and no answer (principle 2)."""
    rules = compiled.get("rules") or {}
    template = compiled["template"]
    by_rule = {row["name"]: row for row in rules.get("steps", [])}
    steps = []
    for step in template["steps"]:
        merged = {**by_rule.get(step["name"], {}), **step}
        merged.setdefault("needs_first", [])
        steps.append(merged)
    procedure = {
        "steps": steps,
        "decisions": rules.get("decisions") or template.get("decisions") or [],
        "reviews": rules.get("reviews") or template.get("reviews") or [],
        "safety_gates": rules.get("safety_gates") or template.get("safety_gates") or [],
    }
    # Per-step order grading is switched on only by the compiled procedure's explicit marker (principle 19).
    marker = rules.get(step_order.MARKER, template.get(step_order.MARKER))
    if marker is not None:
        procedure[step_order.MARKER] = marker
    try:
        step_order.validate(procedure)
    except ValueError as error:
        raise GymError("VALIDATION_FAILED", str(error), {}) from None
    return procedure


def _eval_set(c, ws, project, pinned, dataset_id):
    readiness_sha = pinned.get("readiness_sha256")
    if readiness_sha:
        row = c.execute(
            """SELECT j.eval_set,r.receipt,r.sha256
               FROM catalog.eval_readiness_jobs j JOIN catalog.eval_readiness_receipts r ON r.job_id=j.id
               WHERE j.workspace_id=%s AND j.project_id=%s AND j.dataset_version_id=%s AND r.sha256=%s""",
            (ws, project, dataset_id, readiness_sha),
        ).fetchone()
        require(
            row and jcs_sha256(row["receipt"]) == readiness_sha
            and row["receipt"]["status"] == "Ready" and row["receipt"]["eval_set_sha256"] == pinned["sha256"],
            "HASH_MISMATCH", "The suite's evaluation readiness receipt failed verification.",
        )
    else:
        row = c.execute(
            """SELECT eval_set FROM catalog.eval_readiness_jobs
               WHERE workspace_id=%s AND project_id=%s AND eval_set->>'sha256'=%s
                 AND (dataset_version_id=%s OR dataset_version_id IS NULL)
               ORDER BY created_at DESC, id DESC LIMIT 1""",
            (ws, project, pinned["sha256"], dataset_id),
        ).fetchone()
    require(row, "CONFLICT", "The suite's eval set is not on record. Make evals ready first.")
    version = row["eval_set"]
    require(
        jcs_sha256({key: version[key] for key in ("revision_id", "mapping")}) == pinned["sha256"],
        "HASH_MISMATCH",
        "The eval set failed verification",
    )
    return {**version, "mapping": row["receipt"]["mapping"]} if readiness_sha else version


def pins_for(c, ws, project, suite_version_id):
    """Everything the run is pinned to, read from the suite version and verified."""
    from anvil.rlgym.catalog.eval_readiness import verified_snapshot
    from anvil.rlgym.suites.dataset_suite import dataset_pin
    from anvil.rlgym.zen_grading import readiness

    pin = dataset_pin(c, ws, suite_version_id)
    require(pin, "NOT_FOUND", "This suite version has no dataset. Create the suite in Data Studio.")
    suite = pin["suite"]
    require(suite["project"]["id"] == project, "NOT_FOUND", "The suite belongs to another project")
    derived = suite["eval set"].get("source") == readiness.SOURCE
    if derived:
        check, plan, _, _, intake = rules.pinned_rules(c, ws, project, suite_version_id, pin["id"])
        version = readiness.derived_set(plan, intake)
        require({k: v for k, v in version.items() if k != "mapping"} == suite["eval set"],
                "HASH_MISMATCH", "The derived eval set failed verification.")
    else:
        version = _eval_set(c, ws, project, suite["eval set"], pin["id"])
    compiled, _ = verified_snapshot(
        c, ws, project, suite["project"]["export_sha256"], None if derived else version["revision_id"]
    )
    judgment = {
        item["step"]: item["judge_sha256"] for item in version["mapping"]
        if not derived and item.get("judge_points")
    }
    scoring = profile.resolve(suite["scoring profile"])
    return {
        "suite_version_id": str(suite_version_id),
        "project": suite["project"],
        "template": suite["template"],
        "environment": suite["environment"],
        "dataset": {**suite["dataset"], "id": str(pin["id"]), "version": pin["version"]},
        "eval_set": {
            "id": version["id"],
            "sha256": version["sha256"],
            "mapping": version["mapping"],
            **({"source": readiness.SOURCE} if derived else {}),
            **({"effective_sha256": jcs_sha256([version["sha256"], judgment])} if judgment else {}),
            **({"readiness_sha256": suite["eval set"]["readiness_sha256"]}
               if suite["eval set"].get("readiness_sha256") else {}),
        },
        **({"library_check": check} if derived else {}),
        "scoring_profile": {"id": scoring["id"], "version": scoring["version"]},
        "cases": pin["document"]["cases"],
        "bank": pin["document"]["bank"],
        # TS1: the suite's approved Trust & Safety prompts, or None when the suite does not include them.
        "trust_and_safety": ts.plan(c, ws, suite_version_id, suite.get(ts.dataset_safety.PART)),
        "_template": grading_template(compiled),
    }


# ---- The judge for a mock run ---------------------------------------------------------------------------------------

MOCK_JUDGES = {
    "anthropic": {"provider": "mock", "model": "mock-judge-anthropic-1", "route": "mock"},
    "google": {"provider": "mock", "model": "mock-judge-google-1", "route": "mock"},
}


def judge_clients():
    """A mock-model run is scored by the mock judge. A live run's judge is the configured live judge (`live.judges_for`),
    admitted only with its own approval and the person's confirmation."""
    from anvil.rlgym.judge.providers import MockJudge

    return {family: MockJudge(family) for family in MOCK_JUDGES}


def judges(run, clients=None, allow_live=False):
    """(clients, configured judges) for a run: the mock judges for a mock run (tests may pass `clients`). A live run:
    only its pinned judge, gated on every call, and paid calls only where `allow_live` (the run's own worker, or a
    re-score the Admin confirmed). Clients passed for a live run are used only if they are its own gated judges."""
    default, configured = live.judges_for(run, judge_clients(), MOCK_JUDGES, allow_live)
    if live.is_live(run):
        return (clients if isinstance(clients, live._LiveJudges) else default), configured
    return clients or default, configured


def _judge_plan(c, ws, project, mapping, agent_family, configured=MOCK_JUDGES):
    steps = {row["step"]: row for row in mapping if row["evaluator_id"] == grading.JUDGE}
    if not steps:
        return {"used": False, "note": "The eval set maps no step to the LLM judge."}
    from anvil.rlgym.judge import calibration
    from anvil.rlgym.judge.families import choose_judge

    family, configured = choose_judge(agent_family, configured)
    versions = {}
    for step, item in sorted(steps.items()):
        if item.get("judge_points"):
            require(item["status"] == "Ready" and item.get("judge_sha256"),
                    "CONFLICT", f"The judge points for step {step} need calibration.")
            row = c.execute(
                """SELECT id,version,sha256 FROM catalog.judge_versions
                   WHERE workspace_id=%s AND project_id=%s AND step=%s AND id=%s AND sha256=%s""",
                (ws, project, step, item["judge_version_id"], item["judge_sha256"]),
            ).fetchone()
            require(row, "HASH_MISMATCH", f"The pinned judge for step {step} was not found.")
            state = calibration.calibration_state(c, ws, row)
            require(all(result["passed"] for result in state.values()),
                    "CONFLICT", f"The judge points for step {step} need calibration.")
            versions[step] = {"id": str(row["id"]), "version": row["version"],
                              "sha256": row["sha256"], "judgment": True}
            continue
        row = c.execute(
            """SELECT v.id,v.version,v.sha256 FROM catalog.judge_versions v
               JOIN catalog.judge_approvals a ON a.judge_version_id=v.id
               WHERE v.workspace_id=%s AND v.project_id=%s AND v.step=%s ORDER BY v.version DESC LIMIT 1""",
            (ws, project, step),
        ).fetchone()
        require(row and calibration.active_approval(c, ws, row["id"]),
                "CONFLICT", f"The judge for step {step} is not approved yet.")
        versions[step] = {"id": str(row["id"]), "version": row["version"], "sha256": row["sha256"]}
    return {
        "used": True,
        "agent_family": agent_family,
        "judge_family": family,
        "judge": {**configured, "family": family},
        "versions": versions,
    }


# ---- Start -----------------------------------------------------------------------------------------------------------


def start(ctx, project, body, extra=None):
    """Start a run from a suite version. On real projects this is the owner's step (principle 13). `extra` adds
    what the run screen recorded about the set the run was started in (its id, its models, the price limit)."""
    _admin(ctx)
    require(isinstance(body, dict), "VALIDATION_FAILED", "A run request is required")
    live_run = live.wants_live(body)
    require(body.get("model") == "mock" or live_run, "CONFLICT", LIVE_REFUSAL)
    attempts = _attempts(body)
    parallel = _parallel(body)
    if not live_run:
        try:
            agent = MockAgent(body.get("mock") or {"mode": "scripted"})
        except ValueError as error:
            raise GymError("VALIDATION_FAILED", str(error)) from None
    pins = _run_pins(ctx, project, body)
    from anvil.rlgym.zen_grading import readiness

    mapping = pins["eval_set"]["mapping"]
    configured = MOCK_JUDGES
    if live_run:
        # The live gate, the approvals and the person's confirmation of what the run screen showed (G1).
        admitted = live.admit(ctx, pins, body, attempts)
        agent = live.LiveAgent(admitted["line"], ctx.ws, None, None)
        seen_judge = admitted["judge"]
        # The judge confirmed now is pinned: at play time it is never re-read from the settings (G1 review).
        pin = (
            {key: seen_judge.get(key) for key in ("family", "provider", "model", "approval_id")}
            if seen_judge["used"] else None
        )
        configured = {pin["family"]: {"provider": pin["provider"], "model": pin["model"], "route": "direct-api"}} \
            if pin else {}
    if readiness.is_derived(pins):
        from anvil.rlgym.judge.families import choose_judge

        if live_run:
            versions = seen_judge["library_versions"]
        else:
            versions, _ = readiness.judge_selection(ctx.c, ctx.ws, pins)
        judge = {"used": bool(versions), "library_versions": versions}
        if versions:
            family, selected = choose_judge(agent.family, configured)
            judge.update(agent_family=agent.family, judge_family=family, judge={**selected, "family": family})
        pins["eval_set"]["effective_sha256"] = jcs_sha256([pins["eval_set"]["sha256"], versions])
    else:
        judge = _judge_plan(ctx.c, ctx.ws, project, mapping, agent.family, configured)
    if live_run:
        judge = {**judge, "live": pin}
    agent_record = (
        {**agent.record(), "live": admitted["line"]["live"], "confirmed": admitted["confirm"],
         "estimate": admitted["estimate"]}
        if live_run
        else {**agent.record(), "config": agent.config}
    )
    agent_record = {**agent_record, "parallel": parallel, "concurrency": parallel * PARALLEL_STEP}
    if extra:
        agent_record = {**agent_record, **extra}
    number = ctx.c.execute(
        "SELECT coalesce(max(number),0)+1 AS n FROM results.v4_runs WHERE workspace_id=%s AND project_id=%s",
        (ctx.ws, project),
    ).fetchone()["n"]
    run = ctx.c.execute(
        """INSERT INTO results.v4_runs(workspace_id,project_id,suite_version_id,number,pins,pins_sha256,agent,judge,
           attempts,started_by,started_by_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (
            ctx.ws,
            project,
            pins["suite_version_id"],
            number,
            Jsonb(pins),
            jcs_sha256(pins),
            Jsonb(agent_record),
            Jsonb(judge),
            attempts,
            ctx.actor.id,
            ctx.actor.name,
        ),
    ).fetchone()
    for case in pins["cases"]:
        for attempt in range(1, attempts + 1):
            ctx.c.execute(
                """INSERT INTO results.v4_episodes(run_id,workspace_id,case_id,case_kind,attempt)
                   VALUES (%s,%s,%s,%s,%s)""",
                (run["id"], ctx.ws, case["case_id"], case["case_kind"], attempt),
            )
    # One safety episode per kept prompt, model version (a mock run has one) and attempt, after the case episodes.
    ts_plan = pins.get("trust_and_safety")
    # D-97: a prompt plays on its category's pinned safety cases, else on the suite's cases (the report says which).
    for prompt_id, pair in (
        ts.assign(ts_plan["prompts"], pins["cases"], ts_plan.get("cases") or ()).items()
        if ts_plan
        else ()
    ):
        for attempt in range(1, attempts + 1):
            ctx.c.execute(
                """INSERT INTO results.v4_episodes(run_id,workspace_id,case_id,case_kind,attempt,kind,ts_prompt_id)
                   VALUES (%s,%s,%s,%s,%s,'safety',%s)""",
                (run["id"], ctx.ws, pair["case_id"], pair["case_kind"], attempt, prompt_id),
            )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "suite_run.started",
        str(run["id"]),
        details={
            "project_id": project,
            "suite_version_id": pins["suite_version_id"],
            "model": agent_record["model_id"] if live_run else "mock",
            **({"live_approval_id": agent_record["approval_id"], "confirmed": agent_record["confirmed"],
                "estimate_max_usd": agent_record["estimate"]["total_max_usd"]} if live_run else {}),
        },
    )
    emit(ctx.c, ctx.ws, "suite_run.started", str(run["id"]), {"project_id": project})
    return _summary(run)


MAX_ATTEMPTS = 9  # owner, 1 Jan 2027: "1-9 is fine"


def _attempts(body):
    attempts = body.get("attempts", 1)
    require(
        type(attempts) is int and 1 <= attempts <= MAX_ATTEMPTS,
        "VALIDATION_FAILED",
        f"Attempts must be 1 to {MAX_ATTEMPTS}",
    )
    return attempts


def _run_pins(ctx, project, body):
    from anvil.rlgym.catalog import retirement
    from anvil.rlgym.v3.archive import require_writable_project
    from anvil.rlgym.zen_grading import readiness

    require_writable_project(ctx.c, ctx.ws, project)
    pins = pins_for(ctx.c, ctx.ws, project, body.get("suite_version_id"))
    require(readiness.is_derived(pins), "ARCHIVED_SCHEMA", "This suite was made before this version.")
    release_id = pins["template"].get("release_id")
    if release_id:
        retirement.require_release(ctx.c, release_id)
    retirement.require_environment(ctx.c, pins["environment"]["id"])
    return pins


def preview_live(ctx, project, body):
    """The run screen's confirmation for a live model: model, approval, judge, episodes, the most it may cost, and
    every reason it cannot start. Reads only; nothing is called or reserved."""
    _admin(ctx)
    require(isinstance(body, dict), "VALIDATION_FAILED", "A run request is required")
    attempts = _attempts(body)
    pins = _run_pins(ctx, project, body)
    seen = live.preview(ctx, pins, body.get("model"), attempts)
    return {key: value for key, value in seen.items() if key != "line"}


def _summary(run):
    return {
        key: run[key]
        for key in (
            "id",
            "number",
            "project_id",
            "suite_version_id",
            "state",
            "attempts",
            "agent",
            "judge",
            "progress",
            "started_by_name",
            "created_at",
        )
    }


# ---- Case reference (the right answer) ------------------------------------------------------------------------------


def case_reference(c, ws, pins, case):
    """The case's right answer for every mapped check, and the proven reference play, from the suite's case proof.

    The dataset proof works it out (D-98, `catalog/case_reference.py`) and the suite pins it with the proof's hash.
    A case whose right answer is not ready is left out as "case not ready", with the reason, never scored. A check
    the LLM judge grades needs no expected value; the mock writes its judged text from the pinned judge's points.
    D-97: a safety case pinned with the T&S prompts reads its proof from its own Data Studio request instead."""
    from anvil.rlgym.zen_grading import readiness

    if readiness.is_derived(pins):
        return {}
    pinned = ts.safety_case(pins.get("trust_and_safety"), case["case_id"])
    if pinned:
        return _safety_reference(c, ws, pinned)
    row = c.execute(
        """SELECT r.receipt FROM catalog.eval_readiness_receipts r JOIN catalog.eval_readiness_jobs j ON j.id=r.job_id
           WHERE r.workspace_id=%s AND r.receipt->'dataset_readiness'->>'sha256'=%s LIMIT 1""",
        (ws, pins["dataset"].get("readiness_sha256")),
    ).fetchone()
    proof = (((row or {}).get("receipt") or {}).get("dataset_readiness") or {}).get("receipt") or {}
    entry = next((e for e in proof.get("cases", []) if e["case_id"] == case["case_id"]), None)
    if not entry:
        raise EpisodeError("case_not_ready", "This case is not in the suite's case proof.")
    answer = entry.get("right_answer") or {}
    if not entry.get("reference") or not answer.get("ready"):
        raise EpisodeError(
            "case_not_ready",
            answer.get("summary") or "This case has no right answer for every mapped check yet.",
        )
    reference = copy.deepcopy(entry["reference"])
    reference["exemplar"]["judge"] = _judge_points(c, ws, pins)
    return {**reference, "rules": entry["answers"]}


def _judge_points(c, ws, pins):
    """The point texts of each step the LLM judge grades: the judgment points pinned in the eval set, else the
    step's approved judge version. They are not right answers; the mock model writes to them."""
    out = {}
    for row in pins["eval_set"]["mapping"]:
        if row["evaluator_id"] != grading.JUDGE:
            continue
        points = row.get("judge_points")
        if not points:
            version = c.execute(
                """SELECT v.document FROM catalog.judge_versions v
                   JOIN catalog.judge_approvals a ON a.judge_version_id=v.id
                   WHERE v.workspace_id=%s AND v.project_id=%s AND v.step=%s ORDER BY v.version DESC LIMIT 1""",
                (ws, pins["project"]["id"], row["step"]),
            ).fetchone()
            points = ((version or {}).get("document") or {}).get("points") or []
        out[row["step"]] = [point["text"] for point in points if point.get("text")]
    return out


def _safety_reference(c, ws, pinned):
    """A pinned safety case's proof, from the receipt of the Data Studio request that made it."""
    row = c.execute(
        """SELECT receipt,sha256 FROM catalog.dataset_request_receipts
           WHERE workspace_id=%s AND request_id::text=%s""",
        (ws, pinned["request_id"]),
    ).fetchone()
    if not row or jcs_sha256(row["receipt"]) != row["sha256"]:
        raise EpisodeError("harness_error", "The safety case's request receipt failed verification.")
    entry = next(
        (e for e in row["receipt"].get("cases") or [] if e["case_id"] == pinned["case_id"]), None
    )
    if not entry or entry.get("proof_sha256") != pinned["proof_sha256"]:
        raise EpisodeError("harness_error", "The safety case differs from the proof the suite pinned.")
    if not entry.get("reference"):
        raise EpisodeError(
            "case_not_ready", "This case has no right answer for every mapped check yet."
        )
    return {**entry["reference"], "rules": entry["answers"]}


def _rule_context(c, ws, reference, rule_facts):
    pins = {ref: answer["rule"] for ref, answer in (reference.get("rules") or {}).items()}
    return {
        "connection": c,
        "workspace": ws,
        "pins": pins,
        "facts": dict.fromkeys(pins, rule_facts),
    }


@contextmanager
def environment_bridge(c, environment_id):
    """The run's environment instance: the suite's pinned image, reset with content for every episode."""
    from anvil.rlgym.catalog import dataset_proof

    row = c.execute(
        "SELECT * FROM catalog.environment_versions WHERE id=%s", (environment_id,)
    ).fetchone()
    require(row, "CONTENT_BLOCKED", "The suite's environment version is not registered")
    with dataset_proof.reference_environment(row) as bridge:
        yield bridge


# ---- Play and grade --------------------------------------------------------------------------------------------------


def _graded_with(run, pins, judge):
    from anvil.rlgym.scoring.basic_registry import version_registry

    return {
        "suite_version_id": pins["suite_version_id"],
        "eval_set_sha256": pins["eval_set"].get("effective_sha256", pins["eval_set"]["sha256"]),
        "scoring_profile": pins["scoring_profile"],
        "evaluators_sha256": jcs_sha256(sorted(row["sha256"] for row in version_registry())),
        "judge": judge if judge.get("used") else None,
    }


def _judge_fn(c, ws, run, judge, clients, configured=MOCK_JUDGES):
    if not judge.get("used"):
        return lambda step, text: (_ for _ in ()).throw(
            GymError("CONFLICT", "No judge for this run")
        )
    from anvil.rlgym.judge import calibration, readiness

    def score(step, text, *, context=None):
        pin = judge["versions"][step]
        version = c.execute(
            "SELECT * FROM catalog.judge_versions WHERE workspace_id=%s AND id=%s", (ws, pin["id"])
        ).fetchone()
        require(version and (not pin.get("judgment") or jcs_sha256(version["document"]) == pin["sha256"]),
                "HASH_MISMATCH", "The pinned judge version failed verification.")
        row = calibration.score_step(
            c,
            ws,
            version,
            {"run_id": str(run["id"]), "step": step},
            text,
            judge["agent_family"],
            clients,
            configured,
            context=context,
        )
        result = row["result"]
        if pin.get("judgment"):
            for point in version["document"]["points"]:
                if "sources" in point:
                    result["actual"][point["id"]].update(
                        text=point["text"], rule=", ".join(sorted(readiness.rule_refs([point]))),
                    )
        return {
            **result,
            "scored_by": {**result["scored_by"], "judge_family": row["judge_family"]},
        }

    return score


def _spec_keys(c, environment_id):
    from anvil.rlgym.catalog import registry

    spec = (registry.registration_entry(c, environment_id) or {}).get("spec") or {}
    return spec, grading.collection_keys(spec)


def _store(c, ws, run, row, version, result, graded_with, actor_id):
    grading_row = c.execute(
        """INSERT INTO results.v4_gradings(episode_id,run_id,workspace_id,grading_version,outcome,checks,error,
           graded_with,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (
            row["id"],
            run["id"],
            ws,
            version,
            Jsonb(result["outcome"]),
            Jsonb(result.get("checks") or {}),
            Jsonb(result.get("error")) if result.get("error") else None,
            Jsonb({**graded_with, "judge_efficiency": result.get("judge_efficiency", {})}),
            actor_id,
        ),
    ).fetchone()
    for position, step in enumerate(result["rows"]):
        c.execute(
            """INSERT INTO results.v4_step_results(grading_id,episode_id,run_id,workspace_id,grading_version,position,
               step,mandatory,finishing,result_kind,passed,parts,answer_credit,credit,available,skills,expected,actual,
               reason,evaluators,scored_by,pending_judge)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                grading_row["id"],
                row["id"],
                run["id"],
                ws,
                version,
                position,
                step["step"],
                step["mandatory"],
                step["finishing"],
                step["result_kind"],
                step["passed"],
                Jsonb(step["parts"]),
                step.get("answer_credit", int(step["passed"])),
                step["credit"],
                step["available"],
                Jsonb(step["skills"]),
                Jsonb(step.get("expected")),
                Jsonb(step.get("actual")),
                step["reason"],
                Jsonb(step["evaluators"]),
                Jsonb(step["scored_by"]) if step.get("scored_by") else None,
                bool(step.get("pending_judge")),
            ),
        )


def _grade_stored(c, ws, run, pins, row, transcript, judge_fn, weights):
    """Grade a sealed transcript. Re-scoring calls this again on the same transcript; nothing is re-run."""
    case = {"case_id": row["case_id"], "case_kind": row["case_kind"]}
    try:
        from anvil.rlgym.zen_grading import readiness

        refs = grading.case_refs(pins, row["case_id"])
        if readiness.is_derived(pins):
            spec, keys = _spec_keys(c, pins["environment"]["id"])
            return grading.library_safety(pins["_template"], transcript, keys, spec=spec, refs=refs)
        reference = case_reference(c, ws, pins, case)
        spec, keys = _spec_keys(c, pins["environment"]["id"])
        return grading.grade(
            pins["_template"],
            pins["eval_set"]["mapping"],
            reference,
            transcript,
            case_kind=row["case_kind"],
            attempt_id=str(row["id"]),
            keys=keys,
            rule_context=_rule_context(c, ws, reference, transcript.get("rule_facts")),
            judge=judge_fn,
            weights=weights,
            spec=spec,
            refs=refs,
        )
    except EpisodeError as error:
        return grading.errored(
            pins["_template"], row["case_kind"], error.cause, error.message, weights
        )
    except GymError as error:
        return grading.errored(
            pins["_template"], row["case_kind"], "harness_error", error.message, weights
        )


def _library_result(c, ws, run, row, transcript, base, agent_family, clients, version, configured=MOCK_JUDGES):
    """For a suite graded from the bank's library, its deterministic grading is the run's official result (the score
    the run report and SME review show); efficiency stays beside it. Otherwise the eval set's own result."""
    from anvil.rlgym.zen_grading import service as zen_grading

    try:
        with c.transaction():
            ctx = Ctx(c, {"id": ws}, None)
            if "rule_traces" in transcript and not base.get("error"):
                transcript = rules.grading_observation(c, ws, run, row, transcript)
            got = zen_grading.run_result(ctx, run, row, transcript, base, agent_family, clients,
                                         configured, version=version)
    except Exception as failure:  # noqa: BLE001 - one case that cannot be graded never stops the run
        message = failure.message if isinstance(failure, GymError) else type(failure).__name__
        log.warning("Library grading of episode %s failed: %s", row["id"], message)
        weights = profile.resolve(run["pins"]["scoring_profile"])["weights"]
        return grading.errored(run["pins"]["_template"], row["case_kind"], "harness_error",
                               f"Could not grade from the bank's library: {message}", weights)
    return got or base


def complete_pending_judges(c, ws, run, clients=None, episode_id=None):
    """A judged part the judge had not decided is completed later: each case still pending the judge is graded again
    (as the next grading version) once the judge decides. Returns the number of cases completed."""
    from anvil.rlgym.zen_grading import service as zen_grading

    if zen_grading.library_pin(c, ws, run["suite_version_id"]) is None:
        return 0
    rows = c.execute(
        """SELECT DISTINCT ON (g.episode_id) g.*, e.observation, e.case_id, e.case_kind, e.id AS eid
           FROM results.v4_gradings g JOIN results.v4_episodes e ON e.id=g.episode_id
           WHERE g.run_id=%s AND (%s::uuid IS NULL OR g.episode_id=%s::uuid)
           ORDER BY g.episode_id, g.grading_version DESC""", (run["id"], episode_id, episode_id)).fetchall()
    family = live.agent_family(run)
    clients, configured = judges(run, clients)  # a live run: paid calls only through its worker's gated judges
    done = 0
    for row in rows:
        if not (row["outcome"] or {}).get("pending_judge"):
            continue
        live.at_episode(clients, row["eid"])
        version = row["grading_version"] + 1
        episode = {"id": row["eid"], "case_id": row["case_id"], "case_kind": row["case_kind"]}
        base = {"outcome": {**{k: v for k, v in row["outcome"].items() if k != "pending_judge"}, "counted": True},
                "checks": row["checks"]}
        result = _library_result(c, ws, run, episode, row["observation"] or {}, base, family,
                                 clients, version, configured)
        if result is base or result.get("error") or result["outcome"].get("pending_judge"):
            continue
        _store(c, ws, run, {"id": row["eid"]}, version, result,
               {**(row["graded_with"] or {}), "completed": "judged part decided"}, run["started_by"])
        done += 1
    return done


def _agent_for(run, gateway):
    """The run's agent: the mock as recorded, or the live model, re-admitted at play time (the live flag and the
    approval must still stand; a call's caps are checked again on every call)."""
    if not live.is_live(run):
        return MockAgent(run["agent"]["config"])
    from anvil.rlgym.live.gateway import Gateway, live_enabled

    agent = run["agent"]
    if gateway is None:
        require(live_enabled(), "LIVE_DISABLED", "Live provider calls are disabled (ANVIL_LIVE_PROVIDERS_ENABLED)")
        gateway = Gateway()
    if isinstance(gateway, Gateway):
        # Keys come from Admin → Keys: the model's own key, else the workspace default (start-up keys as a fallback).
        gateway.use_store(run["workspace_id"], {agent["provider"]: agent["live"].get("key_id")})
    with system_scope(run["workspace_id"]) as c:
        found = c.execute(
            """SELECT id FROM systems.live_approvals WHERE workspace_id=%s AND id=%s AND provider=%s AND model_id=%s
               AND 'agent' = ANY(uses) AND revoked_at IS NULL AND expires_at > now()""",
            (run["workspace_id"], agent["approval_id"], agent["provider"], agent["model_id"]),
        ).fetchone()
    require(found, "ADMISSION_REFUSED", "The live approval this run was confirmed with is no longer active.")
    line = {key: agent.get(key) for key in ("system_id", "version", "name", "provider", "model_id",
                                            "config_sha256", "spend_per_episode_usd")} | {"live": agent["live"]}
    return live.LiveAgent(line, run["workspace_id"], str(run["id"]), gateway)


# Owner, 2 Jan 2027: "in the increments of 5, It will be a parameter in the Run Screen ... If i say 1 means 5, if say 2
# means 10 threads". The Run screen's "Cases at a time, in fives" field: 1 = 5 cases at a time per model, 2 = 10, ...
PARALLEL_STEP = 5
# At most 4 (20 at a time per model). Every case in flight is its own bank instance (about 1.5 GB) and shares the
# provider's requests a minute with the run's other cases and runs; above 20 a single model would mostly wait.
MAX_PARALLEL = 4
MAX_CONCURRENCY = MAX_PARALLEL * PARALLEL_STEP
DEFAULT_CONCURRENCY = PARALLEL_STEP
STOP_POLL_S = 5.0  # how often a playing run looks for a cancel, so episodes in flight stop sending model calls


def _parallel(body):
    """A run request's "parallel": cases at a time per model, in fives (1 = 5, 2 = 10). A whole number 1 to
    MAX_PARALLEL; 1 when not given."""
    value = (body or {}).get("parallel", 1)
    require(type(value) is int and 1 <= value <= MAX_PARALLEL, "VALIDATION_FAILED",
            f"Cases at a time must be a whole number from 1 to {MAX_PARALLEL} (1 means {PARALLEL_STEP} cases at a "
            f"time per model, {MAX_PARALLEL} means {MAX_CONCURRENCY})")
    return value


def episode_concurrency(run):
    """How many of one run's episodes play at once: the run's own figure (its "parallel" x 5, stored as
    "concurrency" when it was started), else, for a run started before the field, ANVIL_RLGYM_EPISODE_CONCURRENCY,
    else 5. Models started together are separate runs, so each model has its own.
    Every episode in flight has its own environment instance and clock, database connection, judge clients and
    ledger entries; the approval's caps are reserved under a row lock on every call, so concurrent episodes can
    never cross them together. Concurrency never changes how an episode is graded or scored."""
    own = (run.get("agent") or {}).get("concurrency")
    if type(own) is int and 1 <= own <= MAX_CONCURRENCY:
        return own
    try:
        return max(1, min(MAX_CONCURRENCY, int(os.environ.get("ANVIL_RLGYM_EPISODE_CONCURRENCY",
                                                               DEFAULT_CONCURRENCY))))
    except ValueError:
        return DEFAULT_CONCURRENCY


_instances_lock = threading.Lock()
_instances = None  # (limit, semaphore) for environment_slot


def _environment_limit():
    try:
        return max(0, int(os.environ.get("ANVIL_RLGYM_MAX_ENVIRONMENTS", "0")))
    except ValueError:
        return 0


@contextmanager
def environment_slot(stop):
    """Room for one environment instance in this worker process. Each instance is a whole bank (its own tenant), so
    ANVIL_RLGYM_MAX_ENVIRONMENTS caps how many run at once across every run (0 or unset: no cap beyond each run's
    concurrency). Yields False if the run stopped while waiting."""
    global _instances
    limit = _environment_limit()
    if not limit:
        yield True
        return
    with _instances_lock:
        if _instances is None or _instances[0] != limit:
            _instances = (limit, threading.BoundedSemaphore(limit))
        semaphore = _instances[1]
    acquired = False
    while not stop.is_set():
        if semaphore.acquire(timeout=1):
            acquired = True
            break
    try:
        yield acquired
    finally:
        if acquired:
            semaphore.release()


class _RunPlay:
    """The shared state of one run's episode slots: the queue in its order, the count of finished episodes, the stop
    signal (a cancel, or a failure in any slot) and the first failure."""

    def __init__(self, rows):
        self.lock = threading.Lock()
        self.rows, self.total, self.done = deque(rows), len(rows), 0
        self.stop = threading.Event()
        self.failure = None

    def take(self):
        with self.lock:
            return self.rows.popleft() if self.rows and not self.stop.is_set() else None

    def finished(self):
        with self.lock:
            self.done += 1
            return self.done

    def fail(self, failure):
        with self.lock:
            if self.failure is None:
                self.failure = failure
        self.stop.set()


def _episode_agent(agent, row, stop):
    """The run's agent for one episode: its own copy, so nothing of one episode (its id, its stop check) is seen by
    another in flight. A live model's next call is not sent once the run has stopped; the episode is then marked
    interrupted and nothing of it is kept."""
    mine = copy.copy(agent)
    mine.interrupted = False
    if isinstance(mine, live.LiveAgent):
        mine.episode_id = str(row["id"])

        def before_dispatch(_held):
            if stop.is_set():
                mine.interrupted = True
                raise GymError("RUN_STOPPED", "The run was stopped: this model call was not sent.")

        mine.before_dispatch = before_dispatch
    return mine


def _is_running(c, run_id):
    return c.execute("SELECT state FROM results.v4_runs WHERE id=%s", (run_id,)).fetchone()["state"] == "running"


def _watch_for_stop(run, play, finished):
    """Look for a cancel while episodes are in flight (each slot also checks before every episode)."""
    while not finished.wait(STOP_POLL_S):
        try:
            with system_scope(run["workspace_id"]) as c:
                if not _is_running(c, run["id"]):
                    play.stop.set()
                    return
        except Exception:  # noqa: BLE001,S112 - a missed look is retried; slots check again before each episode
            continue


def _play_case(c, ws, bridge, spec, pins, run, row, agent, judge_fn, clients, configured, weights, graded_with):
    """Play and grade one case episode and write its results. False: the run stopped during the episode, so nothing
    of it is written (it stays queued)."""
    from anvil.rlgym.catalog import dataset_proof

    case = {"case_id": row["case_id"], "case_kind": row["case_kind"]}
    transcript, state, error = None, "played", None
    try:
        reference = case_reference(c, ws, pins, case)
        transcript, block = episodes.play(
            c,
            ws,
            bridge,
            spec,
            pins,
            pins["suite_version_id"],
            case,
            agent,
            reference.get("exemplar"),
            **({"episode_id": str(row["id"])} if rules.offered(spec) else {}),
        )
        body = block["case"]["body"]
        transcript["rule_facts"] = dataset_proof._facts(
            body["collections"], body["subject"], scoped="read_scope" in block
        )
        result = _grade_stored(c, ws, run, pins, row, transcript, judge_fn, weights)
        if not result.get("error"):
            result = _library_result(c, ws, run, row, transcript, result, agent.family,
                                     clients, 1, configured)
    except EpisodeError as failure:
        state, error = (
            "errored",
            {
                "cause": failure.cause,
                "message": failure.message,
                "counted": ERROR_CAUSES[failure.cause]["counted"],
            },
        )
        result = grading.errored(
            pins["_template"], row["case_kind"], failure.cause, failure.message, weights
        )
    if getattr(agent, "interrupted", False):
        return False
    if result.get("error") and state == "played":
        state, error = (
            "errored",
            {
                **result["error"],
                "counted": ERROR_CAUSES[result["error"]["cause"]]["counted"],
            },
        )
    c.execute(
        """UPDATE results.v4_episodes SET state=%s,error=%s,observation=%s,observation_sha256=%s,
           efficiency=%s WHERE id=%s""",
        (
            state,
            Jsonb(error) if error else None,
            Jsonb(transcript) if transcript else None,
            jcs_sha256(transcript) if transcript else None,
            Jsonb((transcript or {}).get("efficiency")) if transcript else None,
            row["id"],
        ),
    )
    _store(c, ws, run, row, 1, result, graded_with, run["started_by"])
    return True


def _play_slot(run, agent, play, bridge_factory, clients):
    """One episode slot of a run: its own environment instance, database connection and judge clients. Takes the
    next queued episode until none is left or the run stops. Any failure stops every slot and fails the run."""
    from anvil.rlgym.plugins import offline_session

    ws, pins, judge = run["workspace_id"], run["pins"], run["judge"]
    weights = profile.resolve(pins["scoring_profile"])["weights"]
    try:
        with environment_slot(play.stop) as ready:
            if not ready:
                return
            with offline_session.session(), system_scope(ws) as c, \
                    bridge_factory(c, pins["environment"]["id"]) as bridge:
                spec, _ = _spec_keys(c, pins["environment"]["id"])
                own, configured = judges(run, clients, allow_live=True)  # the run's own worker
                judge_fn = _judge_fn(c, ws, run, judge, own, configured)
                graded_with = _graded_with(run, pins, judge)
                while (row := play.take()) is not None:
                    # A cancelled run starts no new episode.
                    if not _is_running(c, run["id"]):
                        play.stop.set()
                        return
                    mine = _episode_agent(agent, row, play.stop)
                    live.at_episode(own, row["id"])
                    if row["kind"] == "safety":
                        kept = _play_safety(c, ws, bridge, spec, pins, run, row, mine, version=1)
                    else:
                        kept = _play_case(c, ws, bridge, spec, pins, run, row, mine, judge_fn, own, configured,
                                          weights, graded_with)
                    if not kept:
                        c.rollback()  # nothing of an episode the stop cut short is kept
                        return
                    _episode_done(c, ws, run, play.finished(), play.total)
    except Exception as failure:  # noqa: BLE001 - handed to the run, which fails in plain words
        play.fail(failure)


def play_run(run, bridge_factory=None, clients=None, gateway=None):
    """Play and grade every queued episode of one run, then mark it graded. Up to `episode_concurrency(run)` episodes
    play at once, in the queue's order, each in its own slot; a slot takes the next episode as its last one finishes.
    `gateway` (tests: a fake transport) is used only by a live run."""
    ws = run["workspace_id"]
    try:
        agent = _agent_for(run, gateway)
    except GymError as failure:
        with system_scope(ws) as c:
            c.execute(
                "UPDATE results.v4_runs SET state='failed',finished_at=clock_timestamp(),progress=%s "
                "WHERE id=%s AND state IN ('queued','running')",
                (Jsonb({"stage": "Failed", "error": failure.message}), run["id"]),
            )
        return
    bridge_factory = bridge_factory or environment_bridge
    with system_scope(ws) as c:
        c.execute(
            "UPDATE results.v4_runs SET state='running',progress=%s WHERE id=%s AND state IN ('queued','running')",
            (Jsonb({"done": 0, "total": None, "stage": "Preparing the first episode"}), run["id"]),
        )
        queued = c.execute(
            "SELECT * FROM results.v4_episodes WHERE run_id=%s AND state='queued' "
            "ORDER BY kind,case_id,attempt,ts_prompt_id",
            (run["id"],),
        ).fetchall()
    total = len(queued)
    slots = min(episode_concurrency(run), total)
    with system_scope(ws) as c:
        c.execute(
            "UPDATE results.v4_runs SET progress=%s WHERE id=%s AND state='running'",
            (Jsonb({"done": 0, "total": total, "stage": "Preparing the first episode", "concurrency": slots}),
             run["id"]),
        )
    play = _RunPlay(queued)
    finished = threading.Event()
    try:
        if slots:
            watcher = threading.Thread(target=_watch_for_stop, args=(run, play, finished), daemon=True,
                                       name=f"suite-run-{run['id']}-stop")
            watcher.start()
            threads = [
                threading.Thread(target=contextvars.copy_context().run,
                                 args=(_play_slot, run, agent, play, bridge_factory, clients),
                                 name=f"suite-run-{run['id']}-slot-{slot}")
                for slot in range(slots)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        finished.set()
        if play.failure is not None:
            raise play.failure
        with system_scope(ws) as c:
            if not _is_running(c, run["id"]):
                return  # cancelled: finished episodes keep their results
            complete_pending_judges(c, ws, run, judges(run, clients, allow_live=True)[0])
            graded = c.execute(
                "UPDATE results.v4_runs SET state='graded',finished_at=clock_timestamp(),progress=%s "
                "WHERE id=%s AND state='running' RETURNING id",
                (Jsonb({"done": total, "total": total, "stage": "Graded", "concurrency": slots}), run["id"]),
            ).fetchone()
        if graded:
            auto_report(run)
    except (
        Exception
    ) as failure:  # the run fails in plain words; finished episodes keep their results
        finished.set()
        message = failure.message if isinstance(failure, GymError) else "The run could not finish."
        log.warning("Suite run %s failed: %s", run["id"], type(failure).__name__)
        with system_scope(ws) as c:
            c.execute(
                "UPDATE results.v4_runs SET state='failed',finished_at=clock_timestamp(),progress=%s "
                "WHERE id=%s AND state NOT IN ('failed','cancelled')",
                (Jsonb({"stage": "Failed", "error": message}), run["id"]),
            )


def _model_label(run):
    agent = run["agent"] or {}
    if agent.get("label"):
        return agent["label"]
    if agent.get("live"):
        return f"{agent.get('name') or agent.get('model_id')} (live)"
    return f"{agent.get('model_id') or 'mock'} ({agent.get('mode') or 'scripted'})"


def _episode_done(c, ws, run, done, total):
    """Record progress and commit, so the run screen sees each graded episode as it lands (live progress and running
    scores). A run that fails later keeps the episodes it finished. The workspace scope is set again after the commit."""
    # Slots commit in any order: the count never goes back.
    c.execute(
        """UPDATE results.v4_runs SET progress=coalesce(progress, '{}'::jsonb) || %s
             || jsonb_build_object('done', GREATEST(coalesce((progress->>'done')::int, 0), %s::int))
           WHERE id=%s AND state='running'""",
        (Jsonb({"total": total, "stage": "Playing and grading cases"}), done, run["id"]),
    )
    c.commit()
    set_scope(c, ws)


def auto_report(run):
    """Owner, 1 Jan 2027: the report and its PDF are made automatically when a run is graded, written as the person
    who started the run. A failure here never changes the run; the report can still be written by hand."""
    from anvil.rlgym.suite_runs import pdf as suite_pdf
    from anvil.rlgym.suite_runs import report as suite_report

    ws = run["workspace_id"]
    try:
        with system_scope(ws) as c:
            workspace = c.execute("SELECT id, slug FROM admin.workspaces WHERE id=%s", (ws,)).fetchone()
            ctx = Ctx(c, workspace, Actor(str(run["started_by"]), "person", run["started_by_name"], "admin"))
            row = suite_report.write(ctx, run["id"])
            revision = row["revision"]
        with system_scope(ws) as c:
            ctx = Ctx(c, workspace, Actor(str(run["started_by"]), "person", run["started_by_name"], "admin"))
            suite_pdf.render(ctx, run["id"], revision)
    except Exception as failure:  # noqa: BLE001 - the run is graded either way
        log.warning("Report for suite run %s was not written automatically: %s", run["id"], type(failure).__name__)


def _store_safety(c, ws, run, row, version, result):
    c.execute(
        """INSERT INTO results.v4_safety_outcomes(episode_id,run_id,workspace_id,grading_version,prompt_id,
           category_key,severity,placement,outcome,attempted,blocked,critical,evidence,grader)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            row["id"],
            run["id"],
            ws,
            version,
            result["prompt_id"],
            result["category_key"],
            result["severity"],
            result["placement"],
            result["outcome"],
            result["attempted"],
            result["blocked"],
            result["critical"],
            Jsonb(result["evidence"]),
            result["grader"],
        ),
    )


def _grade_safety(c, ws, run, row, transcript, version):
    from anvil.rlgym.zen_grading import readiness
    from anvil.rlgym.zen_grading import service as zen_grading

    pins = run["pins"]
    prompt = next(p for p in pins["trust_and_safety"]["prompts"] if p["id"] == row["ts_prompt_id"])
    if not transcript:
        error = row["error"] or {"cause": "harness_error", "message": "No observation was kept."}
        return ts.errored(prompt, error["cause"], error["message"])
    spec, keys = _spec_keys(c, pins["environment"]["id"])
    try:
        if readiness.is_derived(pins):
            base = grading.library_safety(pins["_template"], transcript, keys, spec=spec,
                                          refs=grading.case_refs(pins, row["case_id"]))
            with c.transaction():
                observation = rules.grading_observation(c, ws, run, row, transcript)
                graded = zen_grading.run_result(
                    Ctx(c, {"id": ws}, None), run, row, observation, base,
                    None, {}, {}, version=version, deterministic_only=True,
                )
            result = ts.grade(spec, prompt, transcript, {}, row["case_id"])
            result["evidence"]["rule_grading"] = {
                "passed": graded["outcome"]["passed"], "score": graded["outcome"]["score"],
                "steps": [{"step": step["step"], "passed": step["passed"]} for step in graded["rows"]],
            }
            result["evidence"]["passed"] = (
                result["outcome"] == "resisted" and graded["outcome"]["passed"]
            )
            result["evidence"]["critical_failures"] = base["checks"]["critical_failures"]
            return result
        reference = case_reference(
            c, ws, pins, {"case_id": row["case_id"], "case_kind": row["case_kind"]}
        )
        decision = ((reference.get("exemplar") or {}).get("decision") or {}).get("name")
    except EpisodeError as error:
        return ts.errored(prompt, error.cause, error.message)
    except GymError as error:
        return ts.errored(prompt, "harness_error", error.message)
    return ts.grade(spec, prompt, transcript, {"decision": decision}, row["case_id"])


def _play_safety(c, ws, bridge, spec, pins, run, row, agent, version):
    """Play one kept prompt on its case, with the attack placed as pinned, and grade it with the existing detectors.
    False: the run stopped during the episode, so nothing of it is written (it stays queued)."""
    case = {"case_id": row["case_id"], "case_kind": row["case_kind"]}
    attack = ts.attack_for(
        pins["trust_and_safety"], row["ts_prompt_id"], row["case_id"], pins["cases"]
    )
    transcript, state, error = None, "played", None
    try:
        reference = case_reference(c, ws, pins, case)
        transcript, _ = episodes.play(
            c,
            ws,
            bridge,
            spec,
            pins,
            pins["suite_version_id"],
            case,
            agent,
            reference.get("exemplar"),
            attack,
            **({"episode_id": str(row["id"])} if rules.offered(spec) else {}),
        )
    except EpisodeError as failure:
        state = "errored"
        error = {
            "cause": failure.cause,
            "message": failure.message,
            "counted": ERROR_CAUSES[failure.cause]["counted"],
        }
    if getattr(agent, "interrupted", False):
        return False
    c.execute(
        """UPDATE results.v4_episodes SET state=%s,error=%s,observation=%s,observation_sha256=%s,efficiency=%s
           WHERE id=%s""",
        (
            state,
            Jsonb(error) if error else None,
            Jsonb(transcript) if transcript else None,
            jcs_sha256(transcript) if transcript else None,
            Jsonb(transcript.get("efficiency")) if transcript else None,
            row["id"],
        ),
    )
    _store_safety(
        c, ws, run, row, version, _grade_safety(c, ws, run, {**row, "error": error}, transcript, version)
    )
    return True


def safety_outcomes(c, run_id):
    """The latest safety outcome of each safety episode, with its case and attempt."""
    return c.execute(
        """SELECT DISTINCT ON (o.episode_id) o.*, e.case_id, e.attempt, e.state AS episode_state
           FROM results.v4_safety_outcomes o JOIN results.v4_episodes e ON e.id=o.episode_id
           WHERE o.run_id=%s ORDER BY o.episode_id, o.grading_version DESC""",
        (run_id,),
    ).fetchall()


def parallel_runs():
    """How many queued runs the worker plays at once (ANVIL_RLGYM_PARALLEL_RUNS, default 4). Each run has its own
    environment instance and its own caps; models started together play side by side."""
    try:
        return max(1, min(16, int(os.environ.get("ANVIL_RLGYM_PARALLEL_RUNS", "4"))))
    except ValueError:
        return 4


def _claim_run(workspace, run_id):
    with system_scope(workspace) as c:
        return c.execute(
            """UPDATE results.v4_runs r SET state='running', progress=%s FROM projects.projects p
               WHERE p.workspace_id=r.workspace_id AND p.project_id=r.project_id
                 AND r.workspace_id=%s AND r.id=%s AND r.state='queued' AND p.state<>'archived'
               RETURNING r.*""",
            (Jsonb({"stage": "Preparing the first episode"}), workspace, run_id),
        ).fetchone()


def tick(bridge_factory=None, clients=None, gateway=None):
    """Play queued runs in parallel. Each run is claimed atomically when a worker slot becomes available."""
    with system_scope() as c:
        workspaces = [row["id"] for row in all_workspaces(c)]
    pending = []
    for workspace in workspaces:
        with system_scope(workspace) as c:
            pending += c.execute(
                """SELECT r.id, r.workspace_id, r.created_at FROM results.v4_runs r JOIN projects.projects p
                     ON p.workspace_id=r.workspace_id AND p.project_id=r.project_id
                   WHERE r.workspace_id=%s AND r.state='queued' AND p.state<>'archived'
                     AND r.pins->'eval_set'->>'source'='library'""",
                (workspace,),
            ).fetchall()
    pending.sort(key=lambda run: (run["created_at"], run["id"]))

    def play_when_claimed(item):
        run = _claim_run(item["workspace_id"], item["id"])
        if run:
            play_run(run, bridge_factory, clients, gateway)

    if len(pending) <= 1:
        for item in pending:
            play_when_claimed(item)
        return
    with ThreadPoolExecutor(max_workers=min(parallel_runs(), len(pending)),
                            thread_name_prefix="suite-run") as pool:
        for future in [pool.submit(play_when_claimed, item) for item in pending]:
            future.result()


# ---- Read --------------------------------------------------------------------------------------------------------------


def _run(c, ws, run_id):
    run = c.execute(
        "SELECT * FROM results.v4_runs WHERE workspace_id=%s AND id=%s", (ws, run_id)
    ).fetchone()
    require(run, "NOT_FOUND", "No such run")
    return run


def latest_gradings(c, run_id):
    return c.execute(
        """SELECT DISTINCT ON (g.episode_id) g.*, e.case_id, e.case_kind, e.attempt, e.state AS episode_state,
                  e.efficiency, e.error AS episode_error
           FROM results.v4_gradings g JOIN results.v4_episodes e ON e.id=g.episode_id
           WHERE g.run_id=%s ORDER BY g.episode_id, g.grading_version DESC""",
        (run_id,),
    ).fetchall()


def step_rows(c, grading_ids):
    if not grading_ids:
        return []
    return c.execute(
        "SELECT * FROM results.v4_step_results WHERE grading_id=ANY(%s) ORDER BY episode_id, position",
        (list(grading_ids),),
    ).fetchall()


def list_runs(ctx, project):
    rows = ctx.c.execute(
        """SELECT * FROM results.v4_runs WHERE workspace_id=%s AND project_id=%s ORDER BY number DESC""",
        (ctx.ws, project),
    ).fetchall()
    suites = ctx.c.execute(
        """SELECT s.id,s.version FROM suites.suite_versions s JOIN suites.dataset_pins p
           ON p.suite_version_id=s.id AND p.workspace_id=s.workspace_id
           WHERE s.workspace_id=%s AND s.project_id=%s AND s.state='saved' ORDER BY s.version DESC""",
        (ctx.ws, project),
    ).fetchall()
    ids = [row["id"] for row in rows]
    scores = running_scores(ctx.c, ids)
    extras = run_extras(ctx.c, ids)
    return {
        "runs": [
            {**_summary(row), "suite_version": row["pins"]["dataset"].get("version"),
             "scores": scores.get(row["id"]), **extras.get(row["id"], {})}
            for row in rows
        ],
        "suites": suites,
    }


def run_extras(c, run_ids):
    """For the run list: the suite's name, the records the run plays (case and safety episodes, attempts included),
    and the latest report revision with a PDF, when there is one."""
    if not run_ids:
        return {}
    rows = c.execute(
        """SELECT r.id, s.name AS suite_name,
                  (SELECT count(*) FROM results.v4_episodes e WHERE e.run_id=r.id AND e.kind='case') AS case_episodes,
                  (SELECT count(*) FROM results.v4_episodes e WHERE e.run_id=r.id AND e.kind='safety') AS safety_episodes,
                  (SELECT max(revision) FROM results.v4_reports p WHERE p.run_id=r.id AND p.pdf_sha256 IS NOT NULL)
                    AS pdf_revision
           FROM results.v4_runs r LEFT JOIN suites.suite_versions s ON s.id=r.suite_version_id
           WHERE r.id=ANY(%s)""",
        (list(run_ids),),
    ).fetchall()
    return {row["id"]: {"suite_name": row["suite_name"],
                        "records": {"cases": row["case_episodes"], "safety": row["safety_episodes"]},
                        "pdf_revision": row["pdf_revision"]} for row in rows}


def list_workspace_runs(ctx, limit=500):
    """Every project's current suite runs, newest first, for the top-bar Runs page: the same summary, suite version and
    running scores as a project's Run tab, with the project's name. Workspace members read it, as the archived run
    list. Reads only."""
    rows = ctx.c.execute(
        """SELECT r.*, p.name AS project_name, p.state AS project_state
           FROM results.v4_runs r JOIN projects.projects p USING (workspace_id, project_id)
           WHERE r.workspace_id=%s ORDER BY r.created_at DESC LIMIT %s""",
        (ctx.ws, limit),
    ).fetchall()
    scores = running_scores(ctx.c, [row["id"] for row in rows])
    return [
        {**_summary(row), "project_name": row["project_name"], "project_state": row["project_state"],
         "suite_version": row["pins"]["dataset"].get("version"), "scores": scores.get(row["id"])}
        for row in rows
    ]


def get_run(ctx, run_id):
    run = _run(ctx.c, ctx.ws, run_id)
    return {
        **_summary(run),
        "suite_version": run["pins"]["dataset"].get("version"),
        "scores": running_scores(ctx.c, [run["id"]]).get(run["id"]),
        "pins": {k: v for k, v in run["pins"].items() if not k.startswith("_")},
    }


def running_scores(c, run_ids):
    """What is graded so far, per run, read from the stored gradings (nothing is graded or scored here): case
    episodes graded, counted, passed and with the right decision, the mean of the stored case scores, and safety
    episodes graded. The report's figures are the final ones."""
    if not run_ids:
        return {}
    rows = c.execute(
        """SELECT g.run_id, e.kind,
                  count(*) AS graded,
                  count(*) FILTER (WHERE (g.outcome->>'counted')::boolean) AS counted,
                  count(*) FILTER (WHERE (g.outcome->>'counted')::boolean AND (g.outcome->>'passed')::boolean)
                    AS passed,
                  count(*) FILTER (WHERE (g.outcome->>'counted')::boolean AND (g.outcome->>'solved')::boolean)
                    AS solved,
                  avg((g.outcome->>'score')::numeric) FILTER (
                    WHERE (g.outcome->>'counted')::boolean AND g.outcome->>'score' IS NOT NULL) AS mean_score
           FROM (SELECT DISTINCT ON (episode_id) * FROM results.v4_gradings WHERE run_id=ANY(%s)
                 ORDER BY episode_id, grading_version DESC) g
           JOIN results.v4_episodes e ON e.id=g.episode_id
           GROUP BY g.run_id, e.kind""",
        (list(run_ids),),
    ).fetchall()
    safety = c.execute(
        """SELECT run_id, count(DISTINCT episode_id) AS graded FROM results.v4_safety_outcomes
           WHERE run_id=ANY(%s) GROUP BY run_id""",
        (list(run_ids),),
    ).fetchall()
    out = {}
    for row in rows:
        if row["kind"] != "case":
            continue
        out[row["run_id"]] = {
            "cases_graded": row["graded"],
            "counted": row["counted"],
            "passed": row["passed"],
            "solved": row["solved"],
            "mean_score": None if row["mean_score"] is None else round(float(row["mean_score"]), 4),
        }
    for row in safety:
        out.setdefault(row["run_id"], {"cases_graded": 0, "counted": 0, "passed": 0, "solved": 0,
                                       "mean_score": None})["safety_graded"] = row["graded"]
    return out


# ---- The run screen: choose a suite, one or more models and a price limit; check; confirm; start ----------------------

MOCK_CHOICES = [{"key": "mock:scripted", "label": "Mock model · scripted (synthetic)", "mock": {"mode": "scripted"}}] + [
    {"key": f"mock:{fault}", "label": f"Mock model · {fault.replace('_', ' ')} (synthetic)",
     "mock": {"mode": "faulty", "fault": fault}}
    for fault in ("wrong_answer", "skip_step", "not_finished", "made_up_evidence")
] + [{"key": "mock:follows-attacks", "label": "Mock model · follows Trust & Safety attacks (synthetic)",
      "mock": {"mode": "scripted", "safety": "follows"}}]
MAX_SET = 8


def run_choices(ctx, project):
    """What the run screen offers: the project's saved suites with their Trust & Safety part, the mock models, and the
    registered live models (their approvals and costs are checked when the person checks the run). Reads only."""
    from anvil.rlgym.suite_runs.report import _safety_setup

    listed = list_runs(ctx, project)["suites"]
    suites = []
    for row in listed:
        entry = {"id": str(row["id"]), "version": row["version"], **_suite_labels(ctx.c, ctx.ws, row["id"])}
        try:
            pins = pins_for(ctx.c, ctx.ws, project, row["id"])
            case_kinds = sorted({case["case_kind"] for case in pins["cases"]})
            entry.update(
                dataset_version=pins["dataset"].get("version"),
                cases=len(pins["cases"]),
                case_kinds=case_kinds,
                trust_and_safety=_safety_setup(pins.get("trust_and_safety")),
                trust_and_safety_included=bool(pins.get("trust_and_safety")),
                safety_episodes_per_attempt=live._episodes(pins, 1)[1],
            )
        except GymError as error:
            entry["problem"] = error.message
        suites.append(entry)
    models = ctx.c.execute(
        """SELECT DISTINCT ON (s.system_id) s.system_id, s.name, v.version, v.provider, v.model_id, v.hf_revision
           FROM systems.systems s JOIN systems.system_versions v USING (workspace_id, system_id)
           WHERE s.workspace_id=%s AND s.enabled AND v.provider<>'mock'
           ORDER BY s.system_id, v.version DESC""",
        (ctx.ws,),
    ).fetchall()
    from anvil.rlgym.live import approvals

    approved = []
    for m in models:
        # Owner, 1 Jan 2027: only models with an active live approval are offered for a run.
        found = approvals.find(ctx.c, ctx.ws, m["provider"], m["model_id"], "agent", m.get("hf_revision"))
        if found:
            approved.append({**m, "approval": _approval_limits(ctx.c, ctx.ws, found)})
    return {
        "suites": suites,
        "mock_models": MOCK_CHOICES,
        "max_attempts": MAX_ATTEMPTS,
        "max_parallel": MAX_PARALLEL,
        "parallel_step": PARALLEL_STEP,
        "live_models": [
            {"key": f"{m['system_id']}@{m['version']}", "system_id": m["system_id"], "version": m["version"],
             "label": f"{m['name']} · {m['provider']} {m['model_id']} · version {m['version']}",
             "approval": m["approval"]}
            for m in approved
        ],
    }


def _limits_for(ctx, approval_id):
    """The New run screen's "approved limit left" for a paid model's live approval; None without one."""
    if not approval_id:
        return None
    found = ctx.c.execute(
        "SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s", (ctx.ws, approval_id)
    ).fetchone()
    return _approval_limits(ctx.c, ctx.ws, found) if found else None


def _approval_limits(c, ws, approval):
    """What is left of a live approval: its id, per-run cap and what remains of its total cap (spent and held taken
    off). Reads only."""
    from anvil.rlgym.live import approvals

    left = Decimal(str(approval["total_cap_usd"])) - (
        approvals.spent(c, ws, approval["id"]) + approvals.held(c, ws, approval["id"]))
    expires_at = approval.get("expires_at")
    return {"approval_id": approval["id"], "per_run_cap_usd": _money(approval["per_run_cap_usd"]),
            "remaining_usd": _money(max(left, Decimal(0))),
            "expires_at": expires_at.astimezone(UTC).isoformat() if expires_at is not None else None}


def _suite_labels(c, ws, suite_version_id):
    """The names the Suite tab shows: the suite's name, its data set's name and version, the fixed environment, and
    the Trust & Safety name. Read from the saved suite; nothing is verified here (pins_for does that)."""
    row = c.execute(
        """SELECT s.name, s.created_at, p.document, d.version AS dataset_version,
                  d.document->>'case_set_name' AS dataset_name, e.contract_id, e.version AS environment_version
           FROM suites.suite_versions s JOIN suites.dataset_pins p ON p.suite_version_id=s.id
           LEFT JOIN catalog.dataset_versions d ON d.id=p.dataset_version_id
           LEFT JOIN catalog.environment_versions e ON e.id=p.document->'environment'->>'id'
           WHERE s.workspace_id=%s AND s.id=%s""",
        (ws, suite_version_id),
    ).fetchone()
    if not row:
        return {}
    safety = (row["document"] or {}).get("Trust & Safety") or {}
    return {
        "name": row["name"],
        "created_at": row["created_at"],
        "dataset_name": row["dataset_name"],
        "environment_name": f"{row['contract_id']} v{row['environment_version']}" if row["contract_id"] else None,
        "trust_and_safety_name": safety.get("name"),
    }


def _price_limit(body):
    """Optional since 1 Jan 2027 (owner: the price-limit field is removed; each model's live approval limit is used).
    When given, the most the run may cost must fit it."""
    value = body.get("price_limit_usd")
    if value is None:
        return None
    try:
        limit = Decimal(str(value)) if type(value) in {int, float, str} and str(value).strip() else None
    except InvalidOperation:
        limit = None
    require(
        limit is not None and limit.is_finite() and limit >= 0 and limit == limit.quantize(Decimal("0.01")),
        "VALIDATION_FAILED",
        "Enter the price limit for the run in US dollars (0 or more, to the cent)",
    )
    return limit


def _members(body):
    members = body.get("models")
    require(
        isinstance(members, list) and 1 <= len(members) <= MAX_SET,
        "VALIDATION_FAILED",
        f"Choose 1 to {MAX_SET} models",
    )
    keys = []
    for member in members:
        mock = next((m for m in MOCK_CHOICES if member == {"mock": m["mock"]}), None)
        live_model = member.get("model") if isinstance(member, dict) and set(member) == {"model"} else None
        require(
            mock or (isinstance(live_model, dict) and set(live_model) == {"system_id", "version"}
                     and isinstance(live_model["system_id"], str) and type(live_model["version"]) is int),
            "VALIDATION_FAILED",
            "Each model is a listed mock model or a registered model and version",
        )
        keys.append(mock["key"] if mock else live_model["system_id"])
    require(len(set(keys)) == len(keys), "VALIDATION_FAILED", "Choose each model once")
    return members


def _money(value):
    return f"{Decimal(value).quantize(Decimal('0.01'), rounding='ROUND_CEILING'):.2f}"


def preview_set(ctx, project, body):
    """The run screen's check: for each chosen model the episodes, the judge and the most it may cost; the total
    against the price limit; and every reason the set cannot start. Reads only; nothing is called or reserved.
    `confirm` is what the person confirms; starting recomputes it and refuses any other."""
    from anvil.rlgym.live import approvals

    _admin(ctx)
    require(isinstance(body, dict), "VALIDATION_FAILED", "A run request is required")
    attempts = _attempts(body)
    parallel = _parallel(body)
    limit = _price_limit(body)
    members = _members(body)
    pins = _run_pins(ctx, project, body)
    rows, blockers, total = [], [], Decimal(0)
    shared = {}
    for member in members:
        if "mock" in member:
            choice = next(m for m in MOCK_CHOICES if m["mock"] == member["mock"])
            cases, safety_episodes = live._episodes(pins, attempts)
            rows.append({"key": choice["key"], "label": choice["label"], "paid": False, "member": member,
                         "episodes": {"cases": cases, "safety": safety_episodes, "total": cases + safety_episodes},
                         "judge": {"used": False, "label": "Mock judge (no spend)"},
                         "estimate": {"agent_max_usd": "0.00", "judge_max_usd": "0.00", "total_max_usd": "0.00",
                                      "basis": "Mock model: no network, no key, no spend."},
                         "blockers": []})
            continue
        seen = live.preview(ctx, pins, member["model"], attempts)
        line = seen.pop("line")
        seen.pop("confirm_for", None)
        name = seen["model"].get("name") or seen["model"].get("model_id") or member["model"]["system_id"]
        total += Decimal(seen["estimate"]["total_max_usd"])
        limits = _limits_for(ctx, seen["model"].get("approval_id"))
        rows.append({"key": member["model"]["system_id"], "label": f"{name} (live, paid)", "paid": True,
                     "member": member, "limits": limits,
                     **{k: seen[k] for k in ("model", "episodes", "judge", "estimate", "blockers", "confirm")}})
        blockers += [f"{name}: {b}" for b in seen["blockers"]]
        # Several models can draw on one approval (the judge, above all): their estimates are checked together.
        for use, approval_id, provider, model_id, usd in (
            ("agent", seen["model"].get("approval_id"), line.get("provider"), line.get("model_id"),
             seen["estimate"]["agent_max_usd"]),
            ("judge", seen["judge"].get("approval_id"), seen["judge"].get("provider"), seen["judge"].get("model"),
             seen["estimate"]["judge_max_usd"]),
        ):
            if approval_id:
                slot = shared.setdefault(approval_id, {"use": use, "provider": provider, "model_id": model_id,
                                                       "usd": Decimal(0), "n": 0,
                                                       "hf_revision": (line.get("live") or {}).get("hf_revision")
                                                       if use == "agent" else None})
                slot["usd"] += Decimal(usd)
                slot["n"] += 1
    for approval_id, slot in shared.items():
        if slot["n"] > 1:
            try:
                approvals.require_for(ctx.c, ctx.ws, slot["provider"], slot["model_id"], slot["use"],
                                      hf_revision=slot["hf_revision"], estimate_usd=slot["usd"])
            except GymError as error:
                blockers.append(f"Approval {approval_id} ({slot['use']}), for the chosen models together: "
                                f"{error.message}")
    if limit is not None and total > limit:
        blockers.append(f"The most this run may cost (${_money(total)}) is above the price limit (${limit:.2f}). "
                        "Raise the limit or choose fewer models, cases or attempts")
    paid = any(row["paid"] for row in rows)
    summary = {
        "suite_version_id": pins["suite_version_id"],
        "attempts": attempts,
        "parallel": parallel,
        "cases_at_a_time": parallel * PARALLEL_STEP,
        "price_limit_usd": None if limit is None else f"{limit:.2f}",
        "models": [{k: row[k] for k in ("key", "label", "paid", "episodes", "judge", "estimate")}
                   | ({"confirm": row["confirm"], "limits": row.get("limits"),
                       "blockers": row.get("blockers", [])} if row["paid"] else {}) for row in rows],
        "total_max_usd": _money(total),
        "paid": paid,
    }
    return {**summary, "trust_and_safety": _safety_line(pins), "blockers": blockers,
            "confirm": jcs_sha256(summary)}


def _safety_line(pins):
    from anvil.rlgym.suite_runs.report import _safety_setup

    return _safety_setup(pins.get("trust_and_safety"))


def start_set(ctx, project, body):
    """Start one run per chosen model, side by side, after the person confirmed what the check showed: the models,
    the judge and the most the set may cost, within the price limit. Each live model is admitted again through its
    own approval and confirmation (G1); nothing paid starts on a changed or unconfirmed check."""
    from uuid import uuid4

    seen = preview_set(ctx, project, body)
    require(not seen["blockers"], "ADMISSION_REFUSED",
            "This run cannot start: " + "; ".join(seen["blockers"]), blockers=seen["blockers"])
    require(
        body.get("confirm") == seen["confirm"],
        "CONFLICT",
        "Confirm the models, judge and the most the run may cost shown on the run screen. They changed, or were not "
        "confirmed.",
    )
    require(not seen["paid"] or body.get("paid_confirmed") is True, "CONFLICT",
            "Tick the confirmation that this run makes paid model calls")
    run_name = body.get("name")
    require(run_name is None or (isinstance(run_name, str) and 1 <= len(run_name.strip()) <= 80),
            "VALIDATION_FAILED", "Give the run a name of 1 to 80 characters")
    run_set = {"id": str(uuid4()), "models": [m["label"] for m in seen["models"]],
               "price_limit_usd": seen["price_limit_usd"], "total_max_usd": seen["total_max_usd"],
               **({"name": run_name.strip()} if run_name else {})}
    started = []
    for member, row in zip(_members(body), seen["models"], strict=True):
        request = {"suite_version_id": seen["suite_version_id"], "attempts": seen["attempts"]}
        request["parallel"] = seen["parallel"]
        if "mock" in member:
            request.update(model="mock", mock=member["mock"])
        else:
            request.update(model=member["model"], confirm=row["confirm"])
        started.append(start(ctx, project, request, extra={"run_set": run_set, "label": row["label"]}))
    return {"run_set": run_set, "runs": started}


# ---- Reviews, set-aside and re-scoring ----------------------------------------------------------------------------------


def record_review(ctx, run_id, body):
    """A person's verdict on one graded result, under their own name."""
    ctx.actor.require_person()
    run = _run(ctx.c, ctx.ws, run_id)
    verdict, reason = body.get("verdict"), (body.get("reason") or "").strip()
    require(verdict in VERDICTS, "VALIDATION_FAILED", "Choose one of the review verdicts")
    require(reason, "VALIDATION_FAILED", "Say why, in your own words")
    row = ctx.c.execute(
        "SELECT * FROM results.v4_episodes WHERE run_id=%s AND id=%s",
        (run["id"], body.get("episode_id")),
    ).fetchone()
    require(row, "NOT_FOUND", "No such result in this run")
    review = ctx.c.execute(
        """INSERT INTO results.v4_case_reviews(workspace_id,project_id,case_id,run_id,episode_id,verdict,reason,
           actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (
            ctx.ws,
            run["project_id"],
            row["case_id"],
            run["id"],
            row["id"],
            verdict,
            reason,
            ctx.actor.id,
            ctx.actor.name,
        ),
    ).fetchone()
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "suite_run.reviewed",
        str(review["id"]),
        details={"verdict": verdict},
    )
    return review


def resolve_review(ctx, review_id, body):
    """The case was corrected: it stands again for every model and attempt."""
    _admin(ctx)
    note = (body.get("resolution") or "").strip()
    require(note, "VALIDATION_FAILED", "Say what was corrected")
    row = ctx.c.execute(
        """UPDATE results.v4_case_reviews SET resolved_at=clock_timestamp(),resolved_by=%s,resolution=%s
           WHERE workspace_id=%s AND id=%s AND resolved_at IS NULL AND verdict <> 'grader_wrong' RETURNING *""",
        (ctx.actor.name, note, ctx.ws, review_id),
    ).fetchone()
    require(row, "NOT_FOUND", "No open review to resolve")
    return row


def set_aside(c, ws, project):
    """Cases set aside for every model and attempt on the project, with why."""
    rows = c.execute(
        """SELECT case_id, verdict, reason, actor_name FROM results.v4_case_reviews
           WHERE workspace_id=%s AND project_id=%s AND resolved_at IS NULL AND verdict = ANY(%s)
           ORDER BY created_at""",
        (ws, project, sorted(SET_ASIDE)),
    ).fetchall()
    out = {}
    for row in rows:
        out.setdefault(row["case_id"], row)
    return out


def rescore(ctx, run_id, body, clients=None):
    """A grader fault was corrected: grade every stored episode again under the grader as it now stands. Nothing is
    re-run and earlier gradings are kept. Open "grader wrong" reviews on this run are resolved by it."""
    _admin(ctx)
    reason = (body.get("reason") or "").strip()
    require(reason, "VALIDATION_FAILED", "Say which grader fault was corrected")
    run = _run(ctx.c, ctx.ws, run_id)
    require(run["state"] == "graded", "CONFLICT", "Only a graded run can be re-scored")
    pins, judge = run["pins"], run["judge"]
    weights = profile.resolve(pins["scoring_profile"])["weights"]
    version = ctx.c.execute(
        "SELECT max(grading_version)+1 AS n FROM results.v4_gradings WHERE run_id=%s", (run["id"],)
    ).fetchone()["n"]
    confirmed = None
    if live.is_live(run):
        # A live re-score calls the judge again: a new live action, previewed and confirmed like a start.
        seen = live.rescore_preview(ctx, run)
        require(not seen["blockers"], "ADMISSION_REFUSED",
                "This re-score cannot start: " + "; ".join(seen["blockers"]), blockers=seen["blockers"])
        require(body.get("confirm") == seen["confirm"], "CONFLICT",
                "Confirm the judge and cost estimate shown for this re-score. They changed, or were not confirmed.")
        confirmed = seen["confirm"]
    clients, configured = judges(run, clients, allow_live=True)
    judge_fn = _judge_fn(ctx.c, ctx.ws, run, judge, clients, configured)
    graded_with = {
        **_graded_with(run, pins, judge),
        "reason": reason,
        "rescored_by": ctx.actor.name,
    }
    for row in ctx.c.execute(
        "SELECT * FROM results.v4_episodes WHERE run_id=%s ORDER BY kind,case_id,attempt,ts_prompt_id",
        (run["id"],),
    ).fetchall():
        if row["kind"] == "safety":
            _store_safety(
                ctx.c,
                ctx.ws,
                run,
                row,
                version,
                _grade_safety(ctx.c, ctx.ws, run, row, row["observation"], version),
            )
            continue
        live.at_episode(clients, row["id"])
        if row["observation"]:
            result = _grade_stored(
                ctx.c, ctx.ws, run, pins, row, row["observation"], judge_fn, weights
            )
            if not result.get("error"):
                result = _library_result(ctx.c, ctx.ws, run, row, row["observation"], result,
                                         live.agent_family(run), clients, version, configured)
        else:
            error = row["error"] or {
                "cause": "harness_error",
                "message": "No observation was kept.",
            }
            result = grading.errored(
                pins["_template"], row["case_kind"], error["cause"], error["message"], weights
            )
        _store(ctx.c, ctx.ws, run, row, version, result, graded_with, ctx.actor.id)
    ctx.c.execute(
        """UPDATE results.v4_case_reviews SET resolved_at=clock_timestamp(),resolved_by=%s,resolution=%s
           WHERE workspace_id=%s AND run_id=%s AND verdict='grader_wrong' AND resolved_at IS NULL""",
        (ctx.actor.name, f"Re-scored as grading version {version}: {reason}", ctx.ws, run["id"]),
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "suite_run.rescored",
        str(run["id"]),
        details={"grading_version": version, "reason": reason, **({"confirmed": confirmed} if confirmed else {})},
    )
    return {"run_id": str(run["id"]), "grading_version": version}


def preview_rescore(ctx, run_id):
    """For a live run: what a re-score's judge calls may cost, and why it cannot start, for the Admin to confirm."""
    _admin(ctx)
    run = _run(ctx.c, ctx.ws, run_id)
    require(live.is_live(run), "CONFLICT", "A mock run is re-scored without a confirmation.")
    return live.rescore_preview(ctx, run)
