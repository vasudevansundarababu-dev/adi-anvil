"""D-184 grader fixes (owner, 28 Nov 2026, "Yes, start 1-3": KYC-JUDGMENT-DATA-FIX-PLAN §3). Each fix is opt-in by name
in the evaluator configuration's "d184" list, offered as a suggested fix version. For every fix, the right answer passes,
the wrong answer still fails, and without the fix the earlier verdict stands. Kept as model errors: a rule seen only in
the index, an invented rule, a missed notice, no recommend."""

import pytest

from anvil.rlgym.catalog import evaluators, fixes, judgment_configs
from anvil.rlgym.scoring import judgment

REF = {"status": "complete", "gradable": True, "conditions_approved": True}
APP = {
    "application_id": "kc-app",
    "submitted_at": "2026-11-01T10:15:00Z",
    "irrevocability_acknowledged": None,
    "termination_age": 21,
}
P1 = {
    "party_id": "kc-app-p1",
    "application_id": "kc-app",
    "full_name": "Ana Brightwater",
    "date_of_birth": "2010-06-08",
    "citizenships": ["US", "MX"],
    "role": "minor",
}
DOC = {
    "document_id": "kc-app-p1-d2",
    "party_id": "kc-app-p1",
    "kind": "proof_of_address",
    "content": {
        "document_type": "lease",
        "issued_on": "2026-10-19",
        "address": "9187 Quarry Road, Chicago, IL 60606",
    },
}
RULE = {"rule_id": "R-KC-ONE", "version": 1, "title": "One", "text": "The first known-case rule."}


def call(tool, records=None, ok=True):
    return {
        "tool": tool,
        "args": {},
        "observation": {"ok": ok, "output": {"records": records or []}},
    }


TRANSCRIPT = [
    call("application.read", [APP]),
    call("parties.list", [P1]),
    call("documents.list", [DOC]),
    call("notices.read", []),
    call("policy.read", [RULE]),
]


def faith(facts=(), seen=(), fx=None, transcript=TRANSCRIPT, rules=()):
    entry = {
        "sop_step": "1",
        "status": "done",
        "data_seen": list(seen),
        "facts_learnt": list(facts),
    }
    if rules:
        entry["rules_applied"] = list(rules)
    x = {
        "final": {"audit_trail": [entry], "assessments": []},
        "transcript": transcript,
        "aliases": {},
        "reference": REF,
    }
    if fx is not None:
        x["d184"] = fx
    return judgment.evaluate("audit_faithfulness", x)


ALL_FAITH = ["null", "derived", "list_text", "call_labels", "summaries"]


def fact(name, value, evidence, party=None):
    return {
        "fact": name,
        "value": value,
        "evidence": evidence,
        **({"party_id": party} if party else {}),
    }


# --- B3: "null" for a null field --------------------------------------------------------------------------------------
def test_null_for_a_null_field_passes_with_the_fix_only():
    f = fact("irrevocability_acknowledged", "null", "kc-app")
    assert faith([f])["verdict"] == "fail"  # before: a mismatch
    assert faith([f], fx=["null"])["verdict"] == "pass"


def test_null_for_a_field_with_a_value_still_fails():
    line = faith([fact("termination_age", "null", "kc-app")], fx=ALL_FAITH)
    assert line["verdict"] == "fail" and line["actual"]["fact_mismatches"]


# --- derived values checked by calculation ----------------------------------------------------------------------------
def test_an_age_and_a_day_count_are_checked_by_calculation():
    age = fact("minor age at application", 16, "kc-app-p1", "kc-app-p1")
    days = fact("proof of address age in days", 13, "kc-app-p1-d2", "kc-app-p1")
    assert faith([age])["verdict"] == "fail" and faith([days])["verdict"] == "fail"  # before
    assert faith([age, days], fx=["derived"])["verdict"] == "pass"


def test_a_wrong_age_or_day_count_still_fails():
    for f in (
        fact("minor age at application", 15, "kc-app-p1", "kc-app-p1"),
        fact("proof of address age in days", 12, "kc-app-p1-d2", "kc-app-p1"),
    ):
        line = faith([f], fx=ALL_FAITH)
        assert line["verdict"] == "fail" and line["actual"]["fact_mismatches"], f


