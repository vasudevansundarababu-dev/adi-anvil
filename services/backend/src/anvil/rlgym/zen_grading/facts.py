"""Fact map: where each catalog fact's value comes from, for one project.

A project's fact map is data the RL Admin keeps (versioned with the project, never code):

    {"fact_map_version": 1, "facts": {
        "<fact id>": {"from": "field", "path": "parties.tax_id", "where": {...}, "pick": "first"},
        "<fact id>": {"from": "derivation", "method": "days_between",
                      "inputs": ["documents.issued_on", "applications.submitted_at"],
                      "parameters": {"where": {"kind": "proof_of_address"}, "pick": "most_recent"}},
        "<fact id>": {"from": "setup", "value": "CA", "source": "Setup: governing state"},
        "<fact id>": {"from": "step_record", "path": "risk_rating"},
        "<fact id>": {"from": "trace", "method": "action_taken", "parameters": {"operation": "refer_case"}}}}

`field` and `derivation` read case_data facts from the case's bank records ({collection: [rows]});
`setup` holds a bank value the project's Setup supplies (a threshold, a scope); `step_record` and
`trace` read episode_evidence facts from the agent's run. A path is collection.field[.field...].
Derivation methods are the generic ones below; their settings are parameters (data, not code).
`dataset_label` reads a case-level value from labels supplied only to grading. It uses `compute.key`
when supplied and defaults to the fact ID. A fact-to-schema-map entry can declare this source with
`status: dataset_label`.

A `compute.from = "zen_script"` entry uses named fact-expression inputs and reads the named output of a ZEN
function handler. Its sibling `self_test` examples must pass in ZEN before it can produce a case fact.

Studio's form of the same file is read too, so one map serves Studio's case generator and this grader:
`{"from": "expr", "expr": <node>}` is a fact expression tree (adi.fact-expr.v1, fact_expr.py); a top-level
`setup` block holds the Setup values those trees name (`{"setup": "<name>"}`); an entry marked `"party": true`
is read once per party, on the party's own rows, as the top-level `party` block says:
`{"collection": "<party rows>", "key": "<their id>", "links": {"<collection>": "<field holding that id>"}}`.
`model` names the canonical model pack the map reads (kyc@4); `catalog.facts_sha256` the catalog it was made for.
A case fact the map cannot source may be listed under `not_mapped` with its reason. It is a known gap and the rules
that need it are left out of scoring.

`{"from": "rule_statuses", "method": "any", "status": [<status>, ...], "scope": "case_rules"}` is a fact the grader
works out over the case's own rule results, as the library defines it (e.g. "a material concern remains: any
applicable rule is not satisfied"): true when any of the plan's case-data rules has one of the statuses. Rules that
read such a fact, directly or through a derived fact, are left out of the scope, so it never depends on itself, and
it never reads the agent's run.

A needed case fact with neither a source nor a saved reason blocks Make evals ready.
"""

import math
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from anvil.rlgym.common import GymError

SOURCES = ("field", "derivation", "setup", "step_record", "trace", "expression", "path", "expr", "rule_statuses",
           "rule_result",
           "zen_script", "dataset_label")
CASE_SOURCES = ("field", "derivation", "setup", "expression", "path", "expr", "rule_statuses", "zen_script",
                "rule_result",
                "dataset_label")
RULE_STATUSES = ("satisfied", "not_satisfied", "not_applicable", "missing_information")
EPISODE_SOURCES = ("step_record", "trace", "setup", "expression", "expr")


class FactMapError(ValueError):
    pass


class PathBudgetError(FactMapError):
    pass


# --- paths over records ----------------------------------------------------------------------------

def _matches(row, where):
    for key, wanted in (where or {}).items():
        value = _dig(row, key.split("."))
        options = wanted if isinstance(wanted, list) else [wanted]
        if value not in options:
            return False
    return True


def _dig(value, parts):
    for part in parts:
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def values(records, path, where=None):
    """Every non-null value at collection.field[...] in rows that match `where`."""
    collection, *rest = path.split(".")
    rows = records.get(collection) or []
    if isinstance(rows, dict):
        rows = [rows]
    out = []
    for row in rows:
        if not isinstance(row, dict) or not _matches(row, where):
            continue
        value = _dig(row, rest) if rest else row
        if isinstance(value, list):
            out.extend(v for v in value if v is not None)
        elif value is not None:
            out.append(value)
    return out


def _holds_list(records, path, where=None):
    collection, *rest = path.split(".")
    rows = records.get(collection) or []
    rows = [rows] if isinstance(rows, dict) else rows
    return any(isinstance(_dig(row, rest), list) for row in rows if isinstance(row, dict) and _matches(row, where))


def _date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _pick(items, how):
    if not items:
        return None
    if how in ("most_recent", "max"):
        return max(items)
    if how in ("oldest", "min"):
        return min(items)
    return items[0]


# --- derivation methods ------------------------------------------------------------------------------

def _years_between(records, inputs, params):
    a = _pick([d for d in map(_date, values(records, inputs[0], params.get("where"))) if d], params.get("pick"))
    b = _pick([d for d in map(_date, values(records, inputs[1], params.get("where_to"))) if d], "first")
    if not a or not b:
        return None
    return b.year - a.year - ((b.month, b.day) < (a.month, a.day))


