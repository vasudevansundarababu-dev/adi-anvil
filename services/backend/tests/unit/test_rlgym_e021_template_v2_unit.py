"""E-021 / RL Gym review A1: a template v2 activation's authoring profile, and the join of a v2 task with it. Known
cases on a neutral, UC2-shaped template (synthetic data): titles, order and kinds from the template; the text from the
task; private or undeclared fields block the task instead of being dropped; the primary SOP in full and each conditional
SOP with when it applies (agreed with Authoring, 30 Nov); the rubric kept within the template's declared scale."""

from anvil.rlgym.catalog import template_v2
from anvil.rlgym.runs import instructions


def field(key, label, visibility="author_and_agent"):
    return {"key": key, "type": "long_text", "label": label, "visibility": visibility}


PROFILE = {
    "schemaVersion": "praxis.template_profile.v2",
    "profileId": "neutral-investigation",
    "version": 1,
    "titleField": "problem.title",
    "sections": [
        {
            "key": "problem",
            "title": "The problem",
            "kind": "task",
            "level": "task",
            "fields": [
                field("title", "Title"),
                field("scenario", "Scenario"),
                field("reviewer_note", "Reviewer note", "private_reference"),
            ],
        },
        {
            "key": "systems",
            "title": "Inputs and systems",
            "kind": "tools",
            "level": "template",
            "content": {"text": "Case manager and routing queues with receipts."},
        },
        {
            "key": "bank",
            "title": "Bank profile",
            "kind": "profile",
            "level": "project",
            "fields": [
                field("entity", "Entity"),
                field("internal_limits", "Limits", "private_reference"),
            ],
        },
        {"key": "env_data", "title": "Environment and data", "kind": "inputs", "level": "project"},
        {"key": "policies", "title": "Rules and policies", "kind": "rules", "level": "project"},
        {"key": "sops", "title": "Steps (SOP)", "kind": "sop", "level": "project"},
        {
            "key": "branches",
            "title": "Decision points",
            "kind": "procedure",
            "level": "task",
            "fields": [field("notes", "Notes")],
        },
        {"key": "cases", "title": "Test cases", "kind": "cases", "level": "task"},
        {"key": "rubric", "title": "Rubric", "kind": "rubric", "level": "task"},
    ],
    "declaredScale": {
        "kind": "all_or_zero",
        "criteria": 2,
        "pointsEach": 50,
        "total": 100,
        "passMark": 75,
        "criticalFailures": [{"id": "missed_routing", "text": "Missed mandatory routing"}],
    },
    "graderKinds": ["field_match", "trace", "state"],
    "outputContract": {
        "type": "object",
        "properties": {"decision": {"enum": ["escalate", "close"]}},
    },
}
LIBRARY = {
    "schema_version": "adi.utility.policy-library.v1.2",
    "documents": [
        {
            "document_id": "D-1",
            "document_version": 2,
            "title": "Escalation policy",
            "kind": "policy",
        }
    ],
    "rules": [
        {"rule_id": "ESC-02", "title": "Standard escalation"},
        {"rule_id": "RT-07", "title": "Fallback routing"},
    ],
    "sops": [
        {
            "sop_id": "INV-01",
            "version": 1,
            "title": "Escalated investigation",
            "text": "1. Accept and scope the case.\n2. Review the ledger.\n3. Route the case.",
        },
        {
            "sop_id": "ROUTE-FALLBACK",
            "version": 1,
            "title": "Route to the backup queue",
            "text": "Use H03.",
        },
    ],
}
BOUND = {
    "id": "prj_a.india",
    "version": "1",
    "body": {
        "entity": "Next Bank India",
        "internal_limits": "SECRET-LIMIT",
        "time_zone": "Asia/Kolkata",
    },
}
TASK = {
    "sections": {
        "problem": {
            "title": "Investigate INV-101",
            "scenario": "An escalated funds-movement pattern.",
        },
        "branches": {"notes": "Record each receipt."},
    },
    "primary_sop": "INV-01",
    "conditional_sops": ["ROUTE-FALLBACK"],
    "decision_points": [
        {"step": 3, "rule_id": "ESC-02"},
        {"step": 4, "rule_id": "RT-07", "sop_id": "ROUTE-FALLBACK", "record": ["H02 receipt"]},
    ],
    "profile": {"key": "india", "version": 1},
}


