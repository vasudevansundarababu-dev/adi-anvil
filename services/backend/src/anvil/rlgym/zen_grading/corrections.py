"""Accept a correction set from Authoring in the same transaction as its new suite pins."""

import re
from copy import deepcopy
from dataclasses import replace
from datetime import date
from itertools import product

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from anvil.rlgym.common import Actor, Ctx, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects import arrivals
from anvil.rlgym.suites import dataset_safety, dataset_suite
from anvil.rlgym.v3.archive import require_writable_project
from anvil.rlgym.zen_grading import action_map, answers, compiler, value_rules
from anvil.rlgym.zen_grading import predicate as predicates
from anvil.rlgym.zen_grading import service as zen

WIRE_SCHEMA = "adi.authoring.rule-correction.v1"


def _equal_predicate(old, new, old_catalog, new_catalog):
    if jcs_sha256(old) == jcs_sha256(new):
        return True
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    left = {key: value for key, value in old.items() if key != "label"}
    right = {key: value for key, value in new.items() if key != "label"}
    if left.keys() == right.keys() and len(left) == 1:
        key = next(iter(left))
        a, b = left[key], right[key]
        if key == "not":
            return _equal_predicate(a, b, old_catalog, new_catalog)
        if key in {"all", "any"} and isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(
                _equal_predicate(x, y, old_catalog, new_catalog) for x, y in zip(a, b, strict=True)
            )
    fact = left.get("fact")
    if not fact or fact != right.get("fact"):
        return False
    operators = {"eq": "in", "ne": "not_in", "in": "in", "not_in": "not_in"}
    op, new_op = operators.get(left.get("op")), operators.get(right.get("op"))
    if not op or op != new_op:
        return False
    a, b = left.get("value"), right.get("value")
    a, b = (a if isinstance(a, list) else [a]), (b if isinstance(b, list) else [b])
    if jcs_sha256(a) == jcs_sha256(b):
        return True
    if not all(isinstance(value, str) for value in a + b):
        return False
    old_values = (old_catalog.get(fact) or {}).get("allowed_values") or []
    new_values = (new_catalog.get(fact) or {}).get("allowed_values") or []
    removed, added = set(a) - set(b), set(b) - set(a)
    # Only replace unsupported spellings or values retired in the new catalog. Numbers, valid
    # selections and ranges remain fixed, even if the notebook sends positive evidence counts.
    return bool(removed and added and not (removed & set(old_values) & set(new_values))
                and added <= set(new_values))


def _version_shape(old, new, old_catalog, new_catalog):
    stable = ("effect", "effective", "exceptions", "implements_regulation", "value_table")
    if any(jcs_sha256(old.get(key)) != jcs_sha256(new.get(key)) for key in stable):
        return False
    if re.findall(r"\d+(?:[.,]\d+)?", old.get("text") or "") != re.findall(r"\d+(?:[.,]\d+)?", new.get("text") or ""):
        return False
    left, right = old.get("requirement_check"), new.get("requirement_check")
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    options = (old_catalog, new_catalog)
    return (
        all(left.get(key) == right.get(key) for key in ("kind", "judged"))
        and bool(left.get("critical")) == bool(right.get("critical"))
        and all(_equal_predicate(left.get(key), right.get(key), *options) for key in ("when", "met"))
        and _equal_predicate(old.get("condition"), new.get("condition"), *options)
    )


# Owner decision #112 (2 Jan 2027): a correction may move a version's start date earlier, to the start of the version
# it took over from, when nothing else changes. These keys are the version's record, not its logic.
RECORD_KEYS = frozenset({"version", "supersedes", "change", "backing", "approval", "correction", "effective"})


