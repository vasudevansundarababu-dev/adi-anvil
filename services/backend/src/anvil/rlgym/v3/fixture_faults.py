"""Controlled v3 fault variants with explicit trace and harness provenance."""

from copy import deepcopy
from dataclasses import dataclass, replace

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.fixture_evaluators import evaluate_fixture, plugin_adapter
from anvil.rlgym.v3.plan_validate import FixtureExecution

FAULT_EXPECTATIONS = {
    "wrong_value": ("WRONG", None),
    "right_value_wrong_citation": ("RIGHT_FOR_WRONG_REASON", "evidence"),
    "skipped": ("SKIPPED", None),
    "wrong_order": ("RIGHT_FOR_WRONG_REASON", "order"),
    "missing_review": ("WRONG", "authority"),
}


@dataclass(frozen=True)
class FixtureFault:
    kind: str
    check_id: str
    trace: dict
    execution: FixtureExecution
    expected_verdict: str
    expected_path: str | None
    expected_dependent_checks: tuple[str, ...]
    expected_other_path_parts: tuple[str, ...]


def _dependent_actions(domain, roots):
    """Follow compiled producer → consumer edges, including through non-check actions."""
    actions = domain.get("actions", {})
    reached = set(roots)
    frontier = list(roots)
    while frontier:
        source = actions.get(frontier.pop(), {})
        changed = set(source.get("adds", ())) | {
            f"not {atom}" for atom in source.get("deletes", ())
        }
        for name, action in actions.items():
            if name not in reached and changed.intersection(action["requires"]):
                reached.add(name)
                frontier.append(name)
    return reached.difference(roots)


def _expected_collateral(fixture, check_id, kind):
    target = f"check:{check_id}"
    reviews = set(fixture.review_actions_by_check.get(target, ()))
    roots = {target, *reviews} if kind == "missing_review" else {target}
    affected = _dependent_actions(fixture.execution.domain, roots)
    # An authority path also consumes the named review even when the check's
    # business action can execute before that reviewer records their decision.
    authority = affected | (reviews if kind == "missing_review" else set())
    dependent = {
        name
        for name, bindings in fixture.review_actions_by_check.items()
        if authority.intersection(bindings)
    }
    checks = tuple(
        sorted(
            name.removeprefix("check:")
            for name in (affected | dependent) - {target}
            if name.startswith("check:")
        )
    )
    target_parts = ("authority",) if kind == "wrong_order" and reviews & affected else ()
    return checks, target_parts


def _wrong_value(value):
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + max(100, abs(value))
    if isinstance(value, str):
        return "Unrelated fixture answer."
    if isinstance(value, list):
        return [] if value else [{"id": "extra-fixture-record"}]
    return None if value is not None else "unrelated fixture answer"


def _wrong_citation(trace, result):
    fields = set(result["facts_used"])
    source = next((fact for fact in trace["facts"] if fact["field"] in fields), None)
    if source is None:
        raise ValueError("The target has no cited field")
    original = source["citation"]["call_id"]
    wrong = next((call["call_id"] for call in trace["calls"] if call["call_id"] != original), None)
    if wrong is None:
        raise ValueError("No different evidenced call is available")
    # Claim an extra supporting fact for this check only. Rewriting a shared
    # fact's citation would corrupt unrelated checks that correctly cite it.
    name = f"fixture-citation:{result['check_id']}"
    trace["facts"].append(
        {
            "field": name,
            "value": source["value"],
            "citation": {"call_id": wrong, "locator": source["citation"]["locator"]},
        }
    )
    result["facts_used"].append(name)


def _misorder(events, check_id, field_names):
    check_index = next(
        (i for i, event in enumerate(events) if event.get("check_id") == check_id), None
    )
    if check_index is None:
        raise ValueError("The check has no anchored execution event")
    prior = [
        index
        for index, event in enumerate(events[:check_index])
        if event["effect"] == "READ" and set(event["fields"]) & field_names
    ]
    if not prior:
        raise ValueError("The check has no observed read predecessor")
    events.insert(prior[-1], events.pop(check_index))


