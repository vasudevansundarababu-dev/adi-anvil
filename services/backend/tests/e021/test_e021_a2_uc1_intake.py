"""contracts-e022 addendum A2 (UC1) through Authoring's real export intake, on a disposable, fully migrated PostgreSQL
(never the stack's): a kinds-v2 template with regulations, a table and Applicable rules, and a v1.3 library revision.
The task imports ready, and the agent's text lists the regulations and the table and writes each cited rule as a line;
a cited note the agent may not see, an answer-form value, or a table missing from the revision blocks the task.
Run as test_e021_content_store.py says (E021_DB=1). Synthetic, neutral content."""

import copy
import uuid

from test_e021_export_v2 import (  # noqa: F401
    FORGE,
    PROFILE,
    RUBRIC,
    activate,
    app,
    case,
    envelope,
    export,
    owner,
    rows,
    ws,
)

from anvil.rlgym.projects import service as projects
from anvil.rlgym.runs import instructions

A2 = copy.deepcopy(PROFILE)
A2["sectionKinds"] = "adi.section-kinds.v2"
A2["sections"] = [
    *A2["sections"],
    {"key": "policies", "title": "Rules and policies", "kind": "rules", "level": "project"},
    {"key": "regulations", "title": "Regulations", "kind": "regulations", "level": "project"},
    {
        "key": "escalation_matrix",
        "title": "Escalation matrix",
        "kind": "table",
        "level": "project",
        "fields": [
            {"key": "code", "type": "text", "label": "Code"},
            {"key": "route_to", "type": "text", "label": "Route to"},
        ],
    },
    {
        "key": "applicable_rules",
        "title": "Applicable rules",
        "kind": "rules",
        "level": "task",
        "fields": [
            {
                "key": "rules",
                "type": "policy_citation",
                "label": "Applicable rules",
                "visibility": "author_and_agent",
            }
        ],
    },
    {
        "key": "outcome",
        "title": "Your answer",
        "kind": "output",
        "level": "task",
        "fields": [
            {
                "key": "decision",
                "type": "pick_list",
                "label": "Decision",
                "visibility": "author_and_agent",
                "role": "output",
            }
        ],
    },
]
CITE = {
    "ruleId": "RT-07",
    "ruleVersion": 2,
    "locator": "Escalation policy, §4",
    "quote": "Route to the backup queue.",
}


def library_v13(tables=True):
    return {
        "schema_version": "adi.utility.policy-library.v1.3",
        "library_id": "plx-a2",
        "documents": [{"document_id": "D-A2", "document_version": 1, "title": "Escalation policy"}],
        "rules": [
            {
                "rule_id": "RT-07",
                "title": "Fallback routing",
                "versions": [
                    {"version": 2, "text": "Route to the backup queue.", "text_sha256": "b" * 64}
                ],
            }
        ],
        "sops": [
            {
                "sop_id": "INV-01",
                "version": 1,
                "title": "Escalated investigation",
                "text": "Scope, review, route.",
            },
            {"sop_id": "ROUTE-FALLBACK", "version": 1, "title": "Backup queue", "text": "Use H03."},
        ],
        "regulations": [
            {
                "regulation_id": "REG-1",
                "title": "31 CFR 1020.320",
                "jurisdiction": "US",
                "version": "current",
                "issuer": "FinCEN",
                "status": "Published",
                "source": "eCFR",
                "by_reference": True,
                "approved_by_role": "pm",
                "approved_at": "2026-12-01T10:00:00Z",
            }
        ],
        "tables": [
            {
                "table_key": "escalation_matrix",
                "title": "Escalation matrix",
                "version": 1,
                "columns": [
                    {"key": "code", "label": "Code", "type": "text"},
                    {"key": "route_to", "label": "Route to", "type": "text"},
                ],
                "rows": [{"code": "ESC-1", "route_to": "FIU"}],
                "approved_by_role": "pm",
                "approved_at": "2026-12-01T10:00:00Z",
            }
        ]
        if tables
        else [],
    }


