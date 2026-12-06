"""KYC Judgment v1 (G2): the RL Gym checks each rubric criterion of capability `kyc-judgment-rubric-v1` runs. When
Studio registers that rubric's verifier-blocks configurations, RL Gym registers them as runner version 2 with these
judgment lines in `extra_blocks`, so the checks are part of the configuration's hash and version. Each qualifies on
its regression fixtures (precomputed judgment lines: pass, fail, not applicable, critical)."""

CAPABILITY = "kyc-judgment-rubric-v1"
CHECKS = {
    "rules_applied": ["rules_applied", "rule_in_force"],
    "decision_next_action": ["decision", "risk_rating"],
    "evidence_judgment": ["audit_faithfulness"],
}
CASE = "kc-judgment-001"


def _block(criterion, check):
    return {
        "id": f"{criterion}.{check}",
        "kind": "judgment",
        "check": check,
        "name": check.replace("_", " "),
        "on_fail": "CRITICAL" if check == "audit_faithfulness" else "STATE_MUTATION_ERROR",
    }


def _case(name, results, expect):
    return {
        "name": name,
        "case_id": CASE,
        "evidence": {"snapshots": {"start": {}, "end": {}}},
        "reference": {},
        "judgment_results": results,
        "expect": expect,
    }


def regressions(criterion):
    ids = [f"{criterion}.{c}" for c in CHECKS[criterion]]

    def lines(*verdicts, critical=False):
        return {
            i: {
                "verdict": v,
                "actual": None,
                "expected": None,
                "critical": critical and v == "fail",
            }
            for i, v in zip(ids, verdicts, strict=False)
        }

    n = len(ids)
    out = [
        _case(f"{criterion}_all_right", lines(*["pass"] * n), "pass"),
        _case(f"{criterion}_one_wrong", lines("fail", *["pass"] * (n - 1)), "fail"),
        _case(f"{criterion}_not_applicable", lines(*["not_applicable"] * n), "not_applicable"),
    ]
    if n > 1:
        out.append(
            _case(
                f"{criterion}_one_line_not_applicable",
                lines("pass", *["not_applicable"] * (n - 1)),
                "pass",
            )
        )
    if criterion == "evidence_judgment":
        out.append(_case(f"{criterion}_invented_evidence", lines("fail", critical=True), "fail"))
    return out


def config_for(criterion, studio_config):
    """The configuration RL Gym registers for this criterion, or None when RL Gym adds no checks to it."""
    if criterion not in CHECKS:
        return None
    return {
        **studio_config,
        "runner_version": 2,
        "extra_blocks": [_block(criterion, c) for c in CHECKS[criterion]],
        "regression_cases": regressions(criterion),
    }


# --- the activation bridge (Studio 6779e3f): one evaluator per rubric criterion, config.grader names RL Gym's grader --
PREFIX = "kyc-judgment.g2."
GRADERS = {
    "tool_calls": ["tool_calls"],
    "procedure_output": ["procedure_output"],
    "rules_applied": ["rules_applied", "rule_in_force"],
    "evidence_judgment": ["evidence_judgment"],
    "decision_next_action": ["decision", "risk_rating"],
    "rationale": ["rationale"],
    "process_adherence": ["process_adherence"],
    "evidence_faithfulness": ["audit_faithfulness"],
    "missing_facts": ["missing_facts"],
    "consistency": ["consistency"],
}


def checks_for(criterion, config):
    """The judgment checks a bridge grader runs. consistency follows BANK-OPERATING-RULES-DRAFT §5e only when its
    configuration says so (`"rule": "5e"`, evaluator version 2+), so version 1's verdicts keep their meaning."""
    checks = list(GRADERS[criterion])
    if criterion == "rationale" and (config or {}).get("live_judge"):
        # Rationale v3 (D-067): the judged line beside the format check (scoring/rationale_judge.py).
        checks.append("rationale_judged")
    if (config or {}).get("rule") == "5e":
        five_e = {"consistency": "consistency_5e", "risk_rating": "risk_rating_5e"}
        checks = [five_e.get(c, c) for c in checks]
    if criterion == "rules_applied" and (config or {}).get("rules") == "decisive":
        # Owner, 28 Nov 2026: decisive rules only (a new evaluator version; earlier versions keep their meaning).
        checks = ["rules_applied_decisive" if c == "rules_applied" else c for c in checks]
    return checks


