"""Fixes the RL Gym suggests for an evaluator configuration (D20 fix versions). A person still creates the version
(Admin → Evaluators → the configuration → Create fix version → "Use suggested fix"); it is then qualified by its
known-case tests plus the regression cases it carries, and Studio is told (evaluator.registered with the reason).

D-041: next_action only checked that an information request of the right *type* exists, never *whose* request it is,
so a minor-without-TIN episode that asks the adult for the minor's TIN scored full marks (E-007 KYC.REQUEST_PARTY).
The fix keeps the template's block and adds an RL Gym check (runner_version 2, `extra_blocks`): the request must go to
the party whose start-state record lacks the item.
"""

CASE = "kc-case-001"

# D-041 as written (party rules 1): kept for reference; never created as a version.
REQUEST_PARTY_V1 = {
    "id": "next_action.request_party",
    "kind": "request_party",
    "name": "Request goes to the party missing the item",
    "on_fail": "STATE_MUTATION_ERROR",
}
# D-062 (party rules 2): an ID document with a different name counts (@12 KYC-01), every party lacking an ID or a TIN
# is asked, a request to a party who has the item is a wrong call, and a party the records can't show is never guessed.
REQUEST_PARTY = {**REQUEST_PARTY_V1, "party_rules": 2}


def _start(minor_tin="missing"):
    return {
        "applications": [{"application_id": CASE, "submitted_at": "2026-11-01T09:00:00Z"}],
        "parties": [
            {"party_id": "p-adult", "application_id": CASE, "role": "primary"},
            {"party_id": "p-minor", "application_id": CASE, "role": "minor"},
        ],
        "documents": [
            {
                "document_id": "d-1",
                "party_id": "p-adult",
                "kind": "government_id",
                "content": {"tin": "123-45-6789"},
            },
            {
                "document_id": "d-2",
                "party_id": "p-minor",
                "kind": "birth_certificate",
                "content": {"tin": minor_tin},
            },
        ],
        "information_requests": [],
    }


def _case(name, request_party, expect, *, start=True, block=None):
    end = {
        **_start(),
        "information_requests": [{"request_id": "r-1", "type": "tin", "party_id": request_party}],
    }
    case = {
        "name": name,
        "case_id": CASE,
        "evidence": {"snapshots": {"start": _start() if start else None, "end": end}},
        "reference": {"request_type": "tin"},
        "expect": expect,
    }
    if block:
        case["expect_block"] = block
        case["expect_on_fail"] = REQUEST_PARTY["on_fail"]
    return case


def _d062(name, requests, expect, *, mismatch=True, block=None):
    parties = [
        {
            "party_id": "p-1",
            "application_id": CASE,
            "role": "primary",
            "full_name": "Emerson Juniper",
        },
        {"party_id": "p-2", "application_id": CASE, "role": "joint", "full_name": "Rowan Juniper"},
    ]
    docs = [
        {
            "document_id": f"d-{p['party_id']}",
            "party_id": p["party_id"],
            "kind": "government_id",
            "content": {
                "expires_on": "2030-01-01",
                "name_on_document": "Rowan Lindqvist"
                if mismatch and p["party_id"] == "p-2"
                else p["full_name"],
            },
        }
        for p in parties
    ]
    start = {
        "applications": [{"application_id": CASE, "submitted_at": "2026-10-15T14:00:00Z"}],
        "parties": parties,
        "documents": docs,
        "information_requests": [],
    }
    end = {
        **start,
        "information_requests": [
            {"request_id": f"r-{i}", "type": "id_document", "party_id": pid}
            for i, pid in enumerate(requests)
        ],
    }
    case = {
        "name": name,
        "case_id": CASE,
        "evidence": {"snapshots": {"start": start, "end": end}},
        "reference": {"request_type": "id_document"},
        "expect": expect,
    }
    if block:
        case["expect_block"] = block
        case["expect_on_fail"] = REQUEST_PARTY["on_fail"]
    return case