def entry(o, pid, sections=None, tables=True):
    profile = o.add(
        envelope(
            "profile",
            f"{pid}.us",
            1,
            {
                "entity": "Next Bank US",
                "time_zone": "America/New_York",
                "queues": [{"queue_id": "H02"}],
            },
        )
    )
    library = o.add(
        envelope("library_revision", f"plx-a2-{uuid.uuid4().hex[:6]}", 1, library_v13(tables))
    )
    tid = str(uuid.uuid4())
    body = {
        "sections": sections
        or {
            "problem": {"title": "Triage ALERT-7", "scenario": "Cash deposits."},
            "applicable_rules": {"rules": [CITE]},
        },
        "primary_sop": "INV-01",
        "conditional_sops": ["ROUTE-FALLBACK"],
        "decision_points": [
            {"step": 4, "rule_id": "RT-07", "sop_id": "ROUTE-FALLBACK", "record": ["receipt"]}
        ],
        "profile": {"key": "us", "version": 1},
    }
    return {
        "task": envelope("task", tid, 1, body),
        "task_cases": envelope("task_cases", f"{tid}.cases", 1, {"cases": [case("C-01")]}),
        "rubric": envelope("rubric", f"{tid}.rubric", 1, RUBRIC),
        "pins": {
            "library_revision": library,
            "profiles": [profile],
            "environment": {"id": "aml-engine", "version": 1},
            "dataset": {"alias": "aml-cases", "version": 3},
        },
    }


def receive(w, o, **kw):
    t = activate(w, template_id=f"tpl-a2-{uuid.uuid4().hex[:6]}", profile=A2)
    pid = "prj_" + uuid.uuid4().hex[:12]
    with app(w) as c:
        receipt = projects.receive_export(c, w, FORGE, pid, export(pid, t, [entry(o, pid, **kw)]))
        c.commit()
        imp = rows(
            c, "SELECT * FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s", w, pid
        )[0]
        actor = rows(
            c,
            "SELECT content FROM projects.task_payloads WHERE workspace_id=%s AND package_sha256=%s "
            "AND part='actor'",
            w,
            imp["package_sha256"],
        )
    return receipt, imp, (actor[0]["content"] if actor else None)


def test_a_uc1_shaped_task_on_a_v1_3_revision_imports_ready_and_lists_what_the_agent_reads(
    ws,  # noqa: F811
    owner,  # noqa: F811
):
    receipt, imp, actor = receive(ws, owner)
    assert receipt["blocked"] == [] and imp["state"] == "ready", imp["state_reason"]
    text = instructions.build(actor)["text"]
    assert (
        "Regulations in force:\n- 31 CFR 1020.320 (regulation REG-1, US, version current)" in text
    )
    assert "Table Escalation matrix (table escalation_matrix, version 1)" in text
    assert '- Rule RT-07 v2 (Escalation policy, §4): "Route to the backup queue."' in text
    # The rows and the regulation's source stay with the environment's reads; the answer form isn't the agent's text.
    assert "FIU" not in text and "eCFR" not in text and "Your answer" not in text


def test_a_cited_note_or_an_answer_form_value_blocks_the_task(ws, owner):  # noqa: F811
    noted = {
        "problem": {"title": "T", "scenario": "S"},
        "applicable_rules": {"rules": [{**CITE, "rationale": "Matches the alert."}]},
    }
    receipt, imp, _ = receive(ws, owner, sections=noted)
    assert imp["state"] == "blocked" and {b["reason"] for b in receipt["blocked"]} == {
        "TASK_SECTIONS_INVALID"
    }
    assert "cited rule 1 carries rationale, which the agent may not see" in imp["state_reason"]
    answered = {
        "problem": {"title": "T", "scenario": "S"},
        "applicable_rules": {"rules": [CITE]},
        "outcome": {"decision": "escalate"},
    }
    receipt, imp, _ = receive(ws, owner, sections=answered)
    assert imp["state"] == "blocked"
    assert "field outcome.decision is an answer-form field (role output)" in imp["state_reason"]


def test_a_table_missing_from_the_pinned_revision_blocks_the_task(ws, owner):  # noqa: F811
    receipt, imp, _ = receive(ws, owner, tables=False)
    assert imp["state"] == "blocked"
    assert (
        "the template's table escalation_matrix is not in the pinned library revision"
        in imp["state_reason"]
    )
