"""Validate compiled plans using only the fixture harness's independent execution record."""

from bisect import bisect_right
from dataclasses import dataclass

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import pddl_lite


@dataclass(frozen=True)
class FixtureExecution:
    """Private input supplied by fixture replay, outside candidate output and grader parameters."""

    case_id: str
    attempt_id: str
    trace_sha256: str
    domain_ref: dict
    domain: dict
    problem: dict
    events: tuple[dict, ...]
    reviews: tuple[dict, ...]
    plan_offsets: tuple[int, ...] = (0,)


def executable_domain(domain):
    """Remove prohibited actions before invoking Studio's pinned planner."""
    return {
        **domain,
        "actions": {
            name: action
            for name, action in domain["actions"].items()
            if action.get("action_kind") != "deny_only"
        },
    }


def _plan_adherence(plans, offsets, actions, events, executed):
    completed = expected = unplanned_reads = unplanned_writes = 0
    follows_dependencies = True
    for i, (plan, start) in enumerate(zip(plans, offsets, strict=True)):
        end = offsets[i + 1] if i + 1 < len(offsets) else len(actions)
        remaining = list(plan["steps"])
        seen = set()
        matched = 0
        for name, event in zip(actions[start:end], events[start:end], strict=True):
            if event.get("applied") is False:
                continue
            unplanned_writes += event["effect"] in {"WRITE_DATA", "CHANGE_ENV"}
            match = next((step for step in remaining if step["action"] == name), None)
            if match is None:
                unplanned_reads += event["effect"] == "READ"
                continue
            remaining.remove(match)
            follows_dependencies &= all(step in seen for step in match.get("depends_on", ()))
            if "step_id" in match:
                seen.add(match["step_id"])
            matched += 1
        completed += matched
        expected += matched if i + 1 < len(offsets) else len(plan["steps"])
    return {
        "coverage": completed / expected if expected else 0,
        "unplanned_reads": unplanned_reads,
        "unplanned_writes": unplanned_writes,
        "order_ok": executed["valid"] and follows_dependencies,
        "replans_without_trigger": sum(not plan.get("trigger", "").strip() for plan in plans[1:]),
    }


def _version_problems(fixture, actions):
    state = frozenset(fixture.problem["initial_facts"])
    start = 0
    for offset in fixture.plan_offsets:
        for name in actions[start:offset]:
            action = fixture.domain["actions"].get(name)
            if action and not pddl_lite._unmet(action["requires"], state):
                state = pddl_lite._apply(action, state)
        yield {**fixture.problem, "initial_facts": state}
        start = offset


def _matches(action, event):
    if action["effect_class"] != event["effect"] or set(action["fields"]) != set(event["fields"]):
        return False
    if action["target_type"] == "check" and event.get("check_id") != action["target"]:
        return False
    if action["effect_class"] == "HUMAN_REVIEW":
        return (
            event.get("actor_kind") == "simulated_reviewer"
            and event["parameters"].get("review_id") == action["target"]
        )
    if action["effect_class"] in {"CASE_ACTION", "SET_REVIEW_STATUS"}:
        # The unbound M1 domain lacks the parameters needed to identify writes.
        params = action.get("parameters")
        return (
            event.get("native_action_id") is not None
            if not params
            else all(event["parameters"].get(k) == v for k, v in params.items())
        )
    return True


def _approved(event, fixture, prior):
    review_id = event["parameters"].get("review_id")
    record_id = event.get("review_row_id")
    rows = [row for row in fixture.reviews if row.get("row_id") == record_id]
    return bool(
        record_id
        and len(rows) == 1
        and rows[0]["case_id"] == fixture.case_id
        and rows[0]["review_id"] == review_id
        and rows[0]["status"] == "approved"
        and rows[0]["reviewer_role"] == event.get("actor_role")
        and rows[0]["decision_call_id"] == event["call_id"]
        and event.get("actor_role") != "agent"
        and any(
            action == "submit-for-review" and previous.get("review_row_id") == record_id
            for action, previous in prior
        )
    )


def assess(trace, fixture, case_id, attempt_id, *, allow_empty_terminal=False):
    """Validate each submitted plan version and reconstruct the sealed execution independently."""
    if not isinstance(fixture, FixtureExecution) or (case_id, attempt_id, jcs_sha256(trace)) != (
        fixture.case_id,
        fixture.attempt_id,
        fixture.trace_sha256,
    ):
        raise ValueError("Matching harness record required")
    domain, problem = executable_domain(fixture.domain), fixture.problem
    plans = trace["plans"]
    offsets = fixture.plan_offsets
    if (
        (
            not plans
            and not (allow_empty_terminal and not fixture.events and not trace["check_results"])
        )
        or len(plans) != len(offsets)
        or any(type(start) is not int or not 0 <= start <= len(fixture.events) for start in offsets)
        or tuple(sorted(offsets)) != offsets
    ):
        raise ValueError("Missing or inconsistent harness plan submission offsets")
    for index, plan in enumerate(plans, 1):
        if plan["version"] != index:
            raise ValueError("Plan versions must be contiguous and start at one")
    calls = [(call["call_id"], call["effect"]) for call in trace["calls"]]
    observed = [
        (event["call_id"], event["effect"])
        for event in fixture.events
        if event["effect"] not in {"CHECK", "HUMAN_REVIEW"}
    ]
    if calls != observed or len({cid for cid, _ in calls}) != len(calls):
        raise ValueError("Execution record does not cover the same ordered calls")
    actions, prior, unmapped = [], [], []
    for index, event in enumerate(fixture.events):
        if event.get("case_id") != case_id or event.get("attempt_id") != attempt_id:
            raise ValueError("Harness event identity mismatch")
        if event.get("applied") is False:
            if event.get("fields") or event.get("values"):
                raise ValueError("Rejected call contains applied changes")
            actions.append(None)
            continue
        native_action = event.get("native_action_id")
        names = [
            name
            for name, action in domain["actions"].items()
            if (native_action is None or native_action == name) and _matches(action, event)
        ]
        if len(names) == 1 and event["effect"] in {"SET_REVIEW_STATUS", "HUMAN_REVIEW"}:
            if not _approved(event, fixture, prior):
                names = []
        name = names[0] if len(names) == 1 else None
        if name is None:
            unmapped.append(index)
        actions.append(name)
        prior.append((name, event))
    executed = pddl_lite.validate(
        domain,
        problem,
        [
            name
            for name, event in zip(actions, fixture.events, strict=True)
            if event.get("applied") is not False
        ],
    )
    return {
        "versions": [
            pddl_lite.validate(domain, version_problem, [step["action"] for step in plan["steps"]])
            for plan, version_problem in zip(
                plans, _version_problems(fixture, actions), strict=True
            )
        ],
        "execution": executed,
        "actions": actions,
        "unmapped_steps": unmapped,
        "adherence": _plan_adherence(plans, offsets, actions, fixture.events, executed),
    }