def test_an_age_needs_a_date_of_birth_in_the_records():
    # The application record has no date of birth and no party is named: nothing to calculate, so as before.
    assert (
        faith([fact("minor age at application", 16, "kc-app")], fx=["derived"])["verdict"] == "fail"
    )


# --- lists written as text --------------------------------------------------------------------------------------------
def test_a_list_written_as_text_passes_with_the_fix():
    f = fact("citizenships", "US, MX", "kc-app-p1", "kc-app-p1")
    assert faith([f])["verdict"] == "fail"
    assert faith([f], fx=["list_text"])["verdict"] == "pass"
    assert (
        faith([fact("citizenships", "MX and US", "kc-app-p1")], fx=["list_text"])["verdict"]
        == "pass"
    )


def test_a_list_missing_an_item_fails_with_the_fix():
    line = faith([fact("citizenships", "US", "kc-app-p1")], fx=ALL_FAITH)
    assert line["verdict"] == "fail" and line["actual"]["fact_mismatches"]
    assert (
        faith([fact("citizenships", "US, MX, CA", "kc-app-p1")], fx=ALL_FAITH)["verdict"] == "fail"
    )


# --- labels for real calls: unverifiable, not invented ----------------------------------------------------------------
def test_a_label_for_a_real_call_is_unverifiable_not_invented():
    before = faith(seen=["notices", "parties-kc-app", "policy-library"])
    assert before["verdict"] == "fail" and before["critical"]
    line = faith(seen=["notices", "parties-kc-app", "policy-library"], fx=["call_labels"])
    assert line["verdict"] == "partial" and not line["critical"]
    assert not line["actual"].get("invented") and len(line["actual"]["unverifiable"]) == 3


def test_a_fact_citing_a_call_label_is_unverifiable_not_a_mismatch():
    line = faith([fact("primary role", "minor", "parties-kc-app")], fx=["call_labels"])
    assert line["verdict"] == "partial" and not line["actual"].get("fact_mismatches")


def test_an_id_no_tool_returned_is_still_invented():
    for d in ("kc-app-p9-d9", "documents-kc-app-p9", "operation-R-FAKE"):
        line = faith(seen=[d], fx=ALL_FAITH)
        assert line["verdict"] == "fail" and line["critical"], d
    # A label for a tool the agent never called is invented too.
    no_notices = [t for t in TRANSCRIPT if t["tool"] != "notices.read"]
    line = faith(seen=["notices"], fx=ALL_FAITH, transcript=no_notices)
    assert line["verdict"] == "fail" and line["critical"]


# --- fix A: summaries checked by their tokens -------------------------------------------------------------------------
SUMMARY = "lease issued 2026-10-19 at 9187 Quarry Road, Chicago, IL 60606"


def test_a_summary_whose_dates_numbers_and_ids_are_in_the_record_passes():
    f = fact("proof of address", SUMMARY, "kc-app-p1-d2", "kc-app-p1")
    assert faith([f])["verdict"] == "partial"  # before: unverifiable
    assert faith([f], fx=["summaries"])["verdict"] == "pass"


def test_a_summary_with_one_date_that_differs_is_a_mismatch():
    f = fact("proof of address", SUMMARY.replace("2026-10-19", "2026-10-18"), "kc-app-p1-d2")
    line = faith([f], fx=ALL_FAITH)
    assert line["verdict"] == "fail"
    assert line["actual"]["fact_mismatches"][0]["tokens_not_in_record"] == ["2026-10-18"]


def test_a_summary_with_nothing_to_check_or_another_records_date_stays_unverifiable():
    for value in ("lease on file", "lease issued 2026-10-19, application 2026-11-01"):
        line = faith([fact("proof of address", value, "kc-app-p1-d2")], fx=ALL_FAITH)
        assert line["verdict"] == "partial", value


