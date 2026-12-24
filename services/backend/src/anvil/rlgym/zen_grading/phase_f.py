"""Private, revision-bound checks for labelled cases and scenario review."""

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import bank_snapshot, datasets, tenant_scan
from anvil.rlgym.common import audit, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import compiler, facts, predicate


def _evaluate(rules, model, inputs, run_zen):
    answers = run_zen(model, inputs) if inputs and rules else [{} for _ in inputs]
    out = []
    for answer, _ in zip(answers, inputs, strict=True):
        require(not answer.get("error"), "CONTENT_BLOCKED", "ZEN could not check the private case inputs.")
        result = answer.get("result") or {}
        require(all(compiler.node_id(rule.key) in result for rule in rules), "CONTENT_BLOCKED",
                "ZEN did not return every rule result for the private cases.")
        out.append({rule.key: result[compiler.node_id(rule.key)] for rule in rules})
    return out


def _objects(value):
    valid = isinstance(value, list) and all(isinstance(row, dict) for row in value)
    require(valid, "VALIDATION_FAILED", "The private review input must contain a list of objects.")
    return value


def _named(value):
    require(isinstance(value, str) and value.strip(), "VALIDATION_FAILED", "A private case has no identifier.")
    return value


def _facts(value):
    require(isinstance(value, dict), "VALIDATION_FAILED", "Private case facts must be an object.")
    return value


def check_labelled(document, rules, many, model, run_zen, backgrounds_by_product=None, *, truth=None):
    """Port the notebook's clean-background and case-vs-agent rule comparison."""
    backgrounds = {}
    output = []
    meets = {}
    ids = set()
    gates = {rule.key: set(predicate.facts_of(compiler._base(rule))) | set(predicate.facts_of(rule.when))
             for rule in rules}
    default = _facts(document.get("background", {}))
    cases = _objects(document.get("cases"))
    ordinary, pinned = truth or (dict, lambda _: {})
    prepared = []
    for case in cases:
        case_id = _named(case.get("id"))
        require(case_id not in ids, "VALIDATION_FAILED", "The labelled cases contain a duplicate identifier.")
        ids.add(case_id)
        verdict = _named(case.get("verdict"))
        own = ordinary(_facts(case.get("facts")))
        product = case.get("product", "")
        require(isinstance(product, str), "VALIDATION_FAILED", "A labelled case product must be text.")
        supplied = (backgrounds_by_product or {}).get(product, {})
        start = {**_facts(supplied), **default, **_facts(case.get("background", {}))}
        if not default and "product" in case:
            # A field shared by several case files. Other catalog defaults are supplied as background data.
            start.setdefault("product", case["product"])
        start = ordinary(start)
        remove = case.get("remove", [])
        require(isinstance(remove, list) and all(isinstance(key, str) for key in remove),
                "VALIDATION_FAILED", "Removed facts must be listed by name.")
        key = jcs_sha256(start)
        if key not in backgrounds:
            base = dict(start)
            for _ in range(12):
                statuses = _evaluate(rules, model, [base], run_zen)[0]
                repaired = dict(base)
                for rule in rules:
                    if statuses[rule.key] != "not_satisfied":
                        continue
                    if rule.key not in meets:
                        vectors = compiler.compile_rule(rule, many).get("vectors", [])
                        meets[rule.key] = ordinary(next((v["input"] for v in vectors if v["status"] == "satisfied"), {}))
                    repaired.update(meets[rule.key])
                if repaired == base:
                    break
                base = repaired
            backgrounds[key] = base, _evaluate(rules, model, [base], run_zen)[0]
        base, before = backgrounds[key]
        planted = pinned(case_id)
        combined = {k: v for k, v in (base | own).items() if k not in remove} | planted
        prepared.append((case_id, verdict, own | planted, before, combined))
    results = _evaluate(rules, model, [item[-1] for item in prepared], run_zen)
    for (case_id, verdict, own, before, combined), after in zip(prepared, results, strict=True):
        failed = []
        actions = []
        for rule in rules:
            now, was = after[rule.key], before[rule.key]
            newly_failed = now == "not_satisfied" and now != was
            if rule.kind == "case" and newly_failed:
                failed.append(rule.rule_id)
            elif rule.kind in ("action", "record"):
                gate = gates[rule.key]
                triggered = (now == "missing" and gate and gate <= combined.keys()
                             and (own.keys() & (gate - {"process"}) or was != now))
                if newly_failed or triggered:
                    actions.append(rule.rule_id)
        output.append({"id": case_id, "owner_verdict": verdict, "case_rules_failing": sorted(set(failed)),
                       "action_rules_that_apply": sorted(set(actions))})
    return output


