"""contracts-e022 addendum A2 (UC1; draft 3 approved by the owner, 1 Dec): the RL Gym's part.
- Kinds v2 (R1): `sectionKinds` names the vocabulary; `regulations` and `table` are project-level built-ins, filled from
  the task's pinned library revision, never from the task body. A v1 form using either is refused.
- Library v1.3 at intake (R2); the agent's text lists the regulations and tables (R5 a).
- Applicable rules (R6): each cited rule rendered as a line; only agent-visible sub-fields; a rule version in the pinned
  revision.
- R7: a task carrying a value for an answer-form field (role output) is blocked, never shown.
Neutral, UC1-shaped synthetic data."""

import copy

from test_rlgym_e021_template_v2_unit import PROFILE as BASE

from anvil.rlgym.catalog import template_v2
from anvil.rlgym.runs import content
from anvil.rlgym.runs import sections as by_kind


def field(key, label, visibility="author_and_agent", **extra):
    return {
        "key": key,
        "type": extra.pop("type", "long_text"),
        "label": label,
        "visibility": visibility,
        **extra,
    }


COLUMNS = [
    {"key": k, "type": "text", "label": k.title()}
    for k in ("code", "trigger", "condition", "route_to", "urgency", "due", "authority", "sop")
]
PROFILE = {
    **copy.deepcopy(BASE),
    "sectionKinds": "adi.section-kinds.v2",
    "sections": [
        {
            "key": "task",
            "title": "The task",
            "kind": "task",
            "level": "task",
            "fields": [field("title", "Title"), field("scenario", "Scenario")],
        },
        {"key": "policies", "title": "Rules and policies", "kind": "rules", "level": "project"},
        {"key": "regulations", "title": "Regulations", "kind": "regulations", "level": "project"},
        {
            "key": "escalation_matrix",
            "title": "Escalation matrix",
            "kind": "table",
            "level": "project",
            "fields": COLUMNS,
        },
        {
            "key": "applicable_rules",
            "title": "Applicable rules",
            "kind": "rules",
            "level": "task",
            "fields": [field("rules", "Applicable rules", type="policy_citation")],
        },
        {
            "key": "outcome",
            "title": "Your answer",
            "kind": "output",
            "level": "task",
            "fields": [
                field("decision", "Decision", role="output", type="pick_list"),
                field("evidence_ids", "Evidence", role="output", type="long_text"),
            ],
        },
    ],
}
PROFILE["titleField"] = "task.title"
LIBRARY = {
    "schema_version": "adi.utility.policy-library.v1.3",
    "documents": [{"document_id": "D-1", "document_version": 2, "title": "AML escalation policy"}],
    "rules": [
        {
            "rule_id": "R-ESC",
            "versions": [{"version": 3, "text": "Escalate when...", "text_sha256": "a" * 64}],
        }
    ],
    "regulations": [
        {
            "regulation_id": "REG-1",
            "title": "31 CFR 1020.320, Reports of suspicious transactions",
            "jurisdiction": "US",
            "version": "current",
            "issuer": "FinCEN",
            "status": "Published",
            "source": "eCFR",
            "by_reference": True,
        }
    ],
    "tables": [
        {
            "table_key": "escalation_matrix",
            "title": "Escalation matrix",
            "version": 2,
            "columns": [{"key": c["key"], "label": c["label"], "type": "text"} for c in COLUMNS],
            "rows": [{"code": "ESC-1", "trigger": "Structuring", "route_to": "FIU"}],
        }
    ],
}
CITE = {
    "ruleId": "R-ESC",
    "ruleVersion": 3,
    "locator": "AML escalation policy, §4.2",
    "quote": "Escalate structuring alerts to the FIU within one day.",
}
TASK = {
    "sections": {
        "task": {"title": "Triage ALERT-7", "scenario": "Cash deposits under the threshold."},
        "applicable_rules": {"rules": [CITE]},
    }
}


def join(task=TASK, library=LIBRARY, profile=PROFILE):
    return template_v2.join(profile, copy.deepcopy(task), copy.deepcopy(library))


# --- R1: kinds v2 at activation --------------------------------------------------------------------------------------


