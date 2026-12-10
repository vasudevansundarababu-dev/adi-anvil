from copy import deepcopy
from datetime import date
from hashlib import sha256

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import actor_plan, pddl_lite
from anvil.rlgym.v3.fixture_trace import _plan
from anvil.rlgym.v3.plan_gate import SUBMIT_PLAN, PlanGate


def action(kind, target, target_type, needs, adds):
    return {
        "effect_class": kind,
        "target": target,
        "target_type": target_type,
        "requires": needs,
        "adds": adds,
        "deletes": [],
        "fields": [],
    }


DOMAIN = {
    "actions": {
        "read:source": action("READ", "source", "field", ["available-source"], ["known-source"]),
        "check:scope": action("CHECK", "scope", "check", ["known-source"], ["checked-scope"]),
        "submit-for-review": action(
            "CASE_ACTION", "submission", "case_action", ["checked-scope"], ["review-requested"]
        ),
        "review:closure": action(
            "HUMAN_REVIEW",
            "closure",
            "review",
            ["review-requested", "available-review-closure"],
            ["reviewed-closure"],
        ),
        "route:close": action(
            "CASE_ACTION", "close", "route", ["reviewed-closure"], ["route-close"]
        ),
        "route:escalate": action(
            "CASE_ACTION", "escalate", "route", ["checked-scope"], ["route-escalate"]
        ),
        "escalate-gap": action(
            "CASE_ACTION", "gap", "case_action", ["gap-present"], ["gap-escalated"]
        ),
        "route:request": action(
            "CASE_ACTION", "request", "route", ["gap-escalated"], ["route-request"]
        ),
    }
}
SOURCE = {
    "authored": {
        "type_sections": [],
        "procedure_rows": [],
        "human_reviews": [],
        "coverage": "private marker",
    },
    "reviewed_policy_clauses": [
        {
            "clause": "REVIEW",
            "text": "Route on observed evidence.",
            "source": {"title": "Signed SOP", "locator": "§1"},
        }
    ],
}


def gate(*, omit=()):
    offered = {
        name
        for name, item in DOMAIN["actions"].items()
        if item["effect_class"] not in {"CHECK", "HUMAN_REVIEW"} and name not in omit
    }
    catalog = {name: {"effect": DOMAIN["actions"][name]["effect_class"]} for name in offered}
    contract = actor_plan.contract(DOMAIN, offered, SOURCE)
    return contract, PlanGate(catalog, DOMAIN, contract.problem, public_feedback=True)


def plan(steps):
    return _plan(steps, DOMAIN, [], [], "A conditional proposal from the signed procedure")


def test_plan_rejection_describes_only_public_shape_and_prerequisites():
    contract, prepared = gate()
    assert "Signed SOP" in contract.guidance and "Route on observed evidence." in contract.guidance
    assert "private marker" not in contract.guidance
    malformed = plan(["read:source", "check:scope", "route:escalate"])
    malformed["steps"][0]["action"] = "Read records in prose"
    assert (
        "exact available planning action ID"
        in prepared.intercept(SUBMIT_PLAN, malformed)["notices"][0]
    )
    assert "read:source" in prepared.intercept(SUBMIT_PLAN, plan(["check:scope"]))["notices"][0]
    wrong_version = {**plan(["read:source"]), "version": 2}
    assert "Submit version 1" in prepared.intercept(SUBMIT_PLAN, wrong_version)["notices"][0]
    assert not prepared.plans


def test_a282_reports_all_schema_version_order_and_missing_step_faults_together():
    _, prepared = gate()
    malformed = plan(["check:scope", "read:source", "review:closure"])
    malformed["version"] = 2
    malformed["steps"][1]["action"] = "Read the source in prose"
    del malformed["confidence"]
    del malformed["steps"][0]["means"]
    result = prepared.intercept(SUBMIT_PLAN, malformed)
    assert not result["ok"]
    (notice,) = result["notices"]
    assert "required fields at plan: confidence" in notice
    assert "required fields at steps.0: means" in notice
    assert "Submit version 1" in notice
    assert "Step 1 (check:scope): put these steps earlier in your plan" in notice
    assert "read:source" in notice
    assert "Step 2 must use one exact" in notice
    assert "Step 3 (review:closure)" in notice and "submit-for-review" in notice
    assert "Include an authored routing action" in notice
    assert not prepared.plans
    assert prepared.intercept(SUBMIT_PLAN, plan(["read:source", "check:scope", "route:escalate"]))[
        "ok"
    ]


