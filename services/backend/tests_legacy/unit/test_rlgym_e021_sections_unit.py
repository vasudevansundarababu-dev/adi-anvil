"""E-021 step 2: the RL Gym reads a task's sections by kind and role, under the template's own titles and order, and
falls back to the S1–S8 keys. Known cases: an AML UC2-shaped listed payload, and KYC's keyed payload unchanged."""

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.runs import instructions, sections
from anvil.rlgym.suites import environment
from anvil.rlgym.verification import reference

LISTED = [
    {
        "key": "role",
        "title": "The agent's role",
        "kind": "task",
        "content": {"text": "Act as a Level 2 investigator."},
    },
    {
        "key": "scenario",
        "title": "Scenario",
        "kind": "task",
        "level": "task",
        "content": {"text": "Investigate an escalated funds-movement pattern."},
    },
    {
        "key": "tools",
        "title": "Inputs and systems",
        "kind": "tools",
        "content": {
            "text": "Investigation case manager, posted ledger and reversals, routing queues with receipts.",
            "tools": [
                {"operation_id": "case.accept", "description": "accept or link a case"},
                {"operation_id": "ledger.list"},
                "route.send",
            ],
        },
    },
    {
        "key": "sop",
        "title": "Steps (SOP)",
        "kind": "sop",
        "content": {
            "sops": [
                {
                    "sop_id": "INV-01",
                    "version": 1,
                    "role": "primary",
                    "title": "Escalated investigation",
                    "steps": [{"step": 1, "title": "Accept and scope", "tools": ["case.accept"]}],
                },
                {
                    "sop_id": "ROUTE-FALLBACK",
                    "version": 1,
                    "role": "conditional",
                    "when": "the destination rejects",
                },
            ]
        },
    },
    {
        "key": "rules",
        "title": "Rules and policies",
        "kind": "rules",
        "content": {"rules": [{"rule_id": "ESC-02", "version": 1, "title": "Standard escalation"}]},
    },
    {
        "key": "branches",
        "title": "Decision points",
        "kind": "procedure",
        "content": {
            "steps": [{"action": "Decide next action", "tool": "route.send"}],
            "decisionPoints": [
                {
                    "step": "Step 4",
                    "rule": "ESC-02",
                    "sop": "ROUTE-FALLBACK",
                    "record": "H02 receipt",
                }
            ],
        },
    },
    {
        "key": "cases",
        "title": "Test cases",
        "kind": "cases",
        "content": [{"id": "I01-01", "expected": "H02 accepted"}],
    },
    {
        "key": "rubric",
        "title": "Rubric",
        "kind": "rubric",
        "content": {"criteria": [{"id": "c1", "points": 25}]},
    },
    {
        "key": "notes",
        "title": "Reviewer notes",
        "kind": "task",
        "visibility": "private_reference",
        "content": {"text": "SECRET reviewer note"},
    },
]


def test_listed_sections_render_under_the_templates_titles_in_its_order():
    out = instructions.build({"sections": LISTED})
    text = out["text"]
    assert out["source"] == "sections_by_kind"
    heads = [line for line in text.splitlines() if line.startswith("## ")]
    assert heads == [
        "## The agent's role",
        "## Scenario",
        "## Inputs and systems",
        "## Steps (SOP)",
        "## Rules and policies",
        "## Decision points",
    ]
    # The tools section renders its prose; the tool list is the environment's to offer (never named in the text).
    assert "Investigation case manager, posted ledger and reversals" in text
    tools_body = text.split("## Inputs and systems\n", 1)[1].split("\n\n## ", 1)[0]
    assert (
        "case.accept" not in tools_body
        and "route.send" not in tools_body
        and "ledger.list" not in tools_body
    )
    assert "SOP INV-01 v1 (primary): Escalated investigation" in text
    assert "SOP ROUTE-FALLBACK v1 (conditional). Applies when the destination rejects" in text
    assert "- Rule ESC-02 v1: Standard escalation" in text
    assert "Step 4 → ESC-02 → ROUTE-FALLBACK → record: H02 receipt" in text


def test_cases_rubric_and_private_sections_never_reach_the_agent():
    # A key inside an agent section is kept out by the template join (template_v2.join blocks the task), never dropped
    # by its name here (RL Gym review D1.3).
    text = instructions.build({"sections": LISTED})["text"]
    for hidden in ("I01-01", "H02 accepted", "c1", "SECRET", "Test cases", "Rubric"):
        assert hidden not in text


def test_the_same_payload_always_gives_the_same_hash():
    assert (
        instructions.build({"sections": LISTED})["sha256"]
        == instructions.build({"sections": LISTED})["sha256"]
    )


def test_found_by_kind_not_key():
    assert sections.find(LISTED, "tools")["tools"][1] == {"operation_id": "ledger.list"}
    assert sections.find(LISTED, "rubric")["criteria"][0]["id"] == "c1"
    assert [c["text"] for c in sections.all_of(LISTED, "task")][:2] == [
        "Act as a Level 2 investigator.",
        "Investigate an escalated funds-movement pattern.",
    ]
    assert environment.task_tools({"sections": LISTED}) == {
        "case.accept",
        "ledger.list",
        "route.send",
    }
    assert reference.offered({"sections": LISTED}) == {"case.accept", "ledger.list", "route.send"}


def test_keyed_sections_fall_back_to_their_kinds_and_return_the_same_objects():
    s3, s4, s7 = {"tools": ["a"]}, {"statePolicies": []}, {"criteria": []}
    keyed = {"S3": s3, "S4": s4, "S7": s7}
    assert sections.find(keyed, "tools") is s3
    assert sections.find(keyed, "rules") is s4
    assert sections.find(keyed, "rubric") is s7
    assert sections.find(keyed, "sop") is None and sections.find_dict(keyed, "procedure") == {}


def test_unknown_kinds_and_duplicate_keys_are_refused_not_dropped():
    bad = [
        {"key": "x", "title": "X", "kind": "mystery", "content": {"text": "t"}},
        {"key": "a", "title": "A", "kind": "task", "content": {"text": "t"}},
        {"key": "a", "title": "A2", "kind": "task", "content": {"text": "t"}},
    ]
    with pytest.raises(GymError) as e:
        instructions.build({"sections": bad})
    assert (
        "unknown kind 'mystery'" in e.value.message
        and "duplicate section keys: a" in e.value.message
    )


def test_a_listed_payload_with_only_private_kinds_has_no_instructions():
    with pytest.raises(GymError):
        instructions.build({"sections": [LISTED[6], LISTED[7]]})
