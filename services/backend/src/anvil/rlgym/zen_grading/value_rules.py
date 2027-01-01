"""Private Stage A decision tables that produce an enum value."""

from dataclasses import dataclass

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import compiler
from anvil.rlgym.zen_grading import predicate as P

SOURCE = "rule_result"
COMPARE = "equals_pinned_rule_result"
MISSING = "missing_information"


@dataclass
class ValueRule:
    key: str
    fact: str
    branches: list

    @property
    def inputs(self):
        return list(dict.fromkeys(f for row in self.branches for f in P.facts_of(row.get("when"))))


def private_fact(item):
    return item.get("grading_source") == SOURCE


def plan_map(intake, plan, fmap):
    """A plan can select the producer directly, with the map supplying its inputs."""
    entries = dict((fmap or {}).get("facts") or {})
    producers = getattr(intake, "value_rules", {})
    for step in (plan or {}).get("steps", []):
        for key in step.get("rules", []):
            rule = producers.get(key)
            if rule is None:
                continue
            entry = entries.setdefault(rule.fact, {"from": SOURCE, "rule": key})
            if entry.get("from") != SOURCE or entry.get("rule") != key:
                raise GymError("CONTENT_BLOCKED", f"{key}: conflicting sources for {rule.fact}.")
    return {**(fmap or {}), "facts": entries}


def dependencies(fact, nodes):
    seen, pending = set(), [fact]
    while pending:
        parent = pending.pop()
        for child in nodes.get(parent, (None, None, ()))[2]:
            if child not in seen:
                seen.add(child)
                pending.append(child)
    return seen


def configuration(intake, fmap, needed):
    """Validate the producer bindings and episode comparisons for the pinned plan."""
    from anvil.rlgym.zen_grading import facts

    entries = fmap.get("facts") or {}
    catalog = intake.catalog
    producers = getattr(intake, "value_rules", None)
    if not (
        producers
        or any(private_fact(item) or "run_fact" in item for item in catalog.values())
        or any(entry.get("from") == SOURCE for entry in entries.values())
    ):
        return {}
    nodes = facts.derived_nodes(fmap, catalog, intake.derived, value_rules=producers)
    _, cycle = facts.chain_order(fmap, catalog, intake.derived, value_rules=producers)
    problems = {}
    if cycle:
        problems[cycle[0]] = "Derived facts read each other in a cycle: " + " → ".join(cycle)
    for fact, entry in entries.items():
        if entry.get("from") == SOURCE and not private_fact(catalog.get(fact, {})):
            problems[fact] = "Declare this fact's grading_source as rule_result in the catalog."
    for fact, item in catalog.items():
        entry = entries.get(fact, {})
        if private_fact(item):
            if not entry and fact not in needed:
                continue
            if facts.gap_reason(fmap, fact):
                problems[fact] = "A required rule-result fact cannot be listed under not_mapped."
            elif entry.get("from") != SOURCE:
                problems[fact] = "The fact has no rule_result source in the fact map."
            else:
                key = entry.get("rule")
                rule = (producers or {}).get(key) if isinstance(key, str) else None
                if rule is None or rule.fact != fact or entry.get("party"):
                    problems[fact] = "Name a versioned case value table that produces this fact."
                elif any(
                    catalog.get(dep, {}).get("availability") != "case_data"
                    or facts._case_source(entries.get(dep, {}))
                    in {"rule_statuses", "dataset_label"}
                    or entries.get(dep, {}).get("party")
                    for dep in dependencies(fact, nodes)
                ):
                    problems[fact] = (
                        "The value table needs case-level inputs available before deciding rules run."
                    )
        if "run_fact" in item and fact in needed:
            spec = item["run_fact"]
            proposed = spec.get("proposed_fact") if isinstance(spec, dict) else None
            if (
                not isinstance(spec, dict)
                or spec.get("method") != COMPARE
                or item.get("availability") != "episode_evidence"
                or item.get("type") != "boolean"
                or item.get("cardinality") == "many"
                or not isinstance(spec.get("expected_fact"), str)
                or not private_fact(catalog.get(spec["expected_fact"], {}))
                or not isinstance(proposed, str)
                or catalog.get(proposed, {}).get("type") != "enum"
                or catalog[proposed].get("cardinality") == "many"
                or catalog[proposed].get("availability") != "episode_evidence"
                or entries.get(proposed, {}).get("from") not in {"step_record", "expr"}
            ):
                problems[fact] = (
                    "A pinned rule-result comparison needs an episode boolean, a rule-result fact, "
                    "and an episode enum read from a step record or sealed environment rows."
                )
    return problems


