"""Pattern compiler: condition x requirement -> one ZEN decision table per graded rule.

Rows, first match wins:
  1. the condition holds and the requirement holds        -> satisfied
  2. the condition holds and the requirement fails        -> not_satisfied
  3. the condition holds, the requirement can't be decided -> missing
  4. the condition fails                                   -> not_applicable
  5. otherwise (the condition can't be decided)            -> missing
"Holds" and "fails" are definite: a comparison on a fact with no value decides nothing, so an unknown
fact never lets a rule pass (it blocks). `missing` is turned into "ask for more information" (a case
fact is absent) or "not satisfied" (the agent did not record or do what the rule needs) by the grader,
which names the facts.

For judged-only rules the table checks applicability, and an applicable row uses the satisfied
status to send the rule to judgment. The table gives no requirement credit.

Each table is self-tested in the offline ZEN verifier image: one example per row, built from the row's
own literals, plus an empty case. ZEN's answer must equal the three-valued reference evaluation in
`predicate.py` on every example. No model is used.
"""

import json
import re

from anvil.rlgym.zen_grading import predicate as P

STATUSES = ("satisfied", "not_satisfied", "missing", "not_applicable")
OTHER = "zz_other_value"


def node_id(rule_key):
    return "r_" + re.sub(r"[^A-Za-z0-9]", "_", rule_key)


def reference_status(rule, facts, many=frozenset()):
    """A `when` that is false or cannot be decided (a fact unknown) gives not_applicable: "missing information, ask"
    is for facts the rule's condition or requirement needs, never for `when` (owner rule, 20 Dec)."""
    if rule.when is not None and P.evaluate(rule.when, facts, many) is not True:
        return "not_applicable"
    applies = P.evaluate(_base(rule), facts, many)
    if applies is False:
        return "not_applicable"
    if applies is None:
        return "missing"
    met = P.evaluate(rule.met, facts, many)
    return "satisfied" if met else ("missing" if met is None else "not_satisfied")


def _dedupe(rows):
    seen, out = set(), []
    for literals, status in rows:
        key = (json.dumps(sorted(json.dumps(a, sort_keys=True) for a in literals)), status)
        if key not in seen:
            seen.add(key)
            out.append((literals, status))
    return out


def can_be_unknown(predicate):
    """Only a comparison other than present/absent can be undecided."""
    return any(a["op"] not in ("present", "absent") for a in P.atoms(predicate))


def _base(rule):
    """The rule's own condition without `when` (older rules carry only the combined condition)."""
    return rule.base if rule.when is not None else rule.condition


def rows_for(rule, limit=512):
    """First match wins. With `when`: its rows come first in every applies row, a false `when` is not applicable, and
    an undecided `when` falls to a last not-applicable row; an undecided condition (with `when` true) is missing."""
    when_true = P.dnf(rule.when, True, limit)
    base = _base(rule)
    applies = [w + a for w in when_true for a in P.dnf(base, True, limit)]
    met = P.dnf(rule.met, True, limit)
    fails = P.dnf(rule.met, False, limit)
    not_applies = P.dnf(base, False, limit) + (P.dnf(rule.when, False, limit) if rule.when is not None else [])
    rows = [(a + m, "satisfied") for a in applies for m in met]
    rows += [(a + f, "not_satisfied") for a in applies for f in fails]
    if can_be_unknown(rule.met):
        rows += [(a, "missing") for a in applies]
    rows += [(n, "not_applicable") for n in not_applies]
    if can_be_unknown(base):
        rows += [(w, "missing") for w in when_true]
    if rule.when is not None and can_be_unknown(rule.when):
        rows += [([], "not_applicable")]
    rows = _dedupe(rows)
    if len(rows) > limit:
        raise P.PredicateError(f"The table would have {len(rows)} rows (limit {limit}).")
    return rows


def table(rule, many=frozenset(), limit=512):
    """The rule's ZEN decision-table node and its rows (as literals, for display and coverage)."""
    rows = rows_for(rule, limit)
    return decision_node(rule.key, rows, many), rows


def decision_node(key, rows, many, *, output="status"):
    nid = node_id(key)
    columns = []  # (fact, occurrence)
    for literals, _ in rows:
        count = {}
        for atom in literals:
            count[atom["fact"]] = count.get(atom["fact"], 0) + 1
            if (atom["fact"], count[atom["fact"]]) not in columns:
                columns.append((atom["fact"], count[atom["fact"]]))
    inputs = [{"id": f"{nid}_i{j}", "name": fact if n == 1 else f"{fact} ({n})", "field": fact}
              for j, (fact, n) in enumerate(columns)]
    zen_rows = []
    for k, (literals, status) in enumerate(rows):
        cells = {f"{nid}_i{j}": "" for j in range(len(columns))}
        count = {}
        for atom in literals:
            count[atom["fact"]] = count.get(atom["fact"], 0) + 1
            cells[f"{nid}_i{columns.index((atom['fact'], count[atom['fact']]))}"] = P.cell(atom, many)
        zen_rows.append({"_id": f"{nid}_{k}", **cells, f"{nid}_s": json.dumps(status)})
    node = {
        "id": nid, "name": key, "type": "decisionTableNode", "position": {"x": 300, "y": 0},
        "content": {"hitPolicy": "first", "inputs": inputs,
                    "outputs": [{"id": f"{nid}_s", "name": output, "field": nid}],
                    "rules": zen_rows, "passThrough": False, "inputField": None, "outputPath": None,
                    "executionMode": "single"},
    }
    return node