def test_a_v2_form_with_regulations_and_a_table_activates():
    assert template_v2.profile_problems(PROFILE) == []
    # Forms from before A2 (no sectionKinds) read as v1, unchanged.
    assert template_v2.profile_problems(BASE) == []
    assert template_v2.profile_problems({**BASE, "sectionKinds": "adi.section-kinds.v1"}) == []


def test_a_form_that_declares_v1_but_uses_a_new_kind_is_refused():
    v1 = {**PROFILE, "sectionKinds": "adi.section-kinds.v1"}
    why = template_v2.profile_problems(v1)
    assert (
        "section regulations is a regulations section, which adi.section-kinds.v1 doesn't have (declare "
        "adi.section-kinds.v2)" in why
    )
    assert any(w.startswith("section escalation_matrix is a table section") for w in why)
    del v1["sectionKinds"]  # absent is v1
    assert any(
        "which adi.section-kinds.v1 doesn't have" in w for w in template_v2.profile_problems(v1)
    )


def test_the_new_kinds_are_project_level_and_shaped():
    secs = copy.deepcopy(PROFILE["sections"])
    secs[3] = {**secs[3], "level": "task"}
    secs[2] = {**secs[2], "level": "template"}
    secs.append(
        {"key": "more_regulations", "title": "More", "kind": "regulations", "level": "project"}
    )
    secs.append({"key": "empty_table", "title": "Empty", "kind": "table", "level": "project"})
    why = template_v2.profile_problems({**PROFILE, "sections": secs})
    assert "section escalation_matrix: a table section is project level" in why
    assert "section regulations: a regulations section is project level" in why
    assert "a template has at most one regulations section" in why
    assert "section empty_table: a table declares its columns as fields (at least one)" in why
    # A table's columns carry no visibility; every other field still must.
    assert not any("escalation_matrix.code has visibility" in w for w in why)


def test_an_unknown_vocabulary_is_refused_once():
    why = template_v2.profile_problems({**PROFILE, "sectionKinds": "adi.section-kinds.v9"})
    assert why == [
        "authoring_profile.sectionKinds 'adi.section-kinds.v9' is not one the RL Gym reads "
        "(adi.section-kinds.v1, adi.section-kinds.v2)"
    ]


def test_a_listed_payload_may_carry_the_new_kinds():
    secs = [
        {"key": "regulations", "title": "R", "kind": "regulations", "content": {"regulations": []}},
        {"key": "m", "title": "M", "kind": "table", "content": {"table": {"table_key": "m"}}},
    ]
    assert by_kind.problems(secs) == []


# --- R2 / R5: v1.3, and the agent's text lists regulations and tables -------------------------------------------------


def test_library_v1_3_is_read_at_intake_and_g5_still_gates_the_engine():
    assert "adi.utility.policy-library.v1.3" in template_v2.LIBRARY_FORMATS
    v13 = {"schema_version": "adi.utility.policy-library.v1.3"}
    assert content.library_problem(v13, {"format": "adi.utility.policy-library.v1.3"}) is None
    assert "isn't 'adi.utility.policy-library.v1.2' or an earlier minor" in content.library_problem(
        v13, {"format": "adi.utility.policy-library.v1.2"}
    )
    # R2 (a): a revision without the new parts stays v1.2, which a v1.3 engine still reads.
    assert (
        content.library_problem(
            {"schema_version": "adi.utility.policy-library.v1.2"},
            {"format": "adi.utility.policy-library.v1.3"},
        )
        is None
    )


def test_the_agent_text_lists_the_regulations_and_names_the_table():
    sections, problems = join()
    assert problems == []
    by_key = {s["key"]: s for s in sections}
    assert by_key["regulations"]["content"] == {
        "regulations": [
            {
                "regulation_id": "REG-1",
                "title": "31 CFR 1020.320, Reports of suspicious transactions",
                "jurisdiction": "US",
                "version": "current",
            }
        ]
    }
    assert by_key["escalation_matrix"]["content"] == {
        "table": {"table_key": "escalation_matrix", "title": "Escalation matrix", "version": 2}
    }
    text = by_kind.render(sections)
    assert (
        "## Regulations\nRegulations in force:\n- 31 CFR 1020.320, Reports of suspicious transactions "
        "(regulation REG-1, US, version current)" in text
    )
    assert (
        "## Escalation matrix\nTable Escalation matrix (table escalation_matrix, version 2)" in text
    )
    # Rows and regulation text stay with the environment; nothing about the answer form reaches the text.
    assert "Structuring" not in text and "Your answer" not in text and "eCFR" not in text