def test_a282_reports_transitive_missing_prerequisites_without_cascading_order_faults():
    _, prepared = gate()
    refusal = prepared.intercept(SUBMIT_PLAN, plan(["review:closure", "route:close"]))
    (notice,) = refusal["notices"]
    assert "read:source; check:scope; submit-for-review" in notice
    assert "Step 2" not in notice
    assert not prepared.plans


def test_any_workable_provisional_route_passes_but_protected_outcome_is_unchanged():
    contract, prepared = gate()
    steps = ["read:source", "check:scope", "route:escalate"]
    assert prepared.intercept(SUBMIT_PLAN, plan(steps))["ok"]
    private = pddl_lite.problem(["available-source", "available-review-closure"], ["close"])
    private_assessment = pddl_lite.validate(DOMAIN, private, steps)
    assert private_assessment["valid"] and not private_assessment["goal_reached"]
    assert "provisional route conditional" in contract.guidance
    assert "does not confirm a route" in contract.guidance
    _, prepared = gate()
    assert prepared.intercept(SUBMIT_PLAN, plan(["escalate-gap", "route:request"]))["ok"]


def test_withheld_source_and_unavailable_review_are_never_offered_as_plan_answers():
    contract, prepared = gate(omit=("read:source", "submit-for-review"))
    assert "read:source" not in contract.guidance and "check:scope" not in contract.guidance
    assert "review:closure" not in contract.guidance and "route:close" not in contract.guidance
    notice = prepared.intercept(SUBMIT_PLAN, plan(["read:source"]))["notices"][0]
    assert "read:source" not in notice
    assert prepared.intercept(SUBMIT_PLAN, plan(["escalate-gap", "route:request"]))["ok"]


def test_actor_policy_projection_requires_signed_rows_and_only_exposes_cited_approved_text(
    monkeypatch,
):
    from anvil.rlgym import integrations

    text = "Reviewed escalation procedure."
    visible_row = {
        "check": "scope",
        "clause": "REVIEW",
        "needs_first": [],
        "result_type": "field_value",
    }
    raw = {
        "task_id": "task-1",
        "revision": 1,
        "authored": {
            "scenario": "Read the assigned case.",
            "type_sections": [],
            "human_reviews": [],
            "procedure_rows": [{**visible_row, "protected_answer": "omitted"}],
            "coverage": ["omitted"],
        },
    }
    task = {
        "task_id": "task-1",
        "revision": 1,
        "package_sha256": jcs_sha256(raw),
        "private": raw,
        "actor": {"assignment": "Read the assigned case."},
    }
    provenance = {
        "owner_task_binding": {"task_id": "task-1", "submission_version": 1},
        "project_id": "project",
        "policy": {},
        "values": {},
    }
    bindings = [{"id": "scope", "clauses": ["REVIEW"], "result_type": "field_value"}]
    source = {"document_id": "sop", "document_version": 1, "locator": "§1"}
    version = {
        "approval": {"state": "approved"},
        "effective": {"mode": "from_date", "from": "2026-12-08"},
        "text": text,
        "text_sha256": sha256(text.encode()).hexdigest(),
        "source": source,
        "condition": "never expose compiler internals",
    }
    library = {
        "rules": [{"rule_id": "rule", "versions": [version]}],
        "documents": [{"document_id": "sop", "document_version": 1, "title": "Approved SOP"}],
    }
    monkeypatch.setattr(
        integrations,
        "authoring_plan_sources",
        lambda *args: (library, {"clause_map": {"REVIEW": "rule"}}),
    )
    selected = actor_plan.procedure(
        task, provenance, "b" * 64, bindings=bindings, as_of=date(2026, 12, 9)
    )
    assert selected["authored"]["procedure_rows"] == [visible_row]
    assert selected["reviewed_policy_clauses"][0]["text"] == text
    assert "condition" not in selected["reviewed_policy_clauses"][0]
    corrupted = deepcopy(task)
    corrupted["private"]["authored"]["procedure_rows"][0]["clause"] = "OTHER"
    with pytest.raises(GymError, match="approved imported task"):
        actor_plan.procedure(
            corrupted, provenance, "b" * 64, bindings=bindings, as_of=date(2026, 12, 9)
        )