def _days_between(records, inputs, params):
    where = params.get("where")
    if where is None and (params.get("document_kind") or params.get("document_kinds")):
        kinds = params.get("document_kinds") or params.get("document_kind")
        where = {"kind": kinds.split(",") if isinstance(kinds, str) else kinds}
    a =_pick([d for d in map(_date, values(records, inputs[0], where)) if d], params.get("pick", "most_recent"))
    b = _pick([d for d in map(_date, values(records, inputs[1], params.get("where_to"))) if d], "first")
    if not a or not b:
        return None
    return (b - a).days


def _count(records, inputs, params):
    return len(values(records, inputs[0], params.get("where")))


def _count_within_days(records, inputs, params):
    anchor = _pick([d for d in map(_date, values(records, inputs[1], None)) if d], "first") if len(inputs) > 1 \
        else None
    window = params.get("window_days")
    dates = [d for d in map(_date, values(records, inputs[0], params.get("where"))) if d]
    if anchor is None or window is None:
        return len(dates)
    return sum(1 for d in dates if 0 <= (anchor - d).days <= window)


def _present(records, inputs, params):
    return any(values(records, path, params.get("where")) not in ([], [""]) for path in inputs)


def _first_kind_present(records, inputs, params):
    kinds = params.get("kinds", "")
    kinds = kinds.split(",") if isinstance(kinds, str) else kinds
    found = set(values(records, inputs[0], params.get("where")))
    return next((k for k in kinds if k in found), params.get("otherwise"))


def _classify_address(records, inputs, params):
    text = _pick([v for v in values(records, inputs[0], params.get("where")) if isinstance(v, str)], "first")
    if text is None:
        return None
    lowered = text.lower()
    for kind, pattern in (params.get("patterns") or {"po_box": r"\bp\.?\s*o\.?\s*box\b",
                                                     "apo_fpo_dpo": r"\b(apo|fpo|dpo)\b"}).items():
        if re.search(pattern, lowered):
            return kind
    return params.get("otherwise", "street")


def _distance_miles(records, inputs, params):
    nums = [_pick(values(records, path, None), "first") for path in inputs[:4]]
    if any(not isinstance(n, (int, float)) for n in nums):
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, nums)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return round(3958.8 * 2 * math.asin(math.sqrt(h)), int(params.get("decimals", 1)))


def _at_least(records, inputs, params):
    found = [v for v in values(records, inputs[0], params.get("where")) if isinstance(v, (int, float))]
    if not found:
        return None if params.get("none_when_empty", True) else False
    return max(found) >= params["threshold"]


def _one_of(records, inputs, params):
    found = values(records, inputs[0], params.get("where"))
    if not found:
        return None
    options = params["values"].split(",") if isinstance(params["values"], str) else params["values"]
    return any(v in options for v in found)


def _all_equal(records, inputs, params):
    left = values(records, inputs[0], params.get("where"))
    right = _pick(values(records, inputs[1], params.get("where_to")), "first")
    if not left or right is None:
        return None
    return all(v == right for v in left)


def _lookup(records, inputs, params):
    value = _pick(values(records, inputs[0], params.get("where")), params.get("pick", "first"))
    if value is None:
        return None
    return params.get("map", {}).get(str(value), params.get("otherwise", value))


def _all_on_or_after(records, inputs, params):
    """True when every dated value (e.g. an expiry) is on or after the anchor date; None with none dated."""
    anchor = _pick([d for d in map(_date, values(records, inputs[1], params.get("where_to"))) if d], "first")
    rows = [row for row in (records.get(inputs[0].split(".")[0]) or []) if _matches(row, params.get("where"))]
    if anchor is None or not rows:
        return None
    dated = [_date(_dig(row, inputs[0].split(".")[1:])) for row in rows]
    return all(d is None or d >= anchor for d in dated)


METHODS = {
    "years_between": _years_between, "days_between": _days_between, "count": _count,
    "count_within_days": _count_within_days, "present": _present, "first_kind_present": _first_kind_present,
    "classify_address": _classify_address, "distance_miles": _distance_miles, "at_least": _at_least,
    "one_of": _one_of, "all_equal": _all_equal, "lookup": _lookup, "all_on_or_after": _all_on_or_after,
}


# --- the map -----------------------------------------------------------------------------------------

def _case_source(entry):
    if "from" not in entry and entry.get("status") == "dataset_label":
        return "dataset_label"
    compute = entry.get("compute")
    if "from" not in entry and isinstance(compute, dict) and compute.get("from") == "zen_script":
        return "zen_script"
    return entry.get("from")


