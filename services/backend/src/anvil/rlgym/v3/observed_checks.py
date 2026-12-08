"""Record real submissions against the accepted plan, outside the model's final output."""

import json
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from jsonschema import Draft202012Validator

from anvil.config import ROOT
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.plan_validate import FixtureExecution

SUBMIT_CHECK = "submit_check"
DESCRIPTION = "Record a check result and its supporting references for the active plan."


@lru_cache(maxsize=1)
def validator():
    trace = json.loads((ROOT / "contracts/studio-v3/schemas/trace.v1.schema.json").read_bytes())
    return Draft202012Validator(trace["properties"]["check_results"]["items"])


def tool():
    return {
        "operation_id": SUBMIT_CHECK,
        "description": DESCRIPTION,
        "input_schema": deepcopy(validator().schema),
    }


def provenance():
    directory = Path(__file__).parent
    comparator = (directory / "ordinary_grader.py").read_bytes()
    return {
        "tool": SUBMIT_CHECK,
        "description": DESCRIPTION,
        "tool_sha256": jcs_sha256(tool()),
        "comparator_sha256": sha256(comparator).hexdigest(),
    }


def scripted_check(action, authored, evaluator, observed):
    """Copy one directly observed field for a pinned exact-value check; never use private expected values."""
    fields = action["fields"]
    if evaluator["kind"] != "field_match" or len(fields) != 1 or fields[0] not in observed:
        return None
    (field,) = fields
    return {
        "check_id": action["target"],
        "value": deepcopy(observed[field]),
        "facts_used": [field],
        "clauses": list(authored["clauses"]),
        "confidence": 1,
    }


class RecordedChecks:
    def __init__(self, case_id, attempt_id, domain):
        self.case_id = case_id
        self.attempt_id = attempt_id
        self.domain = domain
        self._events = []
        self._plans = []
        self._results = {}

    def accepted_plan(self, plan):
        self._plans.append((deepcopy(plan), len(self._events)))

    def submit(self, result):
        if not self._plans:
            return {
                "ok": False,
                "blocked": True,
                "notices": ["Submit a valid plan before recording a check."],
            }
        if not validator().is_valid(result):
            return {
                "ok": False,
                "blocked": True,
                "notices": ["The submission does not match the check result format."],
            }
        cid = result["check_id"]
        action_id = f"check:{cid}"
        active = self._plans[-1][0]
        action = self.domain["actions"].get(action_id)
        if (
            not action
            or action["effect_class"] != "CHECK"
            or not any(step["action"] == action_id for step in active["steps"])
        ):
            return {
                "ok": False,
                "blocked": True,
                "notices": ["The active plan does not declare this check."],
            }
        self._events.append(
            {
                "case_id": self.case_id,
                "attempt_id": self.attempt_id,
                "call_id": f"submitted-check-{len(self._events) + 1}",
                "effect": "CHECK",
                "check_id": cid,
                "fields": list(action["fields"]),
                "parameters": {},
                "submission_sha256": jcs_sha256(result),
                "plan_version": active["version"],
            }
        )
        self._results[cid] = deepcopy(result)
        return {"ok": True, "output": {"check_id": cid, "recorded": True}}

    def record_call(self, event):
        require(
            event.get("case_id") == self.case_id
            and event.get("attempt_id") == self.attempt_id
            and event.get("effect") != "CHECK",
            "HASH_MISMATCH",
            "Observed action belongs to another execution",
        )
        self._events.append(deepcopy(event))

    def results(self):
        return deepcopy(list(self._results.values()))

    def execution(self, trace, domain_ref, problem, reviews=()):
        require(
            trace["check_results"] == self.results()
            and trace["plans"] == [plan for plan, _ in self._plans],
            "HASH_MISMATCH",
            "Trace differs from the recorded checks or plan history",
        )
        return FixtureExecution(
            self.case_id,
            self.attempt_id,
            jcs_sha256(trace),
            domain_ref,
            self.domain,
            problem,
            tuple(deepcopy(self._events)),
            tuple(reviews),
            tuple(offset for _, offset in self._plans),
        )