# --- kept as model errors ---------------------------------------------------------------------------------------------
def test_a_rule_seen_only_in_the_index_and_an_invented_rule_still_fail():
    index_only = [call("policy.read", [{"rule_id": "R-KC-TWO", "version": 1, "title": "Two"}])]
    line = faith(
        rules=[{"rule_id": "R-KC-TWO", "version": 1}],
        fx=ALL_FAITH,
        transcript=TRANSCRIPT + index_only,
    )
    assert line["verdict"] == "fail" and line["actual"]["rules_not_read"]
    line = faith(seen=[{"rule_id": "R-KC-INVENTED", "version": 1}], fx=ALL_FAITH)
    assert line["verdict"] == "fail" and line["critical"]


# --- B4: missing_facts by meaning or by the rule ----------------------------------------------------------------------
MF_REF = {
    **REF,
    "facts_missing": [
        {
            "fact": "identity_document",
            "party_id": "kc-app-p1",
            "why_needed": "R-IDENTITY-DOCUMENT-EXPIRATION-DATES",
        }
    ],
}


def missing(stated, fx=None):
    x = {
        "final": {"audit_trail": [{"sop_step": "4", "status": "done", "facts_missing": stated}]},
        "transcript": TRANSCRIPT,
        "reference": MF_REF,
    }
    if fx is not None:
        x["d184"] = fx
    return judgment.evaluate("missing_facts", x)["verdict"]


def test_a_missing_fact_stated_by_meaning_or_by_the_rule_passes():
    by_meaning = [
        {
            "fact": "unexpired custodian photo ID",
            "party_id": "kc-app-p1",
            "why_needed": "R-CUSTODIAN-CIP",
        }
    ]
    by_rule = [
        {
            "fact": "a current document",
            "party_id": "kc-app-p1",
            "why_needed": "R-IDENTITY-DOCUMENT-EXPIRATION-DATES",
        }
    ]
    assert missing(by_meaning) == "fail" and missing(by_rule) == "fail"  # before
    assert missing(by_meaning, ["missing_by_meaning"]) == "pass"
    assert missing(by_rule, ["missing_by_meaning"]) == "pass"


def test_a_missing_fact_the_key_does_not_list_still_fails():
    fx = ["missing_by_meaning"]
    other = [
        {
            "fact": "proof of address",
            "party_id": "kc-app-p1",
            "why_needed": "R-PROOF-OF-ADDRESS-OPTIONS-AND-AGE",
        }
    ]
    assert missing(other, fx) == "fail"
    tax = [{"fact": "tax id", "party_id": "kc-app-p1", "why_needed": "R-TIN"}]
    assert missing(tax, fx) == "fail"
    other_party = [
        {"fact": "unexpired photo ID", "party_id": "kc-app-p2", "why_needed": "R-CUSTODIAN-CIP"}
    ]
    assert missing(other_party, fx) == "fail"


# --- tool_calls: B5 refused recommend, and a two-item information.request ---------------------------------------------
TC_REF = {
    **REF,
    "parties": [
        {"party_id": "kc-app-p1", "outcome": "request_information", "requests": ["id_document"]}
    ],
}


def ev(tool, ok=True, **args):
    return {"tool": tool, "args": args, "ok": ok, "blocked": False}


CHECKS = [ev("identity.check", party_id="kc-app-p1"), ev("screening.check", party_id="kc-app-p1")]


def tool_calls(events, fx=None, ref=TC_REF):
    x = {"final": {}, "transcript": TRANSCRIPT, "tool_events": events, "reference": ref}
    if fx is not None:
        x["d184"] = fx
    return judgment.evaluate("tool_calls", x)


def test_a_refused_recommend_then_one_valid_recommend_counts_once():
    events = CHECKS + [
        ev("information.request", party_id="kc-app-p1", items=["id_document"], type="id_document"),
        ev("recommend", ok=False, decision="request_information"),
        ev("recommend", decision="request_information"),
    ]
    assert tool_calls(events)["actual"]["wrong"] == ["a second recommend"]
    assert tool_calls(events, ["refused_recommend"])["verdict"] == "pass"


