"""Deterministic grading, per project: library intake, compile, the eval plan and its associations, fact map,
checks, scenarios and data requests, and grading.

Every write is a new append-only row under the signed-in person's name (principle 13). The eval plan is versioned:
the RL Admin's associations (an existing library rule added to, removed from or moved between steps) each make the
next version, and both approvals (eval plan, sort) are for one version. A suite pins the plan and fact map through
its checks receipt, so later changes never move a suite already made. No model converts a rule or grades a step; the
in-app model only proposes facts for "Describe a scenario", and a rule's judged part goes to the LLM judge of a
different family from the agent (principle 10).
"""

import collections
import copy
import json
from uuid import UUID

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import rule_studio_zen
from anvil.rlgym.common import GymError, audit, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import (
    action_map,
    checks,
    compiler,
    expressions,
    facts,
    grader,
    library,
    phase_f,
    scenario,
    script_facts,
)

ADMIN_ACTIONS = ("take-export", "finding", "action-mapping", "send-back", "intake", "plan", "plan-from-export", "associate", "disassociate", "move", "approve-plan", "fact-map",
                 "checks", "prepare-calibration", "describe-scenario", "review-scenario", "send-data-request", "grade")
APPROVALS = {"approve-plan": "plan"}  # the sort is checked automatically (owner, 20 Dec 2026): sort_check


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
    run.expressions = expressions.zen_expressions(invoke)  # derived facts written as ZEN expressions (data)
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


def _by_id(c, ws, table, row_id):
    return c.execute(f"SELECT * FROM catalog.{table} WHERE workspace_id=%s AND id=%s", (ws, row_id)).fetchone()


def _approvals(c, ws, plan_id):
    rows = c.execute("SELECT * FROM catalog.zen_plan_approvals WHERE workspace_id=%s AND plan_id=%s",
                     (ws, plan_id)).fetchall()
    return {row["kind"]: row for row in rows}


def _state(c, ws, project):
    lib = _latest(c, ws, "zen_libraries", project)
    if lib is None:
        return None
    plan = c.execute(
        """SELECT * FROM catalog.zen_plans WHERE workspace_id=%s AND project_id=%s AND library_id=%s
           ORDER BY version DESC LIMIT 1""",
        (ws, project, lib["id"]),
    ).fetchone()
    approvals = _approvals(c, ws, plan["id"]) if plan else {}
    fmap = _latest(c, ws, "zen_fact_maps", project)
    return {"library": lib, "plan": plan, "approvals": approvals, "fact_map": fmap}


def plan_keys(plan):
    return list(dict.fromkeys(k for step in (plan or {}).get("steps", []) for k in step.get("rules", [])))


def needed_facts(intake, plan, fmap=None):
    """Facts the plan's rules read, and facts its finding conditions read. A fact the library defines needs the
    facts its definition reads, unless the project's fact map gives it a source of its own."""
    from anvil.rlgym.zen_grading import predicate as P

    keys = set(plan_keys(plan)) if plan else None
    needed = collections.defaultdict(list)
    for rule in intake.rules:
        if keys is None or rule.key in keys:
            for fact in rule.facts:
                needed[fact].append(rule.key)
    for step in (plan or {}).get("steps", []):
        for finding in (step.get("finding") or {}).get("rules", []):
            for cond in finding.get("when", []):
                for fact in P.facts_of(cond) if isinstance(cond, dict) and "fact" in cond else []:
                    needed[fact].append(f"step {step.get('key')} finding")
    # A derived fact the library works out needs the facts it reads.
    mapped = set(((fmap or {}).get("facts") or {}))
    for fact in [f for f in list(needed) if f not in mapped]:
        for dep in _derived_deps(intake, fact, mapped=mapped):
            needed[dep].append(f"derived fact {fact}")
    return needed


def _derived_deps(intake, fact, seen=None, mapped=frozenset()):
    from anvil.rlgym.zen_grading import predicate as P

    seen = seen or set()
    item = intake.derived.get(fact)
    if not item or fact in seen or fact in mapped:
        return []
    seen.add(fact)
    deps = P.facts_of(item["definition"])
    return deps + [d for dep in deps for d in _derived_deps(intake, dep, seen, mapped)]


def _unmapped(intake, plan, fmap):
    return facts.unmapped(fmap or {"facts": {}}, sorted(needed_facts(intake, plan, fmap)), intake.derived)


def known_gap_rules(intake, fmap):
    """Rules that read a documented bank gap, including through a library definition."""
    mapped = set(fmap.get("facts") or {})
    result = {}
    for rule in intake.rules:
        dependencies = set(rule.facts)
        for fact in rule.facts:
            dependencies.update(_derived_deps(intake, fact, mapped=mapped))
        gaps = {
            fact: reason
            for fact in facts.unmapped(fmap, sorted(dependencies), intake.derived)
            if intake.catalog[fact]["availability"] == "case_data"
            and (reason := facts.gap_reason(fmap, fact))
        }
        if gaps:
            result[rule.key] = gaps
    return result


def blockers(c, ws, project, with_judge=True, *, state=None, approving=False):
    """Why Make evals ready must wait (None when the project grades no library rules)."""
    state = state or _state(c, ws, project)
    if state is None:
        return None
    work = []
    compiled = state["library"]["compiled"]
    failed = [k for k, v in compiled["rules"].items() if not v["passed"]]
    if failed:
        work.append({"name": "Rule tables", "status": "Blocked",
                     "gap": f"{len(failed)} rule tables failed their ZEN self-test: {', '.join(failed[:5])}"})
    if state["plan"] is None or (not approving and "plan" not in state["approvals"]):
        work.append({"name": "Eval plan", "status": "Blocked",
                     "gap": "The RL Admin has not approved the eval plan for the current version."})
    work += [{"name": "Sort", "status": "Blocked", "gap": gap} for gap in sort_check(state)["problems"]]
    intake = _intake(state["library"])
    plan = state["plan"]["plan"] if state["plan"] else None
    fmap = state["fact_map"]["fact_map"] if state["fact_map"] else {"facts": {}}
    if plan:
        brief = (export_summary(c, ws, project) or {}).get("brief")
        work += [{"name": "Eval plan", "status": "Blocked", "gap": gap} for gap in finding_problems(plan, brief)]
        if with_judge:
            names = {str(s["key"]): s.get("name") or str(s["key"]) for s in plan["steps"]}
            excluded = known_gap_rules(intake, fmap)
            for key, points in judged_points(plan, {
                **intake.guidance, **{r.key: r for r in intake.rules if r.key not in excluded}
            }).items():
                if calibrated_version(c, ws, project, names[key], points) is None:
                    work.append({"name": "Judge calibration", "status": "Blocked", "gap": (
                        f"Step {key} ({names[key]}): the judged parts of {', '.join(p['id'] for p in points)} need the "
                        "SME's calibration of both judges. Make evals ready sends them for labelling.")})
    needed = needed_facts(intake, plan, fmap)
    for fact in facts.unmapped(fmap, sorted(needed), intake.derived):
        if intake.catalog[fact]["availability"] != "case_data" or facts.gap_reason(fmap, fact):
            continue
        rules = needed[fact]
        work.append({"name": "Fact map", "field": fact, "status": "Blocked",
                     "gap": f"Case fact {fact} has no source in the fact map (needs a canonical-model field); "
                            f"{len(rules)} rule(s) need it, e.g. {', '.join(rules[:3])}."})
    for item in facts.check_map(fmap, intake.catalog, intake.derived):
        work.append({"name": "Fact map", "field": item["fact"], "status": "Blocked", "gap": item["problem"]})
    return work


def sort_check(state):
    """The sort is the SME's step-rule associations from the export (owner, 20 Dec 2026): checked automatically, no
    approval click. It passes when the project has an eval plan with steps and at least one rule on them, every rule on
    a step is a rule of the library, and every graded rule on a step passes its ZEN self-test."""
    if not state or state["plan"] is None:
        return {"passed": False, "problems": ["No eval plan yet: it is made from the export's step associations."]}
    compiled = state["library"]["compiled"]["rules"]
    intake = _intake(state["library"])
    used = list(dict.fromkeys(plan_keys(state["plan"]["plan"])))
    problems = []
    if not state["plan"]["plan"].get("steps"):
        problems.append("The eval plan has no steps.")
    elif not used:
        problems.append("No library rule is on any step: the export's step associations are empty.")
    unknown = [k for k in used if k not in intake.all_keys and k not in intake.guidance]
    if unknown:
        problems.append("Rules on a step that the library does not have: " + ", ".join(unknown[:5]))
    failed = [k for k in used if k not in unknown and k not in intake.guidance
              and not compiled.get(k, {}).get("passed")]
    if failed:
        problems.append("A sorted rule's table failed its ZEN self-test: " + ", ".join(failed[:5]))
    return {"passed": not problems, "problems": problems, "rules": len(used),
            "steps": len(state["plan"]["plan"].get("steps") or [])}


def constant_answer_limit():
    """The suite's scoring profile ({id, version}) and its constant-answer limit (default 50%)."""
    from anvil.rlgym.suite_runs import profile
    from anvil.rlgym.suites.dataset_suite import DEFAULT_SCORING_PROFILE

    document = profile.resolve(DEFAULT_SCORING_PROFILE)
    return dict(DEFAULT_SCORING_PROFILE), document.get("constant_answer_limit", checks.DEFAULT_CONSTANT_LIMIT)


def suite_part(c, ws, project, dataset_version_id):
    """The constant-answer part of a suite (None when the project grades no library rules). Its pin (the checks
    receipt) fixes the eval-plan version and fact map the suite is graded with."""
    if _latest(c, ws, "zen_libraries", project) is None:
        return None
    row = _latest(c, ws, "zen_check_receipts", project, "AND dataset_version_id=%s", (dataset_version_id,))
    if row is None:
        return {"ready": False, "work": [{"gap": "Run the solvability and constant-answer checks on this dataset."}]}
    if row["blocked"]:
        return {"ready": False, "work": [{"gap": row["receipt"]["constant_answer"]["reason"]}]}
    scoring, limit = constant_answer_limit()
    if row["receipt"].get("scoring_profile") != scoring or row["receipt"]["constant_answer"].get("limit") != limit:
        return {"ready": False, "work": [{"gap": "The scoring profile's constant-answer limit changed since the checks "
                                                 "ran. Run them again."}]}
    state = _state(c, ws, project)
    if state["plan"] is None or str(state["plan"]["id"]) != str(row["plan_id"]):
        return {"ready": False, "work": [{"gap": "The eval plan changed since the checks ran. Run them again."}]}
    return {"ready": True, "pin": {"check_receipt": str(row["id"]), "plan_id": str(row["plan_id"]),
                                   "fact_map_id": str(row["fact_map_id"]), "sha256": row["sha256"].strip()}}


def _used_by(c, ws, project, keys):
    """Which steps of which projects use each rule (latest plan of every project in the workspace)."""
    rows = c.execute(
        """SELECT DISTINCT ON (project_id) project_id, plan FROM catalog.zen_plans WHERE workspace_id=%s
           ORDER BY project_id, version DESC""",
        (ws,),
    ).fetchall()
    out = collections.defaultdict(list)
    for row in rows:
        for step in row["plan"].get("steps", []):
            for key in step.get("rules", []):
                if key in keys:
                    out[key].append({"project": row["project_id"], "step": str(step["key"]),
                                     "this_project": row["project_id"] == project})
    return out


def _changes(c, ws, project):
    return c.execute(
        """SELECT ch.action, ch.rule_key, ch.from_step, ch.to_step, ch.actor_name, ch.created_at, p.version
           FROM catalog.zen_plan_changes ch JOIN catalog.zen_plans p ON p.id=ch.plan_id
           WHERE ch.workspace_id=%s AND ch.project_id=%s ORDER BY ch.created_at DESC LIMIT 200""",
        (ws, project),
    ).fetchall()


def status(ctx, project):
    from anvil.rlgym.zen_grading import readiness

    state = _state(ctx.c, ctx.ws, project)
    arrived = export_summary(ctx.c, ctx.ws, project)
    if state is None:
        return {"library": None, "export": arrived}
    lib = state["library"]
    intake = _intake(lib)
    compiled = lib["compiled"]
    plan = state["plan"]["plan"] if state["plan"] else None
    fmap = state["fact_map"]["fact_map"] if state["fact_map"] else {"facts": {}}
    needed = needed_facts(intake, plan, fmap)
    graded = {r.key: r for r in intake.rules}
    keys = plan_keys(plan)
    used = _used_by(ctx.c, ctx.ws, project, set(keys))
    rules = []
    for key in keys:
        rule = graded.get(key)
        result = compiled["rules"].get(key, {})
        rules.append({
            "rule": key, "title": intake.all_keys.get(key, key), "graded": rule is not None,
            "kind": rule.kind if rule else None, "subject": rule.subject if rule else None,
            "judged": rule.judged if rule else None, "text": rule.text if rule else None,
            "applies_when": compiler._base(rule) if rule else None, "when": rule.when if rule else None,
            "met_when": rule.met if rule else None, "facts": rule.facts if rule else [],
            "steps": [u["step"] for u in used.get(key, []) if u["this_project"]],
            "used_by": [u for u in used.get(key, []) if not u["this_project"]],
            "passed": result.get("passed"), "rows": result.get("rows"), "examples": result.get("examples"),
            "unreached_rows": result.get("unreached_rows", []), "error": result.get("error"),
            "table": result.get("table")})
    steps = []
    brief_steps = ((arrived or {}).get("brief") or {}).get("steps") or {}
    for step in (plan or {}).get("steps", []):
        mine = step.get("rules", [])
        brief = brief_steps.get(step.get("name"))
        steps.append({**step, "graded": sum(1 for k in mine if k in graded),
                      "judged": sum(1 for k in mine if k in graded and graded[k].judged),
                      "no_rules": not mine, "brief": brief,
                      "values_not_in_brief": finding_values_not_in_brief(step, brief)})
    fact_lines = []
    for f in sorted(needed):
        source = fmap.get("facts", {}).get(f) or (
            {"from": "library definition", "rule": intake.derived[f]["defined_by"].get("rule_id")}
            if f in intake.derived else None)
        evidence = intake.catalog[f]["availability"] == "episode_evidence"
        reason = facts.gap_reason(fmap, f) if not source and not evidence else None
        fact_lines.append({
            "fact": f, "label": intake.catalog[f].get("label") or f, "availability": intake.catalog[f]["availability"],
            "type": intake.catalog[f]["type"], "rules": len(needed[f]), "source": source,
            "group": "run" if evidence else ("mapped" if source else
                                            "known_gap" if reason else "needs_canonical_field"),
            **({"reason": reason} if reason else {})})
    check = _latest(ctx.c, ctx.ws, "zen_check_receipts", project)
    version = state["plan"]["version"] if state["plan"] else None
    first_version = ctx.c.execute(
        "SELECT min(version) AS v FROM catalog.zen_plans WHERE workspace_id=%s AND project_id=%s",
        (ctx.ws, project)).fetchone()["v"]
    return {
        "library": {"id": str(lib["id"]), "library_id": intake.library_id, "schema_version": lib["schema_version"],
                    "fact_catalog": intake.fact_catalog, "graded": len(intake.rules),
                    "ungraded": len(intake.ungraded), "problems": intake.problems, "sha256": lib["sha256"].strip(),
                    "added_by": lib["actor_name"], "added_at": lib["created_at"]},
        "compile": {"tables": len(compiled["rules"]), "passed": sum(v["passed"] for v in compiled["rules"].values()),
                    "rows": sum(v.get("rows", 0) for v in compiled["rules"].values()),
                    "examples": sum(v.get("examples", 0) for v in compiled["rules"].values()),
                    "image": compiled.get("image"), "sha256": lib["compiled_sha256"].strip()},
        "catalogue": [{"rule": k, "title": t, "graded": k in graded, "kind": graded[k].kind if k in graded else None}
                      for k, t in sorted(intake.all_keys.items())],
        "rules": rules,
        "plan": plan, "plan_id": str(state["plan"]["id"]) if state["plan"] else None,
        "write_tools": sorted(_write_tools(ctx, project)) if plan and ctx.actor.profile == "admin" else [],
        "plan_version": version, "plan_changed": bool(version and first_version and version > first_version),
        "steps": steps,
        "sort_check": sort_check(state),
        "approvals": {kind: {"by": row["actor_name"], "at": row["created_at"]}
                      for kind, row in state["approvals"].items()},
        "changes": _changes(ctx.c, ctx.ws, project),
        "facts": fact_lines,
        "unmapped": [line["fact"] for line in fact_lines if not line["source"]],
        "scenario_facts": scenario.allowed_facts(intake, set(keys)),
        "blockers": (readiness.rule_blockers(ctx.c, ctx.ws, project, state)
                     if plan else blockers(ctx.c, ctx.ws, project)),
        "checks": check["receipt"] if check else None,
        "checks_stale": bool(check and state["plan"] and str(check["plan_id"]) != str(state["plan"]["id"])),
        "datasets": [{"id": str(r["id"]), "version": r["version"], "cases": len(r["document"].get("cases", []))}
                     for r in ctx.c.execute(
                         """SELECT id, version, document FROM catalog.dataset_versions WHERE workspace_id=%s
                            AND project_id=%s ORDER BY version DESC""", (ctx.ws, project)).fetchall()],
        "export": arrived,
        "send_backs": send_backs(ctx.c, ctx.ws, project),
        "finding_problems": finding_problems(plan, (arrived or {}).get("brief")) if plan else [],
        "export_requests": _export_requests(ctx.c, ctx.ws, project, arrived, intake, set(keys)),
        "constant_answer_limit": constant_answer_limit()[1],
        "constant_answer_limit_note": "From the suite's scoring profile (default v1); not set per run of the checks.",
    }


