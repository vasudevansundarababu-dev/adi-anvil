"""Deterministic grading, per project: library intake, compile, the RL Admin's sort, fact map, checks, grading.

Screens (Rule Studio's library view, Step eval plan, Solvability check, Data Studio row coverage, Graded run)
read `status`. Every write is a new append-only row under the signed-in person's name (principle 13).
No model converts a rule or grades a step; only a rule's judged part is sent to the LLM judge, chosen from a
different family than the agent (principle 10).
"""

import collections

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import rule_studio_zen
from anvil.rlgym.common import GymError, audit, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import checks, compiler, facts, grader, library

ADMIN_ACTIONS = ("intake", "plan", "approve-sort", "fact-map", "checks", "grade")


# --- ZEN --------------------------------------------------------------------------------------------------

def zen_runner(invoke=None, batch=400):
    manifest = rule_studio_zen.engine()

    def run(jdm, inputs):
        out = []
        for start in range(0, len(inputs), batch):
            reply = rule_studio_zen.run(manifest, jdm, inputs[start:start + batch], invoke=invoke)
            if "error" in reply:
                raise GymError("CONTENT_BLOCKED", f"ZEN refused the tables: {reply['error']}")
            out += reply["results"]
        return out

    run.image = manifest["image"]
    return run


# --- reads ------------------------------------------------------------------------------------------------

def _latest(c, ws, table, project, extra="", args=()):
    return c.execute(
        f"SELECT * FROM catalog.{table} WHERE workspace_id=%s AND project_id=%s {extra} "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (ws, project, *args),
    ).fetchone()


def _intake(row):
    return library.read(row["library"], row["fact_catalog"], row["requirements"])


def _state(c, ws, project):
    lib = _latest(c, ws, "zen_libraries", project)
    if lib is None:
        return None
    plan = _latest(c, ws, "zen_plans", project, "AND library_id=%s", (lib["id"],))
    approval = c.execute(
        "SELECT * FROM catalog.zen_plan_approvals WHERE workspace_id=%s AND plan_id=%s",
        (ws, plan["id"]),
    ).fetchone() if plan else None
    fmap = _latest(c, ws, "zen_fact_maps", project)
    return {"library": lib, "plan": plan, "approval": approval, "fact_map": fmap}


def needed_facts(intake, plan):
    keys = {k for step in (plan or {}).get("steps", []) for k in step.get("rules", [])}
    rules = [r for r in intake.rules if r.key in keys] if keys else intake.rules
    needed = collections.defaultdict(list)
    for rule in rules:
        for fact in rule.facts:
            needed[fact].append(rule.key)
    return needed


def blockers(c, ws, project):
    """Why Make evals ready must wait (None when the project grades no library rules)."""
    state = _state(c, ws, project)
    if state is None:
        return None
    work = []
    compiled = state["library"]["compiled"]
    failed = [k for k, v in compiled["rules"].items() if not v["passed"]]
    if failed:
        work.append({"name": "Rule tables", "status": "Blocked",
                     "gap": f"{len(failed)} rule tables failed their ZEN self-test: {', '.join(failed[:5])}"})
    if state["plan"] is None or state["approval"] is None:
        work.append({"name": "Sort", "status": "Blocked",
                     "gap": "The RL Admin has not approved the sort of rules by kind, use case and step."})
    intake = _intake(state["library"])
    needed = needed_facts(intake, state["plan"]["plan"] if state["plan"] else None)
    fmap = state["fact_map"]["fact_map"] if state["fact_map"] else {"facts": {}}
    for fact in facts.unmapped(fmap, sorted(needed)):
        rules = needed[fact]
        work.append({"name": "Fact map", "field": fact, "status": "Blocked",
                     "gap": f"Fact {fact} ({intake.catalog[fact]['availability']}) has no source in the fact map; "
                            f"{len(rules)} rule(s) need it, e.g. {', '.join(rules[:3])}."})
    problems = facts.check_map(fmap, intake.catalog)
    for item in problems:
        work.append({"name": "Fact map", "field": item["fact"], "status": "Blocked", "gap": item["problem"]})
    return work


def suite_part(c, ws, project, dataset_version_id):
    """The constant-answer part of a suite (None when the project grades no library rules)."""
    if _latest(c, ws, "zen_libraries", project) is None:
        return None
    row = _latest(c, ws, "zen_check_receipts", project, "AND dataset_version_id=%s", (dataset_version_id,))
    if row is None:
        return {"ready": False, "work": [{"gap": "Run the solvability and constant-answer checks on this dataset."}]}
    if row["blocked"]:
        return {"ready": False, "work": [{"gap": row["receipt"]["constant_answer"]["reason"]}]}
    return {"ready": True, "pin": {"check_receipt": str(row["id"]), "sha256": row["sha256"].strip()}}