def test_a_valid_profile_and_refusals_have_no_problems():
    assert template_v2.profile_problems(PROFILE) == [] and template_v2.profile_problems(None) == []
    assert (
        template_v2.refuse_problems(
            [{"operation_id": "rating.change", "reason": "Level 2 may not"}]
        )
        == []
    )
    assert template_v2.refuse_problems([{"operation_id": "rating.change"}]) == [
        "refuse rating.change: a reason is required"
    ]


def test_a_malformed_profile_is_refused_with_every_reason():
    bad = {
        **PROFILE,
        "schemaVersion": "v1",
        "titleField": "problem.nope",
        "sections": [
            *PROFILE["sections"][:2],
            {"key": "Bad Key", "title": "", "kind": "task", "level": "task"},
            {"key": "x", "title": "X", "kind": "mystery", "level": "team", "content": {"a": 1}},
            {**PROFILE["sections"][0]},
        ],
        "declaredScale": {**PROFILE["declaredScale"], "passMark": 120},
    }
    why = template_v2.profile_problems(bad)
    assert "authoring_profile.schemaVersion must be praxis.template_profile.v2" in why
    assert "section key 'Bad Key' is not lower_snake" in why
    assert any("unknown kind 'mystery'" in w for w in why) and any("level 'team'" in w for w in why)
    assert "section x: only a template-level section carries content" in why
    assert "repeated section keys: problem" in why
    assert any("titleField" in w for w in why) and any("pass mark" in w for w in why)


def test_the_join_follows_the_template_and_renders_the_agreed_sop_lines():
    sections, problems = template_v2.join(PROFILE, TASK, LIBRARY, BOUND)
    assert problems == []
    assert [s["title"] for s in sections] == [
        "The problem",
        "Inputs and systems",
        "Bank profile",
        "Rules and policies",
        "Steps (SOP)",
        "Decision points",
    ]
    text = instructions.build(
        {"schema": "rlgym.task-actor.v2", "sections": sections, "task": TASK}
    )["text"]
    assert text.startswith(
        "## The problem\nTitle: Investigate INV-101\nScenario: An escalated funds-movement pattern."
    )
    assert (
        "Entity: Next Bank India" in text
        and "SECRET-LIMIT" not in text
        and "Asia/Kolkata" not in text
    )
    assert "Policy documents in force:\n- Escalation policy (document D-1, version 2)" in text
    # The primary SOP in full; the conditional SOP as id, title and when it applies (its decision point's rule).
    assert (
        "SOP INV-01 v1 (primary): Escalated investigation\n  1. Accept and scope the case." in text
    )
    assert (
        "SOP ROUTE-FALLBACK v1 (conditional): Route to the backup queue. Applies when rule RT-07 "
        "(Fallback routing) applies at step 4"
    ) in text
    assert "Use H03." not in text
    assert (
        "Notes: Record each receipt." in text
        and "- 4 → RT-07 → ROUTE-FALLBACK → record: H02 receipt" in text
    )
    for hidden in ("Test cases", "Rubric", "Environment and data"):
        assert hidden not in text
    assert template_v2.title_of(PROFILE, TASK) == "Investigate INV-101"


def test_private_or_undeclared_fields_and_unknown_references_block_the_task():
    task = {
        **TASK,
        "sections": {
            **TASK["sections"],
            "problem": {**TASK["sections"]["problem"], "reviewer_note": "x", "secret": "y"},
            "rubric": {"criteria": []},
            "nope": {"a": 1},
        },
        "conditional_sops": ["ROUTE-FALLBACK", "ESC-99"],
        "decision_points": [{"step": 4, "rule_id": "RT-99", "sop_id": "INV-01"}],
    }
    _, problems = template_v2.join(PROFILE, task, LIBRARY, BOUND)
    assert (
        "field problem.reviewer_note is private_reference in the template; it can't be in the agent's part"
        in problems
    )
    assert "field problem.secret is not declared by the template" in problems
    assert "section rubric is a rubric section; it can't be in the agent's part" in problems
    assert "section nope is not a task-level section of the template" in problems
    assert "conditional SOP ESC-99 is not in the pinned library revision" in problems
    assert (
        "conditional SOP ROUTE-FALLBACK has no decision point that says when it applies" in problems
    )
    assert (
        "decision point at step 4 names rule RT-99, not in the pinned library revision" in problems
    )
    assert (
        "decision point at step 4 names SOP INV-01, which the task doesn't list as conditional"
        in problems
    )