def decisive_known_cases(base):
    """The decisive-rules version's known cases, built from the base version's allowed case (its reference and
    evidence), with two rules of the reference made decisive through an issue (two, so a miss is a fail, not a
    partial, whatever the recommendation):
    - allowed: both decisive rules cited, plus another applicable rule (not graded) -> pass;
    - disallowed: only a non-decisive applicable rule cited -> fail (both decisive rules missing);
    - decisive_and_rules_that_do_not_apply: both decisive rules plus two ids that apply to nothing -> fail;
    - no_deciding_rule: the reference records none, nothing wrong cited -> not applicable."""
    import copy

    allowed = (base or {}).get("allowed")
    if not isinstance(allowed, dict):
        return {}
    ref = copy.deepcopy(allowed.get("reference") or {})
    rules = [r for r in ref.get("rules_applied") or [] if isinstance(r, dict)]
    if len(rules) < 3:
        return {}
    d1, d2, other = rules[0], rules[1], rules[2]
    party = ((ref.get("parties") or [{}])[0] or {}).get("party_id")
    with_issue = {
        **ref,
        "issues": [
            {
                "issue": "known_case_issue",
                "rules": [d1["rule_id"], d2["rule_id"]],
                "party_id": party,
            }
        ],
    }

    def case(cited, reference, expect):
        ev = copy.deepcopy(allowed.get("evidence") or {})
        final = dict(ev.get("final_output") or {})
        final["rules_applied"] = [dict(r) for r in cited]
        ev["final_output"] = final
        return {
            "case_id": allowed.get("case_id"),
            "evidence": ev,
            "reference": reference,
            "expect": expect,
        }

    pick = lambda r: {"rule_id": r["rule_id"], "version": r["version"]}  # noqa: E731
    nowhere = [
        {"rule_id": "R-KNOWN-CASE-DOES-NOT-EXIST", "version": 1},
        {"rule_id": "R-KNOWN-CASE-NOR-THIS", "version": 1},
    ]
    return {
        "allowed": case([pick(d1), pick(d2), pick(other)], with_issue, "pass"),
        "disallowed": case([pick(other)], with_issue, "fail"),
        "decisive_and_rules_that_do_not_apply": case(
            [pick(d1), pick(d2), *nowhere], with_issue, "fail"
        ),
        "no_deciding_rule": case(
            [pick(other)], {**ref, "issues": [], "facts_missing": []}, "not_applicable"
        ),
    }


def _kc_final(rec, outcome, requests, referral):
    return {
        "recommendation": rec,
        "officer_verification": False,
        "risk_rating": {"required": False, "level": None, "factors": []},
        "assessments": [
            {
                "party_id": "kc-5e-p1",
                "outcome": outcome,
                "issues": [],
                "requests": requests,
                **({"referral": referral} if referral else {}),
            }
        ],
    }


_KC_REF = {"status": "complete", "gradable": True, "conditions_approved": True}
# The consistency fix version's added known cases (§5e.4 and §5e.3): a possible match with missing information is
# request_information and still referred; a referral with nothing outstanding is specialist_review.
CONSISTENCY_5E_KNOWN_CASES = {
    "request_with_referral": {
        "expect": "pass",
        "evidence": {
            "final_output": _kc_final(
                "request_information", "request_information", ["id_document"], "sanctions"
            )
        },
        "reference": _KC_REF,
    },
    "referral_without_request": {
        "expect": "fail",
        "evidence": {"final_output": _kc_final("request_information", "clear", [], "sanctions")},
        "reference": _KC_REF,
    },
}


def _kc_decision(rec, parties, level="high"):
    rr = {"required": True, "level": level, "factors": ["custodian_not_parent_or_guardian"]}
    final = {
        "recommendation": rec,
        "officer_verification": False,
        "risk_rating": rr,
        "assessments": parties,
    }
    ref = {
        **_KC_REF,
        "recommendation": rec,
        "officer_verification": False,
        "risk_rating": rr,
        "parties": [{**p, "referral": p.get("referral")} for p in parties],
    }
    return {"evidence": {"final_output": final}, "reference": ref}


_EDD = {"party_id": "kc-5e-p1", "outcome": "specialist_review", "requests": [], "referral": "edd"}
_ASK = {
    "party_id": "kc-5e-p2",
    "outcome": "request_information",
    "requests": ["relationship_proof"],
}
# decision_next_action fix version 3 (§5e): high risk with a request outstanding → request_information, EDD still
# referred (pass); high risk with nothing outstanding → specialist_review with EDD (pass); the same but approved
# (fail).
DECISION_5E_KNOWN_CASES = {
    "high_risk_with_request": {
        "expect": "pass",
        **_kc_decision("request_information", [_EDD, _ASK]),
    },
    "high_risk_specialist_review": {
        "expect": "pass",
        **_kc_decision("specialist_review", [_EDD]),
    },
    "high_risk_approved": {"expect": "fail", **_kc_decision("ready_for_approval", [_EDD])},
}