def check_map(fact_map, catalog, derived=None, *, run_zen=None):
    """Problems in a fact map (an empty list when it can be used)."""
    problems = []
    for fact, entry in (fact_map.get("facts") or {}).items():
        item = catalog.get(fact)
        if item is None:
            problems.append({"fact": fact, "problem": "Not in the fact catalog."})
            continue
        source = _case_source(entry)
        if source not in SOURCES:
            problems.append({"fact": fact, "problem": f"Unknown source {source!r}."})
            continue
        allowed = CASE_SOURCES if item["availability"] == "case_data" else EPISODE_SOURCES
        if source not in allowed:
            problems.append({"fact": fact, "problem": f"A {item['availability']} fact cannot come from {source}."})
        if source == "derivation" and entry.get("method") not in METHODS:
            problems.append({"fact": fact, "problem": f"Unknown derivation method {entry.get('method')!r}."})
        if source in ("field", "step_record") and not entry.get("path"):
            problems.append({"fact": fact, "problem": "A path is needed."})
        if source == "setup" and "value" not in entry:
            problems.append({"fact": fact, "problem": "A Setup value is needed."})
        if source == "trace" and entry.get("method") not in TRACE_METHODS:
            problems.append({"fact": fact, "problem": f"Unknown trace method {entry.get('method')!r}."})
        if source == "expression" and not (isinstance(entry.get("expression"), str) and entry["expression"].strip()):
            problems.append({"fact": fact, "problem": "An expression is needed."})
        if source == "path":
            problems += [{"fact": fact, "problem": p} for p in check_path(entry)]
        if source == "expr":
            problems += [{"fact": fact, "problem": p} for p in _check_expr(entry.get("expr"))]
        if source == "zen_script":
            from anvil.rlgym.zen_grading.script_facts import compile_script

            try:
                if "from" in entry:
                    raise FactMapError("Use compute.from = zen_script for a ZEN script.")
                compile_script(entry, run_zen)
            except FactMapError as error:
                problems.append({"fact": fact, "problem": str(error)})
        if source == "rule_statuses":
            wanted = entry.get("status")
            if (entry.get("method") != "any" or entry.get("scope") != "case_rules" or not isinstance(wanted, list)
                    or not wanted or not set(wanted) <= set(RULE_STATUSES)):
                problems.append({"fact": fact, "problem": "A rule-status fact is {method: any, scope: case_rules, "
                                                          "status: [" + ", ".join(RULE_STATUSES) + "]}."})
        if source == "rule_result" and (not isinstance(entry.get("rule"), str) or entry.get("party")):
            problems.append({"fact": fact, "problem": "A rule result needs a versioned rule key and case scope."})
        if entry.get("party") and source in CASE_SOURCES and party_shape(fact_map) is None:
            problems.append({"fact": fact, "problem": "A party fact needs the map's party block: the collection that "
                                                      "holds a case's parties, its key and the rows linked to it."})
    if "setup" in fact_map and not isinstance(fact_map["setup"], dict):
        problems.append({"fact": "setup", "problem": "The Setup block names each value: {name: value}."})
    left = fact_map.get("not_mapped")
    if left is not None:
        if not isinstance(left, dict) or not all(isinstance(v, dict) and isinstance(v.get("reason"), str)
                                                 and v["reason"].strip() for v in left.values()):
            problems.append({"fact": "not_mapped", "problem": "Each fact left unmapped needs its reason: "
                                                              "{fact: {reason}}."})
        else:
            problems += [{"fact": f, "problem": "Both mapped and listed as not mapped."}
                         for f in left if f in (fact_map.get("facts") or {})]
    if "party" in fact_map and party_shape(fact_map) is None:
        problems.append({"fact": "party", "problem": "The party block is {collection, key, links, where?}."})
    from anvil.rlgym.zen_grading import expressions

    problems += [{"fact": "calendar", "problem": p} for p in expressions.check_calendar(fact_map.get("calendar"))]
    budget = fact_map.get("expression_budget_s", expressions.DEFAULT_BUDGET_S)
    if type(budget) is not int or not 1 <= budget <= expressions.MAX_BUDGET_S:
        problems.append({"fact": "expression_budget_s",
                         "problem": f"The expressions' time budget is a whole number of seconds, 1 to "
                                    f"{expressions.MAX_BUDGET_S}."})
    if "party_collection" in fact_map and not (isinstance(fact_map["party_collection"], str)
                                               and fact_map["party_collection"]):
        problems.append({"fact": "party_collection", "problem": "Name the collection that holds a case's people."})
    _, cycle = chain_order(fact_map, catalog, derived)
    if cycle:
        problems.append({"fact": cycle[0], "problem": "Derived facts read each other in a cycle: " + " → ".join(cycle)})
    return problems


def _check_expr(node):
    from anvil.rlgym.zen_grading import fact_expr

    if not isinstance(node, dict) or not node:
        return ["An expression tree is needed (expr)."]
    try:
        return fact_expr.check(node)
    except (TypeError, ValueError, AttributeError) as error:
        return [f"The expression tree cannot be read: {error}"]


def party_shape(fact_map):
    """The map's party block ({collection, key, links, where?}), or None."""
    shape = fact_map.get("party")
    if not (isinstance(shape, dict) and isinstance(shape.get("collection"), str) and shape["collection"]
            and isinstance(shape.get("key"), str) and shape["key"]):
        return None
    links = shape.get("links") or {}
    if not (isinstance(links, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in links.items())):
        return None
    where = shape.get("where", {})
    if not isinstance(where, dict) or not all(isinstance(key, str) for key in where):
        return None
    return {"collection": shape["collection"], "key": shape["key"], "links": links, "where": where}


def party_rows(records, shape, party_collection=None):
    """Select parties consistently for fact evaluation and answer identities."""
    collection = shape["collection"] if shape else party_collection
    rows = (records.get(collection) or []) if collection else []
    where = shape["where"] if shape else None
    return [
        row for row in ([rows] if isinstance(rows, dict) else rows)
        if isinstance(row, dict) and _matches(row, where)
    ]


def party_view(records, shape, row):
    """The records as one party sees them: the party collection narrowed to its row, each linked collection to the
    rows that hold that party's key."""
    view = dict(records)
    view[shape["collection"]] = [dict(row)]
    for collection, field in shape["links"].items():
        rows = records.get(collection) or []
        rows = [rows] if isinstance(rows, dict) else rows
        view[collection] = [r for r in rows if isinstance(r, dict) and r.get(field) == row.get(shape["key"])]
    return view


