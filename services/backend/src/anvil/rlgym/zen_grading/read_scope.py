"""Decision #115: a rule row whose inputs the agent cannot read under the read scope is not expected and not graded.

The read scope names the bank record columns the agent may read (`public.<table>.<column>`). A case fact is unreadable
when the fact map works it out from a bank column the scope leaves out: a column whose value it takes, or one it
filters on. Columns used only to join records (an `in` / `not_in` test between two record values, such as a party id
against the application's client id) are not the fact's value: the bank serves each record's key and case references
beside the fields the scope allows (the party block's key and link columns are such references). A fact a read serves
under the scope by its own name (a field of the environment's read operations whose source the scope allows, such as
a derived field) is readable however the fact map works it out. The episode's own environment collections (`env.*`: the case, the agent's writes)
and satellite reads are not bank record reads and are not checked. A fact worked out from other facts is unreadable
when one of them is. Nothing is widened: the read scope stays as the template and task set it."""

import re

_FACT_REF = re.compile(r"facts\.([A-Za-z_][A-Za-z0-9_]*)")
_JOINS = ("in", "not_in")
BANK_SCHEMA = "public"


def _is_const(node):
    return isinstance(node, dict) and set(node) == {"const"}


def _column(path, table):
    """(table, column) a dotted reference names; the last hop of a linked path ("a.b.c" is b.c)."""
    parts = path.split(".")
    if len(parts) >= 2:
        return parts[-2], parts[-1]
    return (table, parts[0]) if table else None


def _walk(node, table, out):
    if isinstance(node, list):
        for child in node:
            _walk(child, table, out)
        return
    if not isinstance(node, dict):
        return
    for join in _JOINS:
        operands = node.get(join)
        if isinstance(operands, list) and len(operands) == 2 and not any(_is_const(o) for o in operands):
            return  # a join between two record values: not the fact's value
    rows = node.get("rows") if isinstance(node.get("rows"), str) else None
    values = node.get("values") if isinstance(node.get("values"), str) else None
    here = (rows or values or "").split(".")[0] or table
    if values:
        out.add(_column(values, here))
    if isinstance(node.get("where"), dict):
        out.update(_column(key, here) for key in node["where"] if isinstance(key, str))
    if isinstance(node.get("field"), str):
        out.add(_column(node["field"], table))
    for key, child in node.items():
        if key not in ("rows", "values", "field"):
            _walk(child, here, out)


def _bank_table(alias):
    """The canonical model's table for a fact-map alias (`public__x` / `x` -> public.x); None for another schema."""
    if "__" in alias:
        schema, name = alias.split("__", 1)
        return f"{BANK_SCHEMA}.{name}" if schema == BANK_SCHEMA else None
    return f"{BANK_SCHEMA}.{alias}"


def bank_columns(entry, party_table=None):
    """The bank columns (`public.t.c`) a fact-map entry takes a value from or filters on."""
    found = set()
    body = entry.get("expr") if "expr" in entry else entry.get("compute")
    _walk(body, party_table if entry.get("party") else None, found)
    out = set()
    for ref in found:
        if ref is None or ref[0] is None:
            continue
        table = _bank_table(ref[0])
        if table:
            out.add(f"{table}.{ref[1]}")
    return out


def _output_fields(schema):
    properties = (schema or {}).get("properties") or {}
    items = properties.get("items")
    if isinstance(items, dict) and isinstance(items.get("items"), dict):
        return _output_fields(items["items"])
    return properties


def served_fields(operations, scope):
    """Names of the read operations' output fields whose source the read scope allows (as the bank serves them)."""
    scope = set(scope or ())
    return sorted({name for operation in operations or () if operation.get("effect") == "read"
                   for name, field in _output_fields(operation.get("output_schema")).items()
                   if isinstance(field, dict) and field.get("x-source") in scope})


def _references(fact_map):
    """The party block's key and link columns: served beside every record the scope lets the agent read."""
    party = (fact_map or {}).get("party") or {}
    table = str(party.get("collection") or "").split(".")[-1]
    out = {f"{BANK_SCHEMA}.{table}.{party['key']}"} if table and isinstance(party.get("key"), str) else set()
    out.update(f"{BANK_SCHEMA}.{linked}.{column}" for linked, column in (party.get("links") or {}).items()
               if isinstance(column, str))
    return out


def unreadable_facts(fact_map, scope, served=()):
    """{fact: sorted bank columns outside the read scope} for each case fact the agent cannot read; a derived fact
    (`from: expression`) names the unreadable facts it is worked out from. `served`: served_fields for the scope."""
    scope = set(scope or ()) | _references(fact_map)
    served = set(served or ())
    entries = (fact_map or {}).get("facts") or {}
    party = ((fact_map or {}).get("party") or {}).get("collection") or (fact_map or {}).get("party_collection")
    party_table = str(party).split(".")[-1] if party else None
    out = {}
    for name, entry in entries.items():
        if not isinstance(entry, dict) or not ("expr" in entry or "compute" in entry) or name in served:
            continue
        missing = sorted(bank_columns(entry, party_table) - scope)
        if missing:
            out[name] = missing
    changed = True
    while changed:  # facts worked out from unreadable facts
        changed = False
        for name, entry in entries.items():
            if name in out or name in served or not isinstance(entry, dict) or entry.get("from") != "expression":
                continue
            used = sorted(set(_FACT_REF.findall(str(entry.get("expression") or ""))) & out.keys())
            if used:
                out[name] = [f"facts.{fact}" for fact in used]
                changed = True
    return out


def drop_unreadable(answer, unreadable):
    """(answer without the rows the agent cannot read, the dropped rows with the facts that drop them). A row drops
    when one of its expected inputs is an unreadable fact; its missing items go with it, and a required action no
    longer rests on it (an action whose support was only dropped rows is not required)."""
    if not unreadable:
        return answer, []
    kept, dropped = [], []
    for row in answer.get("rules") or []:
        facts = sorted(set(row.get("expected_inputs") or {}) & unreadable.keys())
        (dropped if facts else kept).append({**row, "unreadable_inputs": facts} if facts else row)
    if not dropped:
        return answer, []
    gone = {row["answer_evaluation"] for row in dropped if row.get("answer_evaluation")}
    identities = {(str(row["step"]), row["rule"], str((row.get("party") or {}).get("id"))) for row in dropped}
    missing, ungraded = [], list(answer.get("ungraded_missing_items") or [])
    for item in answer.get("missing_items") or []:
        identity = (str(item.get("step")), item.get("rule"), str((item.get("party") or {}).get("id")))
        (ungraded if identity in identities else missing).append(item)
    actions = []
    for action in answer.get("required_actions") or []:
        rests = [i for i in action.get("rests_on") or [] if i not in gone]
        if rests or not action.get("rests_on"):
            actions.append({**action, "rests_on": rests})
    # An item of a dropped row is not asked of the agent; naming it is not an extra either (it is not graded).
    return {**answer, "rules": kept, "missing_items": missing, "ungraded_missing_items": ungraded,
            "required_actions": actions}, dropped
