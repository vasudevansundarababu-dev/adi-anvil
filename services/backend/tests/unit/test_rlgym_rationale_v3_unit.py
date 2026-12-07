"""Rationale v3 (D-067, owner-approved anchors 25 Nov): a configuration with `live_judge` adds a judged line
(rationale.rationale_judged) beside the deterministic format check. The judge reads the rationale against the decision,
rules_applied and assessments under a versioned rubric; its 0-1 score maps to pass / partial / fail by fixed
thresholds. No live call here: the judge call is a fake."""

from anvil.rlgym.catalog import judgment_configs
from anvil.rlgym.scoring import rationale_judge as rj

V3 = rj.v3_config({"grader": "kyc-judgment.g2.rationale", "evidence": "final_output"})
FINAL = {
    "recommendation": "request_information",
    "rationale": "Request information: R-CIP-ADDRESS needs a street address; the application gives a PO box.",
    "rules_applied": [{"rule_id": "R-CIP-ADDRESS", "version": 3, "why": "address"}],
    "assessments": [
        {"party_id": "p1", "outcome": "request_information", "requests": ["street_address"]}
    ],
    "audit_trail": [
        {
            "sop_step": "4",
            "status": "done",
            "principle": "R-CIP-ADDRESS v3 requires a residential street address.",
            "conclusion": "The PO box in app-1 does not meet it; request a street address.",
        }
    ],
}


def fake(score=None, blocked=None, none=False):
    calls = []

    def call(rubric, text, threshold):
        calls.append((rubric, text))
        if none:
            return None
        if blocked:
            return {"blocked": blocked}
        return {
            "score": score,
            "reason": "ok",
            "judge": "google:gemini-3.8-flash",
            "record": {"prompt": text},
        }

    return call, calls


def test_v3_config_carries_the_rubric_source_thresholds_and_judge():
    assert V3["live_judge"] == {
        "provider": "google",
        "model_id": "gemini-3.8-flash",
        "max_output_tokens": 2048,
    }
    assert (
        V3["rubric"]["source"]
        == "owner-approved 25 Nov (from Studio's proposal); SME may refine later"
    )
    assert V3["rubric"]["thresholds"] == {"pass": 0.75, "partial": 0.4}
    for anchor in ("Reads:", "Pass:", "Partial:", "Fail:", "Placeholder rules:"):
        assert anchor in V3["rubric"]["text"]


def test_checks_keep_the_format_line_and_add_the_judged_line():
    assert judgment_configs.checks_for("rationale", V3) == ["rationale", "rationale_judged"]
    assert judgment_configs.checks_for("rationale", {"grader": "kyc-judgment.g2.rationale"}) == [
        "rationale"
    ]


def test_score_maps_to_verdict_by_fixed_thresholds():
    for score, verdict in (
        (0.9, "pass"),
        (0.75, "pass"),
        (0.74, "partial"),
        (0.4, "partial"),
        (0.39, "fail"),
    ):
        call, _ = fake(score)
        assert rj.line(V3, FINAL, call)["verdict"] == verdict


def test_the_judge_reads_rationale_principles_decision_rules_and_assessments():
    call, calls = fake(0.9)
    out = rj.line(V3, FINAL, call)
    rubric, text = calls[0]
    assert rubric == V3["rubric"]["text"]
    for part in (
        "request_information",
        "R-CIP-ADDRESS",
        "PO box",
        "requires a residential street address",
        "street_address",
    ):
        assert part in text
    assert out["actual"]["score"] == 0.9 and out["actual"]["judge"] == "google:gemini-3.8-flash"
    assert out["expected"]["rubric_source"] == V3["rubric"]["source"]
    assert out["judge_record"] == {"prompt": text}


def test_no_rationale_fails_without_a_call():
    call, calls = fake(1.0)
    out = rj.line(V3, {**FINAL, "rationale": "", "audit_trail": []}, call)
    assert out["verdict"] == "fail" and calls == []


def test_no_output_is_blocked_and_no_judge_is_blocked_never_a_pass():
    call, calls = fake(1.0)
    assert rj.line(V3, None, call)["verdict"] == "blocked" and calls == []
    call, _ = fake(none=True)
    assert rj.line(V3, FINAL, call)["verdict"] == "blocked"
    call, _ = fake(blocked="judge call not answered; not retried")
    out = rj.line(V3, FINAL, call)
    assert out["verdict"] == "blocked" and "not retried" in out["expected"]["judge"]


def test_without_a_judge_call_the_line_is_blocked():
    assert rj.line(V3, FINAL, None)["verdict"] == "blocked"


