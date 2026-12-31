"""Solvability, row coverage and the constant-answer check: everything worked out from the rule tables.

- Solvability: each case's expected outcome from the rules, or the facts it lacks, named.
- Row coverage: for every row of every table, how many cases of each case kind reach it. A row no case
  reaches is a line of the data request (principle 11: new data is asked for from the suite).
- Constant answer: a dummy agent that gives the same decision on every case. If its decision is right on more of the
  suite's cases than the limit allows (50%, the owner's number), the suite is blocked: the data is too uniform.
"""

from anvil.rlgym.zen_grading import grader
from anvil.rlgym.zen_grading import predicate as P

DEFAULT_CONSTANT_LIMIT = 0.5


def solvability(plan, exp, unmapped_needed):
    """Per case: its outcome and the facts it lacks; plus the facts no case can supply (unmapped)."""
    outcome_key = next(str(s["key"]) for s in plan["steps"] if s.get("outcome"))
    lines, outcomes = [], {}
    for case_id, item in exp.items():
        missing = set(item.get("missing_rule_inputs", ()))
        missing.update(f for v in item["rules"].values() if v["status"] == "missing_information"
                       for f in v["facts"])
        finding = item["steps"][outcome_key]["finding"]
        outcomes[finding] = outcomes.get(finding, 0) + 1
        lines.append({"case_id": case_id, "case_kind": item["case_kind"], "outcome": finding,
                      "missing_facts": sorted(missing), "scorable": not unmapped_needed,
                      "fact_errors": item.get("fact_errors") or []})
    return {"cases": lines, "outcomes": outcomes, "unmapped": unmapped_needed,
            "scorable": sum(1 for line in lines if line["scorable"])}


def coverage(compiled_rows, exp, case_kinds):
    """compiled_rows: {rule key: [(literals, status), ...]}. Returns one line per row."""
    out = []
    for key, rows in compiled_rows.items():
        for n, (literals, status) in enumerate(rows, start=1):
            counts = {kind: 0 for kind in case_kinds}
            for item in exp.values():
                rule = item["rules"].get(key)
                if rule and n in rule["rows_hit"]:
                    counts[item["case_kind"]] = counts.get(item["case_kind"], 0) + 1
            out.append({"rule": key, "row": n, "status": status,
                        "when": [P.label(a) for a in literals] or ["otherwise"],
                        "cases": counts, "total": sum(counts.values())})
    return out


def deciding_rule_coverage(keys, expected):
    """Count case outcomes for each deciding rule. An inapplicable case supplies neither side."""
    counts = {key: {"rule": key, "passing": 0, "failing_or_missing": 0} for key in keys}
    for item in expected.values():
        for key, result in item["rules"].items():
            if key in counts:
                if result["status"] == "satisfied":
                    counts[key]["passing"] += 1
                elif result["status"] in {"not_satisfied", "missing_information"}:
                    counts[key]["failing_or_missing"] += 1
    return list(counts.values())


def data_request_lines(lines):
    """Rows no case reaches, as plain data-request lines."""
    return [{"rule": line["rule"], "row": line["row"], "status": line["status"],
             "need": "A case where " + " and ".join(line["when"]) + f" (expected: {line['status']})."}
            for line in lines if line["total"] == 0]


def outcome_values(plan):
    step = next(s for s in plan["steps"] if s.get("outcome"))
    finding = step.get("finding") or {}
    values = [r["value"] for r in finding.get("rules", [])] + [finding.get("otherwise")]
    return list(dict.fromkeys(v for v in values if v))


def constant_records(plan, answer):
    """A dummy agent's records: the same decision on every case, the default finding elsewhere,
    no rule statuses, nothing asked for."""
    records = {}
    for step in plan["steps"]:
        finding = answer if step.get("outcome") else (step.get("finding") or {}).get("otherwise")
        records[str(step["key"])] = {"finding": finding, "rules": {}, "asked_for": []}
    return records


def constant_answer(plan, rules, exp, limit=DEFAULT_CONSTANT_LIMIT):
    """The owner's check (19-20 Dec): a dummy that always gives the same decision must not get the decision right on
    more than `limit` of the suite's cases. Only the decision is compared with each case's right decision (from the
    rules). Cases the dummy passes in full (its whole graded record) and its mean score are kept as information."""
    n = len(exp)
    results = []
    for answer in outcome_values(plan):
        passed = right = 0
        score = 0.0
        for item in exp.values():
            # The dummy writes no reasoning, so a judged part cannot be met: 0, never waiting for a judge.
            rolled = grader.grade_case(plan, rules, item, constant_records(plan, answer),
                                       case_kind=item["case_kind"], judge=lambda step, record, points: 0)
            passed += bool(rolled["outcome"]["passed"])
            right += bool(rolled["outcome"]["solved"])
            score += rolled["score"]
        results.append({"answer": answer, "decision_right": right, "share": right / n if n else 0,
                        "passed": passed, "mean_score": score / n if n else 0, "cases": n})
    worst = max(results, key=lambda r: r["decision_right"], default=None)
    blocked = bool(worst and n and worst["decision_right"] / n > limit)
    return {"limit": limit, "answers": results, "blocked": blocked,
            "reason": (f'{worst["decision_right"]} of {n} cases share one decision (\'{worst["answer"]}\'); '
                       f'add other outcomes through a data request.') if blocked else None}