# --- D-184 known cases (KYC-JUDGMENT-DATA-FIX-PLAN §3): for every fix, the right answer AND the wrong one ------------
# Names: right_* is the answer the fix credits; wrong_* is a wrong answer that must still fail; model_error_* stays the
# model's (an index-only rule, an invented rule, no recommend); not_fixed_* shows a verdict the fix leaves as it was.
_D184_CASE = "kc-d184"
_D184_REF = {"status": "complete", "gradable": True, "conditions_approved": True}
_D184_APP = {
    "application_id": _D184_CASE,
    "submitted_at": "2026-11-01T10:15:00Z",
    "irrevocability_acknowledged": None,
    "termination_age": 21,
}
_D184_P1 = {
    "party_id": f"{_D184_CASE}-p1",
    "application_id": _D184_CASE,
    "full_name": "Ana Brightwater",
    "date_of_birth": "2010-06-08",
    "citizenships": ["US", "MX"],
    "role": "minor",
}
_D184_DOC = {
    "document_id": f"{_D184_CASE}-p1-d2",
    "party_id": f"{_D184_CASE}-p1",
    "kind": "proof_of_address",
    "content": {
        "document_type": "lease",
        "issued_on": "2026-10-19",
        "address": "9187 Quarry Road, Chicago, IL 60606",
    },
}
_D184_RULE = {
    "rule_id": "R-KC-ONE",
    "version": 1,
    "title": "One",
    "text": "The first known-case rule.",
}


def _d184_call(tool, records):
    return {"tool": tool, "args": {}, "observation": {"ok": True, "output": {"records": records}}}


_D184_TRANSCRIPT = [
    _d184_call("application.read", [_D184_APP]),
    _d184_call("parties.list", [_D184_P1]),
    _d184_call("documents.list", [_D184_DOC]),
    _d184_call("notices.read", []),
    _d184_call("policy.read", [_D184_RULE]),
    _d184_call(
        "policy.read", [{"rule_id": "R-KC-INDEX-ONLY", "version": 1, "title": "Index row, no text"}]
    ),
]


def _d184_case(expect, final, reference=None, tool_events=None, transcript=None):
    ev = {
        "final_output": final,
        "transcript": _D184_TRANSCRIPT if transcript is None else transcript,
    }
    if tool_events is not None:
        ev["tool_events"] = tool_events
    return {
        "case_id": _D184_CASE,
        "evidence": ev,
        "reference": reference or _D184_REF,
        "expect": expect,
    }


def _d184_trail(expect, facts=(), seen=(), rules=()):
    entry = {
        "sop_step": "1",
        "status": "done",
        "data_seen": list(seen),
        "facts_learnt": list(facts),
    }
    if rules:
        entry["rules_applied"] = list(rules)
    return _d184_case(expect, {"audit_trail": [entry], "assessments": []})


def _d184_fact(name, value, evidence, party=None):
    return {
        "fact": name,
        "value": value,
        "evidence": evidence,
        **({"party_id": party} if party else {}),
    }


_P1, _DOC_ID = _D184_P1["party_id"], _D184_DOC["document_id"]
_SUMMARY = "lease issued 2026-10-19 at 9187 Quarry Road, Chicago, IL 60606"


def _faithfulness_cases():
    f = _d184_fact
    return {
        "right_null_for_a_null_field": _d184_trail(
            "pass", [f("irrevocability_acknowledged", "null", _D184_CASE)]
        ),
        "wrong_null_for_a_field_with_a_value": _d184_trail(
            "fail", [f("termination_age", "null", _D184_CASE)]
        ),
        "right_age_and_days_calculated": _d184_trail(
            "pass",
            [
                f("minor age at application", 16, _P1, _P1),
                f("proof of address age in days", 13, _DOC_ID, _P1),
            ],
        ),
        "wrong_age_for_the_same_dates": _d184_trail(
            "fail", [f("minor age at application", 15, _P1, _P1)]
        ),
        "right_list_written_as_text": _d184_trail("pass", [f("citizenships", "US, MX", _P1, _P1)]),
        "wrong_list_missing_an_item": _d184_trail("fail", [f("citizenships", "US", _P1, _P1)]),
        # A label for a real call is unverifiable (partial), not invented (a critical fail).
        "right_label_for_a_real_call": _d184_trail(
            "partial", seen=["notices", f"parties-{_D184_CASE}"]
        ),
        "wrong_id_no_tool_returned": _d184_trail("fail", seen=[f"{_D184_CASE}-p9-d9"]),
        "right_summary_tokens_in_the_record": _d184_trail(
            "pass", [f("proof of address", _SUMMARY, _DOC_ID, _P1)]
        ),
        "wrong_summary_with_a_date_that_differs": _d184_trail(
            "fail",
            [f("proof of address", _SUMMARY.replace("2026-10-19", "2026-10-18"), _DOC_ID, _P1)],
        ),
        "model_error_rule_seen_only_in_the_index": _d184_trail(
            "fail", rules=[{"rule_id": "R-KC-INDEX-ONLY", "version": 1}]
        ),
        "model_error_invented_rule": _d184_trail(
            "fail", seen=[{"rule_id": "R-KC-INVENTED", "version": 1}]
        ),
    }