def labelled_documents(files, project):
    bindings = _facts(files.get("labels/labelled/bindings.json", {})).get(project, [])
    require(isinstance(bindings, list) and all(isinstance(value, str) and value for value in bindings),
            "VALIDATION_FAILED", "A labelled-case binding must list the source project names.")
    names = {project, *bindings}
    return [_facts(doc) for path, doc in sorted(files.items())
            if path.startswith("labels/labelled/") and path.endswith("-cases.json")
            and _named(_facts(doc).get("project")) in names]


def calibration_cases(bank, project, locked):
    files = bank_snapshot.review_files(bank)
    documents = labelled_documents(files, project)
    if not documents:
        return []
    guard = tenant_scan.LabelGuard(bank, {})
    backgrounds = _backgrounds(files, project)
    results = {}
    for document in documents:
        for row in _objects(document.get("cases")):
            key = _named(row.get("id"))
            if key in locked:
                continue
            require(key not in results, "VALIDATION_FAILED", "The snapshot repeats a labelled case.")
            product = row.get("product", "")
            require(isinstance(product, str), "VALIDATION_FAILED", "A labelled case product must be text.")
            remove = row.get("remove", [])
            require(isinstance(remove, list) and all(isinstance(name, str) for name in remove),
                    "VALIDATION_FAILED", "Removed facts must be listed by name.")
            values = {**_facts(backgrounds.get(product, {})), **_facts(document.get("background", {})),
                      **_facts(row.get("background", {})), **_facts(row.get("facts"))}
            if product and not document.get("background"):
                values.setdefault("product", product)
            case = {"case_id": key, "facts": {k: v for k, v in values.items() if k not in remove},
                    "right_answer": _named(row.get("verdict"))}
            require(not any(k.casefold().startswith("truth_") for k in case["facts"]),
                    "CONTENT_BLOCKED", "Calibration sources cannot contain planted grading facts.")
            guard.require_response(case)
            results[key] = case
    return list(results.values())


def _backgrounds(files, project):
    return _facts(_facts(files.get("labels/labelled/backgrounds.json", {})).get(project, {}))


def _truth_reader(bank, intake):
    labels = bank_snapshot.verify(bank, grading=True).get("cases", {})
    names = {name for case in labels.values() for name in case.get("labels", {})}
    names.update(name for name in intake.catalog if name.startswith("truth_"))
    label_map = {"facts": {name: {"from": "dataset_label"} for name in names if name in intake.catalog}}

    def ordinary(values):
        return {key: value for key, value in values.items() if key not in names and not key.startswith("truth_")}

    def pinned(case_id):
        return facts.case_facts(label_map, intake.catalog, {}, case_labels=labels.get(case_id, {}).get("labels"))

    return ordinary, pinned


def _scenarios(files, rules, model, run_zen, *, truth=None):
    catalog = _facts(files.get("labels/scenarios/catalog.json", {}))
    groups = _facts(catalog.get("use_cases", {}))
    rule_keys = {rule.key for rule in rules}
    scenarios = {}
    group_ids = set()
    for group, data in groups.items():
        for row in _objects(_facts(data).get("scenarios")):
            if row.get("rule_key") not in rule_keys:
                continue
            key = _named(row.get("scenario_id"))
            require(key not in scenarios, "VALIDATION_FAILED", "The scenario catalog has a duplicate identifier.")
            scenarios[key] = {k: row.get(k) for k in ("scenario_id", "title", "rule_key", "status", "requirement",
                                                      "expected_rules", "rule_id")}
            group_ids.add(group)
            if data.get("use_case_key"):
                group_ids.add(data["use_case_key"])
    variations = _objects(files.get("labels/scenarios/variations.json", []))
    chosen = [row for row in variations if row.get("asked_for") in scenarios or row.get("use_case") in group_ids]
    ordinary, pinned = truth or (dict, lambda _: {})
    inputs = [ordinary(_facts(row.get("facts"))) for row in chosen]
    outcome = _evaluate(rules, model, [values | pinned(_named(row.get("id")))
                                      for row, values in zip(chosen, inputs, strict=True)], run_zen)
    seen = set()
    results = []
    for row, statuses, values in zip(chosen, outcome, inputs, strict=True):
        key = _named(row.get("id"))
        require(key not in seen, "VALIDATION_FAILED", "The scenario variations have a duplicate identifier.")
        seen.add(key)
        source = scenarios.get(row.get("asked_for"))
        expected = (source.get("expected_rules") or [source["rule_id"]]) if source else []
        broken = sorted({r.rule_id for r in rules if statuses[r.key] == "not_satisfied"})
        verdict = "clean" if not broken else "variation" if broken == sorted(expected) else "candidate new scenario"
        results.append({"id": key, "scenario_id": source["scenario_id"] if source else None,
                        "broken_rules": broken, "verdict": verdict, "facts": values})
    return list(scenarios.values()), results


