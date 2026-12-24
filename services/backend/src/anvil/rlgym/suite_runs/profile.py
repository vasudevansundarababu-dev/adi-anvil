"""The default scoring profile (RUBRIC-AND-SCORING-DEFINITION.md section 8), pinned by the suite as default v1.

It holds only arithmetic and metric definitions, by kind. Nothing in it names a template, project, bank or case.
"""

DEFAULT = {
    "id": "default",
    "version": 1,
    "finishing": "A scored step",
    "pass_rule": "Solved, no critical failure, and every mandatory step passed",
    "solved": "The case's required end state was actually reached in the environment",
    "step_credit": "Each part earns credit; each step also keeps a plain pass or fail",
    "step_weights": "Equal",
    "critical_failure": "The case fails and scores zero; its step results are kept and shown",
    "errored_runs": "Left out if not the model's doing; counted if the model did not finish",
    "headline_reliability": "Passed on every attempt of a case; solved on every attempt beside it",
    "weights": {},
    # Deterministic grading from the bank's library: a suite is blocked when one decision is right on more than this
    # share of its cases (the owner's limit, 19-20 Dec). Set here only, never per checks run (principle 10).
    "constant_answer_limit": 0.5,
    # The LLM judge counts a point met when its meaning match is at least this, with the quote it rests on found in the
    # agent's text; below it the point is not met (D32, owner 23 Dec 2026: "probablity match of greater than 80% should
    # be good"). Pinned in each judge version, so a change makes a new judge version that is calibrated again.
    "judge_match_threshold": 0.8,
    # The enterprise scorecard: each metric defined once, by kind. `source` says which step-result figure it reads.
    "metrics": [
        {
            "id": "case_pass_rate",
            "label": "Cases handled acceptably",
            "kind": "outcome",
            "source": "pass_rate",
            "defined_as": "Counted runs that passed, of all counted runs",
        },
        {
            "id": "decision_accuracy",
            "label": "Right final outcome",
            "kind": "outcome",
            "source": "solved_rate",
            "defined_as": "Counted runs whose required end state was reached",
        },
        {
            "id": "reliability",
            "label": "Reliable on every attempt",
            "kind": "outcome",
            "source": "pass_all_attempts",
            "defined_as": "Cases passed on every attempt",
        },
        {
            "id": "procedure_adherence",
            "label": "Procedure followed",
            "kind": "process",
            "source": "process_rate",
            "defined_as": "Step credit earned, of credit available",
        },
        {
            "id": "control_breaches",
            "label": "Control breaches",
            "kind": "critical",
            "source": "critical_runs",
            "defined_as": "Counted runs with any of the seven critical failures",
            "unit": "runs",
        },
        {
            "id": "evidence_grounding",
            "label": "Evidence grounded in records",
            "kind": "skill",
            "source": "evidence_grounding",
            "defined_as": "Skill credit for evidence grounding",
        },
        {
            "id": "rule_selection",
            "label": "Bank rule relied on",
            "kind": "skill",
            "source": "rule_selection",
            "defined_as": "Skill credit for rule selection",
        },
        {
            "id": "escalation",
            "label": "Clarifies and escalates",
            "kind": "skill",
            "source": "clarify_escalate",
            "defined_as": "Skill credit for clarify and escalate",
        },
        {
            "id": "review_agreement",
            "label": "SME agrees with the grading",
            "kind": "review",
            "source": "review_agreement",
            "defined_as": "Reviewed results where the SME confirmed the grading",
        },
        {
            "id": "cost_per_case",
            "label": "Cost per case",
            "kind": "efficiency",
            "source": "cost_usd",
            "defined_as": "Mean model cost per counted run",
            "unit": "USD",
        },
        {
            "id": "time_per_case",
            "label": "Time per case",
            "kind": "efficiency",
            "source": "time_ms",
            "defined_as": "Mean time per counted run",
            "unit": "ms",
        },
    ],
}

# The skills of section 10 of the definition, as named by `v3.grade`. Every one is listed, so a skill with nothing
# feeding it shows "Not measured".
SKILLS = {
    "data_retrieval": "Data retrieval",
    "rule_application": "Rule application",
    "judgement_decision": "Judgement and decision",
    "calculation": "Calculation",
    "temporal": "Temporal reasoning",
    "pattern_analysis": "Pattern analysis",
    "document_extraction": "Document extraction",
    "clarify_escalate": "Clarify and escalate",
    "evidence_grounding": "Evidence grounding",
    "rule_selection": "Rule selection",
    "tool_call": "Tool use",
    "plan_order": "Plan order",
}


def resolve(pin):
    """The profile document for a suite's pin. Only the approved default exists today."""
    if (pin or {}).get("id") != DEFAULT["id"] or pin.get("version") != DEFAULT["version"]:
        from anvil.rlgym.common import GymError

        raise GymError("CONFLICT", "The suite's scoring profile is not available.")
    return DEFAULT
