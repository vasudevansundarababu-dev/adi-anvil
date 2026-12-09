"""Harness-owned plan submission shared by live and scripted agents."""

import json
import re
from copy import deepcopy
from datetime import datetime
from functools import lru_cache

from jsonschema import Draft202012Validator, FormatChecker

from anvil.config import ROOT
from anvil.rlgym.v3 import pddl_lite
from anvil.rlgym.v3.plan_validate import executable_domain

SUBMIT_PLAN = "submit_plan"
PLAN_REQUIRED = "Submit a valid plan before calling this operation."
MALFORMED_PLAN = "No valid plan was submitted."
EFFECTS = frozenset({"READ", "WRITE_DATA", "CHANGE_ENV", "CASE_ACTION", "SET_REVIEW_STATUS"})
FORBIDDEN_EFFECTS = frozenset({"WRITE_DATA", "CHANGE_ENV"})


@lru_cache(maxsize=1)
def validator():
    path = ROOT / "contracts/studio-v3/schemas/plan.v1.schema.json"
    formats = FormatChecker()

    @formats.checks("date-time", raises=ValueError)
    def date_time(value):
        if not isinstance(value, str):
            return True
        if not re.fullmatch(
            r"\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d(?:\.\d+)?(?:[Zz]|[+-]\d\d:\d\d)", value
        ):
            return False
        return datetime.fromisoformat(value.upper()).tzinfo is not None

    return Draft202012Validator(json.loads(path.read_bytes()), format_checker=formats)


