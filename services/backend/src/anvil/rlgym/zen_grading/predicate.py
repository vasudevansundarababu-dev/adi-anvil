"""Three-valued predicates (clause-condition.v1) and their ZEN cell form.

A predicate is true, false or unknown. A comparison on a fact with no value is unknown, except
`present` and `absent`, which test the value itself. `all` is false if any part is false, else
unknown if any part is unknown; `any` is true if any part is true, else unknown if any part is
unknown; `not` swaps true and false. A fact whose catalog cardinality is `many` holds a list:
`eq` and `in` hold when any value matches, `ne` and `not_in` when none does; an empty list is a
value, not absence.

No model is used anywhere here. Everything is plain code over the library's own predicates.
"""

import json

OPS = {"eq", "ne", "in", "not_in", "lt", "lte", "gt", "gte", "between", "present", "absent"}
# The literal that is definitely true exactly when the given literal is definitely false.
NEGATE = {"eq": "ne", "ne": "eq", "in": "not_in", "not_in": "in", "lt": "gte", "gte": "lt",
          "gt": "lte", "lte": "gt", "present": "absent", "absent": "present"}


class PredicateError(ValueError):
    pass


def atoms(predicate, acc=None):
    """Every comparison in a predicate, in order."""
    acc = [] if acc is None else acc
    if not predicate:
        return acc
    if "fact" in predicate:
        acc.append(predicate)
    for key in ("all", "any"):
        for part in predicate.get(key, []):
            atoms(part, acc)
    if "not" in predicate:
        atoms(predicate["not"], acc)
    return acc


def facts_of(predicate):
    seen = []
    for atom in atoms(predicate):
        if atom["fact"] not in seen:
            seen.append(atom["fact"])
    return seen


def check(predicate, catalog_ids=None):
    """Raise PredicateError if the predicate is not well formed (or names a fact outside the catalog)."""
    if predicate is None:
        return
    if not isinstance(predicate, dict):
        raise PredicateError("A predicate must be an object or null.")
    keys = set(predicate) - {"label"}
    if keys in ({"all"}, {"any"}):
        parts = predicate[next(iter(keys))]
        if not isinstance(parts, list) or not parts:
            raise PredicateError("all and any need at least one part.")
        for part in parts:
            check(part, catalog_ids)
        return
    if keys == {"not"}:
        check(predicate["not"], catalog_ids)
        return
    if not {"fact", "op"} <= keys <= {"fact", "op", "value"}:
        raise PredicateError(f"Not a comparison: {sorted(keys)}")
    op, value = predicate["op"], predicate.get("value")
    if op not in OPS:
        raise PredicateError(f"Unknown operator {op}")
    if catalog_ids is not None and predicate["fact"] not in catalog_ids:
        raise PredicateError(f"Fact {predicate['fact']} is not in the fact catalog.")
    if op in ("present", "absent"):
        return
    if op in ("in", "not_in") and not (isinstance(value, list) and value):
        raise PredicateError(f"{op} needs a non-empty list.")
    if op == "between" and not (isinstance(value, list) and len(value) == 2):
        raise PredicateError("between needs [low, high].")
    if op in ("lt", "lte", "gt", "gte") and not _number(value):
        raise PredicateError(f"{op} needs a number.")
    if op in ("eq", "ne") and isinstance(value, list):
        raise PredicateError(f"{op} needs a single value.")


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# --- three-valued evaluation (the reference the ZEN tables are checked against) -------------------

def literal(atom, facts, many=frozenset(), presence_unknown=False):
    """True, False or None (unknown) for one comparison.

    presence_unknown: read `present` on a fact with no value as unknown instead of false. Used only to name
    what is missing: a required item that is absent is something to ask for.
    """
    name, op, value = atom["fact"], atom["op"], atom.get("value")
    x = facts.get(name)
    if op == "present":
        return (None if presence_unknown and x is None else x is not None)
    if op == "absent":
        return x is None
    if x is None:
        return None
    if name in many and isinstance(x, list):
        if op == "eq":
            return value in x
        if op == "ne":
            return value not in x
        if op == "in":
            return any(item in value for item in x)
        if op == "not_in":
            return not any(item in value for item in x)
        return False
    if op == "eq":
        return _same(x, value)
    if op == "ne":
        return not _same(x, value)
    if op == "in":
        return any(_same(x, item) for item in value)
    if op == "not_in":
        return not any(_same(x, item) for item in value)
    if not _number(x):
        return False
    if op == "between":
        return value[0] <= x <= value[1]
    return {"lt": x < value, "lte": x <= value, "gt": x > value, "gte": x >= value}[op]