def test_project_content_the_export_doesnt_carry_is_never_dropped_in_silence():
    profile = {
        **PROFILE,
        "sections": [
            *PROFILE["sections"],
            {
                "key": "constraints",
                "title": "Constraints",
                "kind": "constraints",
                "level": "project",
                "fields": [field("limits", "Limits")],
            },
        ],
    }
    _, problems = template_v2.join(profile, TASK, LIBRARY, BOUND)
    assert problems == [
        "the template's project section constraints (constraints) has agent-visible fields, but the "
        "task carries no content for it (project_sections)"
    ]


def rubric(**over):
    base = {
        "criteria": [
            {
                "criterion_id": c,
                "text": c,
                "points": 50,
                "award": "all_or_zero",
                "grader": {"kind": "field_match"},
            }
            for c in ("verify", "route")
        ],
        "pass_mark": 75,
        "critical_failures": [
            {
                "id": "missed_routing",
                "text": "Missed mandatory routing",
                "grader": {"kind": "trace"},
            }
        ],
        "declared_scale": {
            "kind": "all_or_zero",
            "criteria": 2,
            "points_each": 50,
            "total": 100,
            "pass_mark": 75,
            "critical_failures": [{"id": "missed_routing", "text": "Missed mandatory routing"}],
        },
    }
    return {**base, **over}


def test_a_rubric_must_keep_its_templates_declared_scale():
    assert template_v2.rubric_within_scale(rubric(), PROFILE) == []
    assert template_v2.rubric_within_scale(rubric(declared_scale=None), PROFILE) == [
        "the rubric states no declared_scale"
    ]
    other = rubric(declared_scale={**rubric()["declared_scale"], "pass_mark": 50})
    assert template_v2.rubric_within_scale(other, PROFILE) == [
        "the rubric's declared_scale differs from its template's"
    ]
    # The template's camelCase is never read from the rubric (each side has its own spelling).
    camel = rubric(
        declared_scale={
            "kind": "all_or_zero",
            "criteria": 2,
            "pointsEach": 50,
            "total": 100,
            "passMark": 75,
            "criticalFailures": [{"id": "missed_routing", "text": "Missed mandatory routing"}],
        }
    )
    assert template_v2.rubric_within_scale(camel, PROFILE) == [
        "the rubric's declared_scale differs from its template's"
    ]
    drift = rubric(
        pass_mark=50,
        critical_failures=[],
        criteria=[
            {**rubric()["criteria"][0], "points": 60, "award": "anchored"},
            rubric()["criteria"][1],
        ],
    )
    why = template_v2.rubric_within_scale(drift, PROFILE)
    assert "the template's scale is all_or_zero; the rubric also awards anchored" in why
    assert "the template gives each criterion 50 points; not so: verify" in why
    assert "the rubric's points add up to 110, not the template's total 100" in why
    assert "the rubric passes at 50, not the template's 75" in why
    assert "the rubric leaves out the template's critical failures missed_routing" in why


def test_the_output_contract_and_grader_kinds_are_read_from_the_profile():
    assert template_v2.decision_values(PROFILE) == ["escalate", "close"]
    assert template_v2.grader_kinds(PROFILE) == {"field_match", "trace", "state"}
    assert template_v2.decision_values({}) is None and template_v2.grader_kinds({}) is None


def test_a_profile_shows_its_name_and_entity_and_only_its_declared_agent_fields():
    """Agreed with Authoring (its View as agent): the name and entity always; other parts only when the template declares
    them agent-visible; private parts never."""
    bound = {
        "id": "prj_a.india",
        "version": "1",
        "body": {
            "name": "Next Bank India operating profile",
            "entity": "Next Bank India",
            "internal_limits": "SECRET",
            "queues": [{"queue_id": "Q-PROFILE-ONLY"}],
        },
    }
    sections, problems = template_v2.join(PROFILE, TASK, LIBRARY, bound)
    bank = next(s for s in sections if s["kind"] == "profile")
    assert problems == [] and bank["fields"] == [
        {"label": "Profile", "value": "Next Bank India operating profile"},
        {"label": "Entity", "value": "Next Bank India"},
    ]
    bare = {
        **PROFILE,
        "sections": [
            {**s, "fields": None} if s["key"] == "bank" else s for s in PROFILE["sections"]
        ],
    }
    sections, _ = template_v2.join(bare, TASK, LIBRARY, bound)
    text = instructions.build({"sections": sections})["text"]
    assert (
        "Profile: Next Bank India operating profile" in text and "Entity: Next Bank India" in text
    )
    assert "SECRET" not in text and "Q-PROFILE-ONLY" not in text