def test_a_template_table_or_regulations_missing_from_the_revision_blocks_the_task():
    lib = {**LIBRARY, "tables": [], "regulations": []}
    _, problems = join(library=lib)
    assert (
        "the template's table escalation_matrix is not in the pinned library revision" in problems
    )
    assert (
        "the template's regulations section regulations has no regulations in the pinned library revision"
        in problems
    )
    older = {k: v for k, v in LIBRARY.items() if k not in ("tables", "regulations")}
    assert len(join(library={**older, "schema_version": "adi.utility.policy-library.v1.2"})[1]) == 2


# --- R6: Applicable rules ----------------------------------------------------------------------------------------


def test_each_cited_rule_is_a_line_without_its_hash():
    sections, problems = join()
    assert problems == []
    text = by_kind.render(sections)
    assert (
        '## Applicable rules\nApplicable rules:\n- Rule R-ESC v3 (AML escalation policy, §4.2): "Escalate '
        'structuring alerts to the FIU within one day."'
    ) in text
    assert (
        "ruleId" not in text
        and "textSha256" not in text
        and "{" not in text.split("## Applicable rules")[1]
    )


def test_a_cited_rule_carrying_a_note_the_agent_may_not_see_blocks_the_task():
    noted = {
        **TASK,
        "sections": {
            **TASK["sections"],
            "applicable_rules": {
                "rules": [
                    {**CITE, "rationale": "Matches the alert pattern.", "textSha256": "a" * 64}
                ]
            },
        },
    }
    _, problems = join(task=noted)
    assert problems == [
        "field applicable_rules.rules: cited rule 1 carries rationale, textSha256, which the agent may "
        "not see"
    ]
    # A template that makes the note agent-visible (itemFields, the KYC Judgment C4 pattern) shows it.
    prof = copy.deepcopy(PROFILE)
    prof["sections"][4]["fields"][0]["itemFields"] = [
        {"key": "rationale", "visibility": "author_and_agent"},
        {"key": "textSha256", "visibility": "author_and_agent"},
    ]
    sections, problems = join(task=noted, profile=prof)
    assert problems == []
    line = by_kind.render(sections).split("Applicable rules:\n")[1].splitlines()[0]
    assert line.endswith(". Why: Matches the alert pattern.") and "a" * 64 not in line
    # ...and itemFields can hide a default one too.
    prof["sections"][4]["fields"][0]["itemFields"] = [
        {"key": "quote", "visibility": "private_reference"}
    ]
    assert join(profile=prof)[1] == [
        "field applicable_rules.rules: cited rule 1 carries quote, which the agent may not see"
    ]


def test_a_cited_rule_version_must_be_in_the_pinned_revision():
    for cite, why in (
        ({**CITE, "ruleVersion": 9}, "rule R-ESC v9 is not in the pinned library revision"),
        ({**CITE, "ruleId": "R-NONE"}, "rule R-NONE v3 is not in the pinned library revision"),
        ({"locator": "x"}, "cited rule 1 names no ruleId and ruleVersion"),
    ):
        task = {**TASK, "sections": {**TASK["sections"], "applicable_rules": {"rules": [cite]}}}
        assert join(task=task)[1] == [f"field applicable_rules.rules: {why}"]
    task = {**TASK, "sections": {**TASK["sections"], "applicable_rules": {"rules": "R-ESC"}}}
    assert join(task=task)[1] == [
        "field applicable_rules.rules is a policy_citation field; its value is a list of "
        "cited rules"
    ]


# --- R7 -----------------------------------------------------------------------------------------------------------


def test_a_value_for_an_answer_form_field_blocks_the_task_and_is_never_shown():
    leaked = {**TASK, "sections": {**TASK["sections"], "outcome": {"decision": "escalate"}}}
    sections, problems = join(task=leaked)
    assert problems == [
        "field outcome.decision is an answer-form field (role output); a task never carries its value"
    ]
    # An empty one carries nothing.
    sections, problems = join(
        task={**TASK, "sections": {**TASK["sections"], "outcome": {"decision": ""}}}
    )
    assert problems == [] and "outcome" not in {s["key"] for s in sections}