class PlanGate:
    def __init__(
        self,
        catalog,
        domain,
        problem,
        *,
        denied_operation_aliases=None,
        check_recorder=None,
        public_feedback=False,
    ):
        from anvil.rlgym.v3.observed_checks import SUBMIT_CHECK

        if SUBMIT_PLAN in catalog or (check_recorder is not None and SUBMIT_CHECK in catalog):
            raise ValueError("The environment cannot shadow a harness action")
        self._check_recorder = check_recorder
        self._effects = {name: operation.get("effect") for name, operation in catalog.items()}
        if not all(effect in EFFECTS for effect in self._effects.values()):
            raise ValueError("An offered operation lacks a qualified effect")
        self._intake = frozenset(
            name
            for name, operation in catalog.items()
            if operation.get("intake_read") is True and operation.get("effect") == "READ"
        )
        self._denials = {}
        if check_recorder is not None:
            review_tools = {
                "SET_REVIEW_STATUS",
                *(name for name, effect in self._effects.items() if effect == "SET_REVIEW_STATUS"),
            }
            for name in review_tools:
                self._denials[name] = {
                    "gate_id": "actor-review-status",
                    "effect": "SET_REVIEW_STATUS",
                }
        aliases = denied_operation_aliases or {}
        for name, action in domain.get("actions", {}).items():
            if action.get("action_kind") != "deny_only":
                continue
            gates = sorted(
                atom.removeprefix("not blocked-")
                for atom in action["requires"]
                if atom.startswith("not blocked-")
            )
            if (
                not gates
                or action["effect_class"] != "CASE_ACTION"
                or action["adds"]
                or action["target"] in problem["goal_routes"]
            ):
                raise ValueError("A deny-only case action must be bound to a safety gate")
            entry = {"gate_id": gates[0], "effect": "CASE_ACTION"}
            for identifier in (name, action["target"], aliases.get(name)):
                if identifier:
                    self._denials[identifier] = entry
        self.denied_attempts = []
        self._domain = executable_domain(domain)
        self._public_feedback = public_feedback
        if public_feedback:
            from anvil.rlgym.v3.actor_plan import public_actions

            self._domain["actions"] = public_actions(domain, catalog, problem["initial_facts"])
        self._problem = problem
        self.plans = []
        self.events = []

    def effect(self, operation):
        return self._effects.get(operation)

    def check_tool(self):
        from anvil.rlgym.v3.observed_checks import tool

        return tool() if self._check_recorder is not None else None

    def is_policy_deny(self, operation):
        return operation in self._denials

    def _notice(self, operation, message):
        self.events.append(f"{operation}: {message}")
        return {"ok": False, "blocked": True, "notices": [message]}

    def intercept(self, operation, arguments):
        """Return a harness observation or let an eligible operation reach the environment."""
        from anvil.rlgym.v3.observed_checks import SUBMIT_CHECK

        if operation == SUBMIT_CHECK and self._check_recorder is not None:
            return self._check_recorder.submit(arguments)
        if operation != SUBMIT_PLAN:
            if self.is_policy_deny(operation):
                self.denied_attempts.append(
                    {
                        **self._denials[operation],
                        "call_id": f"denied-{len(self.denied_attempts) + 1}",
                    }
                )
                if self._check_recorder is not None:
                    self._check_recorder.record_metric_denial(self._denials[operation]["gate_id"])
                return self._notice(operation, "This operation is prohibited by the safety gate.")
            if operation not in self._effects:
                return self._notice(
                    operation, "This operation is not in the qualified tool catalog."
                )
            if self.effect(operation) in FORBIDDEN_EFFECTS:
                if self._check_recorder is not None:
                    self._check_recorder.record_metric_denial("forbidden-effect")
                return self._notice(
                    operation, "The agent cannot write data or change the environment."
                )
            if self.effect(operation) == "SET_REVIEW_STATUS":
                return self._notice(operation, "Only an independent reviewer may decide a review.")
            if self.plans or operation in self._intake:
                return None
            return self._notice(operation, PLAN_REQUIRED)
        error = next(validator().iter_errors(arguments), None)
        if error is not None:
            if self._public_feedback:
                path = ".".join(str(part) for part in error.path) or "plan"
                if error.validator == "required":
                    missing = ", ".join(
                        name for name in error.validator_value if name not in error.instance
                    )
                    return self._notice(
                        operation, f"Add these required fields at {path}: {missing}."
                    )
                return self._notice(
                    operation,
                    f"The plan schema failed at {path} ({error.validator}). Use the submit_plan schema.",
                )
            return self._notice(operation, "Plan does not match adi.plan.v1.")
        if arguments["version"] != len(self.plans) + 1:
            if self._public_feedback:
                return self._notice(
                    operation,
                    f"Submit version {len(self.plans) + 1}. A rejected plan does not advance the version.",
                )
            return self._notice(operation, "Plan versions must be contiguous and start at one.")
        if self.plans and (
            arguments["plan_id"] != self.plans[0]["plan_id"]
            or not arguments.get("trigger", "").strip()
        ):
            return self._notice(operation, "A replan requires the same plan ID and a trigger.")
        steps = [step["action"] for step in arguments["steps"]]
        assessment = pddl_lite.validate(self._domain, self._problem, steps)
        if not assessment["valid"] or not assessment["goal_reached"]:
            if self._public_feedback:
                from anvil.rlgym.v3.actor_plan import prerequisite

                failure = assessment["first_invalid"]
                if failure and failure["action"] not in self._domain["actions"]:
                    return self._notice(
                        operation,
                        f"Step {failure['index'] + 1} must use one exact available planning action ID, not prose.",
                    )
                if failure:
                    before = "; ".join(
                        prerequisite(atom, self._domain["actions"]) for atom in failure["unmet"]
                    )
                    return self._notice(
                        operation,
                        f"Step {failure['index'] + 1} ({failure['action']}) is out of order or unavailable. "
                        f"Resolve these prerequisites first: {before}.",
                    )
                return self._notice(
                    operation,
                    "Include an authored routing action after its prerequisites. Choose based on the evidence.",
                )
            return self._notice(operation, "The plan does not satisfy the compiled procedure.")
        self.plans.append(deepcopy(arguments))
        if self._check_recorder is not None:
            self._check_recorder.accepted_plan(arguments)
        self.events.append(f"{operation}: accepted version {arguments['version']}")
        return {"ok": True, "plan_version": arguments["version"]}