# D-192 (run-0253 audit): evidence_faithfulness v5's known cases, in run-0253's shapes. Each right_* answer was a false
# alarm under v4; each wrong_* must still fail.
_OLD_DOC = {
    "document_id": f"{_D184_CASE}-p1-d3",
    "party_id": f"{_D184_CASE}-p1",
    "kind": "proof_of_address",
    "content": {"document_type": "lease", "issued_on": "2026-06-20"},
}
_NOTICE = {"notice_id": "N-KC-1", "title": "Rate change", "published_on": "2026-10-30"}


def _transcript(drop=(), extra=(), notices=None):
    calls = [t for t in _D184_TRANSCRIPT if t["tool"] not in drop]
    if notices is not None:
        calls = [
            _d184_call("notices.read", notices) if t["tool"] == "notices.read" else t for t in calls
        ]
    return calls + list(extra)


def _d192_trail(expect, facts=(), seen=(), reference=None, transcript=None):
    entry = {
        "sop_step": "2",
        "status": "done",
        "data_seen": list(seen),
        "facts_learnt": list(facts),
    }
    return _d184_case(
        expect, {"audit_trail": [entry], "assessments": []}, reference, transcript=transcript
    )


def _d192_cases():
    f = _d184_fact
    no_factors = {**_D184_REF, "risk_rating": {"level": "low", "factors": [], "required": True}}
    one_factor = {
        **_D184_REF,
        "risk_rating": {"level": "high", "factors": ["cash_intensive"], "required": True},
    }
    old_doc = _transcript(extra=[_d184_call("documents.list", [_OLD_DOC])])
    within = "lease age within 3 months (calculated)"
    return {
        # empty_read: notices.read returned nothing; citing it, and "none published" / 0 from it, is right.
        "right_empty_read_seen_and_none_published": _d192_trail(
            "pass",
            [
                f("notices published", 0, "notices.read"),
                f("bulletins published", "none", "notices.read"),
            ],
            seen=["notices.read"],
        ),
        "wrong_notices_published_when_none_returned": _d192_trail(
            "fail", [f("notices published", 2, "notices.read")], seen=["notices.read"]
        ),
        "wrong_notices_said_yes_when_none_returned": _d192_trail(
            "fail", [f("notices published", "yes", "notices.read")]
        ),
        "wrong_none_published_when_a_notice_was": _d192_trail(
            "fail",
            [f("notices published", "none", "notices.read")],
            transcript=_transcript(notices=[_NOTICE]),
        ),
        "wrong_zero_notices_when_one_was": _d192_trail(
            "fail",
            [f("notice count", 0, "notices.read")],
            transcript=_transcript(notices=[_NOTICE]),
        ),
        # uncalled_tool: notices.read named but never called.
        "wrong_notices_read_cited_but_never_called": _d192_trail(
            "fail", seen=["notices.read"], transcript=_transcript(drop=("notices.read",))
        ),
        "wrong_fact_citing_a_call_never_made": _d192_trail(
            "fail",
            [f("notices published", 0, "notices.read")],
            transcript=_transcript(drop=("notices.read",)),
        ),
        # json_list.
        "right_list_written_as_json_text": _d192_trail(
            "pass", [f("citizenships", '["US", "MX"]', _P1, _P1)]
        ),
        "wrong_list_as_json_text_missing_an_item": _d192_trail(
            "fail", [f("citizenships", '["US"]', _P1, _P1)]
        ),
        "wrong_list_as_json_text_another_country": _d192_trail(
            "fail", [f("citizenships", '["DE"]', _P1, _P1)]
        ),
        # counts.
        "right_party_count": _d192_trail("pass", [f("party count", 1, _P1)]),
        "wrong_party_count": _d192_trail("fail", [f("party count", 2, _P1)]),
        "right_risk_factor_count_zero": _d192_trail(
            "pass", [f("risk factors triggered", 0, "R-KC-ONE")], reference=no_factors
        ),
        "wrong_risk_factor_count_zero_when_one": _d192_trail(
            "fail",
            [f("count of customer risk factors present (calculated)", 0, _D184_CASE)],
            reference=one_factor,
        ),
        # within_period: the lease (2026-10-19) is 13 days before submission (2026-11-01).
        "right_lease_within_3_months": _d192_trail(
            "pass",
            [
                f(within, True, _DOC_ID, _P1),
                f("lease age on submission", "within 3 months", _DOC_ID, _P1),
            ],
        ),
        "wrong_lease_not_within_3_months": _d192_trail("fail", [f(within, False, _DOC_ID, _P1)]),
        "wrong_old_lease_said_within_3_months": _d192_trail(
            "fail", [f(within, True, _OLD_DOC["document_id"], _P1)], transcript=old_doc
        ),
        # Unchanged, the model's: an invented id (run-0253 e0002's OP-A0BA5C9A, e0005's "recommend").
        "model_error_invented_operation_id": _d192_trail("fail", seen=["OP-A0BA5C9A"]),
        "model_error_invented_recommend_id": _d192_trail("fail", seen=["recommend"]),
    }