def status(ctx, project):
    state = _state(ctx.c, ctx.ws, project)
    if state is None:
        return {"library": None}
    lib = state["library"]
    intake = _intake(lib)
    compiled = lib["compiled"]
    plan = state["plan"]["plan"] if state["plan"] else None
    fmap = state["fact_map"]["fact_map"] if state["fact_map"] else {"facts": {}}
    needed = needed_facts(intake, plan)
    rules = []
    sorted_to = collections.defaultdict(list)
    for step in (plan or {}).get("steps", []):
        for key in step.get("rules", []):
            sorted_to[key].append(str(step["key"]))
    for rule in intake.rules:
        result = compiled["rules"].get(rule.key, {})
        rules.append({"rule": rule.key, "title": rule.title, "kind": rule.kind, "subject": rule.subject,
                      "judged": rule.judged, "process": rule.process, "steps": sorted_to.get(rule.key, []),
                      "passed": result.get("passed"), "rows": result.get("rows"),
                      "examples": result.get("examples"), "unreached_rows": result.get("unreached_rows", []),
                      "error": result.get("error"), "table": result.get("table")})
    fact_lines = [{"fact": f, "availability": intake.catalog[f]["availability"], "type": intake.catalog[f]["type"],
                   "rules": len(needed[f]), "source": fmap.get("facts", {}).get(f)} for f in sorted(needed)]
    check = _latest(ctx.c, ctx.ws, "zen_check_receipts", project)
    return {
        "library": {"id": str(lib["id"]), "library_id": intake.library_id, "schema_version": lib["schema_version"],
                    "fact_catalog": intake.fact_catalog, "graded": len(intake.rules),
                    "ungraded": len(intake.ungraded), "problems": intake.problems, "sha256": lib["sha256"].strip(),
                    "added_by": lib["actor_name"], "added_at": lib["created_at"]},
        "compile": {"tables": len(compiled["rules"]), "passed": sum(v["passed"] for v in compiled["rules"].values()),
                    "rows": sum(v.get("rows", 0) for v in compiled["rules"].values()),
                    "examples": sum(v.get("examples", 0) for v in compiled["rules"].values()),
                    "image": compiled.get("image"), "sha256": lib["compiled_sha256"].strip()},
        "rules": rules,
        "plan": plan, "plan_id": str(state["plan"]["id"]) if state["plan"] else None,
        "approval": {"by": state["approval"]["actor_name"], "at": state["approval"]["created_at"]}
        if state["approval"] else None,
        "facts": fact_lines,
        "unmapped": [line["fact"] for line in fact_lines if not line["source"]],
        "blockers": blockers(ctx.c, ctx.ws, project),
        "checks": check["receipt"] if check else None,
    }


# --- writes -----------------------------------------------------------------------------------------------

def act(ctx, project, action, body, *, run_zen=None, load_cases=None):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
    require(action in ADMIN_ACTIONS, "NOT_FOUND", "Unknown action")
    if action == "intake":
        return _intake_library(ctx, project, body, run_zen or zen_runner())
    if action == "plan":
        return _save_plan(ctx, project, body)
    if action == "approve-sort":
        return _approve(ctx, project, body)
    if action == "fact-map":
        return _save_fact_map(ctx, project, body)
    if action == "checks":
        return _run_checks(ctx, project, body, run_zen or zen_runner(), load_cases or _dataset_cases)
    return _grade(ctx, project, body, run_zen or zen_runner())


def compile_library(intake, run_zen):
    compiled = [compiler.compile_rule(r, intake.many) for r in intake.rules]
    report = compiler.self_test(compiled, run_zen)
    for c in compiled:
        if "node" in c:
            report[c["rule"]]["table"] = c["node"]
    return {"rules": report, "image": getattr(run_zen, "image", None)}


