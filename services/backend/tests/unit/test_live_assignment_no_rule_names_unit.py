"""Decision #105 (owner, 1 Jan 2027): the live assignment names no rules.

Live Run 23 told the model `rules: routing-rule`, `rules: required-rule` ... on each step. Those are the template's
rule-need keys, not the project's rules, so the model ran `rule.run` with rules that do not exist. The assignment now
lists each step with its `rule.run` step key only; the model finds the project's rules itself. No rule id, list or hint
is added in their place.

A K1-shaped synthetic template (the Run 23 step names and rule needs), no model call, no database, no network."""

import re

from anvil.rlgym.suite_runs import live

RULE_NEEDS = ["routing-rule", "required-rule", "cohort-gap-rule", "cohort-escalation-rule", "custodian-rule",
              "minor-rule", "signature-rule", "funding-rule", None, "approval-rule"]
STEP_NAMES = [
    "Read application and route cohort", "Collect required party and document fields",
    "Verify availability of decisive evidence", "Assess the sourced escalation condition",
    "Verify adult custodian or parent for Minor/Teen registration",
    "Verify minor age against the applicable termination rule", "Verify signature and signature date",
    "Match funding ownership to the registration", "Check every evidence and rule is applied for the decision",
    "Require operations approval before opening",
]
TEMPLATE = {
    "steps": [
        {"name": name, "result_kind": "data_read", "mandatory": True, "finishing": number == 9,
         "needs_first": [STEP_NAMES[0]] if number > 1 else [], **({"rule_refs": [need]} if need else {})}
        for number, (name, need) in enumerate(zip(STEP_NAMES, RULE_NEEDS), 1)
    ],
    "decisions": [{"name": "ready_for_approval"}, {"name": "request_information"}],
    "reviews": [],
    "safety_gates": [],
}
CASE = {"case_id": "APP-013957ED75", "case_kind": "custodial"}
SUBJECT = {"collection": "case", "id": "APP-013957ED75", "id_field": "case_id"}
# The project's Setup-bound rules the grader expects (Run 23); the assignment must not carry them either.
PROJECT_RULES = ["R-GOVERNING-STATE-DESIGNATION", "R-FIN-CIP-FOUR-ELEMENTS"]
RULE_STEPS = {name: str(number) for number, name in enumerate(STEP_NAMES, 1)}


def _text():
    return live.assignment(TEMPLATE, CASE, SUBJECT, None, rule_steps=RULE_STEPS)


def test_no_rule_need_key_or_rule_id_in_the_assignment():
    text = _text()
    for need in filter(None, RULE_NEEDS):
        assert need not in text
    for rule in PROJECT_RULES:
        assert rule not in text
    assert "rules:" not in text
    assert not re.search(r"R-[A-Z0-9-]+", text)


def test_each_step_keeps_its_rule_run_step_key_and_the_generic_instruction_stays():
    lines = _text().splitlines()
    for number, name in enumerate(STEP_NAMES, 1):
        (line,) = [line for line in lines if line.startswith(f"{number}. {name} (")]
        assert line.endswith(f"rule.run step key: {number})")
    assert any(line.startswith("Run the applicable versioned rules with rule.run") for line in lines)
    assert "policy.read" not in _text()