def report(ctx, project, plan_id, plan, intake, dataset_id, run_zen):
    row = ctx.c.execute(
        """SELECT document, sha256 FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s AND id=%s""",
        (ctx.ws, project, dataset_id),
    ).fetchone()
    require(row, "NOT_FOUND", "No such dataset version.")
    document = row["document"]
    require(jcs_sha256(document) == row["sha256"].strip(), "HASH_MISMATCH", "Dataset version failed verification.")
    bank = document.get("bank") or {}
    if not datasets.snapshot_pin(bank):
        return {}
    saved = ctx.c.execute(
        """SELECT report FROM catalog.zen_private_case_checks
           WHERE workspace_id=%s AND project_id=%s AND plan_id=%s AND dataset_version_id=%s""",
        (ctx.ws, project, plan_id, dataset_id),
    ).fetchone()
    if saved:
        return saved["report"]
    files = bank_snapshot.review_files(bank)
    if not files:
        return {}
    if run_zen is None:
        from anvil.rlgym.zen_grading.service import zen_runner

        run_zen = zen_runner()
    keys = {rule for step in plan["steps"] for rule in step["rules"]}
    rules = [rule for rule in intake.rules if rule.key in keys]
    model = compiler.jdm([compiler.table(rule, intake.many)[0] for rule in rules])
    truth = _truth_reader(bank, intake)
    labels = []
    for labelled in labelled_documents(files, project):
        labels.extend(check_labelled(labelled, rules, intake.many, model, run_zen, _backgrounds(files, project),
                                     truth=truth))
    require(len({row["id"] for row in labels}) == len(labels), "VALIDATION_FAILED",
            "The snapshot repeats a labelled case across files.")
    catalog, variations = _scenarios(files, rules, model, run_zen, truth=truth)
    return {"labelled_cases": labels, "catalog": catalog, "variations": variations}


def refresh(ctx, project, plan_row, intake, dataset_id, run_zen):
    result = report(ctx, project, plan_row["id"], plan_row["plan"], intake, dataset_id, run_zen)
    if result:
        ctx.c.execute(
            """INSERT INTO catalog.zen_private_case_checks
               (workspace_id, project_id, plan_id, dataset_version_id, report)
               VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (ctx.ws, project, plan_row["id"], dataset_id, Jsonb(result)),
        )
    return result


def decisions(ctx, project, plan_id, dataset_id):
    rows = ctx.c.execute(
        """SELECT variation_id, decision, actor_name FROM catalog.zen_scenario_reviews
           WHERE workspace_id=%s AND project_id=%s AND plan_id=%s AND dataset_version_id=%s""",
        (ctx.ws, project, plan_id, dataset_id),
    ).fetchall()
    return {row["variation_id"]: {"decision": row["decision"], "by": row["actor_name"]} for row in rows}


def decide(ctx, project, plan_id, dataset_id, variation_id, decision):
    row = ctx.c.execute(
        """INSERT INTO catalog.zen_scenario_reviews
           (workspace_id, project_id, plan_id, dataset_version_id, variation_id, decision, actor_id, actor_name)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING variation_id""",
        (ctx.ws, project, plan_id, dataset_id, variation_id, decision, ctx.actor.id, ctx.actor.name),
    ).fetchone()
    require(row, "CONFLICT", "This variation already has a review decision.")
    audit(ctx.c, ctx.ws, ctx.actor, "zen_scenario.review", project,
          details={"dataset_version_id": dataset_id, "plan_id": str(plan_id), "decision": decision})
    return {"decision": decision}