# --- writes -----------------------------------------------------------------------------------------------

def act(ctx, project, action, body, *, run_zen=None, load_cases=None, model=None, send_request=None, case_kinds=None):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
    require(action in ADMIN_ACTIONS, "NOT_FOUND", "Unknown action")
    if action == "take-export":
        return take_export(ctx, project, run_zen or zen_runner())
    if action == "finding":
        return _choose_finding(ctx, project, body)
    if action == "action-mapping":
        return _save_action_mapping(ctx, project, body)
    if action == "send-back":
        return _send_back(ctx, project, body)
    if action == "intake":
        return _intake_library(ctx, project, body, run_zen or zen_runner())
    if action == "plan":
        return _save_plan(ctx, project, body)
    if action == "plan-from-export":
        return _plan_from_export(ctx, project)
    if action in ("associate", "disassociate", "move"):
        return _associate(ctx, project, action, body)
    if action in APPROVALS:
        return _approve(ctx, project, APPROVALS[action], body)
    if action == "fact-map":
        return _save_fact_map(ctx, project, body)
    if action == "checks":
        return _run_checks(ctx, project, body, run_zen or zen_runner(), load_cases or _dataset_cases)
    if action == "prepare-calibration":
        from anvil.rlgym.zen_grading import readiness

        return readiness.prepare_calibration(ctx, project)
    if action == "describe-scenario":
        return _describe(ctx, project, body, model)
    if action == "review-scenario":
        return review_scenario(ctx, project, body, run_zen=run_zen)
    if action == "send-data-request":
        return _send_data_request(ctx, project, body, send_request, case_kinds)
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


def _next_version(c, ws, project):
    row = c.execute("SELECT coalesce(max(version),0)+1 AS v FROM catalog.zen_plans WHERE workspace_id=%s AND "
                    "project_id=%s", (ws, project)).fetchone()
    return row["v"]


def _insert_plan(ctx, project, lib_id, plan, source):
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_plans (workspace_id,project_id,library_id,version,source,plan,sha256,actor_id,
             actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, version""",
        (ctx.ws, project, lib_id, _next_version(ctx.c, ctx.ws, project), source, Jsonb(plan), jcs_sha256(plan),
         ctx.actor.id, ctx.actor.name),
    ).fetchone()
    datasets = ctx.c.execute(
        """SELECT DISTINCT ON (document->'bank'->>'snapshot_manifest_sha256') id
           FROM catalog.dataset_versions WHERE workspace_id=%s AND project_id=%s
           AND document->'bank' ? 'snapshot_manifest_sha256'
           ORDER BY document->'bank'->>'snapshot_manifest_sha256', version DESC""",
        (ctx.ws, project),
    ).fetchall()
    if datasets:
        intake = _intake(_by_id(ctx.c, ctx.ws, "zen_libraries", lib_id))
        for dataset in datasets:
            phase_f.refresh(ctx, project, {**row, "plan": plan}, intake, dataset["id"], None)
    return row


def _review_dataset(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as error:
        raise GymError("VALIDATION_FAILED", "Choose a dataset version.") from error


def refresh_private_cases(ctx, project, dataset_id, *, run_zen=None):
    state = _state(ctx.c, ctx.ws, project)
    if not state or not state["plan"]:
        return {}
    return phase_f.refresh(ctx, project, state["plan"], _intake(state["library"]), dataset_id, run_zen)


def scenario_review(ctx, project, dataset_id, *, run_zen=None):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
    dataset_id = _review_dataset(dataset_id)
    state = _state(ctx.c, ctx.ws, project)
    if not state or not state["plan"]:
        return {}
    plan = state["plan"]
    result = phase_f.report(ctx, project, plan["id"], plan["plan"], _intake(state["library"]), dataset_id, run_zen)
    if not result:
        return {}
    reviews = phase_f.decisions(ctx, project, plan["id"], dataset_id)
    return {**result, "plan_id": str(plan["id"]),
            "variations": [{**row, **reviews.get(row["id"], {})} for row in result["variations"]]}


def review_scenario(ctx, project, body, *, run_zen=None):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
    dataset_id = _review_dataset(body.get("dataset_version_id"))
    variation_id, decision = body.get("variation_id"), body.get("decision")
    require(isinstance(variation_id, str) and decision in ("approved", "rejected"),
            "VALIDATION_FAILED", "Choose a candidate and a review decision.")
    state = _state(ctx.c, ctx.ws, project)
    require(state and state["plan"] and str(state["plan"]["id"]) == body.get("plan_id"),
            "CONFLICT", "The plan changed. Refresh scenario review.")
    plan = state["plan"]
    result = phase_f.refresh(ctx, project, plan, _intake(state["library"]), dataset_id, run_zen)
    require(any(row["id"] == variation_id and row["verdict"] == "candidate new scenario"
                for row in result.get("variations", [])), "NOT_FOUND", "No such candidate variation.")
    return phase_f.decide(ctx, project, plan["id"], dataset_id, variation_id, decision)


def _save_plan(ctx, project, body):
    """The draft sort and the bank's finding values, uploaded (or taken from the Authoring export)."""
    state = _state(ctx.c, ctx.ws, project)
    require(state, "CONFLICT", "Read the rule library first.")
    plan = body.get("plan")
    require(isinstance(plan, dict), "VALIDATION_FAILED", "Send the eval plan.")
    intake = _intake(state["library"])
    problems = grader.check_plan(plan, set(intake.all_keys), intake.catalog)
    require(not problems, "VALIDATION_FAILED", "; ".join(problems[:5]))
    brief = (export_summary(ctx.c, ctx.ws, project) or {}).get("brief")
    if brief:  # finding values come only from the Setup brief: an upload may leave them to choose, never invent one
        plan, _ = to_brief(plan, brief)
    if action_map.FIELD in plan:
        action_map.validate(plan[action_map.FIELD], plan, {r.key: r.kind for r in intake.rules},
                            _write_tools(ctx, project))
    source = "authoring" if body.get("source") == "authoring" else "uploaded"
    row = _insert_plan(ctx, project, state["library"]["id"], plan, source)
    audit(ctx.c, ctx.ws, ctx.actor, "zen_plan.save", project, details={"version": row["version"]})
    return {"id": str(row["id"]), "version": row["version"]}


def _write_tools(ctx, project):
    """Use the registered write operations in the project's locally mirrored environment."""
    from anvil.rlgym.catalog import dataset_proof, environment_readiness

    row = ctx.c.execute(
        """SELECT config->'v4_arrival'->'template'->>'release_id' AS release
           FROM projects.projects WHERE workspace_id=%s AND project_id=%s""",
        (ctx.ws, project),
    ).fetchone()
    if not row or not row["release"]:
        return set()
    environment, _ = environment_readiness.dataset_environment(
        ctx, row["release"], allow_registered=True, mirrored_only=True
    )
    if not environment:
        return set()
    spec = dataset_proof.environment_spec(ctx.c, environment)
    return {op["operation_id"] for op in spec["operations"] if op["effect"] == "write"}


def _save_action_mapping(ctx, project, body):
    ctx.c.execute(
        "SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR NO KEY UPDATE",
        (ctx.ws, project),
    )
    state = _state(ctx.c, ctx.ws, project)
    require(state and state["plan"] and str(state["plan"]["id"]) == body.get("plan_id"),
            "CONFLICT", "The eval plan changed. Reload it before saving required actions.")
    current = state["plan"]["plan"]
    entries = body.get(action_map.FIELD)
    intake = _intake(state["library"])
    action_map.validate(entries, current, {r.key: r.kind for r in intake.rules},
                        _write_tools(ctx, project) if entries else set())
    plan = {**current, action_map.FIELD: entries}
    made = _insert_plan(ctx, project, state["library"]["id"], plan, "finding")
    audit(ctx.c, ctx.ws, ctx.actor, "zen_plan.action_mapping", project,
          details={"version": made["version"], "entries": len(entries)})
    return {"id": str(made["id"]), "version": made["version"]}


def export_associations(document):
    """The SME tasks' step associations in an Authoring export: {step key: [rule@version, ...]}, the union over tasks.

    Read from the V4 export's `tasks[].steps[]` (agreed with Authoring, 20 Dec): `key` is the step's 1-based position
    in the template, the same key the eval plan uses; `rules` are {rule_id, version, applies_to?, rationale?,
    exception?} (a "rule@version" string or a bare rule id is read too). Nothing is read when the export has none.
    """
    out = collections.defaultdict(list)
    for task in (document or {}).get("tasks") or []:
        for step in (task or {}).get("steps") or []:
            key = step.get("key", step.get("step")) if isinstance(step, dict) else None
            for rule in (step.get("rules") or []) if key is not None else []:
                if isinstance(rule, dict) and rule.get("rule_id"):
                    rule = f"{rule['rule_id']}@{rule['version']}" if rule.get("version") else rule["rule_id"]
                if isinstance(rule, str) and rule not in out[str(key)]:
                    out[str(key)].append(rule)
    return dict(out)


def _plan_from_export(ctx, project, document=None):
    """Apply the SME tasks' step associations from the arrived Authoring export, as the next eval-plan version."""
    state = _state(ctx.c, ctx.ws, project)
    require(state and state["plan"], "CONFLICT", "Save the draft sort first; the export's associations are added to it.")
    if document is None:
        row = _arrived(ctx.c, ctx.ws, project)
        document = row["document"] if row else None
    found = export_associations(document)
    require(found, "NOT_FOUND", "The arrived export carries no step associations for its tasks.")
    intake = _intake(state["library"])
    latest = {key.split("@")[0]: key for key in intake.all_keys}
    plan = copy.deepcopy(state["plan"]["plan"])
    steps = {str(s["key"]): s for s in plan["steps"]}
    added, unknown = 0, []
    for step_key, rules in found.items():
        if step_key not in steps:
            unknown.append(f"step {step_key}")
            continue
        for rule in rules:
            # The SME may cite an earlier version; the step carries the rule as the library grades it now.
            key = rule if rule in intake.all_keys else latest.get(rule.split("@")[0])
            if key is None:
                unknown.append(rule)
            elif key not in steps[step_key]["rules"]:
                steps[step_key]["rules"].append(key)
                added += 1
    require(added, "CONFLICT", "The export's associations are already in the eval plan."
            + (f" Not in this library or procedure: {', '.join(unknown[:5])}" if unknown else ""))
    made = _insert_plan(ctx, project, state["library"]["id"], plan, "authoring")
    audit(ctx.c, ctx.ws, ctx.actor, "zen_plan.from_export", project, details={"added": added, "version": made["version"]})
    return {"id": str(made["id"]), "version": made["version"], "added": added, "not_found": unknown}


def _associate(ctx, project, action, body):
    """Add an existing library rule to a step, remove it, or move it between steps. Never creates or edits a rule."""
    state = _state(ctx.c, ctx.ws, project)
    require(state and state["plan"], "CONFLICT", "Save the draft sort first.")
    require(str(state["plan"]["id"]) == body.get("plan_id"), "CONFLICT",
            "The eval plan changed; reload and check it.")
    intake = _intake(state["library"])
    key = body.get("rule")
    require(key in intake.all_keys, "VALIDATION_FAILED", "Choose a rule from the project's library.")
    plan = copy.deepcopy(state["plan"]["plan"])
    steps = {str(s["key"]): s for s in plan["steps"]}
    source, target = body.get("from_step"), body.get("to_step")
    if action == "associate":
        target = body.get("step")
        require(target in steps, "VALIDATION_FAILED", "Choose a step of this project.")
        require(key not in steps[target]["rules"], "CONFLICT", "The rule is already on this step.")
        steps[target]["rules"].append(key)
        source = None
    elif action == "disassociate":
        source = body.get("step")
        require(source in steps and key in steps[source]["rules"], "CONFLICT", "The rule is not on this step.")
        steps[source]["rules"].remove(key)
        target = None
    else:
        require(source in steps and key in steps[source]["rules"], "CONFLICT", "The rule is not on that step.")
        require(target in steps and target != source, "VALIDATION_FAILED", "Choose another step of this project.")
        require(key not in steps[target]["rules"], "CONFLICT", "The rule is already on that step.")
        steps[source]["rules"].remove(key)
        steps[target]["rules"].append(key)
    row = _insert_plan(ctx, project, state["library"]["id"], plan, "association")
    ctx.c.execute(
        """INSERT INTO catalog.zen_plan_changes (plan_id,from_plan_id,workspace_id,project_id,action,rule_key,from_step,
             to_step,actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (row["id"], state["plan"]["id"], ctx.ws, project, action, key, source, target, ctx.actor.id, ctx.actor.name),
    )
    audit(ctx.c, ctx.ws, ctx.actor, f"zen_plan.{action}", project,
          details={"rule": key, "from_step": source, "to_step": target, "version": row["version"]})
    return {"id": str(row["id"]), "version": row["version"]}


def _approve(ctx, project, kind, body):
    state = _state(ctx.c, ctx.ws, project)
    require(state and state["plan"], "CONFLICT", "Save the draft sort first.")
    require(str(state["plan"]["id"]) == body.get("plan_id"), "CONFLICT", "The eval plan changed; reload and check it.")
    require(kind not in state["approvals"], "CONFLICT", "This version is already approved.")
    if kind == "plan":
        from anvil.rlgym.zen_grading import readiness

        work = readiness.rule_blockers(ctx.c, ctx.ws, project, state, approving=True)
        require(not work, "CONFLICT", " ".join(item["gap"] for item in work))
        plan = state["plan"]["plan"]
        if plan.get(action_map.FIELD):
            intake = _intake(state["library"])
            action_map.validate(plan[action_map.FIELD], plan, {r.key: r.kind for r in intake.rules},
                                _write_tools(ctx, project))
    ctx.c.execute(
        """INSERT INTO catalog.zen_plan_approvals (plan_id,kind,workspace_id,project_id,plan_sha256,compiled_sha256,
             actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (state["plan"]["id"], kind, ctx.ws, project, state["plan"]["sha256"], state["library"]["compiled_sha256"],
         ctx.actor.id, ctx.actor.name),
    )
    audit(ctx.c, ctx.ws, ctx.actor, f"zen_plan.approve_{kind}", project, details={"version": state["plan"]["version"]})
    return {"approved": kind, "version": state["plan"]["version"]}


def _save_fact_map(ctx, project, body, brief=False):
    state = _state(ctx.c, ctx.ws, project)
    require(state, "CONFLICT", "Read the rule library first.")
    fmap = body.get("fact_map")
    require(isinstance(fmap, dict) and isinstance(fmap.get("facts"), dict), "VALIDATION_FAILED",
            "Send the fact map.")
    if brief is False:
        brief = (export_summary(ctx.c, ctx.ws, project) or {}).get("brief")
    fmap, filled, setup_sources = fill_from_brief(fmap, brief, _intake(state["library"]).catalog)
    problems = facts.check_map(fmap, _intake(state["library"]).catalog, _intake(state["library"]).derived)
    require(not problems, "VALIDATION_FAILED", "; ".join(f"{p['fact']}: {p['problem']}" for p in problems[:5]))
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_fact_maps (workspace_id,project_id,fact_map,sha256,actor_id,actor_name)
           VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, project, Jsonb(fmap), jcs_sha256(fmap), ctx.actor.id, ctx.actor.name),
    ).fetchone()
    details = None
    if setup_sources:
        details = {"fact_map_id": str(row["id"]), "setup_brief_revision": brief.get("revision"),
                   "setup_brief_sha256": brief.get("sha256"), "setup_sources": setup_sources}
    audit(ctx.c, ctx.ws, ctx.actor, "zen_fact_map.save", project, details=details)
    return {"id": str(row["id"]), "from_setup_brief": filled}


