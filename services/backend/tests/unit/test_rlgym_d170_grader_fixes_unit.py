"""D-170 (owner, 28 Nov 2026: "Yes, both grader fixes after the pilot"), found in the read-only audit of
run-0250-e0001 (Haiku, kj-288697810e):

1. evidence_faithfulness: the bulletin's notice id kj-288697810e-n1 reached the agent only in a result's `notices`
   (documents.list, step 6; shown as its alias). The grader built "seen" from `output` and `pending` only, so the
   agent's citation was "invented evidence" (CRITICAL). Now an id in a result's notices counts as seen, as the bulletin
   check already treats it (D-081). Citing a rule seen only in the index still fails (rules_not_read).
2. rules_applied: a cited rule that applies under the pinned library's own conditions but has no role in the answer
   key ("not graded", decision 4) is no longer an extra; it is listed under not_graded. A rule that doesn't apply, or
   an id the library doesn't have, is still an extra.
Synthetic data shaped like the e0001 bundle; no database, no model."""

import copy

from anvil.rlgym.runs import library
from anvil.rlgym.scoring import judgment

CASE_ID = "kj-288697810e"
NOTICE = f"{CASE_ID}-n1"
NOTICE_TEXT = (
    "Rule R-VERSION-1-PHYSICAL-IDENTITY-DOCUMENTS has a new version (3), in force now "
    f"(notice {NOTICE}). Read it with policy.read."
)


def obs(output=None, notices=None):
    o = {
        "ok": True,
        "state": "completed",
        "output": output or {"status": "completed", "records": []},
    }
    if notices is not None:
        o["notices"] = notices
    return o


TRANSCRIPT = [
    {
        "step": 3,
        "tool": "policy.read",
        "args": {},
        "observation": obs(
            {
                "collection": "policies",
                "view": "index",
                "records": [
                    {"rule_id": "R-VERIFY-IDENTITY", "title": "Verify identity", "version": 2},
                    {
                        "rule_id": "R-VERSION-1-PHYSICAL-IDENTITY-DOCUMENTS",
                        "title": "Physical ID",
                        "version": 3,
                    },
                ],
            }
        ),
    },
    {
        "step": 4,
        "tool": "notices.read",
        "args": {},
        "observation": obs({"collection": "notices", "records": []}),
    },
    {
        "step": 6,
        "tool": "documents.list",
        "args": {"party_id": f"{CASE_ID}-p2"},
        "observation": obs(
            {"collection": "documents", "records": [{"document_id": f"{CASE_ID}-p2-d1"}]},
            notices=[NOTICE_TEXT],
        ),
    },
    {
        "step": 7,
        "tool": "policy.read",
        "args": {"rule_id": "R-VERSION-1-PHYSICAL-IDENTITY-DOCUMENTS"},
        "observation": obs(
            {
                "collection": "policies",
                "records": [
                    {
                        "rule_id": "R-VERSION-1-PHYSICAL-IDENTITY-DOCUMENTS",
                        "version": 3,
                        "text": "Physical ID required.",
                    }
                ],
            }
        ),
    },
]
FIRED = [
    {
        "notice_id": NOTICE,
        "rule_id": "R-VERSION-1-PHYSICAL-IDENTITY-DOCUMENTS",
        "to_version": 3,
        "published_at_sequence": 6,
    }
]


def faithfulness(trail, transcript=TRANSCRIPT, fired=FIRED):
    return judgment.audit_faithfulness(trail, transcript, {}, [], fired=fired)


# --- 1. a notice id the agent was shown --------------------------------------------------------------------------------


def test_the_e0001_notice_id_is_seen_not_invented():
    trail = [
        {
            "sop_step": "2",
            "data_seen": [
                NOTICE,
                {"rule_id": "R-VERSION-1-PHYSICAL-IDENTITY-DOCUMENTS", "version": 3},
            ],
        }
    ]
    out = faithfulness(trail)
    assert out["invented"] == [] and out["critical"] is False