def _day(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _document_day(documents, source):
    """The source document's own start date, as the library gives it (`effective_from` on its document entry)."""
    source = source if isinstance(source, dict) else {}
    found = next((item for item in documents or [] if isinstance(item, dict)
                  and item.get("document_id") == source.get("document_id")
                  and item.get("document_version") == source.get("document_version")), None)
    return _day((found or {}).get("effective_from"))


def _earliest_start(history, before, documents):
    """(date, where) the back-dated version may start from, or (None, why not).

    The floor is the start of the version that `before` took over from. A version replaced on the day it started was
    never in force on its own, so the chain is followed back past it. At the first version, the floor is its source
    document's own date."""
    by_number = {item.get("version"): item for item in history}
    current = before
    while True:
        prior = by_number.get(current.get("supersedes"))
        if prior is None:
            break
        start, prior_start = _day((current.get("effective") or {}).get("from")), \
            _day((prior.get("effective") or {}).get("from"))
        if prior_start is None:
            return None, f"version {prior.get('version')} has no start date"
        if prior_start != start:
            return prior_start, f"the start of version {prior.get('version')}, which version " \
                                f"{current.get('version')} replaced"
        current = prior
    found = _document_day(documents, current.get("source"))
    if found is None:
        return None, (f"version {current.get('version')} is a first version and the library gives no start date for "
                      "its source document")
    return found, f"its source document's own date (first version {current.get('version')})"


def _start_moved(history, before, new, documents):
    """(moved, problem). moved is False when `effective` is unchanged. A moved start is a correction only when just
    `effective.from` changes, to an earlier date that is no earlier than `_earliest_start`."""
    old, fresh = before.get("effective"), new.get("effective")
    if jcs_sha256(old) == jcs_sha256(fresh):
        return False, None
    if not isinstance(old, dict) or not isinstance(fresh, dict) or old.get("mode") != "from_date" \
            or {k: v for k, v in old.items() if k != "from"} != {k: v for k, v in fresh.items() if k != "from"}:
        return True, "only the start date of a dated version may change"
    start, moved = _day(old.get("from")), _day(fresh.get("from"))
    if start is None or moved is None or moved >= start:
        return True, "a correction may only move the start date earlier"
    floor, where = _earliest_start(history, before, documents)
    if floor is None:
        return True, f"the earlier start cannot be checked: {where}"
    if moved < floor:
        return True, f"{moved.isoformat()} is before {floor.isoformat()}, {where}"
    return True, None


def _same_logic(old, new, *_catalogs):
    """Every field but the version's record is identical (decision #112: only the start date moves)."""
    keys = (set(old) | set(new)) - RECORD_KEYS
    return all(jcs_sha256(old.get(key)) == jcs_sha256(new.get(key)) for key in keys)


def _example_translations(before, after):
    forward, backward = {}, {}
    for old, new in zip(
        predicates.atoms(before.base) + predicates.atoms(before.when) + predicates.atoms(before.met),
        predicates.atoms(after.base) + predicates.atoms(after.when) + predicates.atoms(after.met),
        strict=True,
    ):
        left, right = old.get("value"), new.get("value")
        left, right = (left if isinstance(left, list) else [left]), (right if isinstance(right, list) else [right])
        if left == right:
            continue
        removed, added = set(left) - set(right), set(right) - set(left)
        require(len(removed) == 1 and added, "VALIDATION_FAILED",
                f"{before.rule_id}: the value correction does not identify a single old spelling.")
        first = next(iter(removed))
        field = old["fact"]
        slots = [(forward, (field, first), tuple(sorted(added)))]
        slots += [(backward, (field, value), (first,)) for value in sorted(added)]
        for table, key, values in slots:
            require(table.setdefault(key, values) == values, "VALIDATION_FAILED",
                    f"{before.rule_id}: the same spelling has conflicting translations.")
    return forward, backward


def _spell(inputs, translations):
    def choices(field, value):
        if isinstance(value, list):
            return [list(row) for row in product(*(choices(field, item) for item in value))]
        return translations.get((field, value), (value,))

    fields = list(inputs)
    choices_by_field = [choices(field, inputs[field]) for field in fields]
    size = 1
    for values in choices_by_field:
        size *= len(values)
        require(size <= 512, "VALIDATION_FAILED", "The value correction has too many self-test spellings.")
    return [dict(zip(fields, row, strict=True)) for row in product(*choices_by_field)]


def _compiled(rule, intake, key=None):
    """Compile a graded rule or a value table with the RL Gym's own compiler, optionally under another key."""
    if isinstance(rule, value_rules.ValueRule):
        return value_rules.compile_rule(replace(rule, key=key) if key else rule, intake.many)
    if key:
        rule = replace(rule, version=int(key.rsplit("@", 1)[1]))
    return compiler.compile_rule(rule, intake.many)


def _verify_same_tables(old, new, old_key, new_key, runner):
    """Decision #112: the two versions compile to the same ZEN table, so they agree on every value combination. Both
    versions' self-test examples are then run through both tables in ZEN and must agree."""
    find = lambda intake, key: next((r for r in intake.rules if r.key == key), None) \
        or intake.value_rules.get(key)  # noqa: E731
    a, b = find(old, old_key), find(new, new_key)
    require(a is not None and b is not None and type(a) is type(b), "VALIDATION_FAILED",
            f"{new_key}: a correction must keep the rule's form.")
    left, right = _compiled(a, old), _compiled(b, new, key=old_key)
    require("node" in left and "node" in right, "VALIDATION_FAILED", f"{new_key}: could not compile both versions.")
    require(jcs_sha256(left["node"]) == jcs_sha256(right["node"]), "VALIDATION_FAILED",
            f"{new_key}: the compiled table differs from {old_key}. Send this through the task.")
    inputs = [vector["input"] for vector in left["vectors"] + _compiled(b, new)["vectors"]]
    nid = left["node"]["id"]
    results = [[("error", report["error"]) if "error" in report else ("result", (report.get("result") or {}).get(nid))
                for report in runner(compiler.jdm([compiled["node"]]), inputs)] for compiled in (left, right)]
    require(len(results[0]) == len(results[1]) == len(inputs) and results[0] == results[1]
            and all(kind == "result" for kind, _ in results[0]), "VALIDATION_FAILED",
            f"{new_key}: a self-test result differs between the two versions.")
    return len(inputs)


def _verify_examples(old, new, replacements, runner, same=frozenset()):
    before, after = ({r.key: r for r in intake.rules} for intake in (old, new))
    for old_key, new_key in replacements.items():
        if old_key in same:
            _verify_same_tables(old, new, old_key, new_key, runner)
            continue
        a, b = before.get(old_key), after.get(new_key)
        require(a and b and set(a.facts) == set(b.facts), "VALIDATION_FAILED",
                f"{new_key}: a correction must keep the rule's input facts.")
        left, right = compiler.compile_rule(a, old.many), compiler.compile_rule(b, new.many)
        require("vectors" in left and "vectors" in right, "VALIDATION_FAILED",
                f"{new_key}: could not compile both sets of examples.")
        forward, backward = _example_translations(a, b)
        for origin, target, translations in ((left, right, forward), (right, left, backward)):
            expected = [(values, vector["status"]) for vector in origin["vectors"]
                        for values in _spell(vector["input"], translations)]
            model = compiler.jdm([target["node"]])
            reports = runner(model, [values for values, _ in expected])
            require(len(reports) == len(expected) and all(
                (report.get("result") or {}).get(target["node"]["id"]) == status
                for report, (_, status) in zip(reports, expected, strict=True)
            ), "VALIDATION_FAILED", f"{new_key}: a self-test result changes under the equivalent values.")


def _numeric_controls(value):
    if isinstance(value, dict):
        return {key: controls for key, item in value.items()
                if (controls := _numeric_controls(item)) is not None} or None
    if isinstance(value, list):
        return {index: controls for index, item in enumerate(value)
                if (controls := _numeric_controls(item)) is not None} or None
    if type(value) in (int, float):
        return value
    return None


def _check_fact_map(old, new, corrected_facts):
    for key in ("setup", "calendar", "case_kinds", "party", "party_collection"):
        require(old.get(key) == new.get(key), "VALIDATION_FAILED",
                f"The fact map changes {key}. Send this through the task.")
    before, after = old["facts"], new["facts"]
    for fact in before.keys() | after.keys():
        left, right = before.get(fact), after.get(fact)
        if left == right:
            continue
        require(fact in corrected_facts, "VALIDATION_FAILED",
                f"The fact map changes {fact}, which no corrected rule reads.")
        old_script_numbers = re.findall(r"\d+(?:[.,]\d+)?", (left or {}).get("script") or "")
        new_script_numbers = re.findall(r"\d+(?:[.,]\d+)?", (right or {}).get("script") or "")
        require((left or {}).get("from") != "setup" and (right or {}).get("from") != "setup"
                and _numeric_controls(left) == _numeric_controls(right)
                and old_script_numbers == new_script_numbers,
                "VALIDATION_FAILED", f"The fact map changes a Setup binding or number for {fact}.")


def _revised_library(state, body):
    row = state["library"]
    library = deepcopy(row["library"])
    draft = body["bundle"]
    pin = library.get("export") or {}
    require(library.get("library_id") == body.get("library_id")
            and pin.get("library_revision") == body.get("source_revision")
            and body.get("library_export", {}).get("library_revision") == pin["library_revision"] + 1,
            "CONFLICT", "The correction does not replace the arrived library revision.")
    old_catalog = {item["id"]: item for item in row["fact_catalog"]["facts"]}
    catalog = draft.get("fact_catalog", row["fact_catalog"])
    new_catalog = {item["id"]: item for item in catalog["facts"]}
    entries = {rule["rule_id"]: rule for rule in library["rules"]}
    replacements, moved = {}, {}
    for proposed in draft["rules"]:
        rule_id, version = proposed["rule_id"], proposed["version"]
        entry = entries.get(rule_id)
        require(entry and entry["versions"][-1]["version"] == proposed["supersedes"]
                and version.get("supersedes") == proposed["supersedes"]
                and version.get("version") == proposed["supersedes"] + 1,
                "CONFLICT", f"{rule_id}: the correction must replace its current version.")
        before = entry["versions"][-1]
        dated, problem = _start_moved(entry["versions"], before, version, library.get("documents"))
        require(problem is None, "VALIDATION_FAILED", f"{rule_id}: {problem}. Send this through the task.")
        shape = _same_logic if dated else _version_shape
        require(shape(before, version, old_catalog, new_catalog),
                "VALIDATION_FAILED", f"{rule_id}: the obligations differ. Send this through the task.")
        published = body["published_versions"].get(rule_id)
        require(published and published.get("correction") is True
                and published.get("version") == version["version"]
                and published.get("supersedes") == version["supersedes"]
                and jcs_sha256(published.get("effective")) == jcs_sha256(version.get("effective"))
                and shape(before, published, old_catalog, new_catalog),
                "VALIDATION_FAILED", f"{rule_id}: the published version does not match a correction.")
        entry["versions"].append(published)
        replacements[f"{rule_id}@{before['version']}"] = f"{rule_id}@{version['version']}"
        if dated:
            moved[f"{rule_id}@{before['version']}"] = (before["effective"], published["effective"])
    library["export"] = body["library_export"]
    library["fact_catalog"] = f"{catalog['catalog_id']}@{catalog['version']}"
    return library, catalog, replacements, moved


def _retarget(plan, replacements):
    plan = deepcopy(plan)
    for step in plan["steps"]:
        step["rules"] = list(dict.fromkeys(replacements.get(key, key) for key in step["rules"]))
    for entry in plan.get(action_map.FIELD, []):
        if entry["trigger"] == "rule":
            entry["value"] = replacements.get(entry["value"], entry["value"])
        entry["supports"] = [replacements.get(key, key) for key in entry["supports"]]
    return plan


def _rule_results(expected, key):
    found = expected.get("rules", {}).get(key)
    if found is None:
        return None
    return "missing" if found["status"] == "missing_information" else found["status"]


def _verify_dataset_changes(old, new, replacements, confirmed):
    """Compare the existing suite's verified receipt with the refreshed receipt."""
    require(old.keys() == new.keys(), "CONFLICT", "The corrected checks did not cover the same cases.")
    for case, before in old.items():
        after = new[case]
        inverse = {new_key: key for key, new_key in replacements.items()}
        for key in before.get("rules", {}).keys() | {inverse.get(key, key) for key in after.get("rules", {})}:
            rule_id = key.rsplit("@", 1)[0]
            replacement = replacements.get(key, key)
            left, right = _rule_results(before, key), _rule_results(after, replacement)
            claimed = confirmed.get(rule_id, {}) if key != replacement else {}
            if left == right == "deferred" or any(subject.startswith(f"{case} person ") for subject in claimed):
                # The party-by-party trace check below verifies these claims before the suite is saved.
                continue
            reported = claimed.get(case)
            require((left, right) == reported if reported is not None else left == right,
                    "CONFLICT", f"{rule_id} on {case}: the changed result differs from the confirmed list.")


def _opened(moved, clock):
    """Replaced keys whose moved start date brings the case's clock into force (it was not in force before)."""
    now, zone = clock or (None, None)
    return {key for key, (was, fresh) in (moved or {}).items()
            if not answers.in_force(was, now, zone) and answers.in_force(fresh, now, zone)}


def _verify_traces(left, right, replacements, confirmed, moved=None, clock=None):
    """`moved`: old key -> (old effective, new effective) for a start-date correction; `clock`: the case's
    (clock_now, time_zone). A subject checked only after the correction is accepted when the earlier start date is the
    reason: the old version was not in force at the case's clock and the new one is."""
    rules = set(replacements) | set(replacements.values())
    labels = {result: status for status, result in answers.RESULT.items()}

    def indexed(answer):
        result, order = {}, {}
        for item in answer["rules"]:
            if item["rule"] not in rules:
                continue
            person = item["party"]
            if person["role"] == "case":
                case = answer["case_id"]
            else:
                parties = order.setdefault(item["rule"], [])
                if person["id"] not in parties:
                    parties.append(person["id"])
                case = f"{answer['case_id']} person {parties.index(person['id']) + 1}"
            result[item["rule"], case] = (labels[item["expected_result"]], person["id"])
        return result

    case = left["case_id"]
    before, after = indexed(left), indexed(right)
    reverse = {new_key: old_key for old_key, new_key in replacements.items()}
    after_keys = {(reverse.get(key, key), subject) for key, subject in after}
    opened = {key for key in _opened(moved, clock) if not any(rule == key for rule, _ in before)}
    after_keys -= {(key, subject) for key, subject in after_keys if key in opened}
    require(before.keys() == after_keys, "CONFLICT", f"{case}: the correction changes which subjects are checked.")
    for key in replacements:
        rows = {subject: data for (rule, subject), data in before.items() if rule == key}
        if not rows:
            continue
        # A one-party case is represented at case scope by the notebook.
        names = {subject: case if len(rows) == 1 and subject.endswith(" person 1") else subject for subject in rows}
        claims = confirmed.get(key.rsplit("@", 1)[0], {})
        selected = {subject: pair for subject, pair in claims.items()
                    if subject == case or subject.startswith(f"{case} person ")}
        observed = {}
        for subject, (old_result, old_id) in rows.items():
            new_result, new_id = after[replacements[key], subject]
            require(old_id == new_id, "CONFLICT", f"{key} on {subject}: the correction changes the subject.")
            if old_result != new_result:
                observed[names[subject]] = (old_result, new_result)
        require(observed == selected, "CONFLICT", f"{key} on {case}: the rule trace differs from the confirmed list.")


def _clocks(ctx, project, dataset):
    source = zen._dataset_cases(ctx, project, dataset)
    return {case["case_id"]: answers.case_clock(case) for case in source}


def _verify_saved_traces(ctx, project, old, new, replacements, confirmed, moved=None, clocks=None):
    for case in old["receipt"]["expected"]:
        left = answers.load(ctx.c, ctx.ws, project, old["id"], case)
        right = answers.load(ctx.c, ctx.ws, project, new["id"], case)
        require(left and right, "CONFLICT", f"{case}: the corrected dataset lacks a verified answer.")
        _verify_traces(left, right, replacements, confirmed, moved, (clocks or {}).get(case))


def _verify_unassigned(ctx, project, dataset, previous, current, replacements, confirmed, runner, moved=None):
    unassigned = {key: value for key, value in replacements.items()
                  if key not in zen.plan_keys(previous["plan"]["plan"])}
    if not unassigned:
        return
    source = zen._dataset_cases(ctx, project, dataset)
    reports = []
    for state, rules in ((previous, unassigned), (current, unassigned.values())):
        plan = deepcopy(state["plan"]["plan"])
        plan["steps"][0]["rules"].extend(rules)
        batch = deepcopy(source) if isinstance(source, answers.CaseBatch) else answers.CaseBatch(deepcopy(source))
        zen.evaluate_dataset(zen._intake(state["library"]), plan, state["fact_map"]["fact_map"], batch, runner)
        reports.append(batch.documents)
    before, after = reports
    require(set(before) == set(after) == {case["case_id"] for case in source},
            "CONFLICT", "The corrected rules could not be checked on every dataset case.")
    clocks = {case["case_id"]: answers.case_clock(case) for case in source}
    for case, left in before.items():
        _verify_traces(left, after[case], unassigned, confirmed, moved, clocks.get(case))


def receive(peer, authoring_id, digest, body, run_zen=None):
    bundle = body.get("bundle")
    require(body.get("schema") == WIRE_SCHEMA and isinstance(bundle, dict) and bundle.get("sha256") == digest,
            "VALIDATION_FAILED", "Expected an Authoring rule correction set.")
    changes = bundle.get("changed_results")
    require(isinstance(changes, dict) and (isinstance(bundle.get("rules"), list) and bundle["rules"]),
            "VALIDATION_FAILED", "Send the version set and its changed results.")
    marked = "correction, results changed" if changes else "correction"
    require(body.get("marked") == marked, "VALIDATION_FAILED", "The correction mark must match its changed results.")
    arrivals.lock(peer, authoring_id)
    project = arrivals.gym_project_id(authoring_id)
    previous = peer.c.execute(
        """SELECT receipt FROM catalog.rule_corrections
           WHERE workspace_id=%s AND project_id=%s AND digest=%s""", (peer.ws, project, digest),
    ).fetchone()
    if previous:
        require(previous["receipt"]["request_sha256"] == jcs_sha256(bundle),
                "CONFLICT", "The correction identifier was reused with different content.")
        return previous["receipt"]
    require_writable_project(peer.c, peer.ws, project)
    held = peer.c.execute(
        "SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
        (peer.ws, project),
    ).fetchone()
    require(held, "CONFLICT", "This project has not arrived from Authoring.")
    person = body.get("published_by") or {}
    require(person.get("id") and person.get("name") and person.get("role") == "ADMIN",
            "FORBIDDEN", "The correction must name the publishing Admin.")
    ctx = Ctx(peer.c, peer.workspace, Actor(person["id"], "person", person["name"], "admin"))
    from anvil.rlgym.catalog.eval_readiness import _arrived_pin

    require(_arrived_pin(ctx, project)["export_sha256"] == body.get("project_export_sha256"),
            "CONFLICT", "The correction was prepared for a different Authoring export.")
    state = zen._ready_state(ctx, project)
    suites = ctx.c.execute(
        """SELECT DISTINCT ON (p.dataset_version_id) p.dataset_version_id,p.document
           FROM suites.dataset_pins p JOIN suites.suite_versions s ON s.id=p.suite_version_id
           WHERE s.workspace_id=%s AND s.project_id=%s AND s.state='saved'
             AND p.document->'project'->>'export_sha256'=%s
           ORDER BY p.dataset_version_id,s.version DESC""",
        (ctx.ws, project, body["project_export_sha256"]),
    ).fetchall()
    require(suites, "CONFLICT", "The arrived project needs a saved suite before a correction can be applied.")
    require(all(s["document"]["constant answer"]["plan_id"] == str(state["plan"]["id"])
                and s["document"]["constant answer"]["fact_map_id"] == str(state["fact_map"]["id"])
                for s in suites), "CONFLICT", "A saved suite is not on the current rule plan and fact map.")

    library, catalog, replacements, moved = _revised_library(state, body)
    runner = run_zen or zen.zen_runner()
    made = zen._intake_library(ctx, project, {
        "library": library, "fact_catalog": catalog, "requirements": state["library"]["requirements"],
    }, runner)
    compiled = zen._state(ctx.c, ctx.ws, project)["library"]["compiled"]["rules"]
    failed = []
    for key in replacements.values():
        report = compiled.get(key, {})
        if not report.get("passed"):
            failed.append(f"{key}: {report.get('error') or 'the ZEN self-test failed'}")
    require(not failed, "VALIDATION_FAILED", "Compilation or execution failed. " + "; ".join(failed))
    _verify_examples(zen._intake(state["library"]), zen._intake(zen._state(ctx.c, ctx.ws, project)["library"]),
                     replacements, runner, same=frozenset(moved))
    plan = zen._insert_plan(ctx, project, made["id"], _retarget(state["plan"]["plan"], replacements), "authoring")
    incoming_map = body.get("fact_map")
    if incoming_map is not None:
        zen._save_fact_map(ctx, project, {"fact_map": incoming_map})
        changed_map = zen._state(ctx.c, ctx.ws, project)["fact_map"]["fact_map"]
        corrected = set(replacements.values())
        intake = zen._intake(zen._state(ctx.c, ctx.ws, project)["library"])
        inputs = {fact for rule in intake.rules if rule.key in corrected for fact in zen._reads(intake, rule)}
        _check_fact_map(state["fact_map"]["fact_map"], changed_map, inputs)
    zen._approve(ctx, project, "plan", {"plan_id": str(plan["id"])})
    current = zen._state(ctx.c, ctx.ws, project)
    confirmed = {rule: {entry["case"]: (entry["before"], entry["after"]) for entry in data["cases"]}
                 for rule, data in changes.items()}
    correction = {
        "sha256": digest, "marked": body["marked"], "published_by": person, "published_at": body["published_at"],
        "library_revision": body["library_export"]["library_revision"], "changed_results": changes,
        **({"start_dates": {replacements[key]: {"was": was.get("from"), "now": fresh.get("from")}
                            for key, (was, fresh) in moved.items()}} if moved else {}),
    }
    versions = []
    for suite in suites:
        dataset = str(suite["dataset_version_id"])
        original = suite["document"]["constant answer"]
        old = zen._by_id(ctx.c, ctx.ws, "zen_check_receipts", original["check_receipt"])
        require(old and jcs_sha256(old["receipt"]) == original["sha256"],
                "HASH_MISMATCH", "The previous dataset check failed verification.")
        fresh = answers.run_checks(ctx, project, {"dataset_version_id": dataset}, run_zen=runner)
        require(not fresh["blocked"], "CONFLICT", fresh["reason"] or "Dataset solvability blocked the correction.")
        new = zen._by_id(ctx.c, ctx.ws, "zen_check_receipts", fresh["id"])
        ready = zen.suite_part(ctx.c, ctx.ws, project, dataset)
        require(ready["ready"], "CONFLICT", " ".join(item["gap"] for item in ready.get("work", [])))
        _verify_dataset_changes(old["receipt"]["expected"], new["receipt"]["expected"], replacements, confirmed)
        clocks = _clocks(ctx, project, dataset) if moved else None
        _verify_saved_traces(ctx, project, old, new, replacements, confirmed, moved, clocks)
        _verify_unassigned(ctx, project, dataset, state, current, replacements, confirmed, runner, moved)
        safety = dataset_safety.draft(ctx, project, dataset)
        require(dataset_safety.pin(safety) == suite["document"].get(dataset_safety.PART),
                "CONFLICT", "Trust & Safety changed since the suite was saved.")
        saved = dataset_suite.create(
            ctx, project, dataset, safety["revision"], correction=correction, previous_document=suite["document"],
        )
        versions.append({**saved, "dataset_version_id": dataset})
    receipt = jsonable_encoder({
        "state": "published", "sha256": digest, "compiled": list(replacements.values()), "suite_versions": versions,
        "request_sha256": jcs_sha256(bundle),
        "compile_results": {
            key: {field: compiled[key][field] for field in ("passed", "examples", "unreached_rows")}
            for key in replacements.values()
        },
    })
    ctx.c.execute(
        "INSERT INTO catalog.rule_corrections (workspace_id,project_id,digest,receipt) VALUES (%s,%s,%s,%s)",
        (ctx.ws, project, digest, Jsonb(receipt)),
    )
    return receipt