def read(key, spec, catalog):
    fact = spec.get("fact")
    item = catalog.get(fact, {})
    if (
        not private_fact(item)
        or item.get("type") != "enum"
        or item.get("availability") != "case_data"
        or item.get("cardinality") == "many"
        or not item.get("allowed_values")
    ):
        raise P.PredicateError(
            "A value table must produce a declared single case-data enum with rule_result source."
        )
    branches = spec.get("rows")
    if not isinstance(branches, list) or not 1 <= len(branches) <= 512:
        raise P.PredicateError("A value table needs 1 to 512 ordered rows.")
    for row in branches:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("value"), str)
            or row["value"] not in item["allowed_values"]
        ):
            raise P.PredicateError(f"Each value-table row must return a value from {fact}'s enum.")
        P.check(row.get("when"), catalog)
    return ValueRule(key, fact, branches)


def compile_rule(rule, many, limit=512):
    rows = []
    remaining = [[]]
    try:
        for branch in rule.branches:
            condition = branch.get("when")
            true = P.dnf(condition, True, limit)
            false = P.dnf(condition, False, limit)
            if (
                len(rows) + len(remaining) * len(true) >= limit
                or len(remaining) * len(false) > limit
            ):
                raise P.PredicateError(f"The value table would exceed {limit} rows.")
            rows.extend((base + atoms, branch["value"]) for base in remaining for atoms in true)
            remaining = [base + atoms for base in remaining for atoms in false]
        rows.append(([], None))
    except P.PredicateError as error:
        return {"rule": rule.key, "error": str(error)}

    def reference(sample):
        for row in rule.branches:
            test = P.evaluate(row.get("when"), sample, many)
            if test is not False:
                return row["value"] if test is True else None
        return None

    atoms = [atom for row in rule.branches for atom in P.atoms(row.get("when"))]
    return {
        "rule": rule.key,
        "node": compiler.decision_node(rule.key, rows, many, output="value"),
        "rows": rows,
        "vectors": compiler.test_vectors(rows, atoms, many, reference),
    }


def evaluate(rule, items, run_zen, catalog, many):
    """Run one table over whole cases and copy the same value to all party views."""
    compiled = compile_rule(rule, many)
    if "error" in compiled:
        raise GymError("CONTENT_BLOCKED", f"{rule.key}: {compiled['error']}")
    node = compiled["node"]
    model = compiler.jdm([node])
    digest = jcs_sha256(model)
    cases = [item for item in items if "parent" not in item]
    inputs = [
        {key: item["facts"][key] for key in rule.inputs if key in item["facts"]} for item in cases
    ]
    results = run_zen(model, inputs) if inputs else []
    for item, supplied, result in zip(cases, inputs, results, strict=True):
        nid = node["id"]
        value = (result.get("result") or {}).get(nid)
        row = next(
            (trace.get("row") for trace in result.get("trace", []) if trace.get("id") == nid), None
        )
        if (
            "error" in result
            or type(row) is not int
            or not 1 <= row <= len(compiled["rows"])
            or value != compiled["rows"][row - 1][1]
        ):
            raise GymError(
                "CONTENT_BLOCKED",
                f"Case {item['case_id']}: {rule.key} returned an invalid ZEN result for {rule.fact}.",
            )
        pinned = {
            "rule": rule.key,
            "table_sha256": digest,
            "matched_row": row,
            "value": value,
            "inputs": {key: supplied.get(key) for key in rule.inputs},
            "zen_trace": result.get("zen_trace") or result.get("trace", []),
        }
        if value is None:
            # An unknown earlier row prevents a later row from supplying the answer.
            # With complete inputs, no matching row is a table fault.
            condition = next(
                (branch.get("when") for branch in rule.branches
                 if P.evaluate(branch.get("when"), item["facts"], many) is not False),
                None,
            )
            missing = P.blocking_facts(condition, item["facts"], many)
            if not missing:
                raise GymError("CONTENT_BLOCKED", f"Case {item['case_id']}: {rule.key} has no matching value.")
            pinned.update(status=MISSING, missing_inputs=missing)
        elif value not in catalog[rule.fact]["allowed_values"]:
            raise GymError("CONTENT_BLOCKED", f"{rule.key}: {value!r} is outside {rule.fact}'s allowed values.")
        else:
            item["facts"][rule.fact] = value
        item["rule_results"][rule.fact] = pinned
    for item in items:
        if "parent" in item:
            if rule.fact in item["parent"]["facts"]:
                item["facts"][rule.fact] = item["parent"]["facts"][rule.fact]
