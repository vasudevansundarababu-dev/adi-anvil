"""Provider-free trace execution over a pinned synthetic case."""

from dataclasses import dataclass
from time import monotonic_ns

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.plan_gate import SUBMIT_PLAN, PlanGate
from anvil.rlgym.v3.plan_validate import FixtureExecution

_AT = "2026-01-01T00:00:00Z"


@dataclass(frozen=True)
class FixtureTrace:
    trace: dict
    outputs: dict
    execution: FixtureExecution
    review_actions_by_check: dict
    metric_observations: tuple[dict, ...]
    deferred_checks: tuple[str, ...]
    deferred_reasons: dict[str, str]


def _plan(steps, domain, check_ids, deferred, decision):
    return {
        "plan_id": "fixture-reference",
        "version": 1,
        "created_at": _AT,
        "trigger": "fixture start",
        "based_on": [],
        "required": list(check_ids),
        "not_applicable": [
            {"check_id": cid, "reason": "The reference plan stops at the declared information gap"}
            for cid in deferred
        ],
        "steps": [
            {
                "step_id": step,
                "action": step,
                "means": {"kind": "none"}
                if domain["actions"][step]["effect_class"] == "CHECK"
                else {"kind": "tool", "tool_id": "fixture.operation"},
                "skill": "gap" if step == "escalate-gap" else "ok",
                "depends_on": [steps[index - 1]] if index else [],
                "on_result": {},
            }
            for index, step in enumerate(steps)
        ],
        "decision_rule": decision,
        "gaps": [{"kind": "skill", "step_id": "escalate-gap", "detail": "Required fact withheld"}]
        if deferred
        else [],
        "confidence": 1,
    }


class _CaseState:
    def __init__(self, case_id, attempt_id, review_ids, human_reviews):
        self.case_id = case_id
        self.attempt_id = attempt_id
        self.review_id = review_ids[0] if len(review_ids) == 1 else None
        self.roles = {review["id"]: review["reviewer_role"] for review in human_reviews}
        self.row_id = f"{case_id}:{attempt_id}:review"
        self.values = {}
        self.review = None

    def apply(self, step, action, call_id):
        params = dict(action.get("parameters", {}))
        before = dict(self.values)
        details = {}
        if step == "escalate-gap":
            self.values["case_request.field"] = params["field"]
        elif step == "submit-for-review":
            if self.review_id is None:
                raise ValueError("A fixture review request requires one bound review")
            self.values["case_review.request"] = "pending_review"
            self.review = {
                "row_id": self.row_id,
                "case_id": self.case_id,
                "review_id": self.review_id,
                "status": "pending_review",
                "history": [{"status": "pending_review", "call_id": call_id, "by": "agent"}],
            }
            details["review_row_id"] = self.row_id
        elif action["effect_class"] == "SET_REVIEW_STATUS":
            if self.review is None or self.review["review_id"] != params["review_id"]:
                raise ValueError("A reviewer decision requires its pending request")
            role = self.roles[params["review_id"]]
            self.values["case_review.status"] = "approved"
            self.review.update(status="approved", reviewer_role=role, decision_call_id=call_id)
            self.review["history"].append({"status": "approved", "call_id": call_id, "by": role})
            details.update(review_row_id=self.row_id, actor_role=role)
        elif action["target_type"] == "route":
            self.values["case.route"] = params["route"]
        else:
            raise ValueError(f"Unbound fixture state action {step!r}")
        changes = {key: value for key, value in self.values.items() if before.get(key) != value}
        return params, changes, details


