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

A null result leaves a fact unknown. An expression error leaves that fact unknown and records the error.
"""

import json
import re
import subprocess
import time
from datetime import date, datetime, timedelta, timezone

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins import offline_session, runner

RUNNER = """
import json
import sys
import zen

for line in sys.stdin.buffer:
    job = json.loads(line)
    values = {}
    errors = {}
    for key, expression in job["expressions"].items():
        try:
            values[key] = zen.evaluate_expression(expression, job["context"])
        except Exception as error:
            errors[key] = str(error)[:300]
    print(json.dumps({"values": values, "errors": errors}, allow_nan=False))
"""
DEFAULT_BUDGET_S, MAX_BUDGET_S = 600, 3600  # a checks run's overall time for expressions (fact map: expression_budget_s)
MAX_BATCH_BYTES = 32 * 1024 * 1024
CALL_TIMEOUT_S = 60
FACT_REF = re.compile(r"""\bfacts(?:\.([A-Za-z_][A-Za-z0-9_]{0,63})\b|\[\s*["']([^"'\]]{1,64})["']\s*\])""")


def references(expression):
    """The facts an expression reads: facts.<id> or facts["<id>"] (ids in any case)."""
    return sorted({a or b for a, b in FACT_REF.findall(expression or "")})


def _batches(jobs, batch):
    """Bound each payload and send one complete context per line."""
    lines, size = [], 0
    for job in jobs:
        line = json.dumps(job, default=str, separators=(",", ":")).encode() + b"\n"
        if lines and (len(lines) == batch or size + len(line) > MAX_BATCH_BYTES):
            yield b"".join(lines), len(lines)
            lines, size = [], 0
        lines.append(line)
        size += len(line)
    if lines:
        yield b"".join(lines), len(lines)


def zen_expressions(invoke=None, batch=200, *, manifest=None):
    """evaluate(jobs) -> [{values, errors}] in the pinned ZEN image; jobs: [{expressions: {key: expr}, context}]."""
    from anvil.rlgym.catalog import rule_studio_zen

    manifest = manifest if manifest is not None else rule_studio_zen.engine()
    manifest = {**manifest, "entrypoint": ["python", "-c", RUNNER]}
    budget = remaining = None

    def available(deadline):
        if deadline is None:
            return CALL_TIMEOUT_S
        left = deadline - time.monotonic()
        if left <= 0:
            raise GymError("CONTENT_BLOCKED", f"ZEN exceeded the expression time budget ({budget} s).")
        return min(left, CALL_TIMEOUT_S)

    def run_batch(payload, count, deadline):
        timeout = available(deadline)
        try:
            if invoke is None:
                code, stdout, _ = offline_session.run(manifest, payload, timeout, timeout_grace=0)
            else:
                code, stdout, _ = invoke(runner.docker_args(manifest), payload, timeout)
        except subprocess.TimeoutExpired as error:
            available(deadline)
            raise GymError("CONTENT_BLOCKED", "The offline ZEN expression batch timed out.") from error
        except OSError as error:
            raise GymError("CONTENT_BLOCKED", "Could not start the offline ZEN expression evaluator.") from error
        if code != 0:
            raise GymError("CONTENT_BLOCKED", f"The offline ZEN expression evaluator exited with code {code}.")
        try:
            reply = [json.loads(line) for line in stdout.splitlines()]
        except ValueError as error:
            raise GymError("CONTENT_BLOCKED", "The offline ZEN expression evaluator returned invalid JSON.") from error
        available(deadline)
        if len(reply) != count:
            raise GymError("CONTENT_BLOCKED", "The offline ZEN expression evaluator returned incomplete results.")
        return reply

    def evaluate(jobs):
        nonlocal remaining
        deadline = time.monotonic() + remaining if remaining is not None else None
        results = []
        try:
            for payload, count in _batches(jobs, batch):
                for reply in run_batch(payload, count, deadline):
                    expected = jobs[len(results)]["expressions"].keys()
                    if not isinstance(reply, dict) or not isinstance(reply.get("values"), dict) \
                            or not isinstance(reply.get("errors"), dict):
                        raise GymError("CONTENT_BLOCKED", "The offline ZEN expression evaluator returned an invalid result.")
                    values, errors = reply["values"], reply["errors"]
                    if values.keys() & errors.keys() or any(not isinstance(reason, str) for reason in errors.values()):
                        raise GymError("CONTENT_BLOCKED", "The offline ZEN expression evaluator returned an invalid result.")
                    if (values.keys() | errors.keys()) != expected:
                        raise GymError("CONTENT_BLOCKED", "The offline ZEN expression evaluator returned unexpected fact keys.")
                    results.append(reply)
            available(deadline)
            return results
        finally:
            if deadline is not None:
                remaining = deadline - time.monotonic()

    def start(budget_s=DEFAULT_BUDGET_S):
        """Set the cumulative budget for expression work in this checks run."""
        nonlocal budget, remaining
        budget = remaining = budget_s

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