def jdm(nodes):
    head = [{"id": "in", "name": "Case facts", "type": "inputNode", "position": {"x": 0, "y": 0}},
            {"id": "out", "name": "Rule statuses", "type": "outputNode", "position": {"x": 600, "y": 0}}]
    edges = []
    for node in nodes:
        edges += [{"id": "a" + node["id"], "sourceId": "in", "targetId": node["id"], "type": "edge"},
                  {"id": "b" + node["id"], "sourceId": node["id"], "targetId": "out", "type": "edge"}]
    return {"nodes": head + list(nodes), "edges": edges}


# --- examples ---------------------------------------------------------------------------------------

def _candidates(fact, literals, many):
    values = [None]
    for atom in literals:
        value = atom.get("value")
        for v in (value if isinstance(value, list) else [value]):
            if v is None:
                continue
            if P._number(v):
                values += [v, v - 1, v + 1, v - 0.5, v + 0.5]
            else:
                values.append(v)
    values += [True, False, OTHER, 0]
    if fact in many:
        flat = [v for v in values if v is not None]
        return [None, []] + [[v] for v in flat] + [[OTHER]]
    out = []
    for v in values:
        if v not in out or (isinstance(v, bool) and not any(x is v for x in out)):
            out.append(v)
    return out


def example(literals, all_literals, many=frozenset()):
    """Facts that make every literal of the row definitely true, or None if no candidate does."""
    facts = {}
    for fact in dict.fromkeys(a["fact"] for a in literals):
        mine = [a for a in literals if a["fact"] == fact]
        pool = _candidates(fact, [a for a in all_literals if a["fact"] == fact], many)
        chosen = next((v for v in pool if all(P.literal(a, {fact: v}, many) is True for a in mine)), "∅")
        if chosen == "∅":
            return None
        facts[fact] = chosen  # None stays, so a merged example can clear a fact an earlier row set
    return facts


def first_row(rows, facts, many=frozenset()):
    """The row ZEN should hit (1-based), predicted from the literals: first row that holds."""
    return next((k + 1 for k, (literals, _) in enumerate(rows) if P.row_holds(literals, facts, many)), None)


def vectors(rule, rows, many=frozenset()):
    """An example aimed at each row (when one exists) plus the empty case, each with its reference status.

    A row's own literals are tried alone, then on top of each earlier row's example, so that an earlier
    row does not fire first. The example kept is the first whose predicted row is the aimed row.
    """
    everything = P.atoms(rule.condition) + P.atoms(rule.met)
    return test_vectors(rows, everything, many, lambda sample: reference_status(rule, sample, many))


def test_vectors(rows, everything, many, reference):
    bases, out, seen = [{}], [], set()
    for k, (literals, _) in enumerate(rows):
        own = example(literals, everything, many)
        if own is None:
            continue
        tries = [{**base, **own} for base in bases]
        facts = next((t for t in tries if first_row(rows, t, many) == k + 1), tries[0])
        bases.append(facts)
        facts = {name: value for name, value in facts.items() if value is not None}
        key = json.dumps(facts, sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        out.append({"row": k + 1, "input": facts, "status": reference(facts)})
    # A "can't decide" row needs a fact cleared on top of an example that otherwise decides.
    hit = {first_row(rows, v["input"], many) for v in out}
    names = list(dict.fromkeys(a["fact"] for a in everything))
    for k in range(1, len(rows) + 1):
        if k in hit:
            continue
        for base in bases:
            tried = next((t for t in ({**base, name: None} for name in names)
                          if first_row(rows, t, many) == k), None)
            if tried is not None:
                facts = {name: value for name, value in tried.items() if value is not None}
                key = json.dumps(facts, sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    hit.add(k)
                    out.append({"row": k, "input": facts, "status": reference(facts)})
                break
    if "{}" not in seen:
        out.append({"row": None, "input": {}, "status": reference({})})
    return out


def compile_rule(rule, many=frozenset(), limit=512):
    """{node, rows, vectors} or {error}. Pure: the ZEN run is separate (self_test)."""
    try:
        node, rows = table(rule, many, limit)
    except P.PredicateError as error:
        return {"rule": rule.key, "error": str(error)}
    return {"rule": rule.key, "node": node, "rows": rows, "vectors": vectors(rule, rows, many)}


def self_test(compiled, run_zen, batch=40):
    """Run every compiled table's examples in ZEN (run_zen(jdm, inputs) -> list of {result, trace}).

    Returns, per rule: passed, examples, rows reached, rows never reached, failures.
    """
    report = {}
    good = [c for c in compiled if "node" in c]
    for start in range(0, len(good), batch):
        chunk = good[start:start + batch]
        model = jdm([c["node"] for c in chunk])
        inputs = [v["input"] for c in chunk for v in c["vectors"]]
        results = run_zen(model, inputs)
        k = 0
        for c in chunk:
            nid = c["node"]["id"]
            failures, reached = [], set()
            for vector in c["vectors"]:
                answer = results[k]
                k += 1
                got = (answer.get("result") or {}).get(nid)
                row = next((t["row"] for t in answer.get("trace", []) if t.get("id") == nid), None)
                if row:
                    reached.add(row)
                if "error" in answer or got != vector["status"]:
                    failures.append({"input": vector["input"], "expected": vector["status"],
                                     "zen": got, "error": answer.get("error")})
            unreached = [n for n in range(1, len(c["rows"]) + 1) if n not in reached]
            report[c["rule"]] = {"passed": not failures, "examples": len(c["vectors"]),
                                 "rows": len(c["rows"]), "unreached_rows": unreached, "failures": failures}
    for c in compiled:
        if "error" in c:
            report[c["rule"]] = {"passed": False, "error": c["error"], "examples": 0, "rows": 0,
                                 "unreached_rows": [], "failures": []}
    return report