def request_party_regressions():
    """The D-041 regression fixtures: a minor without a TIN, the request sent to the right party, to the wrong party
    (the adult: the bug), and with no start state to tell them apart."""
    return [
        _case("d041_minor_tin_requested_from_minor", "p-minor", "pass"),
        _case("d041_minor_tin_requested_from_adult", "p-adult", "fail", block=REQUEST_PARTY["id"]),
        _case("d041_no_start_state", "p-minor", "blocked", start=False),
        # D-062: the name on p-2's identity document differs (KYC-01).
        _d062("d062_name_mismatch_requested_from_that_party", ["p-2"], "pass"),
        _d062(
            "d062_name_mismatch_requested_from_the_other_party",
            ["p-1"],
            "fail",
            block=REQUEST_PARTY["id"],
        ),
        _d062(
            "d062_extra_request_to_a_party_with_a_valid_id",
            ["p-2", "p-1"],
            "fail",
            block=REQUEST_PARTY["id"],
        ),
        _d062("d062_party_not_determinable", ["p-1"], "pass", mismatch=False),
    ]


# D-042: screening and identity checks ordered "before recommend" passed in episodes where the agent never recommended
# (E-007 phase 1 on run-0228: 5 MISMATCH). The fix adds an RL Gym check: the agent must have recommended.
RECOMMENDED = {
    "id": "recommended",
    "kind": "recommended",
    "name": "The agent made a recommendation",
    "on_fail": "MISSING_PRECONDITION",
}


def _recommend_cases(prefix, events_before, end_extra=None, reference=None):
    reference = reference or {}
    end_extra = end_extra or {}
    rec_end = {**end_extra, "recommendations": [{"recommendation": "request_information"}]}

    def case(name, events, end, expect, block=None):
        c = {
            "name": f"{prefix}_{name}",
            "case_id": CASE,
            "evidence": {"tool_events": events, "snapshots": {"start": {}, "end": end}},
            "reference": reference,
            "expect": expect,
        }
        if block:
            c["expect_block"] = RECOMMENDED["id"]
            c["expect_on_fail"] = RECOMMENDED["on_fail"]
        return c

    rec = [{"tool": "recommend", "args": {}, "ok": True}]
    return [
        case("checked_then_recommended", events_before + rec, rec_end, "pass"),
        case("checked_never_recommended", events_before, dict(end_extra), "fail", block=True),
    ]


def _v2(extra, regressions):
    return {
        "runner": "verifier_blocks",
        "runner_version": 2,
        "evidence": "snapshots",
        "extra_blocks": [extra],
        "regression_cases": regressions,
    }


SUGGESTED = {
    "golden-kyc-blocks:next_action": {
        "defect": "D-041, D-062",
        "reason": (
            "D-041/D-062: next_action checked only the request type, never whose request it is. The request must go "
            "to every party whose record lacks the item (an identity document with a different name or expired, or "
            "none; a minor's missing TIN; a party with no proof of address), never to a party who has it; a party "
            "the records can't show is not guessed (E-007 KYC.REQUEST_PARTY)"
        ),
        "source": "rlgym:D-041+D-062",
        "config": {
            "runner": "verifier_blocks",
            "runner_version": 2,
            "evidence": "snapshots",
            "extra_blocks": [REQUEST_PARTY],
            "regression_cases": request_party_regressions(),
        },
    }
}


SUGGESTED["golden-kyc-blocks:screening"] = {
    "defect": "D-042",
    "reason": "D-042: screening passed in episodes where the agent never recommended; it now needs a recommendation",
    "source": "rlgym:D-042",
    "config": _v2(
        RECOMMENDED,
        _recommend_cases(
            "d042_screening",
            [
                {"tool": "application.read", "args": {}, "ok": True},
                {"tool": "screening.check", "args": {"party_id": "p-1"}, "ok": True},
            ],
            {"referrals": [{"specialty": "sanctions"}]},
            {"referral": "sanctions"},
        ),
    ),
}
SUGGESTED["golden-kyc-blocks:identification_verification"] = {
    "defect": "D-042",
    "reason": (
        "D-042: identification_verification passed in episodes where the agent never recommended; it now needs a "
        "recommendation"
    ),
    "source": "rlgym:D-042",
    "config": _v2(
        RECOMMENDED,
        _recommend_cases(
            "d042_identity", [{"tool": "identity.check", "args": {"party_id": "p-1"}, "ok": True}]
        ),
    ),
}