def _ready_state(ctx, project):
    state = _state(ctx.c, ctx.ws, project)
    require(state and "plan" in state["approvals"], "CONFLICT",
            "The RL Admin has not approved the eval plan for the current version.")
    problems = sort_check(state)["problems"]
    require(not problems, "CONFLICT", " ".join(problems))
    require(state["fact_map"], "CONFLICT", "Save the project's fact map first.")
    return state


def _dataset_cases(ctx, project, dataset_version_id):
    """Load answers from a saved dataset's pinned restore or its legacy case records."""
    from anvil.rlgym.catalog import datasets
    from anvil.rlgym.zen_grading import whole_case

    row = ctx.c.execute(
        "SELECT document, sha256 FROM catalog.dataset_versions WHERE workspace_id=%s AND project_id=%s AND id=%s",
        (ctx.ws, project, dataset_version_id),
    ).fetchone()
    require(row, "NOT_FOUND", "No such dataset version")
    require(jcs_sha256(row["document"]) == row["sha256"].strip(), "HASH_MISMATCH",
            "The dataset version failed verification")
    # The dataset version pins the bank release its cases come from (as a suite's pin does); each case is read there
    # and checked against the bank's own fingerprint.
    bank = row["document"].get("bank") or {}
    if datasets.snapshot_pin(bank):
        return whole_case.read(ctx, project, row["document"])
    release = bank.get("release_id")
    require(release, "CONFLICT", "This dataset version names no bank release.")
    return [_bank_case(release, case, bank.get("revision")) for case in row["document"]["cases"]]


def _bank_case(release, case, revision=None):
    """A case's records at the bank revision it is pinned to: its own, else the dataset version's (a saved
    dataset version pins one revision for the whole bank, not one per case)."""
    from anvil.rlgym.catalog import datasets

    kind = case.get("case_kind") or case.get("kind")
    at = case.get("revision", revision)
    require(at is not None, "CONFLICT", "The case names no bank revision.")
    records = datasets.records(release, kind, case["case_id"], at)["records"]
    return {"case_id": case["case_id"], "case_kind": kind, "records": records}


def case_rule(intake, rule):
    return rule.kind == "case" and all(
        intake.catalog[f]["availability"] != "episode_evidence" for f in _reads(intake, rule)
    )


def _status_scope(intake, plan, fmap):
    """The case-data rules a rule-status fact is worked out over: the plan's case rules that read no rule-status fact,
    directly or through a derived fact (so none depends on itself)."""
    computed = set(facts.rule_status_entries(fmap))
    rules = {r.key: r for r in intake.rules}
    keys = [k for k in dict.fromkeys(plan_keys(plan)) if k in rules and case_rule(intake, rules[k])]
    return [k for k in keys if rules[k].met is not None and not computed & set(_reads(intake, rules[k]))]


def _reads(intake, rule):
    from anvil.rlgym.zen_grading import predicate as P

    seen, todo = set(), list(rule.facts)
    while todo:
        fact = todo.pop()
        if fact in seen:
            continue
        seen.add(fact)
        item = (intake.derived or {}).get(fact)
        if item:
            todo += P.facts_of(item["definition"])
    return seen


def rule_status_facts(intake, plan, fmap, run_zen, unmapped=frozenset()):
    """A step for _case_inputs: sets each rule-status fact from the case rules' expected statuses (one ZEN run)."""
    entries = facts.rule_status_entries(fmap)
    if not entries or plan is None or run_zen is None:
        return None
    scope = _status_scope(intake, plan, fmap)
    rules = {r.key: r for r in intake.rules}
    excluded = known_gap_rules(intake, fmap)
    only = {"steps": [{"key": "rule-statuses", "rules": scope, "finding": {"rules": [], "otherwise": None},
                       "outcome": True}]}

    def apply(items):
        exp = grader.expected(only, rules, intake.catalog, items, run_zen, many=intake.many, with_episode=False,
                              unmapped=set(unmapped), excluded=excluded)
        for item in items:
            statuses = {k: v["status"] for k, v in exp[item["case_id"]]["rules"].items()}
            for fact, entry in entries.items():
                value = facts.rule_status_value(entry, statuses)
                for target in [item["facts"], *(item.get("parties") or [])]:
                    if value is None:
                        target.pop(fact, None)
                    else:
                        target[fact] = value
        return True

    return apply


def _case_inputs(intake, fmap, cases, evaluate=None, statuses=None, *, run_zen=None, labels_document=None):
    """Each case's facts: the map's fields, derivations and Setup values, then its derived facts in dependency order
    (expressions and the library's own definitions). With a party collection named in the map, also once per party.
    `statuses` (rule_status_facts) then sets the facts worked out over the case rules' results, and the derived facts
    are worked out again so those that read them see them."""
    out, resolving = [], []
    party_shape = facts.party_shape(fmap)
    collection = party_shape["collection"] if party_shape else fmap.get("party_collection")
    prepare_script = script_facts.script_compiler(run_zen)
    for case in cases:
        records = case["records"]
        errors = []
        case_labels = ((labels_document or {}).get("cases") or {}).get(case["case_id"], {}).get("labels")
        split = facts.by_party(fmap, intake.catalog, records, errors=errors, prepare_script=prepare_script,
                               case_labels=case_labels)
        if split is not None:  # Studio's form: entries marked party, read on each party's own rows
            case_level, parties = split
            item = {"case_id": case["case_id"], "case_kind": case["case_kind"], "facts": case_level,
                    "fact_errors": errors}
            resolving.append({"facts": item["facts"], "context": {"records": records}})
            if len(parties) > 1:
                item["parties"] = [party_facts for party_facts, _ in parties]
                resolving += [{"facts": party_facts, "context": {"records": view}} for party_facts, view in parties]
            out.append(item)
            continue
        item = {"case_id": case["case_id"], "case_kind": case["case_kind"],
                "facts": facts.case_facts(fmap, intake.catalog, records, errors=errors, prepare_script=prepare_script,
                                          case_labels=case_labels),
                "fact_errors": errors}
        resolving.append({"facts": item["facts"], "context": {"records": records}})
        parties = (records.get(collection) or []) if collection else []
        parties = [
            row for row in ([parties] if isinstance(parties, dict) else parties)
            if isinstance(row, dict)
        ]
        if len(parties) > 1:
            item["parties"] = []
            for person in parties:
                narrowed = {**records, collection: [person]}
                party_facts = facts.case_facts(fmap, intake.catalog, narrowed, prepare_script=prepare_script,
                                               case_labels=case_labels)
                item["parties"].append(party_facts)
                resolving.append({"facts": party_facts, "context": {"records": narrowed}})
        out.append(item)
    facts.resolve(fmap, intake.catalog, resolving, derived=intake.derived, evaluate=evaluate)
    if statuses is not None and statuses(out):
        facts.resolve(fmap, intake.catalog, resolving, derived=intake.derived, evaluate=evaluate)
    return out


def evaluate_dataset(intake, plan, fmap, cases, run_zen, limit=checks.DEFAULT_CONSTANT_LIMIT, *, labels_document=None):
    """Solvability, row coverage and the constant-answer check for a list of cases (pure but for ZEN)."""
    rules = {r.key: r for r in intake.rules}
    unmapped = _unmapped(intake, plan, fmap)
    excluded = known_gap_rules(intake, fmap)
    from anvil.rlgym.zen_grading import answers

    items, exp = answers.evaluate(cases, intake, plan, fmap, run_zen, unmapped, labels_document, excluded=excluded)
    for item in items:
        exp[item["case_id"]]["fact_errors"] = item.get("fact_errors") or []
    used = {k for k in plan_keys(plan) if k in rules and k not in excluded
            and (not isinstance(cases, answers.CaseBatch) or case_rule(intake, rules[k]))}
    rows = {k: compiler.rows_for(rules[k]) for k in sorted(used)}
    kinds = sorted({i["case_kind"] for i in items if i["case_kind"]})
    cov = checks.coverage(rows, exp, kinds)
    reached = collections.Counter(line["rule"] for line in cov if line["total"])
    rule_cover = [{"rule": k, "kind": rules[k].kind, "cases": sum(
        1 for item in exp.values() if item["rules"].get(k, {}).get("status") not in (None, "not_applicable", "unmapped")),
        "rows_reached": reached.get(k, 0), "rows": len(rows[k])} for k in sorted(used)]
    const = checks.constant_answer(plan, rules, exp, limit)
    return {"solvability": checks.solvability(plan, exp, [f for f in unmapped
                                                          if intake.catalog[f]["availability"] == "case_data"
                                                          and not facts.gap_reason(fmap, f)]),
            "coverage": cov, "rule_coverage": rule_cover,
            "data_request": checks.data_request_lines(cov), "constant_answer": const,
            "expected": exp, "case_kinds": kinds}


def _run_checks(ctx, project, body, run_zen, load_cases):
    dataset = body.get("dataset_version_id")
    require(isinstance(dataset, str), "VALIDATION_FAILED", "Choose a dataset version.")
    require("constant_answer_limit" not in body, "VALIDATION_FAILED",
            "The constant-answer limit comes from the suite's scoring profile; it is not set per run of the checks.")
    from anvil.rlgym.zen_grading import readiness

    if readiness.applies(ctx.c, ctx.ws, project):
        readiness.require_rules(ctx, project)
    checked = check_case_mix(ctx, project, load_cases(ctx, project, dataset), run_zen)
    return store_checks(ctx, project, dataset, checked)


def check_case_mix(ctx, project, cases, run_zen, *, labels_document=None):
    state = _ready_state(ctx, project)
    scoring, limit = constant_answer_limit()
    intake = _intake(state["library"])
    fmap = state["fact_map"]["fact_map"]
    if hasattr(getattr(run_zen, "expressions", None), "start"):
        run_zen.expressions.start(fmap.get("expression_budget_s", expressions.DEFAULT_BUDGET_S))
    receipt = evaluate_dataset(intake, state["plan"]["plan"], fmap, cases, run_zen, limit,
                               labels_document=labels_document)
    receipt["plan_version"] = state["plan"]["version"]
    receipt["scoring_profile"] = scoring
    return state, receipt


def store_checks(ctx, project, dataset, checked):
    state, receipt = checked
    receipt = {**receipt, "dataset_version_id": dataset}
    digest = jcs_sha256(receipt)
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_check_receipts (workspace_id,project_id,dataset_version_id,plan_id,fact_map_id,
             receipt,sha256,blocked,actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, project, dataset, state["plan"]["id"], state["fact_map"]["id"], Jsonb(receipt),
         digest, receipt["constant_answer"]["blocked"], ctx.actor.id, ctx.actor.name),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "zen_checks.run", project, details={"dataset_version_id": dataset})
    return {"id": str(row["id"]), "blocked": receipt["constant_answer"]["blocked"], "sha256": digest,
            "reason": receipt["constant_answer"]["reason"], "scorable": receipt["solvability"]["scorable"]}


def _describe(ctx, project, body, model):
    state = _state(ctx.c, ctx.ws, project)
    require(state and state["plan"], "CONFLICT", "Save the draft sort first.")
    intake = _intake(state["library"])
    try:
        out = scenario.convert(body.get("text"), intake, set(plan_keys(state["plan"]["plan"])),
                               model or scenario.client_for_scenarios())
    except scenario.ScenarioError as error:
        raise GymError("VALIDATION_FAILED", str(error)) from error
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_scenarios (workspace_id,project_id,description,proposal,model,actor_id,actor_name)
           VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, project, body["text"].strip(), Jsonb({"facts": out["facts"], "outside": out["outside"]}),
         Jsonb(out["model"]), ctx.actor.id, ctx.actor.name),
    ).fetchone()
    return {"id": str(row["id"]), **out}