def _same(a, b):
    # A boolean never equals a number (1 == True in Python, not in ZEN).
    return type(a) is type(b) and a == b if isinstance(a, bool) or isinstance(b, bool) else a == b


def evaluate(predicate, facts, many=frozenset(), presence_unknown=False):
    if predicate is None:
        return True
    if "fact" in predicate:
        return literal(predicate, facts, many, presence_unknown)
    if "not" in predicate:
        inner = evaluate(predicate["not"], facts, many, presence_unknown)
        return None if inner is None else not inner
    values = [evaluate(part, facts, many, presence_unknown)
              for part in predicate.get("all", predicate.get("any", []))]
    if "all" in predicate:
        return False if False in values else (None if None in values else True)
    return True if True in values else (None if None in values else False)


def blocking_facts(predicate, facts, many=frozenset(), presence_unknown=False):
    """Facts with no value whose absence leaves an unknown predicate unknown (what must be asked for)."""
    if predicate is None or evaluate(predicate, facts, many, presence_unknown) is not None:
        return []
    found = []

    def walk(part):
        if evaluate(part, facts, many, presence_unknown) is not None:
            return
        if "fact" in part:
            if part["fact"] not in found:
                found.append(part["fact"])
            return
        if "not" in part:
            walk(part["not"])
            return
        for item in part.get("all", part.get("any", [])):
            walk(item)

    walk(predicate)
    return found


# --- disjunctive normal form: rows of literals that are each definitely true ------------------------

def _negated(atom):
    op, value = atom["op"], atom.get("value")
    if op == "between":
        return [[{"fact": atom["fact"], "op": "lt", "value": value[0]}],
                [{"fact": atom["fact"], "op": "gt", "value": value[1]}]]
    item = {"fact": atom["fact"], "op": NEGATE[op]}
    if "value" in atom:
        item["value"] = value
    return [[item]]


def dnf(predicate, positive=True, limit=512):
    """Rows (lists of literals) such that the predicate is definitely true (positive) or definitely
    false (not positive) exactly when some row's literals are all definitely true."""
    if predicate is None:
        return [[]] if positive else []
    if "fact" in predicate:
        return [[dict(predicate)]] if positive else _negated(predicate)
    if "not" in predicate:
        return dnf(predicate["not"], not positive, limit)
    conj = ("all" in predicate) == positive
    parts = [dnf(part, positive, limit) for part in predicate.get("all", predicate.get("any", []))]
    if not conj:
        return [row for part in parts for row in part]
    rows = [[]]
    for part in parts:
        rows = [a + b for a in rows for b in part]
        if len(rows) > limit:
            raise PredicateError(f"The predicate expands to more than {limit} rows.")
    return rows


def row_holds(row, facts, many=frozenset()):
    return all(literal(atom, facts, many) is True for atom in row)


# --- ZEN cells ---------------------------------------------------------------------------------------

def _js(value):
    return json.dumps(value)


def cell(atom, many=frozenset()):
    """One literal as a ZEN unary test that is true exactly when the literal is definitely true."""
    op, value, name = atom["op"], atom.get("value"), atom["fact"]
    if op == "present":
        return "$ != null"
    if op == "absent":
        return "$ == null"
    if name in many:
        if op in ("eq", "in"):
            options = value if op == "in" else [value]
            return "some($, " + " or ".join(f"# == {_js(v)}" for v in options) + ")"
        if op in ("ne", "not_in"):
            options = value if op == "not_in" else [value]
            return "$ != null and none($, " + " or ".join(f"# == {_js(v)}" for v in options) + ")"
        raise PredicateError(f"{op} is not defined for a fact with many values ({name}).")
    if op == "eq":
        return f"$ == {_js(value)}"
    if op == "ne":
        return f"$ != null and $ != {_js(value)}"
    if op == "in":
        return ", ".join(_js(v) for v in value)
    if op == "not_in":
        return "$ != null and " + " and ".join(f"$ != {_js(v)}" for v in value)
    if op == "between":
        return f"$ >= {_js(value[0])} and $ <= {_js(value[1])}"
    return {"lt": "$ < ", "lte": "$ <= ", "gt": "$ > ", "gte": "$ >= "}[op] + _js(value)


def label(atom):
    op, value = atom["op"], atom.get("value")
    words = {"eq": "is", "ne": "is not", "in": "is one of", "not_in": "is none of", "lt": "<", "lte": "≤",
             "gt": ">", "gte": "≥", "between": "is between", "present": "is present", "absent": "is absent"}
    if op in ("present", "absent"):
        return f"{atom['fact']} {words[op]}"
    return f"{atom['fact']} {words[op]} {json.dumps(value)}"