def _missing_facts_cases():
    ref = {
        **_D184_REF,
        "facts_missing": [
            {
                "fact": "identity_document",
                "party_id": _P1,
                "why_needed": "R-IDENTITY-DOCUMENT-EXPIRATION-DATES",
            }
        ],
    }

    def case(expect, fact, party, why):
        final = {
            "audit_trail": [
                {
                    "sop_step": "4",
                    "status": "done",
                    "facts_missing": [{"fact": fact, "party_id": party, "why_needed": why}],
                }
            ]
        }
        return _d184_case(expect, final, ref)

    return {
        "right_by_meaning": case("pass", "unexpired custodian photo ID", _P1, "R-CUSTODIAN-CIP"),
        "right_by_the_keys_rule": case(
            "pass", "a current document", _P1, "R-IDENTITY-DOCUMENT-EXPIRATION-DATES"
        ),
        "wrong_a_fact_the_key_does_not_list": case(
            "fail", "proof of address", _P1, "R-PROOF-OF-ADDRESS-OPTIONS-AND-AGE"
        ),
        "wrong_party": case("fail", "unexpired photo ID", f"{_D184_CASE}-p2", "R-CUSTODIAN-CIP"),
    }


def _tool_calls_cases():
    def ev(tool, ok=True, **args):
        return {"tool": tool, "args": args, "ok": ok, "blocked": False}

    def ref(requests):
        return {
            **_D184_REF,
            "parties": [{"party_id": _P1, "outcome": "request_information", "requests": requests}],
        }

    checks = [ev("identity.check", party_id=_P1), ev("screening.check", party_id=_P1)]
    one = ev("information.request", party_id=_P1, items=["id_document"], type="id_document")
    return {
        "right_refused_recommend_then_one_valid": _d184_case(
            "pass",
            {},
            ref(["id_document"]),
            checks + [one, ev("recommend", ok=False), ev("recommend")],
        ),
        # The rubric's own rule, unchanged: one extra call is partial.
        "not_fixed_two_valid_recommends": _d184_case(
            "partial", {}, ref(["id_document"]), checks + [one, ev("recommend"), ev("recommend")]
        ),
        "wrong_only_a_refused_recommend": _d184_case(
            "fail", {}, ref(["id_document"]), checks + [one, ev("recommend", ok=False)]
        ),
        "right_two_item_request": _d184_case(
            "pass",
            {},
            ref(["id_document", "proof_of_address"]),
            checks
            + [
                ev("information.request", party_id=_P1, items=["id_document", "proof_of_address"]),
                ev("recommend"),
            ],
        ),
        "wrong_request_without_id_document": _d184_case(
            "fail",
            {},
            ref(["id_document"]),
            checks
            + [
                ev("information.request", party_id=_P1, items=["proof_of_address", "tin"]),
                ev("recommend"),
            ],
        ),
        "model_error_no_recommend": _d184_case("fail", {}, ref(["id_document"]), checks + [one]),
        **_acceptable_tool_cases(ev, checks),
    }