def _send_data_request(ctx, project, body, send_request, kinds=None):
    """Each situation (facts, number of cases, case kind) becomes one Data Studio request. No answer is typed."""
    from anvil.rlgym.catalog import datasets

    state = _state(ctx.c, ctx.ws, project)
    require(state and state["plan"], "CONFLICT", "Save the draft sort first.")
    intake = _intake(state["library"])
    if kinds is None:
        _, kinds = datasets.project_scope(ctx, project)
    try:
        situations = scenario.check_situations(body.get("situations"), intake,
                                               set(plan_keys(state["plan"]["plan"])), kinds)
    except scenario.ScenarioError as error:
        raise GymError("VALIDATION_FAILED", str(error)) from error
    # A situation is from Authoring only when it is one of the SME's data requests in the arrived export (the same task
    # and the same facts): decided here, never taken from the request.
    from_export = set()
    arrived = _arrived(ctx.c, ctx.ws, project)
    for request in export_data_requests(arrived["document"] if arrived else None):
        try:
            typed = [{"fact": f["fact"], "value": scenario._typed(f["value"], intake.catalog[f["fact"]])}
                     for f in request["facts"]]
        except (scenario.ScenarioError, KeyError, TypeError):
            continue
        from_export.add((str(request.get("task_id") or ""), jcs_sha256(typed)))
    for item, sent in zip(situations, body["situations"], strict=True):
        task = str(sent.get("task_id") or "")
        if (task, jcs_sha256(item["facts"])) in from_export:  # an SME's data request from the export, as it came
            item.update(source="authoring", task_id=task)
    send = send_request or datasets.preview_request
    requests = []
    for item in situations:
        words = scenario.describe(item, intake.catalog)
        if item.get("source") == "authoring":
            words = "From Authoring (an SME's data request). " + words
        # The facts travel as they are: Studio's fact-driven generator makes the cases from them (owner, 20 Dec).
        made = send(ctx, project, {"case_kind": item["case_kind"], "count": item["cases"], "description": words,
                                   "situation": {"facts": item["facts"], "cases": item["cases"]},
                                   "source": item.get("source", "rl_gym")})
        requests.append({"inbox_id": str(made["id"]), "cases": item["cases"], "case_kind": item["case_kind"],
                         "source": item.get("source", "rl_gym")})
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_data_requests (workspace_id,project_id,plan_id,situations,requests,actor_id,
             actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, project, state["plan"]["id"], Jsonb(situations), Jsonb(requests), ctx.actor.id, ctx.actor.name),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "zen_data_request.send", project,
          details={"cases": sum(r["cases"] for r in requests)})
    return {"id": str(row["id"]), "requests": requests}


# --- the arrived Authoring export: library, Setup brief, the SME's data requests -------------------------------

def _arrived(c, ws, project):
    return c.execute(
        """SELECT s.export_id, s.document FROM projects.v4_export_snapshots s JOIN projects.projects p
             ON p.workspace_id=s.workspace_id AND p.project_id=s.project_id
           WHERE s.workspace_id=%s AND s.project_id=%s AND s.export_id=p.config->'v4_arrival'->>'export_sha256'""",
        (ws, project),
    ).fetchone()


def export_brief(document):
    """What grading reads from the export's Setup brief (written by the PM or Admin in Setup): per step, by the step's
    name, its meaning, finding values and named values; and the bank's time zone. None when the export has none."""
    brief = (document or {}).get("setup_brief")
    content = (brief or {}).get("content") if isinstance(brief, dict) else None
    if not isinstance(content, dict):
        return None
    steps = {}
    for name, item in (content.get("steps") or {}).items():
        if not isinstance(item, dict):
            continue
        named = [{"name": str(v["name"]), "value": v.get("value"), "unit": v.get("unit") or "",
                  "source": v.get("source") or ""}
                 for v in item.get("values") or [] if isinstance(v, dict) and v.get("name")]
        steps[name] = {"meaning": str(item.get("meaning") or ""),
                       "finding_values": [str(v) for v in item.get("findingValues") or []],
                       "named_values": named, "not_in_sop": bool(item.get("notInSop"))}
    routing = content.get("routing") if isinstance(content.get("routing"), dict) else {}
    return {"revision": brief.get("revision"), "sha256": brief.get("content_sha256"),
            "confirmed": brief.get("confirmed"), "steps": steps, "time_zone": routing.get("timeZone"),
            "addresses_send_backs": [str(i) for i in brief.get("addresses_send_backs") or [] if isinstance(i, str)]}


def export_data_requests(document):
    """The SME's data requests in the export (adi.forge.coverage-situation.v1): a situation as fact = value (a date fact
    may be a range {from, to}) and a number of cases; no free text. Listed for the RL Admin, who sends them to Data
    Studio (principle 11)."""
    out = []
    for item in (document or {}).get("data_requests") or []:
        if not isinstance(item, dict) or item.get("schema_version") != "adi.forge.coverage-situation.v1":
            continue
        pairs = [{"fact": f.get("fact"), "value": f.get("value")} for f in item.get("facts") or []
                 if isinstance(f, dict) and f.get("fact")]
        out.append({"task_id": item.get("task_id"), "situation": item.get("situation"), "facts": pairs,
                    "cases": item.get("cases"), "source": "authoring"})  # coverage carries no free text
    return out


def finding_values_not_in_brief(step, brief):
    """The finding values the eval plan gives a step that the Setup brief does not list for it."""
    allowed = (brief or {}).get("finding_values") or []
    if not allowed:
        return []
    finding = step.get("finding") or {}
    used = [r.get("value") for r in finding.get("rules") or []] + [finding.get("otherwise")]
    return [v for v in dict.fromkeys(used) if v is not None and v not in allowed]


def _brief_value(named, name, path):
    require(isinstance(name, str) and name.strip(), "VALIDATION_FAILED", f"{path}: give the Setup brief value's name.")
    item = named.get(name)
    require(item, "VALIDATION_FAILED", f"{path}: the Setup brief has no named value '{name}'.")
    return item


def _brief_source(item):
    return f"Setup brief: {item['name']}" + (f" ({item['unit']})" if item["unit"] else "")


def _setup_value(value):
    """Keep native brief values and read explicit JSON numbers, booleans, arrays and objects from text."""
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
            # The fact map is canonical JSON. Keep text that does not represent a finite JSON value.
            json.dumps(decoded, allow_nan=False)
        except (ValueError, RecursionError):
            return value
        if isinstance(decoded, (bool, int, float, list, dict)):
            return decoded
    return value


def fill_from_brief(fmap, brief, catalog):
    """Resolve named references in facts and the Setup block before saving the map.

    Facts use their catalog type. The Setup block has no catalog type, so it uses the brief's native or JSON value.
    The brief's time zone goes into the calendar when the map has none.
    """
    fmap = copy.deepcopy(fmap)
    filled = []
    named = {v["name"]: v for s in ((brief or {}).get("steps") or {}).values() for v in s["named_values"]}
    for fact_id, entry in fmap["facts"].items():
        if not (isinstance(entry, dict) and entry.get("from") == "setup" and "named" in entry and "value" not in entry):
            continue
        item = _brief_value(named, entry["named"], fact_id)
        require(fact_id in catalog, "VALIDATION_FAILED", f"{fact_id}: not a fact in the catalog.")
        try:
            entry["value"] = scenario._typed(item["value"], catalog[fact_id])
        except scenario.ScenarioError as error:
            raise GymError("VALIDATION_FAILED", f"{fact_id}: the Setup brief's '{item['name']}' is {error}.") from error
        entry.setdefault("source", _brief_source(item))
        filled.append(fact_id)
    setup_sources = {}
    setup = fmap.get("setup")
    if isinstance(setup, dict):
        for key, entry in setup.items():
            if isinstance(entry, dict) and entry.keys() == {"named"}:
                path = f"setup.{key}"
                item = _brief_value(named, entry["named"], path)
                setup[key] = _setup_value(copy.deepcopy(item["value"]))
                setup_sources[key] = _brief_source(item)
                filled.append(path)
    zone = (brief or {}).get("time_zone")
    if zone and not (fmap.get("calendar") or {}).get("time_zone"):
        fmap["calendar"] = {**(fmap.get("calendar") or {}), "time_zone": zone}
        filled.append("calendar.time_zone")
    return fmap, filled, setup_sources


def _request_problems(item, intake, rule_keys):
    allowed = {f["id"] for f in scenario.allowed_facts(intake, rule_keys)}
    problems = [f"{f['fact']} is not a case fact this project's rules use" for f in item["facts"]
                if f["fact"] not in allowed]
    if type(item.get("cases")) is not int or not 1 <= item["cases"] <= 50:
        problems.append("asks for a number of cases outside 1 to 50")
    return problems


def _export_requests(c, ws, project, arrived, intake, rule_keys):
    """The SME's data requests from the export, each with what stops it being sent and whether it was sent."""
    sent = set()
    for row in c.execute("SELECT situations FROM catalog.zen_data_requests WHERE workspace_id=%s AND project_id=%s",
                         (ws, project)).fetchall():
        for item in row["situations"]:
            if item.get("source") == "authoring":
                sent.add((item.get("task_id"), jcs_sha256(item["facts"])))
    out = []
    for item in (arrived or {}).get("data_requests") or []:
        problems = _request_problems(item, intake, rule_keys)
        typed = None
        if not problems:
            try:
                typed = [{"fact": f["fact"], "value": scenario._typed(f["value"], intake.catalog[f["fact"]])}
                         for f in item["facts"]]
            except scenario.ScenarioError as error:
                problems.append(f"a value is {error}")
        out.append({**item, "problems": problems,
                    "sent": bool(typed) and (str(item.get("task_id") or ""), jcs_sha256(typed)) in sent})
    return out


def _catalog_for(c, ws, pinned):
    """The bank's fact catalog a library is written over, as the RL Gym was given it before by upload (any project):
    the fallback for an export that does not carry its catalog. Catalogs are told apart by their hash: when two
    different catalogs were given under the same name, none is guessed (the export must carry its own)."""
    rows = c.execute(
        """SELECT fact_catalog FROM catalog.zen_libraries WHERE workspace_id=%s
             AND (fact_catalog->>'catalog_id') || '@' || (fact_catalog->>'version') = %s
           ORDER BY created_at DESC""",
        (ws, pinned),
    ).fetchall()
    distinct = {jcs_sha256(row["fact_catalog"]): row["fact_catalog"] for row in rows}
    return next(iter(distinct.values())) if len(distinct) == 1 else None


def _record_export(ctx, project, digest, library_id, brief, requests, result):
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_export_intakes (workspace_id,project_id,export_sha256,library_id,brief,data_requests,
             result,actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (ctx.ws, project, digest, library_id, Jsonb(brief), Jsonb(requests), Jsonb(result), ctx.actor.id,
         ctx.actor.name),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "zen_export.take", project, details={"export_sha256": digest, **result})
    return row


def take_export(ctx, project, run_zen, *, document=None, digest=None):
    """What the arrived Authoring export carries, read and tested: the library (over the catalog the export carries,
    checked by its hash, else the one uploaded before), the fact map it carries, the eval plan from the SME's step
    associations, the Setup brief and the SME's data requests. Run on arrival under the person who pressed Export
    (on_arrival, owner 20 Dec 2026), or by the RL Admin for an export that names no exporter. The library is read and
    compiled as an upload would be, unless the project already has this exact library."""
    if document is None:
        row = _arrived(ctx.c, ctx.ws, project)
        require(row, "NOT_FOUND", "No Authoring export has arrived for this project.")
        document, digest = row["document"], row["export_id"]
    brief, requests = export_brief(document), export_data_requests(document)
    part = (document or {}).get("rule_library") or {}
    lib = part.get("library") if isinstance(part, dict) else None
    library_id, result = None, {"export_library_sha256": part.get("sha256") if isinstance(part, dict) else None}
    if not isinstance(lib, dict):
        result.update(library="none", message="The export carries no rule library.")
    else:
        catalog, problem = export_catalog(part, lib)
        if catalog is None and not problem:  # an export without its catalog: the one given before by upload
            catalog = _catalog_for(ctx.c, ctx.ws, lib.get("fact_catalog"))
            if catalog is not None:
                result["catalog"] = {"from": "upload", "sha256": jcs_sha256(catalog)}
        elif catalog is not None:
            result["catalog"] = {"from": "export", "sha256": jcs_sha256(catalog)}
        if problem:
            result.update(library="refused", message=problem)
        elif catalog is None:
            result.update(library="refused", message=(
                f"The library is written over the fact catalog {lib.get('fact_catalog')}, which the export does not "
                "carry and the RL Gym has not been given yet. Add the library and its fact catalog once with the "
                "upload."))
        else:
            body = {"library": lib, "fact_catalog": catalog, "requirements": None}
            latest = _latest(ctx.c, ctx.ws, "zen_libraries", project)
            if latest and latest["sha256"].strip() == jcs_sha256(body):
                library_id = latest["id"]
                result.update(library="unchanged", message="The project already has this library.")
            else:
                try:
                    with ctx.c.transaction():
                        made = _intake_library(ctx, project, body, run_zen)
                        library_id = made["id"]
                        result.update(library="read", graded=made["graded"], passed=made["passed"],
                                      tables=made["tables"])
                except GymError as error:
                    library_id = None
                    result = {"export_library_sha256": result["export_library_sha256"], "library": "refused",
                              "message": error.message}
    if library_id is not None:
        state = _state(ctx.c, ctx.ws, project)
        earlier = ctx.c.execute(
            """SELECT * FROM catalog.zen_plans WHERE workspace_id=%s AND project_id=%s ORDER BY version DESC LIMIT 1""",
            (ctx.ws, project)).fetchone()
        if state["plan"] is None and earlier is not None:
            result["plan"] = _carry_plan(ctx, project, earlier, library_id, _intake(state["library"]))
        # The sort is the SME's step associations (owner, 20 Dec 2026): the plan is made or updated from them.
        result["sort"] = _sort_from_export(ctx, project, document, brief)
        if isinstance(part.get("fact_map"), dict):
            result["fact_map"] = _fact_map_from_export(ctx, project, part["fact_map"], brief)
    if brief:
        answered = _answered_by(ctx.c, ctx.ws, project, brief)
        if answered:
            result["answered"] = answered
        moved = _plan_to_brief(ctx, project, brief, force=bool(answered))
        if moved:
            result["plan_to_brief"] = moved
    result.update(steps=len((brief or {}).get("steps") or {}), data_requests=len(requests))
    row = _record_export(ctx, project, digest, library_id, brief, requests, result)
    return {"id": str(row["id"]), "library_id": str(library_id) if library_id else None, **result}


def export_catalog(part, lib):
    """(catalog, problem) from the export's rule_library.catalog {name, sha256, facts} (owner, 20 Dec 2026; agreed with
    Authoring: `facts` is the whole fact-catalog document, `document` is read too): the catalog is used only when its
    canonical hash is the one named and it is the catalog the library is written over. (None, None) when the export
    carries no catalog."""
    item = part.get("catalog")
    if item is None:
        return None, None
    document = (item.get("facts") if isinstance(item.get("facts"), dict) else item.get("document")) \
        if isinstance(item, dict) else None
    if not isinstance(document, dict) or not isinstance(document.get("facts"), list):
        return None, "The export's fact catalog has no facts."
    if jcs_sha256(document) != item.get("sha256"):
        return None, (f"The export's fact catalog does not match its SHA-256 ({str(item.get('sha256'))[:12]}…); it "
                      "was not used.")
    name = f"{document.get('catalog_id')}@{document.get('version')}"
    if item.get("name") not in (None, name) or lib.get("fact_catalog") not in (None, name):
        return None, f"The library is written over {lib.get('fact_catalog')}, but the export's catalog is {name}."
    return document, None