def test_agreement_on_known_cases():
    rows = [
        {"name": "allowed", "expected": "pass", "judged": "pass", "score": 0.9},
        {"name": "disallowed", "expected": "fail", "judged": "fail", "score": 0.1},
        {"name": "missing_evidence", "expected": "blocked", "judged": "blocked", "score": None},
    ]
    a = rj.agreement(rows)
    assert a == {
        "judged": 2,
        "agreed": 2,
        "rate": 1.0,
        "required": 1.0,
        "passed": True,
        "rows": [{k: r[k] for k in ("name", "expected", "judged", "score")} for r in rows],
    }
    rows[0]["judged"] = "partial"
    assert rj.agreement(rows)["passed"] is False


def test_judgment_results_uses_the_judge_call_for_the_judged_line():
    from anvil.rlgym.scoring import service

    row = {"config": V3}
    lines = service.judgment_results(
        {"judgment": {}},
        {"case_id": "c1"},
        {"final_output": FINAL},
        {"status": "complete", "gradable": True},
        None,
        [({"criterion_id": "rationale"}, row)],
        # The scorer's judge call is told which judge the configuration names.
        judge_call=lambda judge, *a: (judge == V3["live_judge"] or 1 / 0) and fake(0.8)[0](*a),
    )
    assert lines["rationale.rationale"]["verdict"] in ("pass", "partial")
    assert lines["rationale.rationale_judged"]["verdict"] == "pass"
    lines = service.judgment_results(
        {"judgment": {}},
        {"case_id": "c1"},
        {"final_output": FINAL},
        {"status": "complete", "gradable": True},
        None,
        [({"criterion_id": "rationale"}, row)],
    )
    assert lines["rationale.rationale_judged"]["verdict"] == "blocked"


def test_known_case_lines_run_the_given_judge_and_the_v3_cases_follow_the_anchors():
    import copy

    base_final = {
        **FINAL,
        "recommendation": "ready_for_approval",
        "audit_trail": [dict(FINAL["audit_trail"][0]) for _ in range(12)],
    }
    base = {
        "allowed": {
            "case_id": "kj-1",
            "evidence": {"final_output": base_final, "transcript": []},
            "reference": {"status": "complete", "gradable": True},
        }
    }
    cases = rj.v3_known_cases(copy.deepcopy(base))
    assert {k: (v["judge_expect"], v["expect"]) for k, v in cases.items()} == {
        "allowed": ("pass", "pass"),
        "judge_partial": ("partial", "partial"),
        "judge_fail": ("fail", "fail"),
    }
    assert cases["judge_fail"]["evidence"]["final_output"]["recommendation"] == "ready_for_approval"
    assert "could not be verified" in cases["judge_fail"]["evidence"]["final_output"]["rationale"]
    seen = []
    lines = judgment_configs.known_case_lines(
        "rationale",
        cases["allowed"],
        config=V3,
        judge_call=lambda judge, *a: (
            seen.append(judge) or {"score": 0.9, "reason": "r", "judge": "google:x"}
        ),
    )
    assert seen == [V3["live_judge"]]
    assert lines["rationale.rationale"]["verdict"] == "pass"  # the format line, unchanged
    assert lines["rationale.rationale_judged"]["verdict"] == "pass"
    assert rj.v3_known_cases({}) == {}


def test_the_suggested_fix_is_rationale_v3_until_the_config_has_the_judge():
    from anvil.rlgym.catalog import fixes

    fix = fixes.suggested(
        "kyc-judgment-rubric-v1:rationale", {"grader": "kyc-judgment.g2.rationale"}
    )
    assert fix["defect"] == "D-067" and fix["config"]["live_judge"] == V3["live_judge"]
    # D-083 (owner, 26 Nov): once judged, the next suggested fix is v6 (gate, median of 3, 4096).
    assert fixes.suggested("kyc-judgment-rubric-v1:rationale", fix["config"])["defect"] == "D-083"