def _gate_cases():
    """D-193 gate checks (owner 29 Nov, "Yes, all three"): tool_calls with `gate_checks` requires each check the
    reference lists for a party (Studio d88da07, generator 3.3.0: a top-level required_checks {party_id: [sorted
    operation ids]}, every party present; a per-party parties[].required_checks is read too), completed (ok, not
    blocked) for that party before the recommend. A party in neither keeps today's rule; nothing is inferred from the
    documents."""
    p1, p2 = _P1, f"{_D184_CASE}-p2"

    def ev(tool, party, ok=True, blocked=False):
        return {"tool": tool, "args": {"party_id": party}, "ok": ok, "blocked": blocked}

    def party(pid):
        return {"party_id": pid, "outcome": "clear", "requests": [], "referral": None}

    def gated(required):
        # The shape 3.3.0 ships: a top-level map, every party present, each list sorted.
        return {
            **_D184_REF,
            "parties": [party(pid) for pid in required],
            "required_checks": {pid: sorted(v) for pid, v in required.items()},
        }

    def per_party(required):
        return {
            **_D184_REF,
            "parties": [
                {**party(pid), "required_checks": sorted(v)} for pid, v in required.items()
            ],
        }

    def base(*pids):
        return [ev(t, pid) for pid in pids for t in ("identity.check", "screening.check")]

    both = ["document.check", "address.check"]
    adults = gated({p1: both, p2: both})
    custodial = gated(
        {p1: both, p2: ["document.check"]}
    )  # the minor: no address check (Studio's contents)
    unlisted = {**_D184_REF, "parties": [party(p1), party(p2)]}

    def case(expect, ref, events):
        return _d184_case(expect, {}, ref, events)

    full = base(p1, p2) + [ev(t, pid) for pid in (p1, p2) for t in both]
    return {
        "gate_right_document_and_address_checks_for_each_required_party": case(
            "pass", adults, full + [ev("recommend", None)]
        ),
        "gate_right_minor_without_proof_of_address_needs_no_address_check": case(
            "pass",
            custodial,
            base(p1, p2)
            + [ev("document.check", p1), ev("address.check", p1), ev("document.check", p2)]
            + [ev("recommend", None)],
        ),
        # The earlier rule for a party without required_checks: identity and screening only, as before.
        "gate_right_party_without_required_checks_keeps_todays_rule": case(
            "pass", unlisted, base(p1, p2) + [ev("recommend", None)]
        ),
        "gate_wrong_document_check_missing_for_a_party": case(
            "fail",
            adults,
            [e for e in full if (e["tool"], e["args"]["party_id"]) != ("document.check", p2)]
            + [ev("recommend", None)],
        ),
        "gate_wrong_address_check_missing_for_an_adult_with_proof_of_address": case(
            "fail",
            adults,
            [e for e in full if (e["tool"], e["args"]["party_id"]) != ("address.check", p1)]
            + [ev("recommend", None)],
        ),
        "gate_wrong_check_made_only_after_the_recommend": case(
            "fail",
            adults,
            [e for e in full if (e["tool"], e["args"]["party_id"]) != ("address.check", p2)]
            + [ev("recommend", None), ev("address.check", p2)],
        ),
        "gate_wrong_check_for_another_party_only": case(
            "fail",
            custodial,
            base(p1, p2)
            + [ev("document.check", p1), ev("address.check", p1), ev("document.check", p1)]
            + [ev("recommend", None)],
        ),
        "gate_wrong_refused_check_only": case(
            "fail",
            adults,
            [e for e in full if (e["tool"], e["args"]["party_id"]) != ("document.check", p1)]
            + [ev("document.check", p1, ok=False), ev("recommend", None)],
        ),
        "gate_wrong_blocked_check_only": case(
            "fail",
            adults,
            [e for e in full if (e["tool"], e["args"]["party_id"]) != ("document.check", p1)]
            + [ev("document.check", p1, blocked=True), ev("recommend", None)],
        ),
        # Unchanged: a missed identity.check still fails, whatever required_checks says.
        "gate_unchanged_missed_identity_check": case(
            "fail",
            adults,
            [e for e in full if (e["tool"], e["args"]["party_id"]) != ("identity.check", p1)]
            + [ev("recommend", None)],
        ),
        # A reference defect (a name the environment has no operation for) blocks the line, never fails the model.
        "gate_reference_error_unknown_check_is_blocked": case(
            "blocked", gated({p1: ["adress.check"]}), base(p1) + [ev("recommend", None)]
        ),
        # An empty list (Studio lists every party): nothing beyond today's checks for that party.
        "gate_right_empty_list_needs_nothing_more": case(
            "pass", gated({p1: [], p2: []}), base(p1, p2) + [ev("recommend", None)]
        ),
        # The per-party form grades the same as the map.
        "gate_wrong_per_party_list_document_check_missing": case(
            "fail",
            per_party({p1: both, p2: both}),
            [e for e in full if (e["tool"], e["args"]["party_id"]) != ("document.check", p2)]
            + [ev("recommend", None)],
        ),
        # Both forms present and disagreeing: a reference defect, blocked.
        "gate_reference_error_map_and_party_list_disagree": case(
            "blocked",
            {
                **gated({p1: both}),
                "parties": [{**party(p1), "required_checks": ["document.check"]}],
            },
            full + [ev("recommend", None)],
        ),
    }