def _fact_map_from_export(ctx, project, item, brief):
    """The export's rule_library.fact_map {sha256, map}, saved as the project's fact map with no upload (owner, 20 Dec
    2026), after the same checks as an upload. Unmapped facts still block Make evals ready."""
    fmap = item.get("map")
    if not isinstance(fmap, dict) or jcs_sha256(fmap) != item.get("sha256"):
        return {"saved": False, "message": "The export's fact map does not match its SHA-256; it was not saved."}
    state = _state(ctx.c, ctx.ws, project)
    catalog = _intake(state["library"]).catalog
    from anvil.rlgym.catalog.situation_cases import studio_catalog

    made_for = (fmap.get("catalog") or {}).get("facts_sha256")
    if made_for and made_for != jcs_sha256(studio_catalog(fmap, catalog)):
        return {"saved": False, "message": f"The export's fact map was made for catalog {made_for[:12]}…, not the "
                                           "library's; it was not saved."}
    try:
        if (state["fact_map"] and isinstance(fmap.get("facts"), dict)
                and state["fact_map"]["fact_map"] == fill_from_brief(fmap, brief, catalog)[0]):
            return {"saved": False, "unchanged": True, "sha256": item["sha256"]}
        with ctx.c.transaction():
            saved = _save_fact_map(ctx, project, {"fact_map": fmap}, brief=brief)
    except GymError as error:
        return {"saved": False, "message": error.message}
    return {"saved": True, "id": saved["id"], "sha256": item["sha256"], "from_setup_brief": saved["from_setup_brief"]}


def _outcome_step(ctx, project):
    """The name of the procedure's finishing (decision) step, from the released template the project is pinned to."""
    from anvil.rlgym.catalog import eval_readiness

    pin = (ctx.c.execute("SELECT config->'v4_arrival' AS pin FROM projects.projects WHERE workspace_id=%s AND "
                         "project_id=%s", (ctx.ws, project)).fetchone() or {}).get("pin")
    if not pin:
        return None
    try:
        compiled, _ = eval_readiness.verified_snapshot(ctx.c, ctx.ws, project, pin["export_sha256"])
    except (GymError, KeyError, TypeError):
        return None
    steps = (compiled.get("template") or {}).get("steps") or []
    named = [s.get("name") for s in steps if s.get("result_kind") == "decision"] \
        or [s.get("name") for s in steps if s.get("finishing")]
    return named[0] if len(named) == 1 else None


def _sort_from_export(ctx, project, document, brief):
    """The eval plan from the SME tasks' steps and their rule associations in the export. A project with no plan gets
    one: the export's steps, each with its associated rules at the version the library grades, the procedure's
    finishing step carrying the case's outcome, and every finding value still to choose from the Setup brief (the RL
    Admin assigns them and approves the plan). A project with a plan gets the associations it lacks, as a new
    version. Then the sort is checked (sort_check)."""
    state = _state(ctx.c, ctx.ws, project)
    found = export_associations(document)
    if not found:
        return {"made": False, "message": "The export carries no step associations.", **sort_check(state)}
    if state["plan"] is not None:
        try:
            with ctx.c.transaction():
                added = _plan_from_export(ctx, project, document=document)
        except GymError as error:
            return {"made": False, "message": error.message, **sort_check(_state(ctx.c, ctx.ws, project))}
        return {"made": False, "added": added["added"], "version": added["version"],
                **sort_check(_state(ctx.c, ctx.ws, project))}
    intake = _intake(state["library"])
    latest = {key.split("@")[0]: key for key in intake.all_keys}
    names = {}
    for task in (document or {}).get("tasks") or []:
        for step in task.get("steps") or []:
            if isinstance(step, dict) and step.get("key") is not None:
                names.setdefault(str(step["key"]), step.get("name"))
    outcome = _outcome_step(ctx, project)
    steps, unknown = [], []
    for key in sorted(names, key=lambda k: (len(k), k)):
        rules = []
        for rule in found.get(key, []):
            now = rule if rule in intake.all_keys else latest.get(rule.split("@")[0])
            if now is None:
                unknown.append(rule)
            elif now not in rules:
                rules.append(now)
        steps.append({"key": key, "name": names[key], "rules": rules,
                      "finding": {"rules": [], "otherwise": None}, "outcome": names[key] == outcome})
    plan = {"steps": steps}
    problems = grader.check_plan(plan, set(intake.all_keys), intake.catalog)
    if problems:
        return {"made": False, "message": "; ".join(problems[:3]), **sort_check(state)}
    made = _insert_plan(ctx, project, state["library"]["id"], plan, "authoring")
    audit(ctx.c, ctx.ws, ctx.actor, "zen_plan.from_export", project, details={"version": made["version"]})
    return {"made": True, "version": made["version"], "not_found": unknown, **sort_check(_state(ctx.c, ctx.ws, project))}


def on_arrival(c, workspace, project, document, digest, run_zen=None):
    """The export is read when it arrives, with no Take button (owner, 20 Dec 2026): what Take does, recorded under
    the person who pressed Export in Authoring (the export's exported_by), never under a service. An export that
    does not name its exporter is left for the RL Admin to take. A failure is shown on the library tab and never
    refuses the export itself."""
    person = (document or {}).get("exported_by")
    if not (isinstance(person, dict) and isinstance(person.get("id"), str) and person["id"]
            and isinstance(person.get("name"), str) and person["name"].strip()):
        return None
    from anvil.rlgym.common import Actor, Ctx

    # Recorded with the exporter's Authoring role as the export sends it, never assumed.
    role = person.get("role") if isinstance(person.get("role"), str) and person["role"] else None
    ctx = Ctx(c, workspace, Actor(person["id"], "person", person["name"].strip(), role))
    try:
        with c.transaction():
            return take_export(ctx, project, run_zen or zen_runner(), document=document, digest=digest)
    except Exception as error:  # noqa: BLE001 - whatever fails here is shown on the tab, never stops the arrival
        message = error.message if isinstance(error, GymError) else "The export could not be read and tested."
        result = {"library": "refused", "message": message, "on_arrival": True}
        row = _record_export(ctx, project, digest, None, export_brief(document), export_data_requests(document),
                             result)
        return {"id": str(row["id"]), **result}


def _carry_plan(ctx, project, plan_row, library_id, intake):
    """A new library keeps the project's eval plan: the same steps, findings and rules, each rule at the version the
    new library grades (by rule id). A rule the new library no longer has is listed. The approvals are not carried."""
    latest = {key.split("@")[0]: key for key in intake.all_keys}
    plan, dropped = copy.deepcopy(plan_row["plan"]), []
    for step in plan["steps"]:
        kept = []
        for key in step.get("rules", []):
            now = key if key in intake.all_keys else latest.get(key.split("@")[0])
            if now is None:
                dropped.append(key)
            elif now not in kept:
                kept.append(now)
        step["rules"] = kept
    problems = grader.check_plan(plan, set(intake.all_keys), intake.catalog)
    if problems:
        return {"carried": False, "message": "; ".join(problems[:3])}
    made = _insert_plan(ctx, project, library_id, plan, "authoring")
    audit(ctx.c, ctx.ws, ctx.actor, "zen_plan.carried", project,
          details={"from_version": plan_row["version"], "version": made["version"], "dropped": dropped})
    return {"carried": True, "from_version": plan_row["version"], "version": made["version"], "dropped": dropped}


def export_summary(c, ws, project):
    """What was taken from the arrived export, for the screens. None when nothing was taken yet."""
    row = c.execute(
        """SELECT * FROM catalog.zen_export_intakes WHERE workspace_id=%s AND project_id=%s
           ORDER BY created_at DESC, id DESC LIMIT 1""",
        (ws, project),
    ).fetchone()
    arrived = _arrived(c, ws, project)
    if row is None:
        return {"arrived": arrived["export_id"] if arrived else None, "taken": None} if arrived else None
    return {"arrived": arrived["export_id"] if arrived else None, "taken": row["export_sha256"],
            "current": bool(arrived and arrived["export_id"] == row["export_sha256"]),
            "result": row["result"], "library_id": str(row["library_id"]) if row["library_id"] else None,
            "brief": row["brief"], "data_requests": row["data_requests"], "by": row["actor_name"],
            "at": row["created_at"]}


# --- finding values come only from the Setup brief (owner, 20 Dec) -----------------------------------------------

def brief_values(brief, step):
    return ((((brief or {}).get("steps") or {}).get(step.get("name")) or {}).get("finding_values")) or []


def _finding_slots(step):
    finding = step.get("finding") or {}
    return [r.get("value") for r in finding.get("rules") or []] + [finding.get("otherwise")]


def finding_problems(plan, brief):
    """Why the eval plan's findings are not yet the Setup brief's values (empty when they all are)."""
    if not brief:
        return ["No Setup brief has arrived from Authoring; the eval plan's finding values come only from it."]
    out = []
    for step in plan.get("steps") or []:
        allowed, used = brief_values(brief, step), _finding_slots(step)
        label = f"Step {step.get('key')} ({step.get('name')})"
        if not allowed:
            out.append(f"{label}: the Setup brief gives this step no finding values.")
        elif any(v is None for v in used):
            out.append(f"{label}: a finding value is still to be chosen from the Setup brief.")
        elif any(v not in allowed for v in used):
            out.append(f"{label}: {', '.join(dict.fromkeys(v for v in used if v not in allowed))} is not among "
                       f"the Setup brief's values ({', '.join(allowed)}).")
        elif any(v not in used for v in allowed):
            out.append(f"{label}: the Setup brief's value {', '.join(v for v in allowed if v not in used)} has no "
                       "result assigned. Assign it, or send it back to Setup.")
    return out


def to_brief(plan, brief):
    """The plan with every finding value the brief does not list for its step set to null (to choose)."""
    plan, changed = copy.deepcopy(plan), False
    for step in plan.get("steps") or []:
        allowed = brief_values(brief, step)
        finding = step.setdefault("finding", {"rules": [], "otherwise": None})
        for row in finding.get("rules") or []:
            if row.get("value") is not None and row["value"] not in allowed:
                row["value"], changed = None, True
        if finding.get("otherwise") is not None and finding["otherwise"] not in allowed:
            finding["otherwise"], changed = None, True
        if changed and finding.get("assigned"):
            finding["assigned"] = [a for a in finding["assigned"] if a.get("value") in allowed]
    return plan, changed


def _plan_to_brief(ctx, project, brief, force=False):
    """A new Setup brief: the current eval plan moves to its values as the next version (needs approval again)."""
    state = _state(ctx.c, ctx.ws, project)
    if not state or not state["plan"]:
        return None
    plan, changed = to_brief(state["plan"]["plan"], brief)
    if not changed and not force:
        return None
    made = _insert_plan(ctx, project, state["library"]["id"], plan, "setup_brief")
    audit(ctx.c, ctx.ws, ctx.actor, "zen_plan.to_setup_brief", project,
          details={"from_version": state["plan"]["version"], "version": made["version"]})
    return {"from_version": state["plan"]["version"], "version": made["version"],
            "to_choose": sum(v is None for st in plan["steps"] for v in _finding_slots(st))}


RESULTS = ("satisfied", "not_satisfied", "missing_information", "not_applicable")


def _choose_finding(ctx, project, body):
    """The RL Admin assigns each of the Setup brief's values for a step to a rule result (owner, 20 Dec): every value
    the brief lists must be used, none can be typed, and who assigned each value and when is kept on the plan version.

    body: {plan_id, step, values: [one per existing row], otherwise, added?: [{status, scope?, value}]}. An added row
    is a rule result of the step (all satisfied, not satisfied, information missing, not applicable), for a brief with
    more values than the draft sort has rows; nothing else about the step changes."""
    from datetime import UTC, datetime

    state = _state(ctx.c, ctx.ws, project)
    require(state and state["plan"], "CONFLICT", "Save the draft sort first.")
    require(str(state["plan"]["id"]) == body.get("plan_id"), "CONFLICT", "The eval plan changed; reload and check it.")
    brief = (export_summary(ctx.c, ctx.ws, project) or {}).get("brief")
    require(brief, "CONFLICT", "No Setup brief has arrived from Authoring yet.")
    plan = copy.deepcopy(state["plan"]["plan"])
    step = next((s for s in plan["steps"] if str(s["key"]) == str(body.get("step"))), None)
    require(step, "VALIDATION_FAILED", "Choose a step of this project.")
    allowed = brief_values(brief, step)
    require(allowed, "CONFLICT", "The Setup brief gives this step no finding values; send it back to Setup.")
    values, otherwise, added = body.get("values"), body.get("otherwise"), body.get("added") or []
    finding = step["finding"]
    require(isinstance(values, list) and len(values) == len(finding.get("rules") or []), "VALIDATION_FAILED",
            "Assign one value to each row of the finding.")
    require(isinstance(added, list) and all(
        isinstance(a, dict) and a.get("status") in RESULTS and a.get("scope", "step") in grader.SCOPES for a in added),
        "VALIDATION_FAILED", "An added row is a rule result: all satisfied, not satisfied, information missing or "
                             "not applicable.")
    chosen = [*values, *(a.get("value") for a in added), otherwise]
    require(all(v in allowed for v in chosen), "VALIDATION_FAILED",
            f"Assign the Setup brief's values only: {', '.join(allowed)}.")
    unused = [v for v in allowed if v not in chosen]
    require(not unused, "VALIDATION_FAILED",
            f"Every value the Setup brief lists must be assigned to a result; not yet: {', '.join(unused)}. "
            "If a value fits no result, send it back to Setup.")
    for row, value in zip(finding["rules"], values, strict=True):
        row["value"] = value
    for a in added:
        finding["rules"].append({"when": [{"status": a["status"], "scope": a.get("scope", "step")}],
                                 "value": a["value"]})
    finding["otherwise"] = otherwise
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    who = {"by": ctx.actor.name, "by_id": ctx.actor.id, "at": at}
    finding["assigned"] = [{"row": i, "value": r["value"], **who} for i, r in enumerate(finding["rules"])] + [
        {"row": "otherwise", "value": otherwise, **who}]
    problems = grader.check_plan(plan, set(_intake(state["library"]).all_keys), _intake(state["library"]).catalog)
    require(not problems, "VALIDATION_FAILED", "; ".join(problems[:3]))
    made = _insert_plan(ctx, project, state["library"]["id"], plan, "finding")
    audit(ctx.c, ctx.ws, ctx.actor, "zen_plan.finding", project,
          details={"step": step["key"], "version": made["version"], "added_rows": len(added)})
    return {"id": str(made["id"]), "version": made["version"]}


# --- "Send back to Setup": pushed to Authoring (owner, 20 Dec) -------------------------------------------------

SEND_BACK_SCHEMA = "adi.rlgym.setup-send-back.v1"
SEND_BACK_PARTS = ("meaning", "finding_values", "values", "sop")