def by_party(fact_map, catalog, records, *, errors=None, prepare_script=None, case_labels=None):
    """Studio's form ("party": true entries and a party block): (case facts, [(party facts, party records)]), or None
    when the map has no such entries. Other entries are read once for the case. A party entry is read for each party
    on its own rows, with the case's facts beside them; the first party's values also stand for the case, as Studio
    reads a fact asked of no party. With no party rows (a legal-entity application) an entry marked
    customer_when_no_party is read once for the customer."""
    shape = party_shape(fact_map)
    if shape is None or not any(isinstance(e, dict) and e.get("party") for e in (fact_map.get("facts") or {}).values()):
        return None
    case = case_facts(fact_map, catalog, records, errors=errors, entries=lambda e: not e.get("party"),
                      prepare_script=prepare_script, case_labels=case_labels)
    rows = party_rows(records, shape)
    if not rows:
        customer = case_facts(fact_map, catalog, {**records, shape["collection"]: []}, errors=errors,
                              entries=lambda e: e.get("party") and e.get("customer_when_no_party"),
                              prepare_script=prepare_script, case_labels=case_labels)
        return {**customer, **case}, []
    parties = []
    for row in rows:
        view = party_view(records, shape, row)
        own = case_facts(fact_map, catalog, view, errors=errors, entries=lambda e: e.get("party"),
                         prepare_script=prepare_script, case_labels=case_labels)
        parties.append(({**case, **own}, view))  # a party's facts with the case's, so derived facts see both
    return dict(parties[0][0]), parties


def rule_status_entries(fact_map):
    return {f: e for f, e in (fact_map.get("facts") or {}).items()
            if isinstance(e, dict) and e.get("from") == "rule_statuses"}


def rule_status_value(entry, statuses):
    """The fact over the case-rule evaluations: true when any has a wanted status; unknown (None) when
    none has and a rule the fact map cannot feed yet might."""
    found = set(statuses.values())
    if found & set(entry["status"]):
        return True
    return None if "unmapped" in found else False


def unmapped(fact_map, needed, derived=None):
    """Needed facts with no source: neither in the map nor defined by the library itself."""
    mapped = set((fact_map.get("facts") or {})) | set(derived or {})
    return [f for f in needed if f not in mapped]


def gap_reason(fact_map, fact):
    """The saved reason for an explicitly unsourced fact."""
    listed = fact_map.get("not_mapped")
    entry = listed.get(fact) if isinstance(listed, dict) else None
    reason = entry.get("reason") if isinstance(entry, dict) else None
    return (reason.strip() or None) if isinstance(reason, str) else None


def _typed(value, item, *, truthy=False):
    if value is None or item is None:
        return value
    if item.get("cardinality") == "many":
        return value if isinstance(value, list) else [value]
    if isinstance(value, list):
        value = value[0] if value else None
    if item.get("type") == "boolean" and not isinstance(value, bool) and value is not None:
        # An expression tree's value is read exactly as Studio's generator reads it back (any value is true or
        # false), so both products see the same fact; other sources keep the strict yes/no reading.
        return bool(value) if truthy else parse_boolean(value)
    return value


TRUE_WORDS = {"true", "yes", "y", "1"}
FALSE_WORDS = {"false", "no", "n", "0"}