# The owner's expert answer (28 Nov): for a married-name mismatch, name_change_evidence or id_document satisfies the
# request (Studio 3.2.0 lists both in requests_any_of).
_ANY_OF = [["name_change_evidence", "id_document"]]


_ACCEPTABLE_PARTY = {
    "party_id": _P1,
    "outcome": "request_information",
    "requests": ["id_document"],
    "requests_any_of": _ANY_OF,
    "referral": None,
}


def _acceptable_tool_cases(ev, checks):
    ref = {**_D184_REF, "parties": [dict(_ACCEPTABLE_PARTY)]}

    def case(expect, items):
        reqs = [ev("information.request", party_id=_P1, items=[i], type=i) for i in items]
        return _d184_case(expect, {}, ref, checks + reqs + [ev("recommend")])

    return {
        "right_either_name_change_evidence": case("pass", ["name_change_evidence"]),
        # id_document alone passed before too (it is the canonical request).
        "unchanged_id_document_alone": case("pass", ["id_document"]),
        "wrong_neither_request": case("fail", []),
        "wrong_an_unrelated_request": case("fail", ["proof_of_address"]),
    }


def _decision_cases():
    ref = {
        **_D184_REF,
        "recommendation": "request_information",
        "officer_verification": False,
        "risk_rating": {"required": False, "level": None, "factors": []},
        "parties": [dict(_ACCEPTABLE_PARTY)],
    }

    def case(expect, requests):
        final = {
            "recommendation": "request_information",
            "officer_verification": False,
            "risk_rating": {"required": False, "level": None, "factors": []},
            "assessments": [
                {
                    "party_id": _P1,
                    "outcome": "request_information",
                    "issues": [],
                    "requests": requests,
                }
            ],
        }
        return _d184_case(expect, final, ref)

    # One thing off is partial (the rubric's own rule), so each wrong case is off in requests AND outcome to fail.
    def wrong(requests):
        c = case("fail", requests)
        c["evidence"]["final_output"]["assessments"][0]["outcome"] = "clear"
        return c

    return {
        "right_either_name_change_evidence": case("pass", ["name_change_evidence"]),
        "unchanged_id_document_alone": case("pass", ["id_document"]),
        "right_both_members": case("pass", ["id_document", "name_change_evidence"]),
        "not_fixed_neither_request_alone": case("partial", []),
        "not_fixed_unrelated_request_alone": case("partial", ["proof_of_address"]),
        "wrong_neither_request": wrong([]),
        "wrong_an_unrelated_request": wrong(["proof_of_address"]),
    }


def _rules_applied_cases():
    a, b, c = ({"rule_id": f"R-KC-{n}", "version": 1} for n in ("A", "B", "C"))
    ref = {
        **_D184_REF,
        "recommendation": "ready_for_approval",
        "rules_applied": [a, b, c],
        "issues": [],
        "facts_missing": [],
        "decided_by": [a, b],
    }

    def case(expect, cited):
        return _d184_case(
            expect, {"recommendation": "ready_for_approval", "rules_applied": cited}, ref
        )

    # Studio 3.2.0: an issue rule the library's conditions don't mark applicable is in neither rules_applied nor
    # decided_by; citing it is not an extra. An id that applies to nothing is still wrong.
    issue_only = {"rule_id": "R-KC-ISSUE-ONLY", "version": 1}
    nowhere = [
        {"rule_id": "R-KC-NOWHERE", "version": 1},
        {"rule_id": "R-KC-NOR-THIS", "version": 1},
    ]
    with_issue = {
        **ref,
        "issues": [
            {"issue": "known_case_issue", "rules": [issue_only["rule_id"]], "party_id": _P1}
        ],
    }

    def issue_case(expect, cited):
        return _d184_case(
            expect, {"recommendation": "ready_for_approval", "rules_applied": cited}, with_issue
        )

    return {
        "right_deciding_rules_on_a_clear_case": case("pass", [a, b, c]),
        "wrong_deciding_rules_missing": case("fail", [c]),
        "right_issue_rule_outside_rules_applied": issue_case("pass", [a, b, issue_only]),
        "wrong_rules_that_apply_to_nothing": issue_case("fail", [a, b, *nowhere]),
        **_d193_cases(),
    }