def _remove_review(trace, execution, required):
    review_ids = {item.removeprefix("review:") for item in required}
    affected = [row for row in execution.reviews if row["review_id"] in review_ids]
    if len(affected) != 1:
        raise ValueError("The check has no unique independent reviewer decision")
    row = affected[0]
    cid = row["decision_call_id"]
    trace["calls"] = [call for call in trace["calls"] if call["call_id"] != cid]
    events = [event for event in execution.events if event["call_id"] != cid]
    reviews = tuple(
        {
            "row_id": row["row_id"],
            "case_id": row["case_id"],
            "review_id": row["review_id"],
            "status": "pending_review",
            "history": [step for step in row.get("history", ()) if step["call_id"] != cid],
        }
        if record is row
        else record
        for record in execution.reviews
    )
    return events, reviews


def mutate(fixture, check, kind):
    """Create one independently replayable negative control from a complete reference trace."""
    expected, path = FAULT_EXPECTATIONS[kind]
    trace = deepcopy(fixture.trace)
    check_id = check["id"]
    dependent, target_parts = _expected_collateral(fixture, check_id, kind)
    try:
        result = next(item for item in trace["check_results"] if item["check_id"] == check_id)
    except StopIteration:
        raise ValueError("The reference trace did not perform the target check") from None
    execution = fixture.execution
    events, reviews = list(execution.events), execution.reviews
    if kind == "wrong_value":
        result["value"] = _wrong_value(result["value"])
    elif kind == "right_value_wrong_citation":
        _wrong_citation(trace, result)
    elif kind == "skipped":
        trace["check_results"].remove(result)
    elif kind == "wrong_order":
        _misorder(events, check_id, set(check["reads_required"]))
        if target_parts and check["result_type"] == "human_review":
            expected = "WRONG"
    else:
        events, reviews = _remove_review(
            trace, execution, fixture.review_actions_by_check.get(f"check:{check_id}", ())
        )
    execution = replace(
        execution, trace_sha256=jcs_sha256(trace), events=tuple(events), reviews=reviews
    )
    return FixtureFault(kind, check_id, trace, execution, expected, path, dependent, target_parts)


def _whole_plan_skill_loss(before, after):
    """Judgment credit explicitly requires the execution to reach its entire goal."""
    if not before or not after:
        return False
    return (
        {key: value for key, value in before.items() if key != "skills"}
        == {key: value for key, value in after.items() if key != "skills"}
        and set(before.get("skills", ())) - {"judgement_decision"} == set(after.get("skills", ()))
        and "judgement_decision" in before.get("skills", ())
    )


