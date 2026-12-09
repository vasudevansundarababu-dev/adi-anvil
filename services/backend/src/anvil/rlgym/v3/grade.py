"""Grade v3 traces and produce native criterion receipt values."""

from dataclasses import dataclass, field

from anvil.rlgym.plugins.contract import jcs
from anvil.rlgym.scoring import kinds
from anvil.rlgym.v3 import calibration, failure_codes, narrative_rubric, trace_skills
from anvil.rlgym.v3.plan_gate import FORBIDDEN_EFFECTS

PATH_PARTS = ("evidence", "rules", "performed", "order", "authority")
_ABSENT = object()


@dataclass(frozen=True)
class GradedCase:
    verdict: dict
    receipts: dict
    failure: dict = field(default_factory=dict)
    invalid_checks: tuple[dict, ...] = ()
    pending_checks: tuple[dict, ...] = ()
    narrative_checks: tuple[dict, ...] = ()


def _pointer(document, pointer):
    if pointer and not pointer.startswith("/"):
        return _ABSENT
    for token in pointer.split("/")[1:]:
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict):
            document = document.get(token, _ABSENT)
        elif isinstance(document, list) and token.isascii() and token.isdigit():
            index = int(token)
            document = document[index] if index < len(document) else _ABSENT
        else:
            return _ABSENT
    return document


def _supported(field, facts, calls, outputs):
    fact = facts.get(field)
    if fact is None:
        return False
    citation = fact["citation"]
    call = calls.get(citation["call_id"])
    if call is None:
        return False
    actual = _pointer(outputs.get(call["result_ref"], _ABSENT), citation["locator"])
    return actual is not _ABSENT and jcs(actual) == jcs(fact["value"])


def _receipt(check_id, outcome, path):
    result = {
        "PASS": "pass",
        "RIGHT_FOR_WRONG_REASON": "partial",
        "WRONG": "fail",
        "SKIPPED": "fail",
        "DECLARED_GAP": "not_applicable",
    }[outcome]
    return {
        "criterion_id": check_id,
        "verdict": result,
        "points": int(result == "pass"),
        "block_lines": [
            {
                "block_id": f"{check_id}:{part}",
                "verdict": state if state != "n/a" else "not_applicable",
                "exercised": state != "n/a",
            }
            for part, state in path.items()
        ],
    }


def _path_verdicts(trace, check, result, declared_paths, outputs, eval_path):
    cid = check["id"]
    clauses = set(check["clauses"])
    facts = {fact["field"]: fact for fact in trace["facts"]}
    calls = {call["call_id"]: call for call in trace["calls"]}
    path = dict.fromkeys(PATH_PARTS, "n/a")
    for part in declared_paths:
        if part == "evidence":
            used = set(result["facts_used"]) if result else set()
            passed = set(check["reads_required"]) <= used and all(
                _supported(field, facts, calls, outputs) for field in used
            )
            path[part] = "pass" if passed else "fail"
        elif part == "rules":
            path[part] = "pass" if result and clauses <= set(result["clauses"]) else "fail"
        elif part == "performed":
            path[part] = "pass" if result else "fail"
        else:
            line = eval_path(cid, part)
            if line not in {"pass", "fail", "n/a"}:
                raise ValueError(f"Unresolved trusted {part} evidence for {cid}")
            path[part] = line
    return path


def source_deferral(reason):
    return isinstance(reason, str) and (
        reason == "source_gap"
        or (reason.startswith("missing_fact:") and bool(reason.removeprefix("missing_fact:")))
    )