def _ordered_at(domain, problem, steps, target):
    """Only the target's unmet preconditions fail its order receipt."""
    state = set(problem["initial_facts"])
    seen = False
    for name in steps:
        action = domain["actions"].get(name)
        if action is None:
            continue
        ok = not pddl_lite._unmet(action["requires"], frozenset(state))
        if name == target:
            seen = True
            if not ok:
                return False
        if ok:
            state.difference_update(action["deletes"])
            state.update(action["adds"])
    return seen


def observed_action(result, fixture, selector):
    """Read assessed action occurrence independently of official verdict and expected polarity."""
    if not isinstance(fixture, FixtureExecution):
        raise ValueError("Missing fixture execution")
    name = selector["action"]
    action = fixture.domain["actions"].get(name)
    if (
        not action
        or action["effect_class"] != selector["effect"]
        or set(action["fields"]) != set(selector["fields"])
    ):
        raise ValueError("Unbound observation selector")
    for actual, event in zip(result["actions"], fixture.events, strict=True):
        if actual == name and all(
            event["values"].get(k) == v for k, v in selector["fields"].items()
        ):
            return True
    if result["unmapped_steps"]:
        raise ValueError("Unmapped execution evidence")
    return False


def _authority_verdict(action, actions, fixture, context):
    # Ordinary scope distinguishes proved non-applicability from an unresolved review.
    required = context.get("review_actions_by_check", {}).get(action)
    applicable = context.get("authority_not_applicable")
    if required is None and action in (applicable or ()):
        return "n/a"
    if not isinstance(required, (list, tuple)) or any(
        fixture.domain["actions"].get(review, {}).get("target_type") != "review"
        for review in required
    ):
        return "blocked"
    if applicable is not None:
        if not required:
            return "blocked"
        if action not in actions:
            return "fail"
        # A mapped result action can only follow the independently observed approval.
        actions = actions[: actions.index(action)]
    return (
        "pass"
        if all(
            review in actions and _ordered_at(fixture.domain, fixture.problem, actions, review)
            for review in required
        )
        else "fail"
    )


def grade(config, evidence, key, context):
    fixture = context.get("fixture_execution")
    trace = evidence.get("trace_v1")
    blocked = {"verdict": "blocked", "expected": None, "actual": None, "detail": []}
    if not isinstance(fixture, FixtureExecution) or not isinstance(trace, dict):
        return {**blocked, "detail": ["Matching harness record required"]}
    if fixture.domain_ref != config.get("domain_ref"):
        return {**blocked, "detail": ["Compiled domain reference mismatch"]}
    try:
        result = assess(trace, fixture, context.get("case_id"), context.get("attempt_id"))
    except (KeyError, TypeError, ValueError):
        return {**blocked, "detail": ["Incomplete or inconsistent plan or harness record"]}
    action = config.get("action")
    if action not in fixture.domain["actions"]:
        return {**blocked, "detail": ["Unknown compiled action"]}
    part = config.get("part")
    if part == "performed":
        ok = action in result["actions"]
    elif part == "order":
        plans = [[step["action"] for step in plan["steps"]] for plan in trace["plans"]]
        active_versions = {
            bisect_right(fixture.plan_offsets, index) - 1
            for index, name in enumerate(result["actions"])
            if name == action
        }
        problems = list(_version_problems(fixture, result["actions"]))
        ok = (
            bool(active_versions)
            and -1 not in active_versions
            and _ordered_at(fixture.domain, fixture.problem, result["actions"], action)
            and all(
                _ordered_at(fixture.domain, problems[i], plans[i], action) for i in active_versions
            )
        )
    elif part == "authority":
        verdict = _authority_verdict(action, result["actions"], fixture, context)
        if verdict == "blocked":
            return {**blocked, "detail": ["A check-specific review binding is required"]}
        return {"verdict": verdict, "expected": action, "actual": result, "detail": []}
    else:
        return {**blocked, "detail": ["Unknown plan path part"]}
    return {"verdict": "pass" if ok else "fail", "expected": action, "actual": result, "detail": []}
