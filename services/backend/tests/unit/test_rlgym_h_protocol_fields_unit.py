"""Harness defect H (owner, 28 Nov 2026, "Rest you please go ahead and fix"): the live agent's protocol line said
'{"final": {...}} when you are done (include "decision" and your findings)', while KYC Judgment's output schema has
`recommendation` and no `decision`. In run-0250, 4 of gpt-oss's 8 finals gave the right decision as {"decision",
"findings"} and scored 4-20. The protocol now names the final's fields from the template's output schema and never a
field the schema doesn't have. Templates without an output schema keep the old line."""

import inspect
import re
from types import SimpleNamespace

from anvil.rlgym.live import agent
from anvil.rlgym.runs import worker

# The KYC Judgment @4 activation's output schema, top level (fields and required list as activated).
KYC = {
    "type": "object",
    "required": [
        "recommendation",
        "rules_applied",
        "assessments",
        "notices_considered",
        "risk_rating",
        "officer_verification",
        "audit_trail",
        "rationale",
    ],
    "properties": {
        k: {}
        for k in [
            "rationale",
            "assessments",
            "audit_trail",
            "risk_rating",
            "rules_applied",
            "recommendation",
            "notices_considered",
            "officer_verification",
        ]
    },
}
PROTOCOL_KEYS = {"tool", "args", "final"}


def quoted_names(text):
    """Every double-quoted identifier in the text (field names, protocol keys), ignoring "<operation id>"."""
    return set(re.findall(r'"([a-z][a-z_0-9]*)"', text))


def test_the_protocol_never_names_a_field_the_output_schema_does_not_have():
    for schema in (KYC, {"properties": {"verdict": {}, "notes": {}}, "required": ["verdict"]}):
        text = agent.protocol(schema)
        named = quoted_names(text) - PROTOCOL_KEYS
        assert named <= set(schema["properties"]), named - set(schema["properties"])
        assert named == set(schema["properties"])  # every field is named
        assert "decision" not in text and "findings" not in text


def test_the_kyc_protocol_names_its_fields_required_first():
    text = agent.protocol(KYC)
    assert text == (
        "You are the agent under evaluation. Work only through the operations listed below. Reply with exactly one "
        'JSON object per turn and nothing else: {"tool": "<operation id>", "args": {...}} to call an operation, or '
        '{"final": {...}} when you are done, with the fields listed under "Output fields" in the task: '
        '"recommendation", "rules_applied", "assessments", "notices_considered", "risk_rating", '
        '"officer_verification", "audit_trail", "rationale". Observations come back as JSON. Checks return the '
        "records they cover, not a verdict; decide from those records."
    )


def test_without_an_output_schema_the_line_is_as_before():
    assert (
        agent.protocol(None)
        == agent.PROTOCOL
        == (
            "You are the agent under evaluation. Work only through the operations listed below. Reply with exactly one "
            'JSON object per turn and nothing else: {"tool": "<operation id>", "args": {...}} to call an operation, or '
            '{"final": {...}} when you are done (include "decision" and your findings). Observations come back as JSON. '
            "Checks return the records they cover, not a verdict; decide from those records."
        )
    )


def test_the_system_message_carries_the_schemas_fields():
    log = {}
    policy = agent.live_agent(
        lambda m: SimpleNamespace(text='{"final": {}}', finish_reason="end_turn"),
        "Review.",
        [],
        log=log,
        max_tool_calls=10,
        output_schema=KYC,
    )
    next(policy)
    system = log["messages"][0]["content"]
    assert agent.protocol(KYC) in system and '"decision"' not in system


def test_the_runner_passes_the_templates_output_schema():
    src = inspect.getsource(worker.execute)
    assert "output_schema=out_schema," in src