def test_only_valid_superseded_proposals_may_differ_from_the_private_final_route():
    from anvil.rlgym.v3.ordinary_grader import _valid_plan_history

    offered = [
        name
        for name, item in DOMAIN["actions"].items()
        if item["effect_class"] not in {"CHECK", "HUMAN_REVIEW"}
    ]
    initial = plan(["read:source", "check:scope", "route:escalate"])
    final = {
        **plan(
            ["read:source", "check:scope", "submit-for-review", "review:closure", "route:close"]
        ),
        "version": 2,
        "trigger": "New supporting evidence",
    }
    private = pddl_lite.problem(["available-source", "available-review-closure"], ["close"])

    def assess(plans, problem=private):
        return {
            "versions": [
                pddl_lite.validate(DOMAIN, problem, [step["action"] for step in row["steps"]])
                for row in plans
            ]
        }

    plans = [initial, final]
    assert _valid_plan_history(DOMAIN, plans, assess(plans), offered)
    assert not _valid_plan_history(DOMAIN, plans, assess(plans), None)
    wrong_version = {**final, "steps": initial["steps"]}
    assert not _valid_plan_history(
        DOMAIN, [initial, wrong_version], assess([initial, wrong_version]), offered
    )
    malformed = deepcopy(initial)
    malformed["steps"][0]["action"] = "unsupported prose"
    assert not _valid_plan_history(DOMAIN, [malformed, final], assess([malformed, final]), offered)
    assert not _valid_plan_history(
        DOMAIN, plans, assess(plans, pddl_lite.problem(["available-source"], ["close"])), offered
    )


def test_published_policy_and_approved_values_must_match_signed_project_scope(monkeypatch):
    from anvil.rlgym import integrations

    project = "native-project"
    bundle = "b" * 64
    library = {"export": {"project_id": project, "library_revision": 2}, "rules": []}
    policy = {"sha256": jcs_sha256(library), "revision": 2}
    values = {"clause_map": {"REVIEW": "rule"}}
    snapshot = {
        "project_id": project,
        "bundle_sha256": bundle,
        "revision": 3,
        "sha256": jcs_sha256(values),
        "values": values,
    }
    calls = []

    def read(owner, path, _what, _timeout, **pins):
        calls.append((owner, path, pins))
        return library if "/policy-library/" in path else snapshot

    monkeypatch.setattr(integrations, "_content_read", read)
    resolved = integrations.authoring_plan_sources(
        project, bundle, policy, {"sha256": snapshot["sha256"], "revision": 3}
    )
    assert resolved == (library, values)
    assert calls == [
        (
            "authoring",
            f"/api/v1/integrations/studio/policy-library/{policy['sha256']}?project_id={project}",
            {"exact_sha256": policy["sha256"]},
        ),
        (
            "authoring",
            f"/api/v1/integrations/studio/policy-libraries/{project}/revisions/3",
            {"revision_sha256": snapshot["sha256"]},
        ),
    ]
    snapshot["values"] = {"clause_map": {"REVIEW": "unverified"}}
    with pytest.raises(GymError, match="approved project"):
        integrations.authoring_plan_sources(
            project, bundle, policy, {"sha256": snapshot["sha256"], "revision": 3}
        )