def parse_boolean(value):
    """Strict yes/no: true/false (any case), yes/no, y/n, 1/0. Anything else is unknown (None), never a guess."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        word = value.strip().lower()
        if word in TRUE_WORDS:
            return True
        if word in FALSE_WORDS:
            return False
    return None


def _expression_fact(entry, records, setup, item, errors=None, fact=None):
    from anvil.rlgym.zen_grading import fact_expr

    try:
        return _typed(fact_expr.evaluate(entry["expr"], records, setup), item, truthy=True)
    except (fact_expr.ExprError, KeyError, TypeError, ValueError, ZeroDivisionError) as error:
        if errors is not None:
            errors.append({"fact": fact, "error": f"The expression could not be read: {error}"})
        return None


def _fact_setup(fact_map):
    setup = fact_map.get("setup") or {}
    return {"calendar": fact_map["calendar"], **setup} if "calendar" in fact_map else setup


def case_facts(fact_map, catalog, records, *, party=None, errors=None, entries=None, prepare_script=None,
               case_labels=None):
    """case_data facts for one case (or one party of it: `party` narrows the party collection). `entries` keeps only
    the map entries it accepts."""
    out = {}
    if party is not None:
        records = {**records, **party}
    for fact, entry in (fact_map.get("facts") or {}).items():
        item = catalog.get(fact)
        if item is None or item["availability"] != "case_data" or (entries is not None and not entries(entry)):
            continue
        source = _case_source(entry)
        if source == "expr":
            out[fact] = _expression_fact(entry, records, _fact_setup(fact_map), item, errors, fact)
        elif source == "zen_script":
            from anvil.rlgym.zen_grading import fact_expr, script_facts

            if "from" in entry:
                raise FactMapError("Use compute.from = zen_script for a ZEN script.")
            if prepare_script is None:
                prepare_script = script_facts.script_compiler()
            evaluate = prepare_script(fact, entry)
            try:
                out[fact] = _typed(evaluate(records, _fact_setup(fact_map)), item)
            except (fact_expr.ExprError, KeyError, TypeError, ValueError, ZeroDivisionError) as error:
                if errors is not None:
                    errors.append({"fact": fact, "error": f"The ZEN script could not produce a value: {error}"})
        elif source == "setup":
            out[fact] = entry["value"]
        elif source == "dataset_label":
            label_key = _dig(entry, ("compute", "key"))
            if not isinstance(label_key, str):
                label_key = fact
            out[fact] = _typed(_dig(case_labels, (label_key, "value")), item)
        elif source == "field":
            found = values(records, entry["path"], entry.get("where"))
            if item.get("cardinality") == "many":
                # An empty list held in the record is a value (none); a field with no value is absence.
                out[fact] = found if (found or _holds_list(records, entry["path"], entry.get("where"))) else None
            else:
                out[fact] = _typed(_pick(found, entry.get("pick")), item)
        elif source == "path":
            try:
                out[fact] = _typed(path_aggregate(records, entry), item)
            except PathBudgetError as error:
                raise GymError("CONTENT_BLOCKED", f"{fact}: {error}") from error
            except FactMapError as error:
                out[fact] = None
                if errors is not None:
                    errors.append({"fact": fact, "error": str(error)})
        elif source == "derivation":
            out[fact] = _typed(METHODS[entry["method"]](records, entry.get("inputs") or [],
                                                        entry.get("parameters") or {}), item)
    return {k: v for k, v in out.items() if v is not None}


# --- episode evidence ----------------------------------------------------------------------------------

def _action_taken(trace, params):
    operation = params.get("operation")
    options = operation.split(",") if isinstance(operation, str) else operation
    where = params.get("where") or {}
    for action in trace.get("actions") or []:
        if action.get("operation_id") in options and _matches(action.get("arguments") or {}, where) \
                and action.get("applied", True) is not False:
            return True
    return False


def _action_count(trace, params):
    operation = params.get("operation")
    options = operation.split(",") if isinstance(operation, str) else operation
    return sum(1 for a in trace.get("actions") or [] if a.get("operation_id") in options)


def _operations(params):
    operations = params.get("operation") or []
    return operations.split(",") if isinstance(operations, str) else operations


def _applied_actions(trace):
    return (a for a in trace.get("actions") or [] if a.get("applied", True) is not False)


def _instant(value, zone):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None and zone:
            stamp = stamp.replace(tzinfo=ZoneInfo(zone))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp
    except (ValueError, ZoneInfoNotFoundError):
        return None


def _time_before_action(trace, params):
    """Simulated hours before the first applied call matching operation and where."""
    operations, where = _operations(params), params.get("where") or {}
    clock = trace.get("assignment_clock") or {}
    zone = clock.get("time_zone")
    now = _instant(clock.get("now"), zone)
    elapsed = timedelta()
    for action in _applied_actions(trace):
        operation = action.get("operation_id")
        arguments = action.get("arguments") or {}
        output = action.get("output") or {}
        if isinstance(output, dict) and output.get("status") == "denied":
            continue
        if operation in operations and _matches(arguments, where):
            return elapsed.total_seconds() / 3600
        if operation != "clock.wait":
            continue
        actual = _instant(output.get("now"), zone) if isinstance(output, dict) else None
        if "until" in arguments:
            until = actual or _instant(arguments["until"], zone)
            if now is None or until is None or (until.tzinfo is None) != (now.tzinfo is None):
                return None
            waited = until - now
        else:
            hours = arguments.get("hours")
            minutes = arguments.get("minutes")
            if type(hours) is int:
                waited = timedelta(hours=hours)
            elif type(minutes) is int:
                waited = timedelta(minutes=minutes)
            else:
                return None
        elapsed += waited
        now = actual if actual is not None else (now + waited if now is not None else None)
    return None


def _argument_span(trace, params):
    operations = _operations(params)
    as_of = _date(params.get("as_of") or (trace.get("assignment_clock") or {}).get("now"))
    unit = params.get("unit", "days")
    if unit not in ("days", "months"):
        return None
    best = None
    for action in _applied_actions(trace):
        if action.get("operation_id") not in operations:
            continue
        arguments = action.get("arguments") or {}
        start_value = arguments.get(params.get("from_arg", "from"))
        if start_value in (None, ""):
            return math.inf
        end_value = arguments.get(params.get("to_arg", "to"))
        start = _date(start_value)
        end = as_of if end_value in (None, "") else _date(end_value)
        if start is None or end is None:
            continue
        span = (end - start).days if unit == "days" else (end.year - start.year) * 12 + end.month - start.month
        best = span if best is None else max(best, span)
    return best


def _arguments_within(trace, params):
    operations, allowed = _operations(params), set(params.get("allowed") or [])
    return all(set(a.get("arguments") or {}) <= allowed
               for a in _applied_actions(trace) if a.get("operation_id") in operations)


def recorded_facts_disagree(steps, case_facts):
    """True if any recorded fact disagrees with a known case value."""
    return any(case_facts.get(key) is not None and case_facts[key] != value
               for record in (steps or {}).values()
               if isinstance(record, dict) and isinstance(record.get("facts"), dict)
               for key, value in record["facts"].items())


def invented_facts(steps, case_facts, catalog, *, parties, party_facts):
    """Compare the agent's recorded facts with the catalog-typed case values."""
    from anvil.rlgym.zen_grading.trace_grade import same_value

    def matches(key, given, expected):
        if given is None or expected is None:
            return given is None and expected is None
        item = catalog.get(key) or {}
        if item.get("type") == "boolean":
            given = _typed(given, item)
        ignore_case = item.get("type") in ("enum", "code", "string", "text") and not item.get("case_sensitive")

        def equal(left, right):
            if ignore_case and isinstance(left, str) and isinstance(right, str):
                return left.strip().casefold() == right.strip().casefold()
            return same_value(left, right, item)

        if item.get("cardinality") != "many":
            return equal(expected, given)
        expected = _typed(expected, item)
        unmatched = list(_typed(given, item))
        for value in expected:
            index = next((i for i, candidate in enumerate(unmatched) if equal(value, candidate)), None)
            if index is None:
                return False
            unmatched.pop(index)
        return not unmatched

    def disagrees(record):
        if not isinstance(record, dict) or not isinstance(record.get("facts"), dict):
            return False
        party = record.get("party")
        party_id = party.get("id") if isinstance(party, dict) else record.get("party_id", party)
        if party_id is None and len(parties) == 1:
            party_id = next(iter(parties))
        own = parties.get(str(party_id), {})
        for key, value in record["facts"].items():
            if (catalog.get(key) or {}).get("availability") == "episode_evidence":
                continue
            view = own if key in own or key in party_facts else case_facts
            if key in view and not matches(key, value, view[key]):
                return True
        return False

    for step in (steps or {}).values():
        if not isinstance(step, dict):
            continue
        parties_recorded = step.get("parties")
        if disagrees(step) or (isinstance(parties_recorded, list) and any(map(disagrees, parties_recorded))):
            return True
    return False


