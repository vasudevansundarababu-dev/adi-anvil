"""Studio's fact expressions (adi.fact-expr.v1), read the same way in the RL Gym.

Vendored from Studio (adi-BenchmarkUtil, simulator application_cases/expr.py at 614066f0), so a fact map entry
``{"from": "expr", "expr": <node>}`` gives the RL Gym's grader the value Studio's generator read back when it made
the case: one fact map file serves both. Only the imports differ from Studio's copy;
``tests/unit/test_fact_map_studio_form.py`` pins its behaviour. Keep it in step with Studio's file.

Fact expressions: how a case fact is computed from a case's records, as data (adi.fact-expr.v1).

A fact map entry ``{"from": "expr", "expr": <node>}`` computes the fact by evaluating the node over the case's
records ``{collection: [row, ...]}``. Nodes are JSON objects with exactly one operator key (plus its options):

Values
    {"const": v}                       a literal
    {"setup": "name"}                  a value the project's Setup supplies (a list, a threshold), from ``setup``
    {"field": "a.b"}                   a field of the current row (inside a row test or row value)
    {"rows": "collection", "where": {field: value | [values]}, "test": node?}
                                       the rows that match; ``test`` is evaluated with each row as the current row
    {"values": "collection.field[.sub]", "where": {...}, "test": node?}
                                       the non-null values at the path in those rows (a list value is flattened)
Aggregates over a list
    {"count": node} {"exists": node} {"sum": node} {"max": node} {"min": node} {"first": node} {"last": node}
    {"distinct": node} (number of distinct values) {"len": node} (length of a value)
    {"sum_of": rows-node, "value": node}       the sum of ``value`` per row
    {"any": rows-node, "test": node} {"all": rows-node, "test": node} {"count_if": rows-node, "test": node}
    {"max_group_sum": rows-node, "by": [node, ...], "value": node}
                                       group the rows by ``by`` and return the largest group total of ``value``
Logic and comparison (three-valued: an unknown input gives unknown, except where the answer is already decided)
    {"and": [..]} {"or": [..]} {"not": node} {"if": [cond, then, else]}
    {"eq"|"ne"|"gt"|"gte"|"lt"|"lte": [a, b]} {"in": [a, list]} {"not_in": [a, list]}
    {"overlaps": [list, list]} (any shared value) {"contains": [text, part]}
Arithmetic and dates
    {"add"|"sub"|"mul"|"div": [a, b]} {"days_between": [a, b]} {"hours_between": [a, b]}
    {"business_days_between": [a, b]} uses Setup's calendar (or a third expression supplying a calendar).
    {"months_between": [a, b]} {"years_between": [a, b]} {"date": node} (the date part)
    {"coalesce": [..]} {"lookup": node, "map": {...}, "otherwise": v}
    {"after": [text, sep]} (the text after the last ``sep``; the text itself without one: "US-CA" -> "CA")
Names (the environment's name-variant dictionary, name_match.py)
    {"name_relation": [a, b]}          how two names relate: same, accent, middle_initial, suffix, double_surname,
                                       swapped, nickname, maiden_married, other
    {"name_score": [a, b]}             0-100, the screening score of the closest variant pair

Nothing here knows a fact, a rule or a use case; a project's map says what each fact is.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from anvil.rlgym.zen_grading.facts import _date as as_date
from anvil.rlgym.zen_grading.facts import _dig as dig

UNKNOWN = None


class ExprError(ValueError):
    pass


def _as_dt(value: Any) -> datetime | None:  # noqa: ANN401
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str) and len(value) >= 10:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return None
    return None


def _matches(row: Mapping[str, Any], where: Mapping[str, Any] | None) -> bool:
    for key, wanted in (where or {}).items():
        value = dig(row, key.split("."))
        options = wanted if isinstance(wanted, list) else [wanted]
        if isinstance(value, list):
            if not any(v in options for v in value):
                return False
        elif value not in options:
            return False
    return True


def _num(v: Any) -> float | None:  # noqa: ANN401
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return None


class Evaluator:
    def __init__(self, records: Mapping[str, Any], setup: Mapping[str, Any] | None = None,
                 names: Any = None) -> None:  # noqa: ANN401
        self.records, self.setup = records, dict(setup or {})
        self._names = names

    @property
    def names(self) -> Any:  # noqa: ANN401
        if self._names is None:
            from anvil.rlgym.zen_grading import name_match as names

            self._names = names
        return self._names

    def rows(self, node: Mapping[str, Any], row: Mapping[str, Any] | None) -> list[dict[str, Any]]:
        if "rows" in node:
            collection = node["rows"]
            rows = self.records.get(collection) or []
            rows = [rows] if isinstance(rows, Mapping) else rows
            out = [r for r in rows if isinstance(r, Mapping) and _matches(r, node.get("where"))]
            if node.get("test") is not None:
                out = [r for r in out if self.eval(node["test"], r) is True]
            return out
        value = self.eval(node, row)
        return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []

    def list_of(self, node: Any, row: Mapping[str, Any] | None) -> list[Any] | None:  # noqa: ANN401
        value = self.eval(node, row)
        if value is None:
            return None
        return value if isinstance(value, list) else [value]

    def eval(self, node: Any, row: Mapping[str, Any] | None = None) -> Any:  # noqa: ANN401, C901, PLR0911, PLR0912
        if not isinstance(node, Mapping):
            return node
        if len(node) == 0:
            raise ExprError("an empty expression")
        op = next(k for k in node if k in OPS)
        return OPS[op](self, node, row)


def _const(ev, n, row):
    return n["const"]


def _setup(ev, n, row):
    return ev.setup.get(n["setup"])


def _field(ev, n, row):
    return dig(row, str(n["field"]).split(".")) if row is not None else None


def _rows(ev, n, row):
    return ev.rows(n, row)


def _values(ev, n, row):
    collection, *rest = str(n["values"]).split(".")
    out = []
    for r in ev.rows({"rows": collection, "where": n.get("where"), "test": n.get("test")}, row):
        v = dig(r, rest) if rest else r
        if isinstance(v, list):
            out.extend(x for x in v if x is not None)
        elif v is not None:
            out.append(v)
    return out


def _agg(fn: Callable[[list[Any]], Any], key: str):
    def run(ev, n, row):
        items = ev.list_of(n[key], row)
        if items is None:
            return None
        return fn(items)
    return run


def _sum(items):
    nums = [_num(x) for x in items]
    return round(sum(x for x in nums if x is not None), 6)  # the same total whatever order the rows come in


def _maxv(items):
    present = [x for x in items if x is not None]
    if not present:
        return None
    nums = [_num(x) for x in present]
    return max(nums) if all(x is not None for x in nums) else max(present)


def _minv(items):
    present = [x for x in items if x is not None]
    if not present:
        return None
    nums = [_num(x) for x in present]
    return min(nums) if all(x is not None for x in nums) else min(present)


def _sum_of(ev, n, row):
    total = 0.0
    for r in ev.rows(n["sum_of"], row):
        v = _num(ev.eval(n["value"], r))
        if v is not None:
            total += v
    return round(total, 6)


def _any(ev, n, row):
    results = [ev.eval(n["test"], r) for r in ev.rows(n["any"], row)]
    if any(x is True for x in results):
        return True
    return None if any(x is None for x in results) else False


def _all(ev, n, row):
    results = [ev.eval(n["test"], r) for r in ev.rows(n["all"], row)]
    if any(x is False for x in results):
        return False
    return None if any(x is None for x in results) else True


def _count_if(ev, n, row):
    return sum(1 for r in ev.rows(n["count_if"], row) if ev.eval(n["test"], r) is True)


def _max_group_sum(ev, n, row):
    groups: dict[tuple, float] = {}
    for r in ev.rows(n["max_group_sum"], row):
        key = tuple(str(ev.eval(b, r)) for b in n.get("by") or [])
        v = _num(ev.eval(n["value"], r)) or 0.0
        groups[key] = groups.get(key, 0.0) + v
    return round(max(groups.values()), 6) if groups else 0.0


def _and(ev, n, row):
    results = [ev.eval(x, row) for x in n["and"]]
    if any(x is False for x in results):
        return False
    return None if any(x is None for x in results) else True


def _or(ev, n, row):
    results = [ev.eval(x, row) for x in n["or"]]
    if any(x is True for x in results):
        return True
    return None if any(x is None for x in results) else False


def _not(ev, n, row):
    v = ev.eval(n["not"], row)
    return None if v is None else not v


def _if(ev, n, row):
    cond, then, other = n["if"]
    c = ev.eval(cond, row)
    if c is None:
        return None
    return ev.eval(then if c else other, row)


def _cmp(name: str):
    def run(ev, n, row):
        a, b = (ev.eval(x, row) for x in n[name])
        if a is None or b is None:
            return None
        if name == "eq":
            return a == b if not (_num(a) is not None and _num(b) is not None) else _num(a) == _num(b)
        if name == "ne":
            return a != b if not (_num(a) is not None and _num(b) is not None) else _num(a) != _num(b)
        x, y = (_num(a), _num(b)) if _num(a) is not None and _num(b) is not None else (str(a), str(b))
        return {"gt": x > y, "gte": x >= y, "lt": x < y, "lte": x <= y}[name]
    return run


def _in(negate: bool):
    def run(ev, n, row):
        a = ev.eval(n["not_in" if negate else "in"][0], row)
        options = ev.list_of(n["not_in" if negate else "in"][1], row)
        if a is None or options is None:
            return None
        hit = any(x in options for x in a) if isinstance(a, list) else a in options
        return not hit if negate else hit
    return run


def _overlaps(ev, n, row):
    a, b = (ev.list_of(x, row) for x in n["overlaps"])
    if a is None or b is None:
        return None
    return bool(set(map(str, a)) & set(map(str, b)))


def _contains(ev, n, row):
    a, b = (ev.eval(x, row) for x in n["contains"])
    if a is None or b is None:
        return None
    return str(b).lower() in str(a).lower()


def _arith(name: str):
    def run(ev, n, row):
        a, b = (_num(ev.eval(x, row)) for x in n[name])
        if a is None or b is None or (name == "div" and b == 0):
            return None
        return {"add": lambda: a + b, "sub": lambda: a - b, "mul": lambda: a * b, "div": lambda: a / b}[name]()
    return run


def _span(unit: str):
    def run(ev, n, row):
        a, b = (_as_dt(ev.eval(x, row)) for x in n[unit])
        if a is None or b is None:
            return None
        if unit == "days_between":
            return (b.date() - a.date()).days
        if unit == "hours_between":
            return (b - a).total_seconds() / 3600
        months = (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)
        return months if unit == "months_between" else months // 12
    return run


def _calendar_date(value, zone):
    if zone and isinstance(value, (str, datetime)):
        try:
            stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
            if stamp.tzinfo is not None:
                return stamp.astimezone(zone).date()
        except ValueError:
            return None
    return as_date(value)


def _business_days_between(ev, n, row):
    args = n["business_days_between"]
    calendar = ev.eval(args[2], row) if len(args) == 3 else ev.setup.get("calendar")
    if not isinstance(calendar, Mapping):
        return None
    try:
        zone_name = calendar.get("time_zone")
        zone = ZoneInfo(zone_name) if zone_name else None
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return None
    start, end = (_calendar_date(ev.eval(x, row), zone) for x in args[:2])
    if start is None or end is None:
        return None
    first, last = sorted((start, end))
    lower, upper = (as_date(calendar.get(key)) for key in ("from", "to"))
    if (lower and first < lower) or (upper and last > upper):
        return None
    weekend = set(calendar.get("weekend", (6, 7)))
    holidays = {as_date(day) for day in calendar.get("holidays") or []}
    weeks, remainder = divmod((last - first).days, 7)
    count = weeks * (7 - len(weekend))
    count += sum((first + timedelta(days=i)).isoweekday() not in weekend for i in range(1, remainder + 1))
    count -= sum(first < day <= last and day.isoweekday() not in weekend for day in holidays if day is not None)
    return count if start <= end else -count


def _date(ev, n, row):
    v = as_date(ev.eval(n["date"], row))
    return str(v) if v else None


def _coalesce(ev, n, row):
    for x in n["coalesce"]:
        v = ev.eval(x, row)
        if v is not None and v != []:
            return v
    return None


def _lookup(ev, n, row):
    v = ev.eval(n["lookup"], row)
    if v is None:
        return None
    return (n.get("map") or {}).get(str(v), n.get("otherwise", v))


def _after(ev, n, row):
    text, sep = (ev.eval(x, row) for x in n["after"])
    if text is None:
        return None
    return str(text).rsplit(str(sep), 1)[-1]


def _name_relation(ev, n, row):
    a, b = (ev.eval(x, row) for x in n["name_relation"])
    if not a or not b:
        return None
    return ev.names.relation(str(a), str(b), former=ev.eval(n["former"], row) if n.get("former") else None)


def _name_score(ev, n, row):
    a, b = (ev.eval(x, row) for x in n["name_score"])
    if not a or not b:
        return None
    return ev.names.score(str(a), str(b))[0]


OPS: dict[str, Callable[..., Any]] = {
    "const": _const, "setup": _setup, "field": _field, "rows": _rows, "values": _values,
    "count": _agg(len, "count"), "exists": _agg(lambda xs: bool(xs), "exists"), "sum": _agg(_sum, "sum"),
    "max": _agg(_maxv, "max"), "min": _agg(_minv, "min"),
    "first": _agg(lambda xs: xs[0] if xs else None, "first"), "last": _agg(lambda xs: xs[-1] if xs else None, "last"),
    "distinct": _agg(lambda xs: len({str(x) for x in xs}), "distinct"),
    "len": _agg(len, "len"),
    "sum_of": _sum_of, "any": _any, "all": _all, "count_if": _count_if, "max_group_sum": _max_group_sum,
    "and": _and, "or": _or, "not": _not, "if": _if,
    **{k: _cmp(k) for k in ("eq", "ne", "gt", "gte", "lt", "lte")},
    "in": _in(False), "not_in": _in(True), "overlaps": _overlaps, "contains": _contains,
    **{k: _arith(k) for k in ("add", "sub", "mul", "div")},
    **{k: _span(k) for k in ("days_between", "hours_between", "months_between", "years_between")},
    "business_days_between": _business_days_between,
    "date": _date, "coalesce": _coalesce, "lookup": _lookup, "after": _after,
    "name_relation": _name_relation, "name_score": _name_score,
}


def evaluate(node: Any, records: Mapping[str, Any], setup: Mapping[str, Any] | None = None) -> Any:  # noqa: ANN401
    return Evaluator(records, setup).eval(node)


def check(node: Any, path: str = "") -> list[str]:  # noqa: ANN401
    """Problems in an expression: unknown operators, wrong arity."""
    out: list[str] = []
    if isinstance(node, list):
        for i, x in enumerate(node):
            out += check(x, f"{path}[{i}]")
        return out
    if not isinstance(node, Mapping):
        return out
    ops = [k for k in node if k in OPS]
    if len(ops) != 1:
        return [f"{path or '/'}: one operator expected, found {ops or list(node)}"]
    op = ops[0]
    arg = node[op]
    if op == "business_days_between" and (not isinstance(arg, list) or len(arg) not in (2, 3)):
        out.append(f"{path}/{op}: takes two dates and an optional calendar")
    if op in ("eq", "ne", "gt", "gte", "lt", "lte", "add", "sub", "mul", "div", "days_between", "hours_between",
              "months_between", "years_between", "in", "not_in", "overlaps", "contains", "name_relation", "after",
              "name_score") and (not isinstance(arg, list) or len(arg) != 2):
        out.append(f"{path}/{op}: takes two arguments")
    for key, value in node.items():
        if key in ("where", "map"):
            continue
        if isinstance(value, (Mapping, list)):
            out += check(value, f"{path}/{key}")
    return out


def reads(node: Any) -> set[str]:  # noqa: ANN401
    """The collections an expression reads."""
    out: set[str] = set()
    if isinstance(node, list):
        for x in node:
            out |= reads(x)
    elif isinstance(node, Mapping):
        if isinstance(node.get("rows"), str):
            out.add(node["rows"])
        if isinstance(node.get("values"), str):
            out.add(node["values"].split(".")[0])
        for k, v in node.items():
            if k not in ("where", "map"):
                out |= reads(v)
    return out


__all__: Sequence[str] = ("Evaluator", "ExprError", "check", "evaluate", "reads")


# --- three more operators (packs and fact map stream, 20 Dec) -------------------------------------------------
#   {"map_values": list-node, "map": {...}}          each value through the map (unmapped values kept)
#   {"starts_with": [text, prefix or list of prefixes]}
#   {"distance_miles": [lat1, lon1, lat2, lon2]}     great-circle distance in miles, one decimal


def _map_values(ev, n, row):
    items = ev.list_of(n["map_values"], row)
    if items is None:
        return None
    table = n.get("map") or {}
    return [table.get(str(x), x) for x in items]


def _starts_with(ev, n, row):
    text, prefixes = ev.eval(n["starts_with"][0], row), ev.list_of(n["starts_with"][1], row)
    if text is None or prefixes is None:
        return None
    return any(str(text).startswith(str(p)) for p in prefixes)


def _distance_miles(ev, n, row):
    import math

    nums = [_num(ev.eval(x, row)) for x in n["distance_miles"]]
    if len(nums) != 4 or any(x is None for x in nums):
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, nums)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return round(3958.8 * 2 * math.asin(math.sqrt(h)), 1)


OPS.update({"map_values": _map_values, "starts_with": _starts_with, "distance_miles": _distance_miles})


# --- two more (catalog fix, owner 20 Dec 2026: "fix the catalog", "keep kyc@4") --------------------------------
#   {"first_match": [[cond, result], ...], "otherwise": node}
#                                    the result of the first condition that holds, else ``otherwise`` (an unknown
#                                    condition gives unknown, as a later one might be the one that holds)
#   {"amount": node}                 a USD amount as a number: a number, "4,200", or a band the bank recorded
#                                    ("1,000-5,000" reads as its top, 5000; "under 1,000" as 1000; an open band
#                                    "over 10,000" or "10,000+" as its floor, 10000; "none" as 0). Reading a band
#                                    by its top keeps a rule that a volume over a threshold must be reviewed from
#                                    missing a case whose band reaches it.


def _first_match(ev, n, row):
    for cond, result in n["first_match"]:
        truth = ev.eval(cond, row)
        if truth is None:
            return None
        if truth:
            return ev.eval(result, row)
    return ev.eval(n["otherwise"], row) if "otherwise" in n else None


def amount_of(v: Any) -> float | None:  # noqa: ANN401
    """A USD amount or band as a number (see ``amount``); None when it isn't one."""
    import re

    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    text = str(v).strip().lower().replace("$", "").replace("usd", "").strip()
    if text in ("none", "no", "zero", "0"):
        return 0
    numbers = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]
    if not numbers:
        return None
    if len(numbers) >= 2:
        return max(numbers)
    return numbers[0]


def _amount(ev, n, row):
    value = ev.eval(n["amount"], row)
    if isinstance(value, list):
        value = value[0] if value else None
    return amount_of(value)


OPS.update({"first_match": _first_match, "amount": _amount})