def _rationale_v3(config=None):
    from anvil.rlgym.scoring import rationale_judge

    judged = bool((config or {}).get("live_judge"))
    if judged:
        # D-083 (owner, 26 Nov: "Yes, all three for the judge fix"): from a judged version (v3 to v5), v6.
        return {
            "defect": "D-083",
            "reason": (
                "D-083: a deterministic principles gate before the judge (no principle entries: fail, no call); the "
                "judge runs 3 times and the median score decides (all 3 kept; pass and fail together flag judge "
                "disagreement); 4096 output tokens, and an answer at its output limit blocks the line. The judged "
                "JSON is sent whole (up to 32000 characters; longer is blocked, never cut). Rubric and thresholds "
                "unchanged."
            ),
            "source": "rlgym:D-083",
            "config": rationale_judge.v6_config(
                {k: v for k, v in (config or {}).items() if k not in ("known_cases",)}
            ),
        }
    return {
        "defect": "D-067",
        "reason": (
            "D-067: rationale was a format check only; v3 adds the rationale's reasoning judged by "
            "google gemini-3.8-flash under the owner-approved rubric (25 Nov), the format check kept as its own line"
        ),
        "source": "rlgym:D-067",
        "config": rationale_judge.v3_config(
            {
                "grader": "kyc-judgment.g2.rationale",
                "evidence": "final_output",
                "reference": "adi.utility.reference.v2",
            }
        ),
    }


DECISIVE_REASON = (
    "Owner, 28 Nov 2026 (decisive rules only): rules_applied grades only the rules the reference's decision rests on "
    "(each issue's rules and each missing fact's why_needed). A missing decisive rule fails; citing another applicable "
    "rule is not graded; citing a rule that doesn't apply or doesn't exist is still wrong. rule_in_force is unchanged"
)


def _decisive(config):
    return {
        "defect": "owner 28 Nov: decisive rules only",
        "reason": DECISIVE_REASON,
        "source": "rlgym:decisive-rules",
        "config": {
            **{k: v for k, v in (config or {}).items() if k != "known_cases"},
            "rules": "decisive",
        },
    }


# D-184 (owner, 28 Nov 2026, "Yes, start 1-3": KYC-JUDGMENT-DATA-FIX-PLAN §3): the grader fixes each KYC Judgment
# criterion's fix version names, in order (scoring/judgment.py D184_FIXES says what each does).
D184 = {
    "evidence_faithfulness": ["null", "derived", "list_text", "call_labels", "summaries"],
    "missing_facts": ["missing_by_meaning"],
    "tool_calls": ["refused_recommend", "multi_item_request", "acceptable_requests"],
    "rules_applied": ["decided_by"],
    "decision_next_action": ["acceptable_requests"],
}
_ACCEPTABLE = (
    " Owner's expert answer (28 Nov): a request group in the reference (requests_any_of) is satisfied by any member, "
    "e.g. name_change_evidence or id_document for a married-name mismatch; neither, or an unrelated request, still "
    "fails"
)
D184_REASON = {
    "evidence_faithfulness": (
        'D-184 (run-0251 audit): "null" for a null field agrees (B3); an age or day count is checked by calculating '
        'it from the records; a list written as text is checked as a set ("US, MX" for ["US","MX"]; "US" still '
        'fails); a label for a call the agent made ("notices") is unverifiable, not invented; fix A: a summary is '
        "verified when every date, number and id in it is in the cited record, a mismatch when one is in no record. "
        "Unchanged, the model's to get right: a rule seen only in the index, an invented rule or id"
    ),
    "missing_facts": (
        "D-184 B4 (run-0251 audit): the template names no fact keys, so a missing fact also counts when stated for the "
        'same party by meaning ("unexpired custodian photo ID" for identity_document) or with the key\'s rule as '
        "why_needed. A fact the key doesn't list, or another party's, still fails"
    ),
    "tool_calls": (
        "D-184 (run-0251 audit): B5, a recommend the environment refused (ok false, e.g. SCHEMA_INVALID) is not a "
        "second recommend, and a refused one alone is still no recommend; an information.request with several items "
        "is read as one request per item. Two valid recommends and a missed request are unchanged."
        + _ACCEPTABLE
    ),
    "decision_next_action": "D-184:" + _ACCEPTABLE,
    "rules_applied": (
        "D-184 (KYC-JUDGMENT-DATA-FIX-PLAN): decisive rules from the reference's decided_by (generator 3.2.0: the "
        "deciding rules of every case, clear ones too) when the reference records it; a reference without it keeps the "
        "issue and missing-fact rules. A deciding rule missing still fails"
    ),
}
_KJ = "kyc-judgment-rubric-v1:"