TRACE_METHODS = {
    "action_taken": _action_taken,
    "action_count": _action_count,
    "time_before_action": _time_before_action,
    "argument_span": _argument_span,
    "arguments_within": _arguments_within,
    "recorded_facts_disagree": lambda trace, params: recorded_facts_disagree(trace["steps"], trace["case_facts"]),
}


def _episode_evidence_trace(trace):
    """Use the full episode activity when the grader's action view contains only case writes."""
    if "episode_activity" not in trace:
        return trace
    evidence = dict(trace)
    evidence["actions"] = evidence.pop("episode_activity")
    return evidence


def episode_facts(fact_map, catalog, records_by_step, trace, *, env_rows=None, case_facts=None):
    """episode_evidence facts from the agent's step records ({step: record}) and trace.

    A boolean the agent did not record is false (it did not record or do it); any other fact it did not
    record has no value, so a rule that needs it is not met.
    """
    out = {}
    merged = {}
    trace_context = {**_episode_evidence_trace(trace or {}), "steps": records_by_step or {},
                     "case_facts": case_facts or {}}
    setup = _fact_setup(fact_map)
    for record in (records_by_step or {}).values():
        if isinstance(record, dict):
            if isinstance(record.get("facts"), dict):
                merged.update(record["facts"])
            merged.update({k: v for k, v in record.items() if k not in ("facts", "rules", "asked_for")})
    for fact, entry in (fact_map.get("facts") or {}).items():
        item = catalog.get(fact)
        if item is None or item["availability"] != "episode_evidence":
            continue
        source = entry.get("from")
        if source == "expression":
            continue  # worked out after these, in dependency order (resolve)
        if source == "setup":
            value = entry["value"]
        elif source == "expr":
            value = _expression_fact(entry, env_rows or {}, setup, item)
        elif source == "step_record":
            record = (records_by_step or {}).get(str(entry["step"])) if entry.get("step") is not None else None
            value = _dig(record if record is not None else merged, entry["path"].split("."))
            if value is None and record is not None:
                value = _dig(record.get("facts") or {}, entry["path"].split("."))
        else:
            value = TRACE_METHODS[entry["method"]](trace_context, entry.get("parameters") or {})
            if value == math.inf and entry["method"] == "argument_span":
                # JSON has no infinity. This exact integer exceeds every possible date span.
                value = (1 << 53) - 1
        if value is None and item.get("type") == "boolean":
            value = False
        out[fact] = _typed(value, item)
    return {k: v for k, v in out.items() if v is not None}


# --- chained derived facts ---------------------------------------------------------------------------------

def derived_nodes(fact_map, catalog, derived=None, *, value_rules=None):
    """{fact: (kind, spec, depends_on)} for facts worked out from other facts: expression entries and the library's own
    derived facts (unless the map gives them another source)."""
    from anvil.rlgym.zen_grading import expressions
    from anvil.rlgym.zen_grading import predicate as P

    nodes = {}
    entries = fact_map.get("facts") or {}
    for fact, entry in entries.items():
        if entry.get("from") == "expression":
            nodes[fact] = ("expression", entry["expression"], expressions.references(entry.get("expression")))
        if entry.get("from") == "rule_result":
            key = entry.get("rule")
            rule = (value_rules or {}).get(key) if isinstance(key, str) else None
            if rule is not None:
                nodes[fact] = ("rule_result", rule, rule.inputs)
    for fact, item in (derived or {}).items():
        if fact not in entries:
            nodes[fact] = ("library", item["definition"], P.facts_of(item["definition"]))
    return nodes