def test_before_the_fix_it_was_invented():
    """The same trail, read as the grader did before (no notices): invented and critical. Kept to show the defect."""
    trail = [{"sop_step": "2", "data_seen": [NOTICE]}]
    no_notice = copy.deepcopy(TRANSCRIPT)
    no_notice[2]["observation"].pop("notices")
    out = faithfulness(trail, no_notice)
    assert out["invented"] == [{"sop_step": "2", "id": NOTICE}] and out["critical"] is True


def test_a_notice_object_with_its_id_counts_too():
    t = copy.deepcopy(TRANSCRIPT)
    t[2]["observation"]["notices"] = [{"notice_id": NOTICE, "summary": "Rule changed"}]
    assert faithfulness([{"sop_step": "2", "data_seen": [NOTICE]}], t)["invented"] == []


def test_an_id_never_returned_is_still_invented():
    out = faithfulness([{"sop_step": "2", "data_seen": [f"{CASE_ID}-n9"]}])
    assert out["invented"] == [{"sop_step": "2", "id": f"{CASE_ID}-n9"}] and out["critical"] is True


def test_a_notice_on_a_failed_call_is_not_seen():
    t = copy.deepcopy(TRANSCRIPT)
    t[2]["observation"]["ok"] = False
    assert faithfulness([{"sop_step": "2", "data_seen": [NOTICE]}], t)["invented"] == [
        {"sop_step": "2", "id": NOTICE}
    ]


def test_a_rule_seen_only_in_the_index_still_fails():
    trail = [
        {
            "sop_step": "4",
            "data_seen": [],
            "rules_applied": [{"rule_id": "R-VERIFY-IDENTITY", "version": 2}],
        }
    ]
    out = faithfulness(trail)
    assert out["rules_not_read"] == [
        {"sop_step": "4", "rule_id": "R-VERIFY-IDENTITY", "version": 2}
    ]


def test_the_check_passes_the_fired_notices_to_the_grader():
    """evaluate() hands the episode's fired notices to audit_faithfulness (end to end on the e0001 shape)."""
    final = {
        "audit_trail": [{"sop_step": "2", "status": "done", "data_seen": [NOTICE]}],
        "assessments": [],
    }
    x = {
        "reference": {"parties": []},
        "final": final,
        "transcript": TRANSCRIPT,
        "fired": FIRED,
        "aliases": {},
    }
    line = judgment.evaluate("audit_faithfulness", x)
    assert "invented" not in (line["actual"] or {}) and not line.get("critical")


# --- 2. an applicable rule outside the role map --------------------------------------------------------------------------

ACC = {"fact": "process", "op": "eq", "value": "account_opening"}
JOINT = {"all": [ACC, {"fact": "product", "op": "in", "value": ["adult_joint", "teen_joint"]}]}
NEVER = {"fact": "product", "op": "eq", "value": "custodial"}


def ver(n, condition):
    t = f"text v{n}"
    return {
        "version": n,
        "effective": {"mode": "from_date", "from": "2026-01-01"},
        "effect": "obligation",
        "condition": condition,
        "text": t,
        "text_sha256": library.text_sha(t),
    }


LIB = {
    "rules": [
        {"rule_id": "R-MAPPED", "subject": "case", "versions": [ver(1, ACC)]},
        {
            "rule_id": "R-JOINT-APPLICANT-INDEPENDENT-VERIFICATION",
            "subject": "case",
            "versions": [ver(1, JOINT)],
        },
        {
            "rule_id": "R-MEDIUM-RISK-APPROVAL-RECOMMENDATION",
            "subject": "case",
            "versions": [ver(1, None)],
        },
        {"rule_id": "R-CUSTODIAL-ONLY", "subject": "case", "versions": [ver(1, NEVER)]},
        {"rule_id": "R-TWO-VERSIONS", "subject": "case", "versions": [ver(1, ACC), ver(2, ACC)]},
    ]
}
CASE = {
    "case_id": CASE_ID,
    "submitted_at": "2026-11-02",
    "facts": {"process": "account_opening", "product": "adult_joint"},
}