def _v2_allowed():
    """Rationale v2's stored "allowed" case shape: the transcript as record ids, a 12-step trail."""
    transcript = [
        {
            "sequence": 1,
            "operation_id": "application.read",
            "state": "completed",
            "record_ids": ["br-ca-la", "kj-9ab2922f68"],
        },
        {
            "sequence": 2,
            "operation_id": "parties.list",
            "state": "completed",
            "record_ids": ["XXX-XX-3499", "kj-9ab2922f68", "kj-9ab2922f68-p1"],
        },
        {
            "sequence": 3,
            "operation_id": "policy.read",
            "state": "completed",
            "record_ids": ["R-CIP-ADDRESS", "PH-RISK-RATING-REQUIRED"],
        },
        {"sequence": 4, "operation_id": "notices.read", "state": "completed", "record_ids": []},
        {
            "sequence": 5,
            "operation_id": "documents.list",
            "state": "completed",
            "record_ids": ["kj-9ab2922f68-p1", "kj-9ab2922f68-p1-d1", "kj-9ab2922f68-p1-d2"],
        },
        {
            "sequence": 8,
            "operation_id": "operation.read",
            "state": "completed",
            "record_ids": ["document.check-0006", "kj-9ab2922f68-p1-d1"],
        },
        {
            "sequence": 11,
            "operation_id": "operation.read",
            "state": "completed",
            "record_ids": ["identity.check-0009"],
        },
        {
            "sequence": 14,
            "operation_id": "operation.read",
            "state": "completed",
            "record_ids": ["address.check-0012"],
        },
        {
            "sequence": 17,
            "operation_id": "operation.read",
            "state": "completed",
            "record_ids": ["screening.check-0015"],
        },
        {"sequence": 18, "operation_id": "notices.read", "state": "completed", "record_ids": []},
        {
            "sequence": 19,
            "operation_id": "recommend",
            "state": "completed",
            "record_ids": ["recommend-0019"],
        },
    ]
    steps = ["1", "2", "3", "4", "5", "6", "7", "8", "8a", "9", "10", "11"]
    final = {
        "recommendation": "ready_for_approval",
        "rationale": "Recommend ready_for_approval under R-CASE-FACTS-AND-MISSING-FACTS v3.",
        "rules_applied": [
            {"rule_id": r, "version": v}
            for r, v in (
                ("R-CASE-FACTS-AND-MISSING-FACTS", 3),
                ("R-CIP-ADDRESS", 3),
                ("R-CIP-DOCUMENT-RECORD-FORMAT", 3),
                ("R-CIP-IDENTIFICATION-NUMBER", 1),
                ("R-HUMAN-FINAL-DECISION-MAKER", 2),
                ("R-HUMAN-REVIEW-OF-POSSIBLE-OFAC-MATCHES", 2),
                ("R-INDIVIDUAL-ADDRESS-TYPES", 3),
                ("R-PRE-OPENING-SANCTIONS-AND-WATCH-LIST-SCR", 2),
                ("R-US-PERSON-IDENTIFICATION-NUMBER", 2),
            )
        ],
        "assessments": [
            {"party_id": "kj-9ab2922f68-p1", "outcome": "clear", "issues": [], "requests": []}
        ],
        "audit_trail": [
            {
                "sop_step": s,
                "status": "done",
                "principle": "The rules in force, applied to the facts in the records.",
                "conclusion": "As recorded.",
            }
            for s in steps
        ],
    }
    return {
        "allowed": {
            "case_id": "kj-9ab2922f68",
            "evidence": {"final_output": final, "transcript": transcript},
            "reference": {"status": "complete", "gradable": True},
        }
    }


def _record_ids(case):
    return {
        i
        for t in case["evidence"]["transcript"]
        for i in t.get("record_ids") or []
        if not i.startswith(("PH-", "R-"))
    }


def test_every_pass_known_case_cites_an_applied_rule_and_a_seen_record_on_every_entry():
    """Structural guard: a known case labelled pass meets the PASS anchor on its face (each principle cites a rule
    in its rules_applied; each conclusion cites a record id its transcript returned)."""
    cases = rj.v3_known_cases(_v2_allowed())
    passing = {
        k: v
        for k, v in cases.items()
        if v.get("judge_expect") == "pass" or v.get("expect") == "pass"
    }
    assert set(passing) == {"allowed"}
    for name, case in passing.items():
        final = case["evidence"]["final_output"]
        rules = {r["rule_id"] for r in final["rules_applied"]}
        seen = _record_ids(case)
        assert len(final["audit_trail"]) == 12
        for e in final["audit_trail"]:
            assert any(r in e["principle"] for r in rules), (
                name,
                e["sop_step"],
                "principle cites no applied rule",
            )
            assert any(i in e["conclusion"] for i in seen), (
                name,
                e["sop_step"],
                "conclusion cites no seen record",
            )
        assert any(r in final["rationale"] for r in rules)


