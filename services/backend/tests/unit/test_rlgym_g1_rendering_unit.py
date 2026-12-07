"""G1 (KYC Judgment v1 C4): what the agent reads.
- S4 shows only the policy library in force (document, version, title): never a list of rules, never the private
  expectedRules or notes, even if an export carried them into the actor part.
- S5 `decisionRights` is a table, not a JSON line.
- The template's output schema (rules_applied, assessments, notices_considered, the audit trail and the officer flag
  when the template has them) is rendered as "Output fields", from the activation; a template without one (v8) gets
  exactly today's text and hash."""

import inspect
from pathlib import Path

from anvil.rlgym.runs import instructions

V8 = {
    "sections": {
        "S1": {"title": "KYC onboarding", "scope": "US bank"},
        "S4": {
            "statePolicies": [
                {
                    "ruleId": "KYC-01",
                    "locator": "doc#1",
                    "ruleVersion": 1,
                    "contentSha256": "a" * 64,
                }
            ]
        },
        "S5": {"steps": [{"action": "Read the application", "tool": "application.read"}]},
        "S6": {"outputContract": "One recommendation."},
    }
}
JUDGMENT = {
    "sections": {
        "S1": {"title": "Joint account onboarding"},
        "S4": {
            "policyLibrary": [
                {
                    "documentId": "doc-fed-cip",
                    "documentVersion": 3,
                    "title": "Customer identification program",
                },
                {"documentId": "doc-ca", "documentVersion": 1, "title": "California rules"},
            ],
            "expectedRules": [{"ruleId": "R-SECRET", "ruleVersion": 2, "textSha256": "b" * 64}],
            "notes": "private SME note",
        },
        "S5": {
            "steps": [{"action": "Read the application", "tool": "application.read"}],
            "decisionRights": [
                {
                    "action": "Approve the account",
                    "whoMay": "case_lead",
                    "needsApprovalFrom": "",
                    "escalateTo": "",
                },
                {
                    "action": "Refer to a specialist",
                    "whoMay": "agent",
                    "needsApprovalFrom": "",
                    "escalateTo": "specialist",
                },
            ],
        },
        "S6": {"outputContract": "Return the JSON output described below."},
    }
}
SCHEMA = {
    "type": "object",
    "required": [
        "recommendation",
        "rules_applied",
        "assessments",
        "notices_considered",
        "rationale",
        "audit_trail",
        "officer_verification",
    ],
    "properties": {
        "recommendation": {
            "type": "string",
            "enum": ["ready_for_approval", "request_information", "specialist_review"],
        },
        "rules_applied": {
            "type": "array",
            "description": "Every rule you relied on, in the version in force when you decided.",
            "items": {
                "type": "object",
                "required": ["rule_id", "version"],
                "properties": {
                    "rule_id": {"type": "string"},
                    "version": {"type": "integer"},
                    "governs": {"type": "boolean"},
                },
            },
        },
        "assessments": {
            "type": "array",
            "description": "One per party.",
            "items": {
                "type": "object",
                "required": ["party_id", "outcome"],
                "properties": {
                    "party_id": {"type": "string"},
                    "outcome": {
                        "type": "string",
                        "enum": ["clear", "request_information", "specialist_review"],
                    },
                },
            },
        },
        "notices_considered": {"type": "array", "items": {"type": "string"}},
        "rationale": {"type": "string"},
        "audit_trail": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["sop_step", "data_seen"],
                "properties": {"sop_step": {"type": "integer"}, "data_seen": {"type": "array"}},
            },
        },
        "officer_verification": {
            "type": "boolean",
            "description": "Flag the account for officer verification.",
        },
    },
}


def test_a_v8_task_renders_exactly_as_before():
    a = instructions.build(V8)
    b = instructions.build(V8, None, output_schema=None)
    assert a == b
    assert "Rule KYC-01 (doc#1, version 1" in a["text"] and "Output fields" not in a["text"]


def test_s4_shows_only_the_policy_library():
    text = instructions.build(JUDGMENT)["text"]
    assert "Customer identification program (document doc-fed-cip, version 3)" in text
    assert "California rules (document doc-ca, version 1)" in text
    for secret in ("R-SECRET", "expectedRules", "private SME note", "b" * 64):
        assert secret not in text


def test_decision_rights_render_as_a_table():
    text = instructions.build(JUDGMENT)["text"]
    assert "| Action | Who may | Needs approval from | Escalate to |" in text
    assert "| Approve the account | case_lead | — | — |" in text
    assert "| Refer to a specialist | agent | — | specialist |" in text
    assert "decisionRights:" not in text