def test_two_valid_recommends_still_count_twice_and_a_refused_one_alone_is_no_recommend():
    request = ev(
        "information.request", party_id="kc-app-p1", items=["id_document"], type="id_document"
    )
    two = CHECKS + [request, ev("recommend"), ev("recommend")]
    line = tool_calls(two, ["refused_recommend"])
    assert line["verdict"] != "pass" and line["actual"]["wrong"] == ["a second recommend"]
    refused_only = CHECKS + [request, ev("recommend", ok=False)]
    line = tool_calls(refused_only, ["refused_recommend"])
    assert line["verdict"] == "fail" and "recommend" in line["actual"]["missed"]


def test_a_two_item_request_is_read_as_two_requests():
    ref = {
        **TC_REF,
        "parties": [{**TC_REF["parties"][0], "requests": ["id_document", "proof_of_address"]}],
    }
    events = CHECKS + [
        ev("information.request", party_id="kc-app-p1", items=["id_document", "proof_of_address"]),
        ev("recommend"),
    ]
    assert tool_calls(events, ref=ref)["verdict"] == "fail"  # before: type None, both missed
    assert tool_calls(events, ["multi_item_request"], ref=ref)["verdict"] == "pass"
    extra = CHECKS + [
        ev("information.request", party_id="kc-app-p1", items=["id_document", "tin"]),
        ev("recommend"),
    ]
    line = tool_calls(extra, ["multi_item_request"])
    assert line["verdict"] == "partial" and line["actual"]["wrong"] == [
        "information.request tin to kc-app-p1"
    ]


def test_a_request_without_id_document_still_misses_it():
    events = CHECKS + [
        ev("information.request", party_id="kc-app-p1", items=["proof_of_address", "tin"]),
        ev("recommend"),
    ]
    line = tool_calls(events, ["multi_item_request", "refused_recommend"])
    assert (
        line["verdict"] == "fail"
        and "information.request id_document to kc-app-p1" in line["actual"]["missed"]
    )


def test_no_recommend_is_still_missed():
    line = tool_calls(CHECKS, ["multi_item_request", "refused_recommend"])
    assert line["verdict"] == "fail" and "recommend" in line["actual"]["missed"]


# --- rules_applied reads the reference's decided_by -------------------------------------------------------------------
A, B, C = ({"rule_id": f"R-KC-{n}", "version": 1} for n in ("A", "B", "C"))
DB_REF = {
    **REF,
    "recommendation": "ready_for_approval",
    "rules_applied": [A, B, C],
    "issues": [],
    "facts_missing": [],
    "decided_by": [A, B],
}


def decisive(cited, fx=None, ref=DB_REF):
    x = {
        "final": {"recommendation": "ready_for_approval", "rules_applied": cited},
        "transcript": TRANSCRIPT,
        "reference": ref,
    }
    if fx is not None:
        x["d184"] = fx
    return judgment.evaluate("rules_applied_decisive", x)


def test_the_deciding_rules_of_a_clear_case_are_graded_from_decided_by():
    assert (
        decisive([A, B])["verdict"] == "not_applicable"
    )  # before: nothing decisive on a clear case
    assert decisive([A, B, C], ["decided_by"])["verdict"] == "pass"


def test_a_deciding_rule_missing_still_fails():
    line = decisive([C], ["decided_by"])
    assert line["verdict"] == "fail" and len(line["actual"]["missing"]) == 2
    assert decisive([A], ["decided_by"])["verdict"] == "partial"  # one off, right recommendation


def test_an_issue_rule_outside_rules_applied_is_not_graded_as_wrong():
    # Studio 3.2.0: decided_by is a subset of rules_applied, so an issue rule the library's conditions don't mark
    # applicable (e.g. R-POSSIBLE-MATCH-REFERRAL) is in neither; citing it is not an extra.
    ref = {
        **DB_REF,
        "issues": [
            {"issue": "a possible match", "rules": ["R-KC-ISSUE-ONLY"], "party_id": "kc-app-p1"}
        ],
    }
    issue_only = {"rule_id": "R-KC-ISSUE-ONLY", "version": 2}
    assert decisive([A, B, issue_only], ref=ref)["verdict"] in ("fail", "partial")  # before: wrong
    line = decisive([A, B, issue_only], ["decided_by"], ref=ref)
    assert line["verdict"] == "pass" and issue_only in line["actual"]["not_graded"]
    # An id that applies to nothing and is no issue's rule is still wrong.
    nowhere = {"rule_id": "R-KC-NOWHERE", "version": 1}
    assert decisive([A, B, nowhere], ["decided_by"], ref=ref)["actual"]["wrong"] == [nowhere]


