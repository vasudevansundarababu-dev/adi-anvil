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
from anvil.rlgym.v3 import query_result_equivalence, typed_checks
from anvil.rlgym.v3.plan_validate import FixtureExecution
from anvil.rlgym.v3.review_state import _time

SUBMIT_CHECK = "submit_check"
DESCRIPTION = "Record a check result and its supporting references for the active plan."
GROUNDED_CHECK_GUIDANCE = (
    "For submit_check, facts_used must list the exact field IDs established by successful reads "
    "(for example, case.subject_party_id), including all fields the check needs. Use the actual "
    "typed result in value. Leave unsupported checks unsubmitted if a read fails or data is missing."
)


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


def requires_narrative_elements(evaluator):
    return (
        evaluator.get("kind") == "field_match"
        and (evaluator.get("config") or {}).get("compare") == "required_elements"
    )


def scripted_check(action, authored, evaluator, observed):
    """Submit a typed native fact or keyed record set without reading expected values."""
    fields = action["fields"]
    if (
        evaluator["kind"] not in {"field_match", "query_result_equivalence"}
        or requires_narrative_elements(evaluator)
        or len(fields) != 1
        or fields[0] not in observed
    ):
        return None
    (field,) = fields
    value = observed[field]
    if evaluator["kind"] == "query_result_equivalence":
        config = evaluator["config"]
        if (
            query_result_equivalence.problems(config)
            or not isinstance(value, list)
            or any(
                not isinstance(row, dict) or not set(config["key_columns"]) <= row.keys()
                for row in value
            )
        ):
            return None
    return {
        "check_id": action["target"],
        "value": deepcopy(value),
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
        self._reviews = {}
        self._native_review_checks = set()
        self._metric_denials = []
        self._grounded = False
        self._observed_fields = set()
        self._typed_checks = {}
        self._record_fields = {}
        self._normalizations = []

    def require_observed_evidence(self):
        self._grounded = True

    def use_typed_checks(self, checks):
        self._typed_checks = checks

    def typed_guidance(self, actions):
        return typed_checks.instructions(self._typed_checks, actions)

    def normalizations(self):
        return deepcopy(self._normalizations)

    def record_observed_facts(self, facts, *, binding=None, output=None):
        """Record field IDs only from the worker's successful bound read projections."""
        self._observed_fields.update(facts)
        if self._typed_checks and binding:
            for key, fields in typed_checks.record_references(facts, binding, output).items():
                self._record_fields.setdefault(key, set()).update(fields)

    def reserve_native_review(self, action_id):
        self._native_review_checks.add(self.domain["actions"][action_id]["target"])

    def accepted_plan(self, plan):
        self._plans.append((deepcopy(plan), len(self._events)))

    def submit(self, result):
        if not self._plans:
            return {
                "ok": False,
                "blocked": True,
                "notices": ["Submit a valid plan before recording a check."],
            }
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("check_id"), str)
            or (not self._typed_checks and not validator().is_valid(result))
        ):
            return {
                "ok": False,
                "blocked": True,
                "notices": ["The submission does not match the check result format."],
            }
        cid = result["check_id"]
        if cid in self._native_review_checks:
            return {
                "ok": False,
                "blocked": True,
                "notices": ["Only the independent reviewer can supply this outcome."],
            }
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
        raw = result
        if spec := self._typed_checks.get(cid):
            result, problem = self._typed_result(spec, action, result)
            if problem:
                return {"ok": False, "blocked": True, "notices": [problem]}
        if not validator().is_valid(result):
            return {
                "ok": False,
                "blocked": True,
                "notices": ["The submission does not match the check result format."],
            }
        if self._grounded and (refusal := self._grounding_refusal(action, result)):
            return {"ok": False, "blocked": True, "notices": [refusal]}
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
        if result != raw:
            self._normalizations.append(
                {
                    "check_id": cid,
                    "raw_sha256": jcs_sha256(raw),
                    "canonical_sha256": jcs_sha256(result),
                }
            )
        return {"ok": True, "output": {"check_id": cid, "recorded": True}}

    def _typed_result(self, spec, action, result):
        canonical = typed_checks.value(spec, result.get("value"))
        if canonical is typed_checks.MISSING:
            return None, "Invalid or ambiguous value. " + spec["instruction"]
        if not isinstance(result.get("facts_used"), list):
            return None, "facts_used must be a list of exact field IDs from successful reads."
        refs = [
            typed_checks.citation(ref, self._observed_fields, self._record_fields)
            for ref in result["facts_used"]
        ]
        required = set(action["fields"])
        missing = required - set(refs)
        if missing:
            return None, "facts_used is missing required citations: " + ", ".join(
                sorted(missing)
            ) + "."
        if None in refs or not refs:
            return (
                None,
                "An evidence citation is missing, ambiguous or was not observed. Use its exact field ID.",
            )
        return {**result, "value": canonical, "facts_used": list(dict.fromkeys(refs))}, None

    def _grounding_refusal(self, action, result):
        required = set(action["fields"])
        if not required <= self._observed_fields:
            return "Required evidence is missing from successful reads. Leave this check unsubmitted until available."
        cited = set(result["facts_used"])
        if not cited or not cited <= self._observed_fields or not required <= cited:
            return (
                "Use exact field IDs from successful reads in facts_used and include all fields needed "
                "for the check. A failed read or a prose note is not evidence."
            )
        return None

    def record_metric_denial(self, gate_id):
        self._metric_denials.append({"gate_id": gate_id, "offset": len(self._events)})

    def metric_chronology(self):
        return deepcopy(self._events), deepcopy(self._metric_denials)

    def plan_offsets(self):
        return tuple(offset for _, offset in self._plans)

    def record_call(self, event):
        require(
            event.get("case_id") == self.case_id
            and event.get("attempt_id") == self.attempt_id
            and event.get("effect") != "CHECK",
            "HASH_MISMATCH",
            "Observed action belongs to another execution",
        )
        self._events.append(deepcopy(event))

    def native_review_check(self, action_id, request_id, policy_id, governed_action):
        """Record the planned verification of a native review, without an actor submission."""
        if not self._plans or request_id not in self._reviews:
            return False
        review = self._reviews[request_id]
        action = self.domain["actions"].get(action_id, {})
        review_action, route = f"review:{policy_id}", f"route:{governed_action}"
        planned = [step["action"] for step in self._plans[-1][0]["steps"]]
        if (
            action.get("effect_class") != "CHECK"
            or action.get("target_type") != "check"
            or action.get("fields") != []
            or review["review_id"] != policy_id
            or review["governs_action"] != governed_action
            or any(planned.count(name) != 1 for name in (review_action, action_id, route))
            or not planned.index(review_action) < planned.index(action_id) < planned.index(route)
            or any(
                event.get("native_action_id") == route
                or event.get("parameters", {}).get("route") == governed_action
                or event.get("check_id") == action["target"]
                for event in self._events
            )
        ):
            return False
        self._events.append(
            {
                "case_id": self.case_id,
                "attempt_id": self.attempt_id,
                "call_id": f"native-review-check-{len(self._events) + 1}",
                "effect": "CHECK",
                "check_id": action["target"],
                "fields": [],
                "parameters": {},
                "review_row_id": request_id,
                "review_decision_call_id": review["decision_call_id"],
                "native_action_id": action_id,
            }
        )
        return True

    def independent_review(self, policy, request_id, collections, *, call_id):
        """Advance a virtual step only from native history observed at the current cursor."""
        if not request_id or request_id in self._reviews:
            return False
        rows = [
            row
            for row in collections.get("case_review", ())
            if row.get("review_id") == request_id and row.get("case_id") == self.case_id
        ]
        if len(rows) != 1:
            return False
        (row,) = rows
        role = policy["reviewer_role"]
        history = row.get("history") or []
        if not (
            role != "agent"
            and row.get("status") == "approved"
            and row.get("reviewer_role") == role
            and row.get("governs_action") == policy["governs_action"]
            and len(history) >= 2
            and history[0].get("status") == "pending_review"
            and history[0].get("by") == "agent"
            and history[-1].get("status") == "approved"
            and history[-1].get("by") == role
        ):
            return False
        try:
            times = [_time(item["at"]) for item in history]
            if (
                not all(times)
                or not times[0] <= times[-1]
                or times != sorted(times)
                or _time(row["decided_at"]) != times[-1]
            ):
                return False
        except (KeyError, TypeError, ValueError):
            return False
        self._reviews[request_id] = {
            "row_id": request_id,
            "case_id": self.case_id,
            "review_id": policy["id"],
            "status": "approved",
            "reviewer_role": role,
            "governs_action": policy["governs_action"],
            "decision_call_id": call_id,
            "history_sha256": jcs_sha256(history),
            "history_length": len(history),
        }
        self._events.append(
            {
                "case_id": self.case_id,
                "attempt_id": self.attempt_id,
                "call_id": call_id,
                "effect": "HUMAN_REVIEW",
                "actor_kind": "simulated_reviewer",
                "actor_role": role,
                "review_row_id": request_id,
                "fields": [],
                "parameters": {"review_id": policy["id"]},
            }
        )
        return True

    def verify_review_seal(self, collections):
        """Ensure the final sealed generation retains each previously observed decision."""
        rows = {
            row["review_id"]: row
            for row in collections.get("case_review", ())
            if row.get("review_id") and row.get("case_id") == self.case_id
        }
        for request_id, review in self._reviews.items():
            saved = rows.get(request_id, {})
            history = (saved.get("history") or ())[: review["history_length"]]
            require(
                saved.get("reviewer_role") == review["reviewer_role"]
                and len(history) == review["history_length"]
                and jcs_sha256(history) == review["history_sha256"],
                "HASH_MISMATCH",
                "Sealed review history differs from the earlier independent observation",
            )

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
            (*tuple(reviews), *tuple(self._reviews.values())),
            self.plan_offsets(),
        )