def _send_back(ctx, project, body):
    """The RL Admin sends parts of steps' Setup (meaning, finding values, named values, SOP) back to the PM, with a
    reason. The message (shape agreed with Authoring, 20 Dec) is pushed to Authoring under the RL Admin's name through
    the outbox, which retries it; the project waits until an export whose Setup brief addresses it is taken."""
    from uuid import uuid4

    from anvil.rlgym.common import emit

    arrived = _arrived(ctx.c, ctx.ws, project)
    require(arrived, "CONFLICT", "No Authoring export has arrived for this project.")
    brief = arrived["document"].get("setup_brief") or {}
    reason = body.get("reason")
    require(isinstance(reason, str) and 0 < len(reason.strip()) <= 4000, "VALIDATION_FAILED",
            "Give the reason (up to 4000 characters).")
    state = _state(ctx.c, ctx.ws, project)
    steps = {str(s["key"]): s for s in ((state or {}).get("plan") or {}).get("plan", {}).get("steps", [])}
    items = body.get("items")
    require(isinstance(items, list) and 1 <= len(items) <= 50, "VALIDATION_FAILED", "Send back 1 to 50 items.")
    out = []
    for item in items:
        require(isinstance(item, dict) and item.get("part") in SEND_BACK_PARTS, "VALIDATION_FAILED",
                "Each item is a step's meaning, finding values, named values or SOP.")
        key = str(item.get("step_key") or "")
        require(key in steps, "VALIDATION_FAILED", f"Step {key or '?'} is not a step of this project.")
        line = {"step_key": key, "step_name": steps[key].get("name") or "", "part": item["part"]}
        if item.get("note"):
            line["note"] = str(item["note"]).strip()[:500]
        out.append(line)
    send_back_id = str(uuid4())
    message = {"schema_version": SEND_BACK_SCHEMA, "send_back_id": send_back_id,
               "export_sha256": arrived["export_id"], "workspace": ctx.workspace.get("slug"),
               "requested_by": {"name": ctx.actor.name, "role": "rl_admin"}, "reason": reason.strip(),
               "items": out}
    digest = jcs_sha256(message)
    revision = brief.get("revision") if isinstance(brief.get("revision"), int) else 0
    ctx.c.execute(
        """INSERT INTO catalog.zen_send_backs (id,workspace_id,project_id,export_sha256,setup_revision,body,sha256,
             actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (send_back_id, ctx.ws, project, arrived["export_id"], revision, Jsonb(message), digest,
         ctx.actor.id, ctx.actor.name))
    emit(ctx.c, ctx.ws, "forge.setup_send_back", send_back_id, {**message, "_sha256": digest}, destination="forge")
    audit(ctx.c, ctx.ws, ctx.actor, "zen_setup.send_back", project,
          details={"send_back_id": send_back_id, "items": len(out)})
    return {"send_back_id": send_back_id, "sha256": digest, "state": "sent"}


def _answered_by(c, ws, project, brief):
    """This project's open send-backs that the taken export's Setup brief says it addresses (ids)."""
    named = [str(i) for i in (brief or {}).get("addresses_send_backs") or []]
    if not named:
        return []
    done = {i for row in c.execute(
        "SELECT result FROM catalog.zen_export_intakes WHERE workspace_id=%s AND project_id=%s",
        (ws, project)).fetchall() for i in (row["result"].get("answered") or [])}
    mine = {str(r["id"]) for r in c.execute(
        "SELECT id FROM catalog.zen_send_backs WHERE workspace_id=%s AND project_id=%s", (ws, project)).fetchall()}
    return [i for i in dict.fromkeys(named) if i in mine and i not in done]


def send_backs(c, ws, project):
    """Each send-back with where it stands: delivered to Authoring or not, and answered or waiting for the PM."""
    answered = {}
    for row in c.execute("""SELECT result, export_sha256, created_at FROM catalog.zen_export_intakes
                            WHERE workspace_id=%s AND project_id=%s""", (ws, project)).fetchall():
        for i in row["result"].get("answered") or []:
            answered[i] = {"export_sha256": row["export_sha256"], "at": row["created_at"]}
    out = []
    for row in c.execute("""SELECT s.*, o.published_at, o.refused, o.last_error, o.attempts, r.reply
                            FROM catalog.zen_send_backs s
                            LEFT JOIN infra.outbox o ON o.key = s.id::text AND o.topic = 'forge.setup_send_back'
                            LEFT JOIN catalog.zen_send_back_receipts r ON r.send_back_id = s.id
                            WHERE s.workspace_id=%s AND s.project_id=%s ORDER BY s.created_at DESC""",
                         (ws, project)).fetchall():
        sid = str(row["id"])
        delivery = ("delivered" if row["published_at"] else "refused" if row["refused"]
                    else "retrying" if row["attempts"] else "queued")
        out.append({"send_back_id": sid, "reason": row["body"]["reason"], "items": row["body"]["items"],
                    "setup_revision": row["setup_revision"], "by": row["actor_name"], "at": row["created_at"],
                    "delivery": delivery, "delivery_error": row["last_error"],
                    "state": "answered" if sid in answered else "waiting", "answered": answered.get(sid),
                    "authoring_url": authoring_link(row["reply"])})
    return out


def keep_send_back_reply(c, ws, send_back_id, reply):
    """Authoring's reply to a delivered send-back ({id, project_id, setup_url}), kept once for the link."""
    if not isinstance(reply, dict):
        return
    c.execute("""INSERT INTO catalog.zen_send_back_receipts (send_back_id, workspace_id, reply) VALUES (%s,%s,%s)
                 ON CONFLICT (send_back_id) DO NOTHING""", (send_back_id, ws, Jsonb(reply)))


def authoring_link(reply):
    """The send-back on Authoring's Setup screen: Authoring's own path, on Authoring's console (never another host)."""
    import os

    path = (reply or {}).get("setup_url")
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
        return None
    from anvil.rlgym import integrations

    base = (os.environ.get("RLGYM_AUTHORING_CONSOLE_URL") or integrations.forge_url()).rstrip("/")
    return base + path


def _rule_ref(key):
    rule_id, _, version = key.rpartition("@")
    return {"rule_id": rule_id, "version": int(version)} if rule_id and version.isdigit() else {"rule_id": key,
                                                                                               "version": None}


def _export_task(document, step_key, rule):
    """The export task whose step associates this rule with this step (its SME authored it); else the first task."""
    ref = _rule_ref(rule)
    tasks = (document or {}).get("tasks") or []
    for task in tasks:
        for step in task.get("steps") or []:
            if str(step.get("key")) != step_key:
                continue
            for item in step.get("rules") or []:
                if isinstance(item, dict) and item.get("rule_id") == ref["rule_id"]:
                    return task
                if isinstance(item, str) and item.split("@")[0] == ref["rule_id"]:
                    return task
    return tasks[0] if tasks else None


def judged_points_waiting(c, ws, run):
    """The run's judged points the judge left undecided, not yet sent to the SME and not yet decided."""
    pin = library_pin(c, ws, run["suite_version_id"])
    if pin is None:
        return []
    plan = _by_id(c, ws, "zen_plans", pin["plan_id"])["plan"]
    names = {str(s["key"]): s.get("name") or str(s["key"]) for s in plan["steps"]}
    rows = c.execute(
        """SELECT DISTINCT ON (g.episode_ref) g.result, e.id AS episode_id, e.case_id, e.observation
           FROM catalog.zen_gradings g JOIN results.v4_episodes e ON e.id::text = g.episode_ref
           WHERE g.workspace_id=%s AND e.run_id=%s AND e.kind='case' AND g.plan_id=%s AND g.fact_map_id=%s
           ORDER BY g.episode_ref, g.grading_version DESC""",
        (ws, run["id"], pin["plan_id"], pin["fact_map_id"])).fetchall()
    sent = {r["id"] for r in c.execute(
        "SELECT id FROM results.sme_review_items WHERE workspace_id=%s AND kind='judged_point'", (ws,)).fetchall()}
    out = []
    for row in rows:
        if not row["result"].get("pending_judge"):
            continue
        records = step_records(row["observation"])
        for request in row["result"].get("judge_requests") or []:
            step = str(request["step"])
            texts = {p["rule"]: p["point"] for p in request["points"]}
            for rule in request.get("undecided") or []:
                item_id = f"{row['episode_id']}:{step}:{rule}"
                if item_id in sent:
                    continue
                out.append({"item_id": item_id, "episode_id": str(row["episode_id"]), "case_id": row["case_id"],
                            "step_key": step, "step_name": names.get(step, step), "rule": rule,
                            "point": texts[rule].strip(), "agent_text": _record_text(records.get(step))})
    return out


def send_judged_to_sme(ctx, run_id):
    """The RL Admin or RL Engineer sends the run's judge disagreements to the project's SME reviewer as an SME review
    batch, the existing way (rlgym.sme-review-package.v1 to Authoring's run-reviews, through the outbox). One item per
    undecided point (kind judged_point; shape agreed with Authoring, 20 Dec); never an expected answer."""
    from anvil.rlgym.common import emit

    ctx.actor.require_person()
    require(ctx.actor.profile in ("admin", "rl_engineer"), "FORBIDDEN", "Viewers cannot send an SME review")
    run = ctx.c.execute("SELECT * FROM results.v4_runs WHERE workspace_id=%s AND id=%s", (ctx.ws, run_id)).fetchone()
    require(run, "NOT_FOUND", "No such run")
    points = judged_points_waiting(ctx.c, ctx.ws, run)
    require(points, "CONFLICT", "No judged point of this run is waiting for the SME.")
    arrived = _arrived(ctx.c, ctx.ws, run["project_id"])
    require(arrived, "CONFLICT", "The project's Authoring export is not available; Authoring could not place the review.")
    document = arrived["document"]
    batch_id = "smr-" + f"{ctx.c.execute('SELECT nextval(%s) n', ('results.batch_number',)).fetchone()['n']:04d}"
    tasks, items = {}, []
    for point in points:
        task = _export_task(document, point["step_key"], point["rule"]) or {}
        task_id = str(task.get("task_id") or "")
        require(task_id, "CONFLICT", "The project's export has no task for the SME to review under.")
        ref = _rule_ref(point["rule"])
        episode = {"item_id": point["item_id"], "episode_id": point["episode_id"], "kind": "judged_point",
                   "case_id": point["case_id"],
                   "judged_point": {"step_key": point["step_key"], "step_name": point["step_name"], **ref,
                                    "point": point["point"], "agent_text": point["agent_text"]}}
        tasks.setdefault(task_id, {"task_id": task_id, "revision": task.get("submission_version"),
                                   "package_sha256": task.get("submission_sha256"), "episodes": []})
        tasks[task_id]["episodes"].append(episode)
        items.append((point, task_id, task.get("submission_version") or 1, episode["judged_point"]))
    template = document.get("template") or {}
    package = {"schema": "rlgym.sme-review-package.v1", "batch_id": batch_id, "run_id": str(run["id"]),
               "project_id": str(document.get("project_id")), "template": template,
               "scoring_pass": {"pass": 1, "reason": "Judge disagreements on the bank library's judged points"},
               "rubric": [], "tasks": [tasks[k] for k in sorted(tasks)], "synthetic": True,
               "note": "Each item is one judged point the LLM judge could not decide: met or not met, with your reason."}
    digest = jcs_sha256(package)
    ctx.c.execute(
        """INSERT INTO results.sme_review_batches(id,workspace_id,project_id,run_id,v4_run_id,template_id,
             template_version,state,batch_sha256,created_by) VALUES(%s,%s,%s,NULL,%s,%s,%s,'building',%s,%s)""",
        (batch_id, ctx.ws, run["project_id"], run["id"], str(template.get("key") or template.get("template_id")),
         int(template.get("version") or 1), digest, ctx.actor.id))
    for point, task_id, revision, judged in items:
        ctx.c.execute(
            """INSERT INTO results.sme_review_items(id,batch_id,workspace_id,episode_id,v4_episode_id,task_id,
                 task_revision,kind,judged_point) VALUES(%s,%s,%s,NULL,%s,%s,%s,'judged_point',%s)""",
            (point["item_id"], batch_id, ctx.ws, point["episode_id"], task_id, int(revision), Jsonb(judged)))
    emit(ctx.c, ctx.ws, "forge.run_review", batch_id,
         {"_path": f"/api/v1/projects/{document.get('project_id')}/run-reviews", "_batch_id": batch_id, **package,
          "batch_sha256": digest}, destination="forge")
    audit(ctx.c, ctx.ws, ctx.actor, "sme_batch.created", batch_id,
          details={"v4_run_id": str(run["id"]), "items": len(items), "sha256": digest, "kind": "judged_point"})
    return {"batch_id": batch_id, "items": len(items)}


JUDGED_DECISIONS = ("met", "not_met")


def receive_judged_decisions(c, ws, actor, batch, body):
    """Authoring posts the SME reviewer's decisions on judged points (rlgym.sme-decisions.v1): met or not_met, with
    the reason, under the SME's name. Each decision is final. When every undecided point of a case is decided, the
    case is completed as the next grading version (no re-score)."""
    from anvil.rlgym.suite_runs import service as suite_runs

    require(body.get("schema") == "rlgym.sme-decisions.v1", "VALIDATION_FAILED",
            "schema must be rlgym.sme-decisions.v1")
    require(batch["state"] in ("sent", "in_review", "decided"), "CONFLICT", f"Batch {batch['id']} is {batch['state']}")
    decisions = body.get("decisions") or []
    require(decisions, "VALIDATION_FAILED", "decisions are required")
    items = {i["id"]: i for i in c.execute("SELECT * FROM results.sme_review_items WHERE batch_id=%s",
                                           (batch["id"],)).fetchall()}
    run = c.execute("SELECT * FROM results.v4_runs WHERE workspace_id=%s AND id=%s",
                    (ws, batch["v4_run_id"])).fetchone()
    touched = set()
    for d in decisions:
        item = items.get(d.get("item_id"))
        require(item, "VALIDATION_FAILED", "Unknown item in this batch", item=d.get("item_id"))
        require(item["kind"] == "judged_point", "VALIDATION_FAILED", "This item is not a judged point",
                item=item["id"])
        decision = d.get("decision")
        require(decision in JUDGED_DECISIONS, "VALIDATION_FAILED", "A judged point is decided met or not_met",
                item=item["id"])
        require(d.get("verdict") in (None, decision), "VALIDATION_FAILED", "verdict must match the decision",
                item=item["id"])
        point = item["judged_point"]
        rule = f"{point['rule_id']}@{point['version']}" if point.get("version") is not None else point["rule_id"]
        require(d.get("criterion_id") == rule, "VALIDATION_FAILED", "criterion_id must name the judged rule",
                item=item["id"])
        rationale, decided_by = (d.get("rationale") or "").strip(), (d.get("decided_by") or "").strip()
        require(rationale, "VALIDATION_FAILED", "A rationale is required", item=item["id"])
        require(decided_by, "VALIDATION_FAILED", "decided_by is required", item=item["id"])
        evidence = d.get("evidence_sha256")
        require(evidence is None or (isinstance(evidence, str) and len(evidence) == 64
                                     and all(ch in "0123456789abcdef" for ch in evidence)),
                "VALIDATION_FAILED", "evidence_sha256 must be a SHA-256 hex digest", item=item["id"])
        if item["decision"]:
            require(item["decision"] == decision, "CONFLICT", "An SME decision is final", item=item["id"])
            continue
        c.execute("""UPDATE results.sme_review_items SET decision=%s, rationale=%s, decided_by=%s, decided_at=now(),
                       criterion_id=%s, review_verdict=NULL, evidence_sha256=%s WHERE id=%s""",
                  (decision, rationale, decided_by, rule, evidence, item["id"]))
        c.execute(
            """INSERT INTO catalog.zen_judge_settlements (workspace_id,project_id,run_id,episode_id,step,rule_key,met,
                 reason,actor_id,actor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (ws, run["project_id"], run["id"], item["v4_episode_id"], point["step_key"], rule, decision == "met",
             rationale, decided_by, f"{decided_by} (SME reviewer, in Authoring)"))
        touched.add(str(item["v4_episode_id"]))
    left = c.execute("SELECT count(*) AS n FROM results.sme_review_items WHERE batch_id=%s AND decision IS NULL",
                     (batch["id"],)).fetchone()["n"]
    c.execute("UPDATE results.sme_review_batches SET state=%s, decided_at=CASE WHEN %s THEN now() END WHERE id=%s",
              ("decided" if not left else "in_review", not left, batch["id"]))
    completed = sum(suite_runs.complete_pending_judges(c, ws, run, episode_id=e) for e in sorted(touched))
    audit(c, ws, actor, "sme_batch.decided", batch["id"], details={"decided": len(decisions), "completed": completed})
    return {"batch_id": batch["id"], "state": "decided" if not left else "in_review", "cases_completed": completed}


def pending_send_backs(c, ws, after=None):
    """The safety-net pull for Authoring: every send-back body in this workspace, oldest first, after an id."""
    rows = c.execute("""SELECT id, body, created_at FROM catalog.zen_send_backs WHERE workspace_id=%s
                        ORDER BY created_at, id""", (ws,)).fetchall()
    ids = [str(r["id"]) for r in rows]
    start = ids.index(after) + 1 if after in ids else 0
    page = rows[start:start + 100]
    return {"items": [r["body"] for r in page],
            "next": str(page[-1]["id"]) if len(page) == 100 and start + 100 < len(rows) else None}


# --- grading ----------------------------------------------------------------------------------------------

def _environment_rows(trace):
    """Expose only the public rows kept with this episode under the fact-expression collection names."""
    rows = (trace or {}).get("end_snapshot") or {}
    return {
        "env__" + name.removeprefix("env__").removeprefix("env."): collection
        for name, collection in rows.items() if isinstance(collection, list)
    }


def grade_episode(intake, plan, fmap, case, records_by_step, trace, run_zen, *, judge=None, efficiency=None,
                  critical_failures=(), labels_document=None, answer=None, rule_traces=None, calibrated_steps=None,
                  pinned_case_facts=None):
    """Grade one finished episode: expected from the tables on the case facts (plus the run's own evidence),
    then the agent's records item by item, rolled up by grade_v4_case. A rule whose facts have no source in the
    fact map is not scored. The optional grading-only JSON document uses
    {"cases": {case_id: {"labels": {fact_id: {"value": value}}}}}.

    With the case's pinned answer (adi.case-answer.v1) the episode is graded from its rule traces instead
    (trace_grade): the case rules are not run again."""
    excluded = known_gap_rules(intake, fmap)
    if answer is not None:
        # A previously pinned answer may have scored one of these rules. Keep its original scoring.
        for row in answer["rules"] + answer.get("guidance_rules", []):
            excluded.pop(row["rule"], None)
    gaps = [
        {"step": str(step["key"]), "rule": key, "reason": f"not scored: {fact} has no bank source ({reason})"}
        for step in plan["steps"]
        for key in dict.fromkeys(step.get("rules", []))
        for fact, reason in excluded.get(key, {}).items()
    ]
    if answer is not None:
        rolled = _grade_from_traces(intake, plan, fmap, case, records_by_step, trace, run_zen, answer, rule_traces,
                                    judge=judge, efficiency=efficiency, critical_failures=critical_failures,
                                    excluded={(g["step"], g["rule"]) for g in gaps},
                                    calibrated_steps=calibrated_steps, pinned_case_facts=pinned_case_facts)
        if gaps:
            rolled.setdefault("rules_not_scored", []).extend(gaps)
        return rolled
    rules = {r.key: r for r in intake.rules}
    entries = fmap.get("facts") or {}
    episode_entries = {k: v for k, v in entries.items()
                       if (intake.catalog.get(k) or {}).get("availability") == "episode_evidence"}
    case_map = {**fmap, "facts": {k: v for k, v in entries.items() if k not in episode_entries}}
    item = _case_inputs(intake, case_map, [case], getattr(run_zen, "expressions", None),
                        rule_status_facts(intake, plan, fmap, run_zen, _unmapped(intake, plan, fmap)), run_zen=run_zen,
                        labels_document=labels_document)[0]
    env_rows = _environment_rows(trace)
    episode = facts.episode_facts(fmap, intake.catalog, records_by_step, trace, env_rows=env_rows,
                                  case_facts=item["facts"])
    context = {**env_rows, "trace": trace or {}, "steps": records_by_step or {},
               "records": {**case["records"], **env_rows}}
    run_item = {"facts": {**item["facts"], **episode}, "context": context}
    facts.resolve({**fmap, "facts": episode_entries},
                  intake.catalog, [run_item], evaluate=getattr(run_zen, "expressions", None))
    item["episode"] = {k: v for k, v in run_item["facts"].items() if k in episode_entries}
    exp = grader.expected(plan, rules, intake.catalog, [item], run_zen, many=intake.many,
                          unmapped=set(_unmapped(intake, plan, fmap)), excluded=excluded)[case["case_id"]]
    rolled = grader.grade_case(plan, rules, exp, records_by_step, judge=judge, efficiency=efficiency,
                               case_kind=case["case_kind"], critical_failures=critical_failures, env_rows=env_rows)
    rolled["expected"] = exp
    if gaps:
        rolled["rules_not_scored"] = gaps
    return rolled


def _grade_from_traces(intake, plan, fmap, case, records_by_step, trace, run_zen, answer, rule_traces, *,
                       judge=None, efficiency=None, critical_failures=(), excluded=frozenset(), calibrated_steps=None,
                       pinned_case_facts=None):
    """The trace grader (contract zen-trace-grader.v1): the answer and the traces, plus the episode's own evidence
    for record, action and timing rules (path 3). No rule table runs; ZEN's expression evaluator runs only when the
    fact map works an episode fact out as an expression, as it does today."""
    from anvil.rlgym.zen_grading import trace_grade

    entries = fmap.get("facts") or {}
    episode_entries = {k: v for k, v in entries.items()
                       if (intake.catalog.get(k) or {}).get("availability") == "episode_evidence"}
    env_rows = _environment_rows(trace)
    rule_inputs = trace_grade.case_inputs(answer)
    case_values = {**rule_inputs, **(pinned_case_facts or {})}
    evidence = facts.episode_facts(fmap, intake.catalog, records_by_step, trace, env_rows=env_rows,
                                   case_facts=case_values)
    episode = trace_grade.episode_from_trace(trace, records_by_step, plan)
    needed = needed_facts(intake, plan, fmap)
    # A rule input may use null for an unresolved fact. The receipt and the
    # answer's missing items distinguish known absence from unresolved inputs.
    known_values = {k: v for k, v in rule_inputs.items() if v is not None}
    known_values.update(pinned_case_facts or {})
    sealed = {
        key: source(answer, episode, records=records_by_step, catalog=intake.catalog,
                    case_values=known_values, fact_map=fmap)
        for key, source in trace_grade.RUN_FACT_SOURCES.items()
        if key in needed and (intake.catalog.get(key) or {}).get("availability") == "episode_evidence"
    }
    evidence.update(sealed)
    if any(v.get("from") == "expression" for v in episode_entries.values()):
        run_item = {"facts": {**case_values, **evidence},
                    "context": {**env_rows, "trace": trace or {}, "steps": records_by_step or {}}}
        facts.resolve({**fmap, "facts": episode_entries}, intake.catalog, [run_item],
                      evaluate=getattr(run_zen, "expressions", None))
        evidence = {k: v for k, v in run_item["facts"].items() if k in episode_entries}
        evidence.update(sealed)
    mapping = plan.get(action_map.FIELD)
    action_evidence = action_map.episode_evidence(mapping, answer["decision"], intake.rules, entries, trace or {}) \
        if mapping else None
    score = judge
    if judge is not None and calibrated_steps is not None:
        def score(step, record, points, **kwargs):
            if step in calibrated_steps:
                return judge(step, record, points, **kwargs)

    graded = trace_grade.grade(answer, rule_traces or [], episode, steps=[str(s["key"]) for s in plan["steps"]],
                               records_by_step=records_by_step, episode_evidence=evidence,
                               rules={**intake.guidance, **{r.key: r for r in intake.rules}},
                               catalog=intake.catalog, many=intake.many,
                               judge=score, env_rows=env_rows, action_mapping=mapping, action_evidence=action_evidence,
                               excluded=excluded)
    deferred = []
    if calibrated_steps is not None:
        for step in graded["steps"]:
            if step["step"] in calibrated_steps:
                continue
            waiting = {item["rule"] for item in answer.get("guidance_rules", [])
                       if str(item["step"]) == step["step"]}
            deferred.extend({"step": step["step"], "rule": key,
                             "reason": "not scored yet: both judges need SME calibration"}
                            for key in sorted(waiting))
            if step["pending_judge"]:
                step["pending_judge"] = []
                step["reason"] = step["reason"].replace("judged part pending the judge", "judged part not scored yet")
                if step["answer_credit"] == 1 and all(value == 1 for value in step["parts"].values()):
                    step["result"] = "pass"
    rolled = trace_grade.roll_up(graded, plan, case_kind=case.get("case_kind"),
                                 critical_failures=critical_failures, efficiency=efficiency)
    if deferred:
        rolled["rules_not_scored"] = deferred
    rolled["graded_by"] = trace_grade.SCHEMA
    return rolled


def _grade(ctx, project, body, run_zen):
    """Grade one agent record set for one case (a check by hand; suite runs use episode_grading)."""
    from anvil.rlgym.judge import families

    state = _ready_state(ctx, project)
    case = body.get("case")
    require(isinstance(case, dict) and isinstance(case.get("records"), dict), "VALIDATION_FAILED",
            "Send the case and its bank records.")
    from anvil.rlgym.suite_runs.service import MOCK_JUDGES, judge_clients

    intake = _intake(state["library"])
    agent_family = body.get("agent_family")
    # Judged parts go through the LLM-judge path to the judge of the other family (the mock judge: no live call).
    judge = library_judge(ctx.c, ctx.ws, project, state["plan"]["plan"], agent_family, judge_clients(), MOCK_JUDGES,
                          run_ref={"manual": True, "case_id": case["case_id"]}) if agent_family else None
    rolled = grade_episode(intake, state["plan"]["plan"], state["fact_map"]["fact_map"], case,
                           body.get("records") or {}, body.get("trace") or {}, run_zen,
                           efficiency=body.get("efficiency"), judge=judge)
    rolled["judge_family"] = families.judge_family_for(agent_family) if agent_family else None
    return {"id": _store_grading(ctx, project, state["plan"]["id"], state["fact_map"]["id"], case["case_id"],
                                 body.get("episode_ref"), rolled), **rolled}


def _store_grading(ctx, project, plan_id, fact_map_id, case_id, episode_ref, rolled, version=1):
    """Kept once per episode, pinned plan, fact map and grading version: a second writer finds the first row."""
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_gradings (workspace_id,project_id,plan_id,fact_map_id,case_id,episode_ref,result,
             sha256,grading_version) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (workspace_id, episode_ref, plan_id, fact_map_id, grading_version)
             WHERE episode_ref IS NOT NULL DO NOTHING RETURNING id""",
        (ctx.ws, project, plan_id, fact_map_id, case_id, episode_ref, Jsonb(rolled), jcs_sha256(rolled), version),
    ).fetchone()
    if row is None:
        row = ctx.c.execute(
            """SELECT id FROM catalog.zen_gradings WHERE workspace_id=%s AND episode_ref=%s AND plan_id=%s
                 AND fact_map_id=%s AND grading_version=%s""",
            (ctx.ws, episode_ref, plan_id, fact_map_id, version)).fetchone()
    return str(row["id"])


# --- the run's official result (review, 20 Dec) ------------------------------------------------------------------

LIBRARY_EVALUATOR = "library_rules"


def library_pin(c, ws, suite_version_id):
    """The suite's pin of the library grading (check receipt, eval plan, fact map), or None."""
    from anvil.rlgym.suites.dataset_suite import dataset_pin

    return ((dataset_pin(c, ws, suite_version_id) or {}).get("suite") or {}).get("constant answer")


def _record_text(record):
    for key in ("rationale", "reason", "note", "narrative", "text"):
        if isinstance((record or {}).get(key), str) and record[key].strip():
            return record[key]
    return json.dumps(record or {}, sort_keys=True, default=str)


def judged_points(plan, rules):
    """{step key: [point]} for the plan's judged rule parts: one judge point per rule (its id is the rule key)."""
    out = {}
    for step in (plan or {}).get("steps", []):
        points = [{"id": k, "text": rules[k].judged.strip(), "rule": k} for k in step.get("rules", [])
                  if k in rules and rules[k].judged]
        if points:
            out[str(step["key"])] = points
    return out


def calibrated_version(c, ws, project, step_name, points, *, both_required=False, family=None, model=None):
    """The judge version for this step whose points include these judged parts, word for word, and which has passed
    the SME's calibration for both judge families (principle 10), or been approved. None when there is none yet."""
    from anvil.rlgym.judge import calibration as cal
    from anvil.rlgym.judge import readiness

    wanted = {p["id"]: p["text"] for p in points}
    for version in c.execute(
            """SELECT * FROM catalog.judge_versions WHERE workspace_id=%s AND project_id=%s AND step=%s
               ORDER BY version DESC""", (ws, project, step_name)).fetchall():
        have = {p["id"]: p["text"] for p in version["document"].get("points", [])}
        if any(have.get(k) != text for k, text in wanted.items()):
            continue
        if not both_required and c.execute(
            "SELECT 1 FROM catalog.judge_approvals WHERE judge_version_id=%s", (version["id"],)
        ).fetchone():
            return version
        state = cal.calibration_state(c, ws, version)
        if both_required:
            from anvil.rlgym.judge.families import JUDGE_FAMILIES

            if not all(state.get(name, {}).get("passed") for name in JUDGE_FAMILIES):
                continue
            if family:
                judge = state[family]["calibration"]["receipt"]["judge"]
                if judge.get("model") != model or judge.get("provider") in (None, "mock"):
                    continue
        if set(wanted) <= readiness._calibrated_points(version["document"], state) and all(
                line["passed"] for line in state.values()):
            return version
    return None


def judged_items(c, ws, project):
    """Make evals ready: the library's judged rule parts as LLM-judge items (evaluator 13 with judge points), so they
    go through the same SME calibration as the eval set's own judge points (principle 10)."""
    state = _state(c, ws, project)
    if not state or not state["plan"]:
        return []
    intake = _intake(state["library"])
    fmap = state["fact_map"]["fact_map"] if state["fact_map"] else {"facts": {}}
    excluded = known_gap_rules(intake, fmap)
    rules = {**intake.guidance, **{r.key: r for r in intake.rules if r.key not in excluded}}
    names = {str(s["key"]): s.get("name") for s in state["plan"]["plan"]["steps"]}
    items = []
    for key, points in judged_points(state["plan"]["plan"], rules).items():
        items.append({
            "step": names[key], "field": "library_judged", "reference": None, "evaluator_id": 13,
            "name": "LLM judge (bank library rules)", "version": None, "evaluator_sha256": None,
            "gap": "The judge points need calibration.", "includes_wording": False, "library": True,
            "judge_points": [{"id": p["id"], "text": p["text"], "sources": [
                {"rule_ref": p["rule"], "setup_field": None, "document": state["library"]["library"].get("library_id"),
                 "section": p["rule"], "quote": rules[p["rule"]].text[:300]}]} for p in points]})
    return items


def library_judge(c, ws, project, plan, agent_family, clients, configured, *, run_ref=None, settled=None,
                  pinned=None):
    """A rule's judged part, scored by the LLM judge of the other family (principle 10) with the step's judge version
    that passed the SME's calibration, through the judge's own path (catalog.judge_results; saved verdicts reused).
    A step's score is None (pending the judge) while there is no calibrated version, the judge has not answered, or
    its runs disagree and the SME has not settled it (`settled`: {(step key, rule key): met})."""
    from anvil.rlgym.judge import calibration as cal

    names = {str(s["key"]): s.get("name") or str(s["key"]) for s in plan["steps"]}
    settled = settled or {}

    def score(step, record, points, *, env_rows=None):
        listed = [{"id": p["rule"], "text": p["point"].strip(), "rule": p["rule"]} for p in points]
        decided = {p["rule"]: settled[(step, p["rule"])] for p in points if (step, p["rule"]) in settled}
        scored_by = {"sme_settled": sorted(decided)} if decided else {}
        if len(decided) < len(listed):
            if pinned is None:
                version = calibrated_version(c, ws, project, names[step], listed)
            else:
                pin = pinned.get(step)
                if not pin:
                    return None
                version = c.execute(
                    "SELECT * FROM catalog.judge_versions WHERE workspace_id=%s AND project_id=%s AND id=%s",
                    (ws, project, pin["id"]),
                ).fetchone()
                require(version and jcs_sha256(version["document"]) == pin["sha256"],
                        "HASH_MISMATCH", "The pinned library judge failed verification.")
            if version is None:
                return None
            evidence = _record_text(record)
            if env_rows:
                rows = json.dumps(env_rows, sort_keys=True, ensure_ascii=False)
                # The rows are quotable episode evidence inside the existing untrusted agent-text block.
                evidence += "\n\nRecorded environment rows:\n" + rows.replace("<", "\\u003c").replace(">", "\\u003e")
            try:
                with c.transaction():
                    row = cal.score_step(c, ws, version, {**(run_ref or {}), "step": names[step]},
                                         evidence, agent_family, clients, configured)
            except Exception:  # noqa: BLE001 - the judge did not answer: the step waits for it, nothing is guessed
                return None
            verdicts = row["result"]["actual"]
            undecided = [p["rule"] for p in listed if p["rule"] not in decided
                         and (verdicts.get(p["rule"]) or {}).get("met") is None]
            if undecided:
                # The judge's runs disagree on these points: the project's SME reviewer settles them (in Authoring).
                return {"credit": None, "undecided": undecided, "verdicts": {
                    k: (verdicts.get(k) or {}).get("met") for k in (p["rule"] for p in listed)},
                    "scored_by": {**row["result"]["scored_by"], "judge_family": row["judge_family"],
                                  "judge_version_id": str(version["id"])}}
            for p in listed:
                if p["rule"] not in decided:
                    decided[p["rule"]] = verdicts[p["rule"]]["met"]
            scored_by = {**row["result"]["scored_by"], "judge_family": row["judge_family"],
                         "judge_version_id": str(version["id"]), **scored_by}
        return {"credit": sum(bool(decided[p["rule"]]) for p in listed) / len(listed), "verdicts": decided,
                "scored_by": scored_by}

    return score


def official(rolled, base, pin, plan_row):
    """The run's result in the shape the run report and SME review read: outcome, process and skills from the same
    step results, efficiency beside them and never changing them (principle 19)."""
    names = {str(s["key"]): s.get("name") or str(s["key"]) for s in plan_row["plan"]["steps"]}
    rows = []
    for row in rolled["steps"]:
        rows.append({**{k: v for k, v in row.items() if k not in ("items", "performed", "asked", "name")},
                     "step": names.get(row["step"], row["step"]), "key": row["step"],
                     "evaluators": [LIBRARY_EVALUATOR], "scored_by": row.get("scored_by"),
                     "pending_judge": bool(row.get("pending_judge"))})
    outcome = {**rolled["outcome"], "score": rolled["score"], "finished": base["outcome"].get("finished", True),
               "counted": True}
    if rolled.get("pending_judge"):
        # Waiting for the judge: not passed and not counted until complete (the run report shows it as waiting).
        outcome.update(pending_judge=rolled["pending_judge"], passed=False, score=None, counted=False)
    return {"outcome": outcome, "process": rolled["process"], "skills": rolled["skills"],
            "checks": {**(base.get("checks") or {}),
                       "library": {"plan_id": pin["plan_id"], "fact_map_id": pin["fact_map_id"],
                                   "plan_version": plan_row["version"],
                                   "pending_judge": rolled.get("pending_judge") or []}},
            "rows": rows, "judge_efficiency": base.get("judge_efficiency", {})}


def read_run_case(c, ws, suite_version_id, bridge, generation, scope):
    from anvil.rlgym.zen_grading import run_facts

    pin = library_pin(c, ws, suite_version_id)
    if pin is None:
        return None
    plan = _by_id(c, ws, "zen_plans", pin["plan_id"])
    fmap = _by_id(c, ws, "zen_fact_maps", pin["fact_map_id"])["fact_map"]
    intake = _intake(_by_id(c, ws, "zen_libraries", plan["library_id"]))
    return run_facts.load(bridge, generation, scope, fmap, intake.catalog, needed_facts(intake, plan["plan"], fmap))


def pinned_answer(ctx, run, pin, episode, transcript):
    """The case's answer and the episode's rule traces, when the episode kept traces (rule.run) and the suite's
    check receipt saved an answer for the case; else (None, None) and the episode is graded as before. Traces are
    the rule service's own shape ({evaluation_id: trace}, as `traces()` returns and step 5 seals) or a list. The
    answer is read through answers.load, which verifies its digest."""
    from anvil.rlgym.zen_grading import answers

    traces = (transcript or {}).get("rule_traces")
    if isinstance(traces, dict):  # the rule service's own shape: {evaluation_id: trace}
        traces = list(traces.values())
    if not isinstance(traces, list) or not pin.get("check_receipt"):
        return None, None
    answer = answers.load(ctx.c, ctx.ws, run["project_id"], pin["check_receipt"], episode["case_id"])
    return (answer, traces) if answer is not None else (None, None)


def run_result(ctx, run, episode, transcript, base, agent_family, clients, configured, *, version=1, run_zen=None,
               load_case=None, deterministic_only=False):
    """Grade a played episode from the bank's library with the eval plan and fact map the run's suite pinned, keep it,
    and return the run's official result. `base` is the eval set's own result: its critical failures stand (a case
    with one scores zero); an errored episode keeps `base`. None when the suite is not graded from the library."""
    pin = library_pin(ctx.c, ctx.ws, run["suite_version_id"])
    if pin is None or base.get("error"):
        return None
    from anvil.rlgym.catalog import bank_snapshot, case_scope
    from anvil.rlgym.catalog.datasets import snapshot_pin
    from anvil.rlgym.suite_runs.safety import safety_case
    from anvil.rlgym.zen_grading import readiness, run_facts, trace_grade

    pins = run["pins"]
    plan_row = _by_id(ctx.c, ctx.ws, "zen_plans", pin["plan_id"])
    lib = _by_id(ctx.c, ctx.ws, "zen_libraries", plan_row["library_id"])
    fmap = _by_id(ctx.c, ctx.ws, "zen_fact_maps", pin["fact_map_id"])
    answer, rule_traces = pinned_answer(ctx, run, pin, episode, transcript)
    judge_pins = (run.get("judge") or {}).get("library_versions", {}) if readiness.is_derived(pins) else None
    if judge_pins is not None:
        require(answer is not None, "CONTENT_BLOCKED", "The episode has no pinned library answer and rule traces.")
    case = {"case_id": episode["case_id"], "case_kind": episode["case_kind"]}
    labels = None
    if answer is None:
        safety_pin = (safety_case(pins.get("trust_and_safety"), episode["case_id"])
                      if episode.get("kind") == "safety" else None)
        bank = bank_snapshot.episode_bank(pins.get("bank") or {}, safety_pin)
        labels = bank_snapshot.verify(bank, grading=True)
        pinned_case = safety_pin or next(
            (case for case in pins.get("cases", []) if case["case_id"] == episode["case_id"]), None,
        )
        require(pinned_case is not None or load_case is not None, "CONTENT_BLOCKED",
                "This episode has no pinned case for fact grading")
        pinned_case = pinned_case or {"case_id": episode["case_id"], "case_kind": episode["case_kind"]}
        if snapshot_pin(bank):
            scope = case_scope.for_case(ctx.c, ctx.ws, pins, pinned_case, pins["_template"])
            require(isinstance((transcript or {}).get("scoped_case_records"), dict),
                    "CONTENT_BLOCKED", "This episode has no sealed fact records from its restored bank")
            case = {"case_id": episode["case_id"], "case_kind": episode["case_kind"],
                    "records": run_facts.project_records(transcript["scoped_case_records"], scope)}
            transcript = {**transcript, "scoped_case_records": case["records"]}
        elif load_case is None:
            case_scope.requires_scoped_service(ctx.c, ctx.ws, pins, pinned_case)
            scope = case_scope.fields(pins["_template"])
            case = _bank_case(bank["release_id"], pinned_case, bank.get("revision"))
            case["records"] = run_facts.project_records(case["records"], scope, collections=True)
        else:
            case = load_case({**pinned_case, "case_kind": episode["case_kind"]})
    judge = None
    if not deterministic_only:
        settled = {(r["step"], r["rule_key"]): r["met"] for r in ctx.c.execute(
            "SELECT step, rule_key, met FROM catalog.zen_judge_settlements WHERE workspace_id=%s AND episode_id=%s",
            (ctx.ws, episode["id"])).fetchall()}
        judge = library_judge(ctx.c, ctx.ws, run["project_id"], plan_row["plan"], agent_family, clients, configured,
                              run_ref={"run_id": str(run.get("id")), "episode_id": str(episode["id"]),
                                       "case_id": episode["case_id"]}, settled=settled, pinned=judge_pins)
    intake = _intake(lib)
    case_values = None
    if answer is not None and trace_grade.RUN_FACT_SOURCES.keys() & needed_facts(intake, plan_row["plan"], fmap["fact_map"]):
        receipt = _by_id(ctx.c, ctx.ws, "zen_check_receipts", pin["check_receipt"])["receipt"]
        require(jcs_sha256(receipt) == pin["sha256"], "HASH_MISMATCH",
                "The suite's case facts failed verification.")
        case_values = receipt["expected"][episode["case_id"]]["facts"]
    rolled = grade_episode(intake, plan_row["plan"], fmap["fact_map"], case, step_records(transcript),
                           transcript or {}, run_zen or zen_runner(), judge=judge,
                           efficiency=(transcript or {}).get("efficiency") or {},
                           critical_failures=(base.get("outcome") or {}).get("critical_failures") or [],
                           labels_document=labels, answer=answer, rule_traces=rule_traces,
                           pinned_case_facts=case_values,
                           calibrated_steps=set(judge_pins) if judge_pins is not None else None)
    rolled["judge_family"] = None
    for request in rolled.get("judge_requests") or []:
        rolled["judge_family"] = ((request.get("scored_by") or {}).get("judge_family")) or rolled["judge_family"]
    _store_grading(ctx, run["project_id"], pin["plan_id"], pin["fact_map_id"], episode["case_id"],
                   str(episode["id"]), rolled, version)
    return official(rolled, base, pin, plan_row)


def step_records(observation):
    """The agent's step records from a played episode: its output for each step (the answer form's record)."""
    outputs = (observation or {}).get("outputs") or {}
    return {str(step): value for step, value in outputs.items() if isinstance(value, dict)}


def episode_grading(ctx, run_id, episode_id, *, run_zen=None, load_case=None):
    """Runs -> run -> case: the grader's result per step and rule against the agent's record, graded with the eval
    plan and fact map the run's suite pinned. SME review opens this page. The grading is written when the run is
    graded (the run's official result); a case of a run graded before that is graded once, never twice."""
    from anvil.rlgym.suite_runs import service as suite_runs

    ctx.actor.require_person()  # read-only: any member may open it, as SME review does
    run = ctx.c.execute("SELECT * FROM results.v4_runs WHERE workspace_id=%s AND id=%s", (ctx.ws, run_id)).fetchone()
    require(run, "NOT_FOUND", "No such run")
    episode = ctx.c.execute("SELECT * FROM results.v4_episodes WHERE run_id=%s AND id=%s AND kind='case'",
                            (run["id"], episode_id)).fetchone()
    require(episode, "NOT_FOUND", "No such case in this run")
    pin = library_pin(ctx.c, ctx.ws, run["suite_version_id"])
    require(pin, "NOT_FOUND", "This run's suite is not graded from the bank's library.")
    plan_row = _by_id(ctx.c, ctx.ws, "zen_plans", pin["plan_id"])

    def kept():
        return ctx.c.execute(
            """SELECT * FROM catalog.zen_gradings WHERE workspace_id=%s AND episode_ref=%s AND plan_id=%s
                 AND fact_map_id=%s ORDER BY grading_version DESC LIMIT 1""",
            (ctx.ws, str(episode["id"]), pin["plan_id"], pin["fact_map_id"])).fetchone()

    row = kept()
    if row is None:
        require(episode["state"] == "played", "CONFLICT", "This case has not been played yet.")
        # A read never makes a paid call: a live run's case is graded only by its worker or a confirmed re-score.
        require(not suite_runs.live.is_live(run), "CONFLICT", "This case is not graded yet.")
        clients, configured = suite_runs.judges(run)
        run_result(ctx, run, episode, episode["observation"] or {}, {"outcome": {}}, suite_runs.live.agent_family(run),
                   clients, configured, run_zen=run_zen, load_case=load_case)
        row = kept()
    return {"run": {"id": str(run["id"]), "number": run["number"]}, "case_id": episode["case_id"],
            "case_kind": episode["case_kind"], "plan_version": plan_row["version"], "plan": plan_row["plan"],
            "result": row["result"], "grading_version": row["grading_version"]}


def run_cases(ctx, run_id):
    """The cases of a run whose suite is graded from the bank's library (empty when it is not)."""
    from anvil.rlgym.suites.dataset_suite import dataset_pin

    ctx.actor.require_person()  # read-only: any member may open it, as SME review does
    run = ctx.c.execute("SELECT * FROM results.v4_runs WHERE workspace_id=%s AND id=%s", (ctx.ws, run_id)).fetchone()
    require(run, "NOT_FOUND", "No such run")
    pin = (dataset_pin(ctx.c, ctx.ws, run["suite_version_id"]) or {}).get("suite", {}).get("constant answer")
    if not pin:
        return {"library_graded": False, "cases": []}
    rows = ctx.c.execute(
        """SELECT id, case_id, case_kind, attempt, state FROM results.v4_episodes WHERE run_id=%s AND kind='case'
           ORDER BY case_id, attempt""",
        (run["id"],),
    ).fetchall()
    batches = ctx.c.execute(
        """SELECT b.id, b.state, count(i.id) AS items, count(i.decision) AS decided FROM results.sme_review_batches b
           JOIN results.sme_review_items i ON i.batch_id=b.id WHERE b.workspace_id=%s AND b.v4_run_id=%s
           GROUP BY b.id, b.state ORDER BY b.id""", (ctx.ws, run["id"])).fetchall()
    return {"library_graded": True, "cases": [{**row, "id": str(row["id"])} for row in rows],
            "judged_points_waiting": len(judged_points_waiting(ctx.c, ctx.ws, run)), "sme_batches": batches,
            "can_send": ctx.actor.profile in ("admin", "rl_engineer")}