def _intake_library(ctx, project, body, run_zen):
    try:
        intake = library.read(body.get("library"), body.get("fact_catalog"), body.get("requirements"))
    except library.IntakeError as error:
        raise GymError("VALIDATION_FAILED", str(error)) from error
    require(intake.rules, "VALIDATION_FAILED", "No rule in this library has a requirement to grade.")
    digest = jcs_sha256({k: body.get(k) for k in ("library", "fact_catalog", "requirements")})
    compiled = compile_library(intake, run_zen)
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_libraries (workspace_id,project_id,schema_version,library,fact_catalog,requirements,
             sha256,compiled,compiled_sha256,actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           RETURNING id""",
        (ctx.ws, project, intake.schema_version, Jsonb(body["library"]), Jsonb(body["fact_catalog"]),
         Jsonb(body.get("requirements")), digest, Jsonb(compiled), jcs_sha256(compiled), ctx.actor.id,
         ctx.actor.name),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "zen_library.read", project, details={"sha256": digest})
    passed = sum(v["passed"] for v in compiled["rules"].values())
    return {"id": str(row["id"]), "graded": len(intake.rules), "passed": passed, "tables": len(compiled["rules"])}


def _save_plan(ctx, project, body):
    state = _state(ctx.c, ctx.ws, project)
    require(state, "CONFLICT", "Read the rule library first.")
    plan = body.get("plan")
    require(isinstance(plan, dict), "VALIDATION_FAILED", "Send the eval plan.")
    keys = set(state["library"]["compiled"]["rules"])
    problems = grader.check_plan(plan, keys)
    require(not problems, "VALIDATION_FAILED", "; ".join(problems[:5]))
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_plans (workspace_id,project_id,library_id,plan,sha256,actor_id,actor_name)
           VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, project, state["library"]["id"], Jsonb(plan), jcs_sha256(plan), ctx.actor.id, ctx.actor.name),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "zen_plan.save", project)
    return {"id": str(row["id"])}


def _approve(ctx, project, body):
    state = _state(ctx.c, ctx.ws, project)
    require(state and state["plan"], "CONFLICT", "Save the sort first.")
    require(str(state["plan"]["id"]) == body.get("plan_id"), "CONFLICT", "The sort changed; reload and check it.")
    require(state["approval"] is None, "CONFLICT", "This sort is already approved.")
    failed = [k for k, v in state["library"]["compiled"]["rules"].items() if not v["passed"]]
    used = {k for s in state["plan"]["plan"]["steps"] for k in s.get("rules", [])}
    require(not (used & set(failed)), "CONFLICT",
            "A sorted rule's table failed its ZEN self-test: " + ", ".join(sorted(used & set(failed))[:5]))
    ctx.c.execute(
        """INSERT INTO catalog.zen_plan_approvals (plan_id,workspace_id,project_id,plan_sha256,compiled_sha256,
             actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (state["plan"]["id"], ctx.ws, project, state["plan"]["sha256"], state["library"]["compiled_sha256"],
         ctx.actor.id, ctx.actor.name),
    )
    audit(ctx.c, ctx.ws, ctx.actor, "zen_plan.approve", project)
    return {"approved": True}


def _save_fact_map(ctx, project, body):
    state = _state(ctx.c, ctx.ws, project)
    require(state, "CONFLICT", "Read the rule library first.")
    fmap = body.get("fact_map")
    require(isinstance(fmap, dict) and isinstance(fmap.get("facts"), dict), "VALIDATION_FAILED",
            "Send the fact map.")
    problems = facts.check_map(fmap, _intake(state["library"]).catalog)
    require(not problems, "VALIDATION_FAILED", "; ".join(f"{p['fact']}: {p['problem']}" for p in problems[:5]))
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_fact_maps (workspace_id,project_id,fact_map,sha256,actor_id,actor_name)
           VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, project, Jsonb(fmap), jcs_sha256(fmap), ctx.actor.id, ctx.actor.name),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "zen_fact_map.save", project)
    return {"id": str(row["id"])}


def _ready_state(ctx, project):
    state = _state(ctx.c, ctx.ws, project)
    require(state and state["approval"], "CONFLICT", "The RL Admin has not approved the sort.")
    require(state["fact_map"], "CONFLICT", "Save the project's fact map first.")
    return state


def _dataset_cases(ctx, project, dataset_version_id):
    """[{case_id, case_kind, records}] for a saved dataset version, read from the bank like Data Studio does."""
    from anvil.rlgym.catalog import datasets

    row = ctx.c.execute(
        "SELECT document FROM catalog.dataset_versions WHERE workspace_id=%s AND project_id=%s AND id=%s",
        (ctx.ws, project, dataset_version_id),
    ).fetchone()
    require(row, "NOT_FOUND", "No such dataset version")
    release, _ = datasets.project_scope(ctx, project)
    out = []
    for case in row["document"]["cases"]:
        kind = case.get("case_kind") or case.get("kind")
        records = datasets.records(release, kind, case["case_id"], case.get("revision"))["records"]
        out.append({"case_id": case["case_id"], "case_kind": kind, "records": records})
    return out


def _case_inputs(intake, fmap, cases):
    out = []
    for case in cases:
        records = case["records"]
        parties = records.get("parties") or []
        item = {"case_id": case["case_id"], "case_kind": case["case_kind"],
                "facts": facts.case_facts(fmap, intake.catalog, records)}
        if len(parties) > 1:
            item["parties"] = [facts.case_facts(fmap, intake.catalog, records, party={"parties": [p]})
                               for p in parties]
        out.append(item)
    return out


