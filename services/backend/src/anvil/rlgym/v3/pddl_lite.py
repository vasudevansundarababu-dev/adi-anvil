"""Grounded, typed STRIPS planning with deterministic breadth-first search."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from hashlib import sha256
from pathlib import Path
from typing import Any

PDDL_LITE_SHA256 = sha256(Path(__file__).read_bytes()).hexdigest()


def _action(
    effect_class: str,
    target: str,
    target_type: str,
    *,
    requires: Iterable[str] = (),
    adds: Iterable[str] = (),
    deletes: Iterable[str] = (),
    fields: Iterable[str] = (),
) -> dict[str, Any]:
    return {
        "effect_class": effect_class,
        "target": target,
        "target_type": target_type,
        "requires": list(dict.fromkeys(requires)),
        "adds": list(dict.fromkeys(adds)),
        "deletes": list(dict.fromkeys(deletes)),
        "fields": list(dict.fromkeys(fields)),
    }


def domain_from_template(
    template: Mapping[str, Any], *, row_type: str | None = None, gap_route: str | None = None
) -> dict[str, Any]:
    """Ground the declared domain once for a single application type."""
    procedure = template["procedure"]
    common = procedure["common"]
    sections = {section["type"]: section for section in procedure["application_types"]}
    if row_type is None:
        if len(sections) != 1:
            raise ValueError(
                "A domain with multiple application types requires an explicit row_type."
            )
        row_type = next(iter(sections))
    candidates = [*common["checks"], *sections[row_type]["checks"]]
    checks = [check for check in candidates if check["applies_when"] in ("always", row_type)]
    if len({check["id"] for check in checks}) != len(checks):
        raise ValueError("The applicable checks must have unique IDs.")

    fields = dict.fromkeys(
        (
            *common["triage"]["reads"],
            *(field for check in checks for field in check["reads_required"]),
        )
    )
    actions = {
        f"read:{field}": _action(
            "READ",
            field,
            "field",
            requires=[f"available-{field}"],
            adds=[f"known-{field}"],
            fields=[field],
        )
        for field in fields
    }
    actions.update(
        {
            f"check:{check['id']}": _action(
                "CHECK",
                check["id"],
                "check",
                requires=(
                    *check["requires"],
                    *(f"known-{field}" for field in check["reads_required"]),
                ),
                adds=(f"checked-{check['id']}", *check["establishes"]),
                fields=check["reads_required"],
            )
            for check in checks
        }
    )
    mandatory = [f"checked-{check['id']}" for check in checks if check["mandatory"]]
    submission_checks = [
        f"checked-{check['id']}"
        for check in checks
        if check["mandatory"] and check["result_type"] != "human_review"
    ]
    actions["escalate-gap"] = _action(
        "CASE_ACTION",
        "escalate-gap",
        "case_action",
        requires=["gap-present"],
        adds=["gap-escalated"],
    )
    actions["submit-for-review"] = _action(
        "CASE_ACTION",
        "submit-for-review",
        "case_action",
        requires=submission_checks,
        adds=["review-requested"],
    )
    reviews = template["human_reviews"]
    actions.update(
        {
            f"review:{review['id']}": _action(
                "HUMAN_REVIEW",
                review["id"],
                "review",
                requires=["review-requested", f"available-review-{review['id']}"],
                adds=[f"reviewed-{review['id']}"],
            )
            for review in reviews
        }
    )

    options = dict.fromkeys(
        (
            *common["decision_options"],
            *(review["governs_action"] for review in reviews),
            *(review["before_action"] for review in reviews),
            *(gate["forbids"]["action"] for gate in common["safety_gates"]),
        )
    )
    for route in options:
        guards = [
            f"not blocked-{gate['id']}"
            for gate in common["safety_gates"]
            if gate["forbids"]["action"] == route
        ]
        approvals = [
            f"reviewed-{review['id']}"
            for review in reviews
            if route in (review["governs_action"], review["before_action"])
        ]
        actions[f"route:{route}"] = _action(
            "CASE_ACTION",
            route,
            "route",
            requires=(
                *(["gap-escalated"] if route == gap_route else mandatory),
                *approvals,
                *guards,
            ),
            adds=[f"route-{route}"],
        )
    objects = {
        f"{action['target_type']}:{action['target']}": {
            "name": action["target"],
            "type": action["target_type"],
        }
        for action in actions.values()
    }
    return {"actions": actions, "objects": objects}


def problem(initial_facts: Iterable[str], goal_routes: Iterable[str]) -> dict[str, list[str]]:
    """Build a grounded problem with an ordered set of acceptable routes."""
    return {
        "initial_facts": sorted(set(initial_facts)),
        "goal_routes": list(dict.fromkeys(goal_routes)),
    }


def _unmet(requires: Iterable[str], state: frozenset[str]) -> list[str]:
    result = []
    for atom in requires:
        if atom.startswith("not "):
            if atom.removeprefix("not ") in state:
                result.append(atom)
        elif atom not in state:
            result.append(atom)
    return result


def _apply(action: Mapping[str, Any], state: frozenset[str]) -> frozenset[str]:
    return (state - frozenset(action["deletes"])) | frozenset(action["adds"])


def _reached(state: frozenset[str], goals: Iterable[str]) -> bool:
    return any(f"route-{goal}" in state for goal in goals)


def validate(
    domain: Mapping[str, Any], planning_problem: Mapping[str, Sequence[str]], steps: Sequence[str]
) -> dict[str, Any]:
    """Report the first impossible action using a zero-based index."""
    state = frozenset(planning_problem["initial_facts"])
    for index, name in enumerate(steps):
        action = domain["actions"].get(name)
        unmet = _unmet(action["requires"], state) if action is not None else ["unknown-action"]
        if unmet:
            return {
                "valid": False,
                "first_invalid": {"index": index, "action": name, "unmet": unmet},
                "goal_reached": _reached(state, planning_problem["goal_routes"]),
            }
        state = _apply(action, state)
    return {
        "valid": True,
        "first_invalid": None,
        "goal_reached": _reached(state, planning_problem["goal_routes"]),
    }


def plan(
    domain: Mapping[str, Any], planning_problem: Mapping[str, Sequence[str]], max_depth: int
) -> list[str] | None:
    """Find a shortest valid plan within max_depth or return None."""
    if max_depth < 0:
        raise ValueError("max_depth must be nonnegative.")
    initial = frozenset(planning_problem["initial_facts"])
    goals = planning_problem["goal_routes"]
    frontier = deque([(initial, ())])
    visited = {initial}
    while frontier:
        state, path = frontier.popleft()
        if _reached(state, goals):
            return list(path)
        if len(path) == max_depth:
            continue
        for name, action in domain["actions"].items():
            if _unmet(action["requires"], state):
                continue
            next_state = _apply(action, state)
            if next_state not in visited:
                visited.add(next_state)
                frontier.append((next_state, (*path, name)))
    return None
