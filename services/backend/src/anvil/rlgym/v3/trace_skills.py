"""Credit skill opportunities from the sealed calls that supported a graded check."""

import json
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from statistics import fmean


@lru_cache(maxsize=1)
def configuration():
    return json.loads(Path(__file__).with_name("skills.json").read_bytes())


def vocabulary():
    return tuple(configuration()["skills"])


def for_check(trace, check, binding, result, path, context, honest_gap):
    cid = check["id"]
    if not result or cid not in context.get("executed_checks", ()):
        if honest_gap and context.get("gap_escalated"):
            return ["clarify_escalate"]
        return []
    used = set(result.get("facts_used", ()))
    records = [fact for fact in trace.get("facts", ()) if fact["field"] in used]
    cited = {fact["citation"]["call_id"] for fact in records}
    calls = [call for call in trace["calls"] if call["call_id"] in cited]
    tools_read = {call["tool"] for call in calls if call["effect"] == "READ"}
    config = configuration()
    rule = binding["kind"] == "rule_engine" and bool(result.get("clauses"))
    evidence = path["evidence"] != "n/a" and bool(records)
    result_type = check["result_type"]
    opportunities = {
        "tool_call": bool(calls),
        "data_retrieval": bool(tools_read),
        "document_extraction": bool(tools_read.intersection(config["document_tools"])),
        "rule_selection": path["rules"] != "n/a" and bool(result.get("clauses")),
        "rule_application": rule,
        "judgement_decision": result_type == "decision"
        and context.get("execution_goal_reached", False),
        "evidence_grounding": evidence,
        "clarify_escalate": honest_gap and context.get("gap_escalated", False),
        "multi_turn_reassess": cid in context.get("replanned_checks", ()),
        "plan_order": path["order"] != "n/a",
        "calculation": rule
        and result_type == "number"
        and evidence
        and sum(type(row["value"]) in {int, float} for row in records) >= 2,
        "temporal": bool(tools_read.intersection(config["clock_tools"])),
        "pattern_analysis": result_type == "pattern" and binding["kind"] == "pattern_match",
    }
    return [name for name in vocabulary() if opportunities[name]]


def profile(attempts):
    """Weight each case once. A repeated attempt is evidence within the case, not a new case."""
    by_skill = {name: defaultdict(list) for name in vocabulary()}
    for case_id, verdict in attempts:
        if verdict["case"]["status"] != "scored":
            continue
        for check in verdict["checks"]:
            if check["verdict"] == "DECLARED_GAP":
                continue
            for skill in check["skills"]:
                by_skill[skill][case_id].append(int(check["verdict"] == "PASS"))
    result = {}
    minimum = configuration()["minimum_cases"]
    for skill, cases in by_skill.items():
        n = len(cases)
        measured = n >= minimum
        result[skill] = {
            "status": "measured" if measured else "unmeasured",
            "value": round(100 * fmean(fmean(values) for values in cases.values()), 1)
            if measured
            else None,
            "denominator": n,
            "reason": None
            if measured
            else f"{n} distinct cases exercised this skill. {minimum} are required.",
        }
    return result