def test_project_sections_carry_the_projects_own_agent_visible_values_in_the_templates_order():
    """Authoring (30 Nov): the task body's project_sections [{key, title, kind, version, values}] hold only the fields the
    template declares agent-visible, for project-level sections without a built-in screen."""
    constraints = {
        "key": "constraints",
        "title": "Operating constraints",
        "kind": "constraints",
        "level": "project",
        "fields": [
            field("limits", "Limits"),
            field("notes", "Internal notes", "private_reference"),
        ],
    }
    profile = {
        **PROFILE,
        "sections": [*PROFILE["sections"][:2], constraints, *PROFILE["sections"][2:]],
    }
    task = {
        **TASK,
        "project_sections": [
            {
                "key": "constraints",
                "title": "Operating constraints",
                "kind": "constraints",
                "version": 2,
                "values": {"limits": "Escalate within one business day"},
            }
        ],
    }
    sections, problems = template_v2.join(profile, task, LIBRARY, BOUND)
    assert problems == []
    assert [s["title"] for s in sections][:4] == [
        "The problem",
        "Inputs and systems",
        "Operating constraints",
        "Bank profile",
    ]
    text = instructions.build({"sections": sections})["text"]
    assert "## Operating constraints\nLimits: Escalate within one business day" in text
    # Authoring always sends each such section at its confirmed version; an optional field left empty sends values {}:
    # nothing is rendered for it and the task isn't blocked.
    empty = {
        **TASK,
        "project_sections": [
            {
                "key": "constraints",
                "title": "Operating constraints",
                "kind": "constraints",
                "version": 1,
                "values": {},
            }
        ],
    }
    sections, problems = template_v2.join(profile, empty, LIBRARY, BOUND)
    assert problems == [] and "Operating constraints" not in [s["title"] for s in sections]
    bad = {
        **TASK,
        "project_sections": [
            {
                "key": "constraints",
                "title": "Other",
                "kind": "constraints",
                "values": {"notes": "x", "extra": "y"},
            },
            {"key": "bank", "title": "Bank profile", "kind": "profile", "values": {}},
        ],
    }
    _, problems = template_v2.join(profile, bad, LIBRARY, BOUND)
    assert "project section constraints: its title or kind differs from the template's" in problems
    assert (
        "field constraints.notes is private_reference in the template; it can't be in the agent's part"
        in problems
    )
    assert "field constraints.extra is not declared by the template" in problems
    assert (
        "project section 'bank' is not a project-level section of the template that carries values"
        in problems
    )


def test_draft_3_scale_rules():
    """contracts-e022 draft 3 §1: no weighted scale; the template's critical failures may be plain strings, numbered by
    their place (CF1, CF2…), and the rubric's declared_scale must state them so."""
    weighted = {**PROFILE, "declaredScale": {**PROFILE["declaredScale"], "kind": "weighted"}}
    assert any(
        "declared scale kind 'weighted'" in w for w in template_v2.profile_problems(weighted)
    )
    plain = {
        **PROFILE,
        "declaredScale": {
            **PROFILE["declaredScale"],
            "criticalFailures": ["Missed mandatory routing"],
        },
    }
    assert template_v2.template_scale(plain)["critical_failures"] == [
        {"id": "CF1", "text": "Missed mandatory routing"}
    ]
    numbered = rubric(
        critical_failures=[
            {"id": "CF1", "text": "Missed mandatory routing", "grader": {"kind": "trace"}}
        ],
        declared_scale={
            **rubric()["declared_scale"],
            "critical_failures": [{"id": "CF1", "text": "Missed mandatory routing"}],
        },
    )
    assert template_v2.rubric_within_scale(numbered, plain) == []