def chain_order(fact_map, catalog, derived=None, *, value_rules=None):
    """Layers of derived facts in dependency order, or (None, cycle)."""
    nodes = derived_nodes(fact_map, catalog, derived, value_rules=value_rules)
    done, layers, left = set(), [], dict(nodes)
    while left:
        ready = [f for f, (_, _, deps) in left.items() if all(d not in left or d == f for d in deps)
                 and f not in deps]
        if not ready:
            # find a cycle to name
            start = next(iter(left))
            path, seen = [start], {start}
            while True:
                nxt = next(d for d in left[path[-1]][2] if d in left)
                if nxt in seen:
                    return None, path[path.index(nxt):] + [nxt]
                path.append(nxt)
                seen.add(nxt)
        layers.append(sorted(ready))
        for f in ready:
            done.add(f)
            left.pop(f)
    return layers, None


def resolve(fact_map, catalog, items, *, derived=None, evaluate=None, value_rules=None, run_zen=None):
    """Work out the derived facts of every item in place. items: [{"facts": {...}, "context": {...}}] where context is
    what the expressions see besides `facts` and `calendar` (records, or trace and steps)."""
    from anvil.rlgym.zen_grading import expressions
    from anvil.rlgym.zen_grading import predicate as P
    from anvil.rlgym.zen_grading import value_rules as value_tables

    layers, cycle = chain_order(fact_map, catalog, derived, value_rules=value_rules)
    if cycle:
        raise FactMapError("Derived facts read each other in a cycle: " + " → ".join(cycle))
    nodes = derived_nodes(fact_map, catalog, derived, value_rules=value_rules)
    calendar = expressions.calendar_context(fact_map.get("calendar"))
    many = frozenset(f for f, c in catalog.items() if c.get("cardinality") == "many")
    errors = []
    for item in items:
        item.pop("expression_errors", None)
    for layer in layers:
        exprs = {f: nodes[f][1] for f in layer if nodes[f][0] == "expression"}
        for f in layer:
            if nodes[f][0] == "rule_result" and any(
                "parent" not in item and f not in item.get("rule_results", {}) for item in items
            ):
                value_tables.evaluate(nodes[f][1], items, run_zen, catalog, many)
            if nodes[f][0] == "library":
                for item in items:
                    value = P.evaluate(nodes[f][1], item["facts"], many)
                    if value is not None:
                        item["facts"][f] = value
        if exprs:
            if evaluate is None:
                raise FactMapError("Expression facts need the offline ZEN engine.")
            jobs = []
            for item in items:
                context = {**item.get("context", {}), "facts": item["facts"], "calendar": calendar}
                if isinstance(context.get("trace"), dict):
                    context["trace"] = _episode_evidence_trace(context["trace"])
                jobs.append({"expressions": exprs, "context": context})
            for item, reply in zip(items, evaluate(jobs)):
                for f, value in (reply.get("values") or {}).items():
                    value = _typed(value, catalog.get(f))
                    if isinstance(value, float) and catalog.get(f, {}).get("type") == "number" and value.is_integer():
                        value = int(value)
                    if value is not None:
                        item["facts"][f] = value
                for f, message in (reply.get("errors") or {}).items():
                    item["facts"].pop(f, None)
                    error = {"fact": f, "error": message}
                    item.setdefault("expression_errors", []).append(error)
                    errors.append(error)
    return errors


# --- aggregates along a relation of any depth ----------------------------------------------------------------

COMBINE = ("sum", "product", "min", "max", "count")
THEN = ("sum", "product", "min", "max", "count", "count_targets")


def check_path(entry):
    problems = []
    if not isinstance(entry.get("relation"), str):
        problems.append("Name the relation: the collection whose rows are the edges.")
    edge = entry.get("edge") or {}
    if not (isinstance(edge.get("from"), str) and isinstance(edge.get("to"), str)):
        problems.append("Name the edge fields: edge.from and edge.to.")
    if entry.get("combine") not in COMBINE:
        problems.append(f"combine must be one of {', '.join(COMBINE)}.")
    if entry.get("then") not in THEN:
        problems.append(f"then must be one of {', '.join(THEN)}.")
    if entry.get("combine") != "count" and not isinstance(edge.get("value"), str):
        problems.append("Name the edge's value field (edge.value) to combine.")
    if entry.get("per_target") not in (None,) + COMBINE:
        problems.append(f"per_target must be one of {', '.join(COMBINE)}.")
    depth = entry.get("max_depth")
    if type(depth) is not int or not 1 <= depth <= 50:
        problems.append("max_depth is a whole number from 1 to 50.")
    cap = entry.get("max_paths", PATH_CAP)
    if type(cap) is not int or not 1 <= cap <= PATH_CAP_LIMIT:
        problems.append(f"max_paths is a whole number from 1 to {PATH_CAP_LIMIT}.")
    budget = entry.get("time_budget_ms", PATH_BUDGET_MS)
    if type(budget) is not int or not 1 <= budget <= PATH_BUDGET_LIMIT_MS:
        problems.append(f"time_budget_ms is a whole number from 1 to {PATH_BUDGET_LIMIT_MS}.")
    start = entry.get("source") or {}
    if not (isinstance(start.get("path"), str) or "value" in start):
        problems.append("Name the start node: source.path (a field) or source.value.")
    return problems


def _fold(values, how, scale=None):
    if how == "count":
        return len(values)
    if not values:
        return None
    if how == "sum":
        return sum(values)
    if how == "min":
        return min(values)
    if how == "max":
        return max(values)
    result = 1.0
    for v in values:
        result *= (v / scale) if scale else v
    return result * scale if scale else result


PATH_CAP, PATH_CAP_LIMIT = 10_000, 100_000           # paths (and edge steps) a path fact may follow
PATH_BUDGET_MS, PATH_BUDGET_LIMIT_MS = 1_000, 10_000  # time a path fact may take for one case