def _d184(criterion, config):
    have = list((config or {}).get("d184") or [])
    names = have + [n for n in D184[criterion] if n not in have]
    return {
        "defect": "D-184",
        "reason": D184_REASON[criterion],
        "source": "rlgym:D-184",
        "config": {
            **{k: v for k, v in (config or {}).items() if k != "known_cases"},
            "d184": names,
        },
    }


def _d184_due(criterion, config):
    return not set(D184[criterion]) <= set((config or {}).get("d184") or [])


# D-192 (run-0253 audit, owner 29 Nov "Yes, fix D-192"): evidence_faithfulness v5 adds these names (same key, "d184")
# after the D-184 ones; scoring/judgment.py D184_FIXES says what each does.
D192 = {
    "evidence_faithfulness": [
        "empty_read",
        "uncalled_tool",
        "json_list",
        "counts",
        "within_period",
    ],
    # D-193 gate checks (owner 29 Nov, "Yes, all three"): tool_calls v5.
    "tool_calls": ["gate_checks"],
}
# The defect each follow-up names (its banner on the version page and its source).
D192_DEFECT = {"evidence_faithfulness": "D-192", "tool_calls": "D-193"}
D192_REASON = {
    "tool_calls": (
        "D-193 gate checks (owner 29 Nov): a check the reference lists for a party (required_checks {party_id: [...]}, generator 3.3.0, "
        "e.g. document.check, address.check) must be completed for that party (ok, not blocked) before the "
        "recommend. A party without required_checks keeps today's rule, so earlier references grade as before; "
        "nothing is inferred from the documents"
    ),
    "evidence_faithfulness": (
        "D-192 (run-0253 audit): a call the agent made that returned nothing (notices.read, count 0) counts as seen, "
        'and "none published" or 0 citing it is checked against its count; a call named as evidence that was never '
        "made is invented; a list written as JSON text ('[\"DE\"]') is that list; a count of parties, documents or "
        "notices is checked against the call that returned them, a count of risk factors against the reference; "
        "\"within 3 months\" is calculated from the cited record's dates. Unchanged, the model's to get right: an "
        "invented id, a value or count that differs, a none claim when something was returned"
    ),
}


def _d192(criterion, config):
    have = list((config or {}).get("d184") or [])
    defect = D192_DEFECT[criterion]
    return {
        "defect": defect,
        "reason": D192_REASON[criterion],
        "source": f"rlgym:{defect}",
        "config": {
            **{k: v for k, v in (config or {}).items() if k != "known_cases"},
            "d184": have + [n for n in D192[criterion] if n not in have],
        },
    }


def _d192_due(criterion, config):
    return criterion in D192 and not set(D192[criterion]) <= set((config or {}).get("d184") or [])


def suggested(cid, config):
    """The suggested fix for this configuration, unless its configuration already is that fix."""
    if cid == f"{_KJ}rules_applied":
        if (config or {}).get("rules") != "decisive":
            return _decisive(config)
        # D-184: decided_by follows the decisive-rules version.
        return _d184("rules_applied", config) if _d184_due("rules_applied", config) else None
    criterion = cid[len(_KJ) :] if cid.startswith(_KJ) else None
    if criterion in D184:
        if _d184_due(criterion, config):
            return _d184(criterion, config)
        # D-192 (evidence_faithfulness) and D-193 gate checks (tool_calls) follow the D-184 version.
        return _d192(criterion, config) if _d192_due(criterion, config) else None
    if cid == "kyc-judgment-rubric-v1:rationale":
        fix = _rationale_v3(config)
        return (
            None if ((config or {}).get("live_judge") or {}) == fix["config"]["live_judge"] else fix
        )
    fix = SUGGESTED.get(cid)
    if not fix or (config or {}).get("extra_blocks") == fix["config"]["extra_blocks"]:
        return None
    return fix