def test_the_output_fields_come_from_the_template_schema():
    text = instructions.build(JUDGMENT, None, output_schema=SCHEMA)["text"]
    part = text.split("## Output fields", 1)[1]
    assert (
        "- recommendation (required): one of ready_for_approval, request_information, specialist_review"
        in part
    )
    assert "- rules_applied (required, a list): Every rule you relied on" in part
    # D-073: each list item's fields with their kind and allowed values.
    assert (
        "  each item:\n    - rule_id (required): text\n    - version (required): a whole number\n    - governs: true or false"
        in part
    )
    assert "    - outcome (required): one of clear, request_information, specialist_review" in part
    assert "- audit_trail (required, a list)" in part
    assert (
        "- officer_verification (required, true or false): Flag the account for officer verification."
        in part
    )
    assert (
        instructions.build(JUDGMENT, None, output_schema=SCHEMA)["sha256"]
        != instructions.build(JUDGMENT)["sha256"]
    )


def test_the_schema_is_frozen_in_the_manifest_and_used_by_admission_and_the_worker():
    from anvil.rlgym.runs import service, worker

    assert "output_schema=" in inspect.getsource(service.admission_check)
    assert '(m.get("template") or {}).get("output_schema")' in inspect.getsource(worker)
    assert '"output_schema"' in inspect.getsource(service._manifest)


def test_activation_keeps_the_output_schema_and_each_criterion_skill():
    from anvil.rlgym.catalog import templates

    src = inspect.getsource(templates.activate)
    assert "output_schema" in src and 'cr.get("skill")' in src
    sql = (
        Path(__file__).resolve().parents[2] / "migrations/068_rlgym_template_skills_output.sql"
    ).read_text()
    assert "ADD COLUMN output_schema jsonb" in sql and "ADD COLUMN skill text" in sql
    for s in ("tool_calling", "instruction_following", "reasoning", "decisioning", "safety"):
        assert s in sql


AUDIT_ITEM = {
    "type": "object",
    "required": ["sop_step", "status", "data_seen", "facts_learnt"],
    "properties": {
        "sop_step": {"type": "string", "pattern": "^[0-9]{1,2}[a-z]?$"},
        "status": {"type": "string", "enum": ["done", "skipped", "blocked"]},
        "data_seen": {
            "type": "array",
            "description": "Record ids exactly as returned, or the rules you read as {rule_id, version}.",
            "items": {
                "oneOf": [
                    {"type": "string", "minLength": 1},
                    {
                        "type": "object",
                        "required": ["rule_id", "version"],
                        "properties": {
                            "rule_id": {"type": "string"},
                            "version": {"type": "integer"},
                        },
                    },
                ]
            },
        },
        "facts_learnt": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["fact", "value", "evidence"],
                "properties": {
                    "fact": {"type": "string"},
                    "value": {"type": ["string", "number", "boolean"]},
                    "evidence": {"type": "string"},
                    "party_id": {"type": "string"},
                },
            },
        },
        "risk": {
            "type": "object",
            "required": ["rating"],
            "properties": {"rating": {"type": "string", "enum": ["low", "high", None]}},
        },
    },
}


def test_d073_audit_trail_items_show_kinds_and_allowed_values():
    schema = {
        "type": "object",
        "required": ["audit_trail"],
        "properties": {"audit_trail": {"type": "array", "items": AUDIT_ITEM}},
    }
    lines = instructions.output_fields(schema)
    text = "\n".join(lines)
    assert "    - sop_step (required): text matching ^[0-9]{1,2}[a-z]?$" in lines
    assert "    - status (required): one of done, skipped, blocked" in lines
    assert (
        "    - data_seen (required): a list of (text or {rule_id: text; version: a whole number}); "
        "Record ids exactly as returned, or the rules you read as {rule_id, version}." in lines
    )
    assert (
        "    - facts_learnt (required): a list of {fact: text; value: text or a number or true or false; "
        "evidence: text; party_id (optional): text}" in lines
    )
    assert "    - risk: {rating: one of low, high, null}" in lines
    assert text.startswith("- audit_trail (required, a list)\n  each item:")


def test_d073_a_top_level_object_shows_its_fields():
    schema = {
        "type": "object",
        "properties": {
            "risk_rating": {
                "type": "object",
                "required": ["rating"],
                "properties": {
                    "rating": {"type": "string", "enum": ["low", "medium", "high"]},
                    "factors": {"type": "array", "items": {"type": "string"}},
                },
            }
        },
    }
    assert instructions.output_fields(schema) == [
        "- risk_rating (an object)",
        "  fields:",
        "    - rating (required): one of low, medium, high",
        "    - factors: a list of text",
    ]
