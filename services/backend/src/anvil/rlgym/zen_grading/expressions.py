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
import time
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
DEFAULT_BUDGET_S, MAX_BUDGET_S = 600, 3600  # a checks run's overall time for expressions (fact map: expression_budget_s)
FACT_REF = re.compile(r"""\bfacts(?:\.([A-Za-z_][A-Za-z0-9_]{0,63})\b|\[\s*["']([^"'\]]{1,64})["']\s*\])""")


def references(expression):
    """The facts an expression reads: facts.<id> or facts["<id>"] (ids in any case)."""
    return sorted({a or b for a, b in FACT_REF.findall(expression or "")})


def zen_expressions(invoke=None, batch=200):
    """evaluate(jobs) -> [{values, errors}] in the pinned ZEN image; jobs: [{expressions: {key: expr}, context}]."""
    from anvil.rlgym.catalog import rule_studio_zen

    manifest = rule_studio_zen.engine()

    command = runner.docker_args({**manifest, "entrypoint": ["python", "-c", RUNNER]})

    def once(part, timeout):
        try:
            code, stdout, _ = (invoke or runner._docker)(command, json.dumps(part, default=str).encode(), timeout)
            reply = json.loads(stdout) if code == 0 else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            reply = None
        return reply if isinstance(reply, list) and len(reply) == len(part) else None

    clock = {"deadline": None, "budget": None}

    def over():
        return clock["deadline"] is not None and time.monotonic() > clock["deadline"]

    def out_of_time(job):
        why = f"Over the checks run's time budget for expressions ({clock['budget']} s); not worked out."
        return {"values": {}, "errors": {key: why for key in job["expressions"]}}

    def alone(job):
        """A job the batch could not finish: each expression on its own, so only the failing fact is unknown."""
        if over():
            return out_of_time(job)
        reply = once([job], 20)
        if reply is not None:
            return reply[0]
        values, errors = {}, {}
        for key, expression in job["expressions"].items():
            if over():
                errors[key] = f"Over the checks run's time budget for expressions ({clock['budget']} s); not worked out."
                continue
            got = once([{"expressions": {key: expression}, "context": job["context"]}], 20)
            if got is None:
                errors[key] = "The ZEN container did not finish this expression (timed out or failed)."
            else:
                values.update(got[0]["values"])
                errors.update(got[0]["errors"])
        return {"values": values, "errors": errors}

    def evaluate(jobs):
        out = []
        for start in range(0, len(jobs), batch):
            part = jobs[start:start + batch]
            if over():
                out += [out_of_time(job) for job in part]
                continue
            reply = once(part, 60)
            out += reply if reply is not None else [alone(job) for job in part]
        if jobs and all(not r["values"] and r["errors"] and all("did not finish" in e for e in r["errors"].values())
                        for r in out):
            raise GymError("CONTENT_BLOCKED", "The offline ZEN container could not work out the derived facts.")
        return out

    def start(budget_s=DEFAULT_BUDGET_S):
        """Begin one checks run's overall time budget for expressions (seconds, from the fact map)."""
        clock["budget"] = budget_s
        clock["deadline"] = time.monotonic() + budget_s

    evaluate.start = start
    return evaluate


# --- the business-day calendar (Setup values, not code) ------------------------------------------------------

def calendar_context(calendar):
    """{time_zone, holidays, weekend, business_days[epoch seconds]} from the fact map's calendar (Setup values)."""
    if not calendar:
        return {}
    weekend = set(calendar.get("weekend") or [6, 7])
    holidays = set(calendar.get("holidays") or [])
    start = date.fromisoformat(calendar.get("from", "2024-01-01"))
    end = min(date.fromisoformat(calendar.get("to", "2028-12-31")), start + timedelta(days=366 * CALENDAR_YEARS))
    days, day = [], start
    while day <= end:
        if day.isoweekday() not in weekend and day.isoformat() not in holidays:
            days.append(int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()))
        day += timedelta(days=1)
    return {"time_zone": calendar.get("time_zone"), "holidays": sorted(holidays), "weekend": sorted(weekend),
            "business_days": days}


CALENDAR_YEARS = 20  # the business-day calendar covers at most this many years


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
    try:
        span = date.fromisoformat(calendar.get("to", "2028-12-31")) - date.fromisoformat(calendar.get("from",
                                                                                                    "2024-01-01"))
        if span.days < 0 or span.days > 366 * CALENDAR_YEARS:
            problems.append(f"The calendar runs from 'from' to 'to', at most {CALENDAR_YEARS} years.")
    except (TypeError, ValueError):
        pass
    if not set(calendar.get("weekend") or [6, 7]) <= set(range(1, 8)):
        problems.append("Weekend days are numbers 1 (Monday) to 7 (Sunday).")
    return problems