def evaluate_dataset(intake, plan, fmap, cases, run_zen, limit=checks.DEFAULT_CONSTANT_LIMIT):
    """Solvability, row coverage and the constant-answer check for a list of cases (pure but for ZEN)."""
    rules = {r.key: r for r in intake.rules}
    needed = needed_facts(intake, plan)
    unmapped = facts.unmapped(fmap, sorted(needed))
    items = _case_inputs(intake, fmap, cases)
    exp = grader.expected(plan, rules, intake.catalog, items, run_zen, many=intake.many, unmapped=set(unmapped))
    used = {k for s in plan["steps"] for k in s.get("rules", [])}
    rows = {k: compiler.rows_for(rules[k]) for k in sorted(used)}
    kinds = sorted({i["case_kind"] for i in items if i["case_kind"]})
    cov = checks.coverage(rows, exp, kinds)
    const = checks.constant_answer(plan, rules, exp, limit)
    return {"solvability": checks.solvability(plan, exp, unmapped), "coverage": cov,
            "data_request": checks.data_request_lines(cov), "constant_answer": const,
            "expected": exp, "case_kinds": kinds}


def _run_checks(ctx, project, body, run_zen, load_cases):
    state = _ready_state(ctx, project)
    dataset = body.get("dataset_version_id")
    require(isinstance(dataset, str), "VALIDATION_FAILED", "Choose a dataset version.")
    limit = body.get("constant_answer_limit", checks.DEFAULT_CONSTANT_LIMIT)
    require(isinstance(limit, (int, float)) and 0 <= limit <= 1, "VALIDATION_FAILED",
            "The constant-answer limit is a share between 0 and 1.")
    intake = _intake(state["library"])
    receipt = evaluate_dataset(intake, state["plan"]["plan"], state["fact_map"]["fact_map"],
                               load_cases(ctx, project, dataset), run_zen, limit)
    receipt["dataset_version_id"] = dataset
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_check_receipts (workspace_id,project_id,dataset_version_id,plan_id,fact_map_id,
             receipt,sha256,blocked,actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, project, dataset, state["plan"]["id"], state["fact_map"]["id"], Jsonb(receipt),
         jcs_sha256(receipt), receipt["constant_answer"]["blocked"], ctx.actor.id, ctx.actor.name),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "zen_checks.run", project, details={"dataset_version_id": dataset})
    return {"id": str(row["id"]), "blocked": receipt["constant_answer"]["blocked"],
            "reason": receipt["constant_answer"]["reason"], "scorable": receipt["solvability"]["scorable"]}


def grade_episode(intake, plan, fmap, case, records_by_step, trace, run_zen, *, judge=None, efficiency=None):
    """Grade one finished episode: expected from the tables on the case facts (plus the run's own evidence),
    then the agent's records item by item, rolled up by grade_v4_case."""
    rules = {r.key: r for r in intake.rules}
    item = _case_inputs(intake, fmap, [case])[0]
    item["episode"] = facts.episode_facts(fmap, intake.catalog, records_by_step, trace)
    exp = grader.expected(plan, rules, intake.catalog, [item], run_zen, many=intake.many)[case["case_id"]]
    return grader.grade_case(plan, rules, exp, records_by_step, judge=judge, efficiency=efficiency,
                             case_kind=case["case_kind"])


def _grade(ctx, project, body, run_zen):
    """Grade one agent record set for one case (the Graded run page's check, and the suite run's grader)."""
    from anvil.rlgym.judge import families

    state = _ready_state(ctx, project)
    case = body.get("case")
    require(isinstance(case, dict) and isinstance(case.get("records"), dict), "VALIDATION_FAILED",
            "Send the case and its bank records.")
    intake = _intake(state["library"])
    agent_family = body.get("agent_family")
    judge_family = families.judge_family_for(agent_family) if agent_family else None
    rolled = grade_episode(intake, state["plan"]["plan"], state["fact_map"]["fact_map"], case,
                           body.get("records") or {}, body.get("trace") or {}, run_zen,
                           efficiency=body.get("efficiency"))
    # Judged parts are queued for the LLM judge of another family; no live call is made here.
    rolled["judge_family"] = judge_family
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_gradings (workspace_id,project_id,plan_id,fact_map_id,case_id,episode_ref,result,
             sha256) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, project, state["plan"]["id"], state["fact_map"]["id"], case["case_id"], body.get("episode_ref"),
         Jsonb(rolled), jcs_sha256(rolled)),
    ).fetchone()
    return {"id": str(row["id"]), **rolled}