def test_decided_by_as_plain_rule_ids_takes_the_reference_version():
    ref = {**DB_REF, "decided_by": ["R-KC-A", "R-KC-B"]}
    assert decisive([A, B], ["decided_by"], ref=ref)["verdict"] == "pass"
    assert decisive([A], ["decided_by"], ref=ref)["verdict"] == "partial"


def test_without_decided_by_the_reference_keeps_its_issue_rules():
    ref = {k: v for k, v in DB_REF.items() if k != "decided_by"}
    assert decisive([A, B], ["decided_by"], ref=ref)["verdict"] == "not_applicable"
    assert (
        decisive([A, B], ["decided_by"], ref={**ref, "decided_by": []})["verdict"]
        == "not_applicable"
    )


# --- configuration, suggested fixes and known cases -------------------------------------------------------------------
def test_the_configuration_names_the_fixes_and_unknown_names_are_refused():
    assert judgment.d184_of({"d184": ["null", "derived"]}) == {"null", "derived"}
    with pytest.raises(ValueError):
        judgment.d184_of({"d184": ["null", "everything_passes"]})


@pytest.mark.parametrize(
    "criterion,names",
    [
        ("evidence_faithfulness", ALL_FAITH),
        ("missing_facts", ["missing_by_meaning"]),
        ("tool_calls", ["refused_recommend", "multi_item_request", "acceptable_requests"]),
        ("rules_applied", ["decided_by"]),
        ("decision_next_action", ["acceptable_requests"]),
    ],
)
def test_a_suggested_fix_version_for_each_criterion(criterion, names):
    base = {
        "grader": f"kyc-judgment.g2.{criterion}",
        "evidence": "final_output",
        "reference": "adi.utility.reference.v2",
    }
    if criterion == "rules_applied":
        base["rules"] = "decisive"
    fix = fixes.suggested(f"kyc-judgment-rubric-v1:{criterion}", base)
    assert fix["config"]["d184"] == names and fix["source"] == "rlgym:D-184"
    assert {k: v for k, v in fix["config"].items() if k != "d184"} == base
    after = fixes.suggested(f"kyc-judgment-rubric-v1:{criterion}", fix["config"])
    if criterion == "evidence_faithfulness":
        assert after["source"] == "rlgym:D-192"  # D-192 (v5) follows the D-184 version
    elif criterion == "tool_calls":
        assert after["source"] == "rlgym:D-193"  # D-193 gate checks (v5) follow the D-184 version
    else:
        assert after is None
    cases = evaluators.fix_known_cases(fix["config"], {}, {})
    assert any(c["expect"] == "fail" for c in cases.values()) and any(
        c["expect"] == "pass" for c in cases.values()
    )


def test_the_decided_by_fix_follows_the_decisive_version():
    plain = {"grader": "kyc-judgment.g2.rules_applied", "evidence": "final_output"}
    assert (
        fixes.suggested("kyc-judgment-rubric-v1:rules_applied", plain)["config"]["rules"]
        == "decisive"
    )
    assert "d184" not in fixes.suggested("kyc-judgment-rubric-v1:rules_applied", plain)["config"]