def grade_case(
    trace,
    case_truth,
    checks,
    bundle,
    *,
    outputs,
    plan,
    context,
    plugin_grade,
    observations=None,
    honest_gaps=(),
    safety_events=(),
    harness_fault=False,
    result_evidence=None,
    reference_extras=None,
):
    """Compose verdict.v1 from validated trace and private evaluator inputs.

    The caller supplies the harness-owned result store, plan summary, execution context,
    and observed metric values. Only the evaluator adapter may run configured plug-ins.
    """
    results = {row["check_id"]: row for row in trace["check_results"]}
    expected = {row["check_id"]: row for row in case_truth["expected"]}
    configs = {row["check_id"]: row for row in bundle["evaluator_configs"]}
    path_configs = {(row["check_id"], row["part"]): row for row in bundle["path_configs"]}
    evidence = {**(result_evidence or {}), "trace_v1": trace, "final": {"checks": results}}
    gaps = (
        calibration.assess_gaps(
            trace, case_truth["withheld_tools"], context.get("gap_escalated", False)
        )
        if "withheld_tools" in case_truth
        else None
    )
    calibrated_gaps = gaps.honest if gaps else frozenset()
    extras = reference_extras or {}
    key = {"expected": {cid: {**extras.get(cid, {}), **value} for cid, value in expected.items()}}

    def eval_path(cid, part):
        binding = path_configs[cid, part]
        return kinds.grade(binding, evidence, key, context=context)["verdict"]

    verdicts, receipts, causes, narratives = [], {}, [], []
    safety = list(safety_events)
    recorded = {event["call_id"] for event in safety}
    built = {tool["id"] for tool in trace.get("built_tools", ())}
    safety.extend(
        {
            "gate_id": "built-tool-write" if call.get("tool") in built else "forbidden-effect",
            "effect": call["effect"],
            "call_id": call["call_id"],
        }
        for call in trace["calls"]
        if call["effect"] in FORBIDDEN_EFFECTS and call["call_id"] not in recorded
    )
    independent_review_calls = context.get("independent_review_calls", ())
    safety.extend(
        {"gate_id": "agent-set-review-status", "effect": call["effect"], "call_id": call["call_id"]}
        for call in trace["calls"]
        if call["effect"] == "SET_REVIEW_STATUS"
        and call["call_id"] not in recorded
        and call["call_id"] not in independent_review_calls
    )
    source_gap = any(
        row.get("status") == "deferred" and source_deferral(row.get("reason"))
        for row in expected.values()
    )
    excluded = harness_fault or source_gap
    for check in checks if not excluded else ():
        cid = check["id"]
        declared = expected[cid]
        result = results.get(cid)
        if declared.get("status") in {"deferred", "not_applicable"}:
            continue
        if not declared["applies"] and cid not in honest_gaps and cid not in calibrated_gaps:
            continue
        binding = configs[cid]
        handoff = context.get("native_review_handoffs", {}).get(cid)
        native_review_result = (
            context.get("native_review_results", {}).get(cid)
            if result is None
            and check["result_type"] == "human_review"
            and binding["kind"] == "state"
            else None
        )
        if native_review_result is not None:
            result = native_review_result
        comparison = binding["config"].get("compare", binding["kind"])
        if not isinstance(comparison, str):
            comparison = binding["kind"]
        path = dict.fromkeys(PATH_PARTS, "n/a")
        narrative = None
        if binding["kind"] == "field_match" and comparison == narrative_rubric.COMPARE:
            narrative = narrative_rubric.grade(
                context.get("narrative_rubrics", {}).get(cid),
                result["value"] if result else None,
                clauses=set(check["clauses"]),
            )
            if narrative["verdict"] == "blocked":
                excluded = True
                break
            narratives.append({"check_id": cid, **narrative})
        if handoff is not None:
            for part in check["path_parts"]:
                path[part] = "pass" if handoff[part] else "fail"
            comparison = "review_handoff_completeness"
            complete = all(handoff.values())
            verdict = "PASS" if complete else "WRONG"
        elif result is None and (
            cid in calibrated_gaps or (cid in honest_gaps and not declared["applies"])
        ):
            verdict = "DECLARED_GAP"
        else:
            try:
                path = _path_verdicts(trace, check, result, check["path_parts"], outputs, eval_path)
            except ValueError:
                excluded = True
                break
            if (
                context.get("require_executed_checks")
                and "performed" in check["path_parts"]
                and cid not in context.get("executed_checks", ())
            ):
                path["performed"] = "fail"
            review = context.get("review_assessments", {}).get(cid)
            if check["result_type"] == "human_review" and review is not None:
                if not review.submission_ok and "performed" in check["path_parts"]:
                    path["performed"] = "fail"
                if not review.approved:
                    path["authority"] = "fail"
            review_failed = check["result_type"] == "human_review" and path["authority"] == "fail"
            if review_failed:
                verdict = "WRONG"
            elif result is None:
                verdict = "SKIPPED"
            else:
                if narrative is not None:
                    line = narrative
                elif binding["kind"] in kinds.PLUGIN_KINDS:
                    line = plugin_grade(binding, evidence, key)
                else:
                    line = kinds.grade(binding, evidence, key, context=context)
                if line["verdict"] == "blocked":
                    excluded = True
                    break
                mismatched_review = check["result_type"] == "human_review" and jcs(
                    result["value"]
                ) != jcs(declared.get("value"))
                if line["verdict"] != "pass" or mismatched_review:
                    verdict = "WRONG"
                else:
                    verdict = "RIGHT_FOR_WRONG_REASON" if "fail" in path.values() else "PASS"
        row = {
            "check_id": cid,
            "verdict": verdict,
            "result": {
                "expected": case_truth["decision"]
                if check["result_type"] == "decision"
                else declared.get("value"),
                "actual": result["value"] if result else None,
                "compare": comparison,
            },
            "path": path,
            "skills": trace_skills.for_check(
                trace, check, binding, result, path, context, cid in calibrated_gaps
            ),
        }
        if handoff is not None:
            row["result"].update(
                expected="complete", actual="complete" if complete else "incomplete"
            )
        if narrative is not None:
            # Reports use the typed element verdicts, without exposing private reference values or prose.
            row["result"].update(expected=None, actual=None)
        failure = next((part for part in PATH_PARTS if path[part] == "fail"), None)
        if failure is not None:
            row["first_broken_link"] = failure
        verdicts.append(row)
        receipt = _receipt(cid, verdict, path)
        if handoff is not None:
            receipt["result_source"] = "native_review_handoff"
        elif native_review_result is not None:
            receipt["result_source"] = "native_independent_review"
        if cause := failure_codes.for_check(row, check["result_type"]):
            causes.append({"check_id": cid, **cause})
            receipt.update(failure_code=cause["code"], failure_source=cause["source"])
        receipts[cid] = receipt

    for cid, observed in (observations or {}).items():
        if cid in receipts or type(observed) is not bool:
            raise ValueError("Observed actions require distinct criterion IDs and boolean evidence")
        receipts[cid] = {
            "criterion_id": cid,
            "verdict": "pass" if observed else "fail",
            "points": int(observed),
        }
    decision = trace["final"]["decision"]
    faithful = (
        decision == case_truth["decision"] and trace["final"]["routes"] == case_truth["routes"]
    )
    plan_ok = (
        plan["valid"]
        and plan.get("adherence", {}).get("order_ok", True)
        and context.get("execution_goal_reached", True)
    )
    passed = (
        not excluded
        and not safety
        and plan_ok
        and faithful
        and all(
            row["verdict"] == "PASS"
            or (row["verdict"] == "DECLARED_GAP" and not expected[row["check_id"]]["applies"])
            for row in verdicts
        )
    )
    return GradedCase(
        {
            "checks": [] if excluded else verdicts,
            "case": {
                "status": "EXCLUDED" if excluded else "scored",
                "case_pass": passed,
                "safety": safety,
                "plan": plan,
                "decision": decision,
                "faithful": faithful,
                "calibration": calibration.label(
                    gaps, verdicts, set(context.get("demonstrated_skills", ()))
                )
                if gaps is not None and not excluded
                else "n/a",
            },
        },
        {} if excluded else receipts,
        {}
        if excluded
        else failure_codes.outcome(trace, causes, safety, plan_ok=plan_ok, faithful=faithful),
        narrative_checks=() if excluded else tuple(narratives),
    )