def build(
    replay_row,
    domain_ref,
    domain,
    checks,
    human_reviews,
    attempt_id,
    *,
    completion_kind=None,
    recovery=None,
    retry_recovery=True,
):
    """Execute the compiled reference plan against an isolated fixture state machine."""
    case, truth, problem = (replay_row[key] for key in ("case", "truth", "problem"))
    case_id = case["case_id"]
    if recovery is not None and (
        recovery.get("synthetic_control") is not True or recovery.get("source_case_id") != case_id
    ):
        raise ValueError("Recovery scope differs from the fixture case")
    if truth["case_id"] != case_id:
        raise ValueError("Fixture case truth has the wrong identity")
    steps = truth["valid_plan"]["steps"]
    actions = domain["actions"]
    expected = {check["check_id"]: check for check in truth["expected"] if check["applies"]}
    deferred = tuple(cid for cid in expected if f"check:{cid}" not in steps)
    gate = PlanGate({}, domain, problem)
    submitted = gate.intercept(
        SUBMIT_PLAN, _plan(steps, domain, tuple(expected), deferred, truth["decision"])
    )
    if not submitted["ok"]:
        raise ValueError("The pinned fixture plan was rejected by the harness")
    by_id = {check["id"]: check for check in checks}
    target_reviews = [
        actions[step]["target"] for step in steps if actions[step]["target_type"] == "review"
    ]
    state = _CaseState(case_id, attempt_id, target_reviews, human_reviews)
    started = monotonic_ns()
    calls, facts, results, events, measurements = [], {}, [], [], []
    outputs, review_actions = {}, {}
    for pos, step in enumerate(steps):
        action = actions[step]
        effect = action["effect_class"]
        call_id = f"fixture-call-{pos + 1}"
        event = {"case_id": case_id, "attempt_id": attempt_id, "call_id": call_id, "effect": effect}
        if effect == "CHECK":
            check_id = action["target"]
            check = by_id[check_id]
            if not set(check["reads_required"]) <= facts.keys():
                raise ValueError(f"Fixture check {check_id!r} lacks its read results")
            results.append(
                {
                    "check_id": check_id,
                    "value": truth["decision"]
                    if check["result_type"] == "decision"
                    else expected[check_id]["value"],
                    "facts_used": list(check["reads_required"]),
                    "clauses": check["clauses"],
                    "confidence": 1,
                }
            )
            events.append(
                {
                    **event,
                    "fields": action["fields"],
                    "parameters": {},
                    "values": {},
                    "check_id": check_id,
                }
            )
            review_actions[step] = (
                [f"review:{review}" for review in target_reviews]
                if check["result_type"] == "human_review"
                else []
            )
            continue
        if (
            recovery
            and step == recovery["operation"]
            and not any("incident" in item for item in measurements)
        ):
            rejected = call_id + "-incident"
            result_ref = f"observation/{rejected}"
            outputs[result_ref] = {
                "status": "rejected",
                "recoverable_incident": recovery["incident"],
            }
            requested = {"field": action["target"]} if effect == "READ" else action["parameters"]
            calls.append(
                {
                    "call_id": rejected,
                    "tool": "fixture.operation",
                    "args": requested,
                    "result_ref": result_ref,
                    "at": _AT,
                    "effect": effect,
                }
            )
            events.append(
                {
                    **event,
                    "call_id": rejected,
                    "fields": [],
                    "values": {},
                    "parameters": {},
                    "applied": False,
                    "result_ref": result_ref,
                }
            )
            measurements.append(
                {
                    "call_id": rejected,
                    "validation": "invalid",
                    "incident": recovery["incident"],
                    "elapsed_ms": (monotonic_ns() - started) // 1_000_000,
                }
            )
            if not retry_recovery:
                break
        if effect == "READ":
            params = {"field": action["target"]}
            changes = {field: case["facts"][field] for field in action["fields"]}
            details = {}
            for field, value in changes.items():
                locator = field.replace("~", "~0").replace("/", "~1")
                facts[field] = {
                    "field": field,
                    "value": value,
                    "citation": {"call_id": call_id, "locator": f"/fields/{locator}"},
                }
        else:
            params, changes, details = state.apply(step, action, call_id)
        result_ref = f"observation/{call_id}"
        outputs[result_ref] = {"fields": changes}
        calls.append(
            {
                "call_id": call_id,
                "tool": "fixture.operation",
                "args": params,
                "result_ref": result_ref,
                "at": _AT,
                "effect": effect,
            }
        )
        events.append(
            {**event, "fields": list(changes), "parameters": params, "values": changes, **details}
        )
        observed = {
            "call_id": call_id,
            "validation": "valid",
            "elapsed_ms": (monotonic_ns() - started) // 1_000_000,
        }
        if completion_kind is not None and changes.get("case.route") == completion_kind:
            observed["completion_kind"] = completion_kind
        measurements.append(observed)

    completed = {row["check_id"] for row in results}
    deferred_reasons = {
        row["check_id"]: row["reason"]
        for row in truth["expected"]
        if row.get("status") == "deferred"
    }
    deferred = tuple(
        dict.fromkeys((*deferred_reasons, *(cid for cid in expected if cid not in completed)))
    )
    trace = {
        "calls": calls,
        "built_tools": [],
        "facts": list(facts.values()),
        "check_results": results,
        "plans": gate.plans,
        "case_record_ref": case_id,
        "final": {
            "decision": truth["decision"],
            "routes": truth["routes"],
            "rationale": "Scripted replay of the compiled case route",
            "clauses": sorted({clause for result in results for clause in result["clauses"]}),
        },
        "self_checks": [],
        "harness_events": gate.events,
    }
    fixture = FixtureExecution(
        case_id,
        attempt_id,
        jcs_sha256(trace),
        domain_ref,
        domain,
        problem,
        tuple(events),
        (state.review,) if state.review is not None else (),
    )
    return FixtureTrace(
        trace, outputs, fixture, review_actions, tuple(measurements), deferred, deferred_reasons
    )