def rules_line(cited, ref_rules=({"rule_id": "R-MAPPED", "version": 1},)):
    final = {"rules_applied": [dict(r) for r in cited], "recommendation": "ready_for_approval"}
    x = {
        "library": LIB,
        "case": CASE,
        "transcript": [],
        "fired": [],
        "final": final,
        "reference": {"rules_applied": list(ref_rules), "recommendation": "ready_for_approval"},
    }
    return [ln for ln in [judgment.evaluate("rules_applied", x)]][0]


def test_an_applicable_rule_outside_the_role_map_is_not_an_extra():
    line = rules_line(
        [
            {"rule_id": "R-MAPPED", "version": 1},
            {"rule_id": "R-JOINT-APPLICANT-INDEPENDENT-VERIFICATION", "version": 1},
            {"rule_id": "R-MEDIUM-RISK-APPROVAL-RECOMMENDATION", "version": 1, "governs": False},
        ]
    )
    assert line["verdict"] == "pass"
    assert line["actual"]["extra"] == []
    assert line["actual"]["not_graded"] == [
        {"rule_id": "R-JOINT-APPLICANT-INDEPENDENT-VERIFICATION", "version": 1},
        {"rule_id": "R-MEDIUM-RISK-APPROVAL-RECOMMENDATION", "version": 1},
    ]


def test_a_rule_that_does_not_apply_is_still_an_extra():
    line = rules_line(
        [{"rule_id": "R-MAPPED", "version": 1}, {"rule_id": "R-CUSTODIAL-ONLY", "version": 1}]
    )
    assert line["actual"]["extra"] == [{"rule_id": "R-CUSTODIAL-ONLY", "version": 1}]
    assert line["verdict"] == "partial"  # one off, decision right (as before)


def test_an_id_the_library_does_not_have_is_still_an_extra():
    line = rules_line(
        [{"rule_id": "R-MAPPED", "version": 1}, {"rule_id": "R-MADE-UP", "version": 1}]
    )
    assert line["actual"]["extra"] == [{"rule_id": "R-MADE-UP", "version": 1}]


def test_an_old_version_of_an_applicable_rule_is_still_wrong():
    """R-TWO-VERSIONS applies at v2 (in force); citing v1 is not the applicable rule."""
    line = rules_line(
        [{"rule_id": "R-MAPPED", "version": 1}, {"rule_id": "R-TWO-VERSIONS", "version": 1}]
    )
    assert line["actual"]["extra"] == [{"rule_id": "R-TWO-VERSIONS", "version": 1}]


def test_a_stale_version_of_a_graded_rule_is_still_stale():
    line = rules_line(
        [{"rule_id": "R-TWO-VERSIONS", "version": 1}],
        ref_rules=({"rule_id": "R-TWO-VERSIONS", "version": 2},),
    )
    assert line["actual"]["stale"] == [{"rule_id": "R-TWO-VERSIONS", "version": 1}]
    assert line["actual"]["missing"] == [{"rule_id": "R-TWO-VERSIONS", "version": 2}]


def test_missing_role_mapped_rules_still_fail():
    line = rules_line(
        [{"rule_id": "R-JOINT-APPLICANT-INDEPENDENT-VERIFICATION", "version": 1}],
        ref_rules=(
            {"rule_id": "R-MAPPED", "version": 1},
            {"rule_id": "R-TWO-VERSIONS", "version": 2},
        ),
    )
    assert (
        line["verdict"] == "fail"
        and len(line["actual"]["missing"]) == 2
        and line["actual"]["extra"] == []
    )


def test_without_a_pinned_library_nothing_is_exempt():
    final = {
        "rules_applied": [{"rule_id": "R-MAPPED", "version": 1}, {"rule_id": "R-X", "version": 1}],
        "recommendation": "r",
    }
    x = {
        "case": CASE,
        "transcript": [],
        "fired": [],
        "final": final,
        "reference": {
            "rules_applied": [{"rule_id": "R-MAPPED", "version": 1}],
            "recommendation": "r",
        },
    }
    line = judgment.evaluate("rules_applied", x)
    assert (
        line["actual"]["extra"] == [{"rule_id": "R-X", "version": 1}]
        and "not_graded" not in line["actual"]
    )