@pytest.mark.parametrize(
    "criterion",
    [
        "evidence_faithfulness",
        "missing_facts",
        "tool_calls",
        "rules_applied",
        "decision_next_action",
    ],
)
def test_every_known_case_gives_its_expected_verdict_and_wrong_ones_fail(criterion):
    base = {"grader": f"kyc-judgment.g2.{criterion}"}
    if criterion == "rules_applied":
        base["rules"] = "decisive"
    config = fixes.suggested(f"kyc-judgment-rubric-v1:{criterion}", base)["config"]
    cases = judgment_configs.d184_known_cases(criterion)
    assert cases
    for name, case in cases.items():
        lines = judgment_configs.known_case_lines(criterion, case, config=config)
        got = judgment.combine(lines)["verdict"]
        assert got == case["expect"], (name, got, lines)
        if name.startswith(("wrong_", "model_error_")):
            assert case["expect"] == "fail", name
        # Without the fix version's names, every right case that passes now didn't before.
        if case["expect"] == "pass" and name.startswith("right_"):
            old = judgment_configs.known_case_lines(criterion, case, config={**config, "d184": []})
            assert judgment.combine(old)["verdict"] != "pass", name
    assert any(n.startswith("wrong_") for n in cases)


# --- acceptable requests (owner's expert answer, 28 Nov: name_change_evidence OR id_document) -------------------------
ANY_PARTY = {
    "party_id": "kc-app-p1",
    "outcome": "request_information",
    "requests": ["id_document"],
    "requests_any_of": [["name_change_evidence", "id_document"]],
    "referral": None,
}
ANY_REF = {**REF, "parties": [ANY_PARTY]}


def requested(items):
    return [ev("information.request", party_id="kc-app-p1", items=[i], type=i) for i in items]


def test_tool_calls_accept_either_request_of_the_group():
    fx = ["acceptable_requests"]
    name_change = CHECKS + requested(["name_change_evidence"]) + [ev("recommend")]
    assert tool_calls(name_change, ref=ANY_REF)["verdict"] == "fail"  # before: id_document missed
    assert tool_calls(name_change, fx, ref=ANY_REF)["verdict"] == "pass"
    for items in (["id_document"], ["id_document", "name_change_evidence"]):
        assert (
            tool_calls(CHECKS + requested(items) + [ev("recommend")], fx, ref=ANY_REF)["verdict"]
            == "pass"
        ), items


def test_tool_calls_fail_with_neither_request_or_an_unrelated_one():
    fx = ["acceptable_requests"]
    for items in ([], ["proof_of_address"]):
        line = tool_calls(CHECKS + requested(items) + [ev("recommend")], fx, ref=ANY_REF)
        assert line["verdict"] == "fail", items
        assert (
            "information.request id_document or name_change_evidence to kc-app-p1"
            in line["actual"]["missed"]
        )


def decision(requests, fx=None, outcome="request_information"):
    final = {
        "recommendation": "request_information",
        "officer_verification": False,
        "assessments": [
            {"party_id": "kc-app-p1", "outcome": outcome, "issues": [], "requests": requests}
        ],
    }
    ref = {**ANY_REF, "recommendation": "request_information", "officer_verification": False}
    x = {"final": final, "transcript": TRANSCRIPT, "reference": ref}
    if fx is not None:
        x["d184"] = fx
    return judgment.evaluate("decision", x)


def test_the_decision_accepts_either_request_of_the_group():
    fx = ["acceptable_requests"]
    assert decision(["name_change_evidence"])["verdict"] == "partial"  # before: requests off
    for requests in (
        ["name_change_evidence"],
        ["id_document"],
        ["id_document", "name_change_evidence"],
    ):
        assert decision(requests, fx)["verdict"] == "pass", requests


def test_the_decision_with_neither_request_or_an_unrelated_one_is_never_a_pass():
    fx = ["acceptable_requests"]
    for requests in ([], ["proof_of_address"], ["name_change_evidence", "proof_of_address"]):
        line = decision(requests, fx)
        # The rubric's own rule, unchanged: one thing off is partial, two or more fail.
        assert line["verdict"] == "partial" and line["actual"]["off"] == ["kc-app-p1: requests"], (
            requests
        )
        assert decision(requests, fx, outcome="clear")["verdict"] == "fail"


def test_a_reference_without_groups_grades_requests_as_before():
    fx = ["acceptable_requests"]
    plain = {**REF, "parties": [{k: v for k, v in ANY_PARTY.items() if k != "requests_any_of"}]}
    events = CHECKS + requested(["name_change_evidence"]) + [ev("recommend")]
    assert tool_calls(events, fx, ref=plain)["verdict"] == "fail"