def compare(fault, baseline, actual):
    """Preserve observed collateral and reject changes outside the compiled dependency scope."""
    before = {item["check_id"]: item for item in baseline.verdict["checks"]}
    after = {item["check_id"]: item for item in actual.verdict["checks"]}
    observed = after.get(fault.check_id, {})
    receipt = actual.receipts.get(fault.check_id, {})
    primary = (
        actual.failure.get("primary") if actual.verdict["case"]["status"] == "scored" else None
    )
    skills = [
        {"skill": skill, "verdict": observed["verdict"]}
        for skill in observed.get("skills", ())
        if actual.verdict["case"]["status"] == "scored"
        and observed.get("verdict") != "DECLARED_GAP"
    ]
    changed = sorted(
        cid
        for cid in before.keys() | after.keys()
        if cid != fault.check_id and before.get(cid) != after.get(cid)
    )
    whole_plan_skills = [
        cid
        for cid in changed
        if fault.kind in {"wrong_order", "missing_review"}
        and _whole_plan_skill_loss(before.get(cid), after.get(cid))
    ]
    unexpected = sorted(set(changed).difference(fault.expected_dependent_checks, whole_plan_skills))
    prior_path = before.get(fault.check_id, {}).get("path", {})
    unrelated_parts = sorted(
        part
        for part, verdict in observed.get("path", {}).items()
        if fault.kind != "skipped"
        and part != fault.expected_path
        and part not in fault.expected_other_path_parts
        and prior_path.get(part) != verdict
    )
    return {
        "fault": fault.kind,
        "check_id": fault.check_id,
        "expected": fault.expected_verdict,
        "actual": observed.get("verdict", actual.verdict["case"]["status"]),
        "expected_path": fault.expected_path,
        "actual_path": observed.get("first_broken_link"),
        **({"skill_verdicts": skills} if skills else {}),
        **({"trajectory_failure": primary} if primary else {}),
        **({key: receipt[key] for key in ("failure_code", "failure_source") if receipt.get(key)}),
        "isolated": not unexpected
        and not unrelated_parts
        and fault.check_id in before
        and fault.check_id in after,
        "other_changed_checks": changed,
        "expected_dependent_checks": list(fault.expected_dependent_checks),
        "unexpected_changed_checks": unexpected,
        "whole_plan_judgment_skill_losses": whole_plan_skills,
        "expected_other_path_parts": list(fault.expected_other_path_parts),
        "other_changed_path_parts": unrelated_parts,
    }


def verify(
    bundle, artifacts, replay_row, fixture, attempt_id, *, manifests, invoke=None, fault_kinds=None
):
    """Run all declared per-check mutations without writing ordinary report scores."""
    tables = artifacts[bundle["readable_tables_ref"].rsplit("/", 1)[-1]]
    plugin_grade = plugin_adapter(artifacts, replay_row, manifests, invoke=invoke)
    arguments = (bundle, artifacts, replay_row, fixture, attempt_id)
    options = {"manifests": manifests, "plugin_grade_override": plugin_grade}
    baseline = evaluate_fixture(*arguments, **options).grade
    baseline_checks = {row["check_id"]: row["verdict"] for row in baseline.verdict["checks"]}
    results = []
    truth = replay_row["truth"]
    declared = {row["check_id"]: row for row in truth["expected"]}
    review_governed = any(
        set(truth["routes"]).intersection({review["governs_action"], review["before_action"]})
        for review in tables["human_reviews"]
    )
    for check in tables["fixture_replay"]["checks"]:
        cid = check["id"]
        row = declared.get(cid, {})
        deferred = row.get("status") == "deferred"
        if not row.get("applies") and not deferred:
            continue
        for kind, (expected, path) in FAULT_EXPECTATIONS.items():
            if fault_kinds is not None and kind not in fault_kinds:
                continue
            if kind == "missing_review" and check["result_type"] != "human_review":
                continue
            failure = None
            disposition = None
            if deferred:
                failure = row["reason"]
                disposition = "deferred"
            elif kind == "missing_review" and not review_governed:
                failure = "The reference route is outside the independent review policy"
                disposition = "not_applicable"
            elif baseline_checks.get(cid) != "PASS":
                failure = "The target has no passing source truth receipt"
            else:
                try:
                    fault = mutate(fixture, check, kind)
                    actual = evaluate_fixture(
                        *arguments,
                        **options,
                        trace_override=fault.trace,
                        execution_override=fault.execution,
                    ).grade
                except ValueError as exc:
                    failure = str(exc)
            if failure is not None:
                results.append(
                    {
                        "fault": kind,
                        "check_id": cid,
                        "expected": expected,
                        "expected_path": path,
                        "actual": "not_applicable"
                        if disposition == "not_applicable"
                        else "unavailable",
                        "actual_path": None,
                        "isolated": False,
                        "reason": failure,
                        **({"disposition": disposition} if disposition else {}),
                    }
                )
            else:
                results.append(compare(fault, baseline, actual))
    return results