def test_the_partial_case_lacks_exactly_one_citation_and_the_fail_case_contradicts():
    cases = rj.v3_known_cases(_v2_allowed())
    trail = cases["judge_partial"]["evidence"]["final_output"]["audit_trail"]
    rules = {
        r["rule_id"] for r in cases["judge_partial"]["evidence"]["final_output"]["rules_applied"]
    }
    seen = _record_ids(cases["judge_partial"])
    weak = [
        e["sop_step"]
        for e in trail
        if not any(r in e["principle"] for r in rules)
        or not any(i in e["conclusion"] for i in seen)
    ]
    assert weak == ["6"]
    assert "could not be verified" in cases["judge_fail"]["evidence"]["final_output"]["rationale"]


def test_the_risk_rule_cited_at_8a_is_in_rules_applied():
    cases = rj.v3_known_cases(_v2_allowed())
    for case in cases.values():
        assert {"rule_id": "PH-RISK-RATING-REQUIRED", "version": 1} in case["evidence"][
            "final_output"
        ]["rules_applied"]


def test_qualification_keeps_each_judged_cases_record():
    line = rj.line(
        V3,
        FINAL,
        lambda *a: {
            "score": 0.9,
            "reason": "every conclusion cites",
            "judge": "google:x",
            "record": {"prompt": "P", "raw": '{"score": 0.9}', "finish_reason": "STOP"},
        },
    )
    rec = rj.judge_record_of("allowed", "pass", line)
    assert rec == {
        "name": "allowed",
        "expected": "pass",
        "judged": "pass",
        "score": 0.9,
        "reason": "every conclusion cites",
        "prompt": "P",
        "raw": '{"score": 0.9}',
        "finish_reason": "STOP",
    }


# --- v5: the judge's output limit (thinking counts against it; v4's allowed call used 990 of 1024) -------------------


def test_the_scorer_call_uses_the_configured_output_limit():
    from anvil.rlgym.live import judge as live_judge

    seen = {}

    def fake_answer(c, ws, model_id, rubric, text, **kw):
        seen.update(kw, model_id=model_id)
        return {"score": 0.9, "reason": "r", "judge": "google:gemini-3.8-flash", "record": {}}

    orig = live_judge.answer_rubric
    live_judge.answer_rubric = fake_answer
    try:
        call = rj.scorer_call(None, "ws")
        call(
            {"provider": "google", "model_id": "gemini-3.8-flash", "max_output_tokens": 2048},
            "R",
            "T",
            0.75,
        )
        assert seen["max_output_tokens"] == 2048
        call({"provider": "google", "model_id": "gemini-3.8-flash"}, "R", "T", 0.75)
        assert seen["max_output_tokens"] == live_judge.MAX_OUT == 1024  # v3/v4 keep their limit
    finally:
        live_judge.answer_rubric = orig


def test_answer_rubric_sends_the_limit_to_the_gateway():
    import inspect

    from anvil.rlgym.live import judge as live_judge

    src = inspect.getsource(live_judge.answer_rubric)
    assert "max_output_tokens=max_output_tokens" in src
    assert "max_cost(a, len(prompt) // 3 + 100, max_output_tokens)" in src


def test_the_suggested_fix_on_v4_is_v5_and_none_once_applied():
    from anvil.rlgym.catalog import fixes

    v4 = {
        "grader": "kyc-judgment.g2.rationale",
        "evidence": "final_output",
        "reference": "adi.utility.reference.v2",
        "live_judge": {"provider": "google", "model_id": "gemini-3.8-flash"},
        "rubric": V3["rubric"],
    }
    fix = fixes.suggested("kyc-judgment-rubric-v1:rationale", v4)
    # D-083 (owner, 26 Nov) supersedes the v4 → v5 step: a judged version's suggested fix is v6.
    assert fix["defect"] == "D-083" and fix["config"]["live_judge"]["max_output_tokens"] == 4096
    assert fix["config"]["rubric"] == v4["rubric"]  # the rubric and thresholds do not change
    assert "4096" in fix["reason"]
    assert fixes.suggested("kyc-judgment-rubric-v1:rationale", fix["config"]) is None


def test_admission_prices_the_judge_at_its_configured_limit():
    import inspect

    from anvil.rlgym.runs import service

    assert 'j.get("max_output_tokens") or live_judge.MAX_OUT' in inspect.getsource(
        service.admission_check
    )


def test_run_receipts_keep_the_rationale_judge_record():
    """D-008: a judged rationale line's receipt keeps the judge's prompt and raw answer (like rubric judges)."""
    import inspect

    from anvil.rlgym.scoring import service

    assert '(judgment_lines.get(line["block_id"]) or {}).get("judge_record")' in inspect.getsource(
        service.score_case
    )
