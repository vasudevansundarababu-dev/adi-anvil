"""Derived facts as data: ZEN expressions over a case's records, its other facts and the project's calendar.

A fact map entry {"from": "expression", "expression": "<ZEN expression>"} computes a fact in the RL Gym's pinned
offline ZEN image (no network, no model). ZEN's expression language has sums, averages, ratios, filters with
comparisons, variables (for per-person or per-day groups) and date arithmetic, so a new derived fact is data in the
project's fact map, not code. The expression sees:

  records   the case's bank records {collection: [rows]}                 (case facts)
  trace     the agent's run: actions, outputs                              (run facts)
  steps     the agent's step records {step: record}                        (run facts)
  facts     the facts already worked out for this case (chained facts read others here)
  calendar  the project's business-day calendar from Setup: time_zone, holidays, business_days (dates as epoch
            seconds, so `len(filter(calendar.business_days, # > date(a) and # <= date(b)))` counts business days)

Each expression is evaluated on its own: one that fails (a missing field, a division by zero) leaves its fact with no
value, which the rules then treat as unknown. Nothing here is written for one use case.
"""

import json
import re
import subprocess
from datetime import date, datetime, timedelta, timezone

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins import runner

RUNNER = """
import json
import sys
import zen

jobs = json.load(sys.stdin)
out = []
for job in jobs:
    values = {}
    errors = {}
    for key, expression in job["expressions"].items():
        try:
            values[key] = zen.evaluate_expression(expression, job["context"])
        except Exception as error:
            errors[key] = str(error)[:300]
    out.append({"values": values, "errors": errors})
json.dump(out, sys.stdout)
"""
FACT_REF = re.compile(r"\bfacts\.([a-z][a-z0-9_]{0,63})\b")


def references(expression):
    """The facts an expression reads (facts.<id>)."""
    return sorted(set(FACT_REF.findall(expression or "")))


def zen_expressions(invoke=None, batch=200):
    """evaluate(jobs) -> [{values, errors}] in the pinned ZEN image; jobs: [{expressions: {key: expr}, context}]."""
    from anvil.rlgym.catalog import rule_studio_zen

    manifest = rule_studio_zen.engine()

    def evaluate(jobs):
        out = []
        for start in range(0, len(jobs), batch):
            part = jobs[start:start + batch]
            command = runner.docker_args({**manifest, "entrypoint": ["python", "-c", RUNNER]})
            try:
                code, stdout, _ = (invoke or runner._docker)(command, json.dumps(part, default=str).encode(), 60)
                reply = json.loads(stdout) if code == 0 else None
            except (OSError, ValueError, subprocess.TimeoutExpired):
                reply = None
            if not isinstance(reply, list) or len(reply) != len(part):
                raise GymError("CONTENT_BLOCKED", "The offline ZEN container could not work out the derived facts.")
            out += reply
        return out

    return evaluate


# --- the business-day calendar (Setup values, not code) ------------------------------------------------------

def calendar_context(calendar):
    """{time_zone, holidays, weekend, business_days[epoch seconds]} from the fact map's calendar (Setup values)."""
    if not calendar:
        return {}
    weekend = set(calendar.get("weekend") or [6, 7])
    holidays = set(calendar.get("holidays") or [])
    start = date.fromisoformat(calendar.get("from", "2024-01-01"))
    end = date.fromisoformat(calendar.get("to", "2028-12-31"))
    days, day = [], start
    while day <= end:
        if day.isoweekday() not in weekend and day.isoformat() not in holidays:
            days.append(int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()))
        day += timedelta(days=1)
    return {"time_zone": calendar.get("time_zone"), "holidays": sorted(holidays), "weekend": sorted(weekend),
            "business_days": days}


def check_calendar(calendar):
    problems = []
    if calendar is None:
        return problems
    if not isinstance(calendar, dict):
        return ["The calendar must be an object."]
    for key in ("from", "to"):
        if key in calendar:
            try:
                date.fromisoformat(calendar[key])
            except (TypeError, ValueError):
                problems.append(f"Calendar {key} is not a date.")
    for item in calendar.get("holidays") or []:
        try:
            date.fromisoformat(item)
        except (TypeError, ValueError):
            problems.append(f"Holiday {item!r} is not a date.")
    if not set(calendar.get("weekend") or [6, 7]) <= set(range(1, 8)):
        problems.append("Weekend days are numbers 1 (Monday) to 7 (Sunday).")
    return problems