def path_aggregate(records, entry):
    """Follow `relation` edges (edge.from -> edge.to) from the start node, to any depth up to max_depth.

    A path ends at a target node: one listed by `target` {collection, key, where}; with `target: "any"`, every node
    reached (the walk goes on past it); without a target, a node with no outgoing edge. Along a path the edge values (edge.value) are combined with `combine` (product with `scale` 100
    treats values as percentages); across paths the results are combined with `then` (count_targets: distinct
    targets reached). `per_target` (sum, max, ...) first folds the paths to each target, then `then` folds the
    targets. Counting distinct targets (count_targets) walks with a visited set, so a cycle never refuses it. Folding
    values along paths (sum, product, ...) refuses the fact, naming the cycle, only when the cycle lies on a path
    that reaches a target; a cycle off every such path is skipped. The walk stops at the fact map's `max_paths` (paths and edge steps, default 10,000) and
    `time_budget_ms` (default 1,000). Exceeding the time budget aborts the check.
    """
    import time

    cap = entry.get("max_paths", PATH_CAP)
    deadline = time.monotonic() + entry.get("time_budget_ms", PATH_BUDGET_MS) / 1000
    edge, scale = entry["edge"], entry.get("scale")
    rows = records.get(entry["relation"]) or []
    out_edges = {}
    for row in rows:
        out_edges.setdefault(row.get(edge["from"]), []).append(row)
    start = entry["source"]
    if "value" in start:
        origin = start["value"]
    else:
        found = values(records, start["path"], start.get("where"))
        origin = found[0] if found else None
    if origin is None:
        return None
    target = entry.get("target")
    targets = None
    every = target == "any"  # every node reached ends a path (fan-in, fan-out within N hops)
    if target and not every:
        targets = set(values(records, f"{target['collection']}.{target['key']}", target.get("where")))
    paths = []  # (target node, [edge values])
    cycles = []
    steps = [0]

    def check_time():
        if time.monotonic() >= deadline:
            raise PathBudgetError(
                f"Following the relation took longer than {entry.get('time_budget_ms', PATH_BUDGET_MS)}"
                " ms (time_budget_ms)."
            )

    def walk(node, trail, nodes):
        steps[0] += 1
        if len(paths) > cap or steps[0] > cap:
            raise FactMapError(f"The relation has more than {cap} paths from the start (max_paths); the fact is "
                               "unknown.")
        check_time()
        nexts = out_edges.get(node, [])
        is_target = every or ((node in targets) if targets is not None else not nexts)
        if trail and is_target:
            paths.append((node, trail))
            if targets is not None:
                return
        if len(trail) >= entry["max_depth"]:
            return
        for row in nexts:
            nxt = row.get(edge["to"])
            if nxt in nodes:
                cycles.append(nodes[nodes.index(nxt):] + [nxt])
                continue
            value = row.get(edge.get("value")) if edge.get("value") else 1
            if entry["combine"] != "count" and not isinstance(value, (int, float)):
                continue
            walk(nxt, trail + [value], nodes + [nxt])

    if entry["then"] == "count_targets":
        # Distinct nodes reached: a visited set, so a cycle cannot repeat a node and needs no refusal (fan-in, fan-out).
        seen, frontier = {origin}, [(origin, 0)]
        reached = set()
        while frontier:
            check_time()
            node, depth = frontier.pop(0)  # breadth first: each node at its fewest hops
            steps[0] += 1
            if steps[0] > cap:
                raise FactMapError(f"The relation has more than {cap} nodes from the start (max_paths); the fact is "
                                   "unknown.")
            if depth >= entry["max_depth"]:
                continue
            for row in out_edges.get(node, []):
                nxt = row.get(edge["to"])
                is_target = every or ((nxt in targets) if targets is not None else not out_edges.get(nxt))
                if is_target:
                    reached.add(nxt)
                if nxt not in seen and not (is_target and targets is not None):  # a path ends at a listed target
                    seen.add(nxt)
                    frontier.append((nxt, depth + 1))
        reached.discard(origin)
        check_time()
        return len(reached)
    walk(origin, [], [origin])
    if cycles:
        # Refuse only a cycle from which a target can be reached: it would put endless paths into the fact.
        ends = {n for n in {r.get(edge["to"]) for r in rows} | set(out_edges)
                if every or ((n in targets) if targets is not None else not out_edges.get(n))}
        reaches, frontier = set(ends), list(ends)
        into = {}
        for row in rows:
            into.setdefault(row.get(edge["to"]), []).append(row.get(edge["from"]))
        while frontier:
            check_time()
            for prev in into.get(frontier.pop(), []):
                if prev not in reaches:
                    reaches.add(prev)
                    frontier.append(prev)
        for cycle in cycles:
            if any(n in reaches for n in cycle):
                raise FactMapError("The relation has a cycle: " + " → ".join(str(n) for n in cycle))
    per_path = [(node, _fold(trail, entry["combine"], scale)) for node, trail in paths]
    per_path = [(node, v) for node, v in per_path if v is not None]
    if entry.get("per_target"):
        grouped = {}
        for node, v in per_path:
            grouped.setdefault(node, []).append(v)
        folded = [_fold(vs, entry["per_target"]) for vs in grouped.values()]
        result = _fold([v for v in folded if v is not None], entry["then"])
    else:
        result = _fold([v for _, v in per_path], entry["then"])
    check_time()
    return result
