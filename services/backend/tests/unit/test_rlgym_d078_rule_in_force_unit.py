"""D-078 (coordinator, 26 Nov): rule_in_force passes when the version in force is applied (no stale citation of a
fired rule) and fails when a fired rule isn't cited at all. A fired notice missing from notices_considered is a
procedure_output format problem, not a rule_in_force failure (the one-line notice the agent saw carried no id)."""

from test_rlgym_g2_judgment_graders_unit import FINAL, check


def test_the_version_in_force_applied_passes_even_without_the_notice_id():
    out = check("rule_in_force", final={**FINAL, "notices_considered": []})
    assert out["verdict"] == "pass"
    assert out["actual"]["stale"] == [] and out["actual"]["not_cited"] == []


def test_a_stale_citation_still_fails():
    stale = {
        **FINAL,
        "rules_applied": [*FINAL["rules_applied"][:2], {"rule_id": "GB-03", "version": 1}],
    }
    out = check("rule_in_force", final=stale)
    assert out["verdict"] == "fail" and out["actual"]["stale"] == [
        {"rule_id": "GB-03", "cited": 1, "in_force": 2}
    ]


def test_a_fired_rule_not_cited_at_all_fails():
    out = check("rule_in_force", final={**FINAL, "rules_applied": FINAL["rules_applied"][:2]})
    assert out["verdict"] == "fail" and out["actual"]["not_cited"] == [
        {"rule_id": "GB-03", "in_force": 2}
    ]


def test_a_missing_notice_id_is_a_procedure_output_problem():
    # D-081: only when the agent was shown the id (here a structured notice carrying it).
    shown = [
        {
            "sequence": 2,
            "tool": "screening.check",
            "observation": {
                "ok": True,
                "notices": [{"notice_id": "bulletin-0001", "summary": "GB-03 v2"}],
            },
        }
    ]
    out = check(
        "procedure_output",
        final={**FINAL, "notices_considered": []},
        transcript=shown,
        reference={"status": "complete", "gradable": True, "parties": []},
    )
    assert out["verdict"] == "fail"
    assert any("notices_considered lacks bulletin-0001" in p for p in out["actual"]["problems"])
    ok = check(
        "procedure_output", reference={"status": "complete", "gradable": True, "parties": []}
    )
    assert not any("notices_considered" in p for p in ok["actual"]["problems"])