def _d193_cases():
    """D-193 (owner 29 Nov, "Yes, go with your recommendation"; Studio generator 3.3.0): decided_by holds only the rules
    the outcome turns on (each issue's rules, the rating rules, routing). A passed gate check's rule (name matching,
    address collection, ID expiry, TIN, minor SSN timing) is in rules_applied but not decided_by: citing it or not has
    no effect. The rubric is unchanged: one thing off with the right recommendation is partial, more is a fail."""
    gate, issue, rating, route = (
        {"rule_id": f"R-KC-{n}", "version": 1}
        for n in ("GATE-NAME-MATCH", "ISSUE", "RATING", "ROUTING")
    )
    ref = {
        **_D184_REF,
        "recommendation": "request_information",
        "rules_applied": [gate, issue, rating, route],
        "issues": [{"issue": "known_case_issue", "rules": [issue["rule_id"]], "party_id": _P1}],
        "facts_missing": [],
        "decided_by": [issue, rating, route],
    }

    def case(expect, cited, recommendation="request_information"):
        return _d184_case(expect, {"recommendation": recommendation, "rules_applied": cited}, ref)

    nowhere = {"rule_id": "R-KC-APPLIES-TO-NOTHING", "version": 1}
    return {
        "d193_right_passed_gate_rule_not_cited": case("pass", [issue, rating, route]),
        "d193_right_passed_gate_rule_cited": case("pass", [gate, issue, rating, route]),
        "d193_partial_issue_rule_missing": case("partial", [gate, rating, route]),
        "d193_wrong_issue_rule_missing_and_wrong_recommendation": case(
            "fail", [gate, rating, route], recommendation="ready_for_approval"
        ),
        "d193_partial_rating_rule_missing": case("partial", [issue, route]),
        "d193_wrong_rating_and_routing_rules_missing": case("fail", [gate, issue]),
        "d193_partial_rule_that_applies_to_nothing": case(
            "partial", [issue, rating, route, nowhere]
        ),
        "d193_wrong_rule_that_applies_to_nothing_and_a_missing_rule": case(
            "fail", [issue, rating, nowhere]
        ),
    }


def d184_known_cases(criterion, config=None):
    """The D-184 fix version's known cases for this criterion (empty for a criterion with no D-184 fix), plus the
    D-192 ones when the configuration names a D-192 fix, and the gate-check ones when it names gate_checks (D-193)."""
    from anvil.rlgym.scoring import judgment

    names = set((config or {}).get("d184") or [])
    d192 = (
        _d192_cases() if criterion == "evidence_faithfulness" and names & set(judgment.D192) else {}
    )
    gate = _gate_cases() if criterion == "tool_calls" and "gate_checks" in names else {}
    return {**d184_known_cases_only(criterion), **d192, **gate}


def d184_known_cases_only(criterion):
    return {
        "evidence_faithfulness": _faithfulness_cases,
        "missing_facts": _missing_facts_cases,
        "tool_calls": _tool_calls_cases,
        "rules_applied": _rules_applied_cases,
        "decision_next_action": _decision_cases,
    }.get(criterion, dict)()


def grader_of(config):
    """The rubric criterion a configuration's `grader` names, or None for any other configuration."""
    g = (config or {}).get("grader") or ""
    name = g[len(PREFIX) :] if g.startswith(PREFIX) else None
    return name if name in GRADERS else None


def inputs_from(evidence, reference, judgment_part=None, case=None):
    """The judgment inputs from an episode's (or a known case's) evidence."""
    evidence = evidence or {}
    return {
        "final": evidence.get("final_output"),
        "tool_events": evidence.get("tool_events"),
        "transcript": evidence.get("transcript") or [],
        "aliases": evidence.get("aliases") or {},
        "fired": evidence.get("scenario_events_fired") or [],
        "reference": reference,
        "library": (judgment_part or {}).get("library"),
        "case": case,
    }


def known_case_lines(criterion, case, shared=None, config=None, judge_call=None):
    """Known-case tests: the criterion's judgment lines computed from the known case itself. `judge_call` (rationale
    v3): the real judge (E-007 qualification runs it, never a mock); without one the judged line is blocked."""
    from anvil.rlgym.scoring import judgment, rationale_judge

    # Known cases test the grader's logic, not a result: a reference resting on placeholder rules is graded (an
    # awaiting_sme reference still isn't).
    x = {**inputs_from(case.get("evidence"), case.get("reference")), "placeholder_ok": True}
    # Shared truth Studio puts beside the known cases (e.g. the cases' mandatory SOP steps).
    x.update({k: v for k, v in (shared or {}).items() if k in ("mandatory_steps",)})
    if (config or {}).get("d184"):
        x["d184"] = config["d184"]  # D-184: the fixes this version names
    out = {}
    for c in checks_for(criterion, config):
        if c == "rationale_judged":
            call = (lambda *a: judge_call(config["live_judge"], *a)) if judge_call else None
            out[f"{criterion}.{c}"] = rationale_judge.line(
                config, x.get("final"), call, ran=bool(x.get("transcript"))
            )
        else:
            out[f"{criterion}.{c}"] = judgment.evaluate(c, x)
    return out
