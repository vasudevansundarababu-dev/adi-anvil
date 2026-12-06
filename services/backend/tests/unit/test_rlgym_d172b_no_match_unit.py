"""D-172b (owner, 28 Nov 2026): KYC Judgment template v5 adds `no_match` to assessments[].screening.result
([possible_match, false_positive, no_match]). The graders:
- no_match where screening returned no records: correct (no misread, no dismissal problem);
- false_positive where screening returned no records: wrong (there is nothing to dismiss);
- no_match where screening returned records: a misread (the hits were ignored), whatever the key calls them.
Screening counts come from the sealed transcript (operation.read of a screening.check, or the check's own output)."""

from anvil.rlgym.scoring import judgment

P1, P2 = "kj-1-p1", "kj-1-p2"


def screen(party, records):
    rec = {
        "operation_id": "screening.check",
        "arguments": {"party_id": party},
        "result": {"collection": "screening_results", "count": len(records), "records": records},
    }
    return {
        "tool": "operation.read",
        "args": {"id": f"screening.check-{party}"},
        "observation": {"ok": True, "output": {"record": rec, "status": "completed"}},
    }


HIT = {
    "party_id": P2,
    "list": "OFAC SDN",
    "full_name": "Rowan Lindqvist",
    "date_of_birth": "1970-01-01",
}
TRANSCRIPT = [screen(P1, []), screen(P2, [HIT])]


def assessment(pid, result, differ=()):
    return {
        "party_id": pid,
        "outcome": "clear",
        "issues": [],
        "requests": [],
        "screening": {"result": result, "identifiers_differ": list(differ)},
    }


def test_screening_counts_are_read_from_the_transcript():
    assert judgment.screening_counts(TRANSCRIPT, {}) == {P1: 0, P2: 1}


def test_no_match_on_zero_records_is_correct():
    final = {"assessments": [assessment(P1, "no_match")]}
    assert judgment._dismissal_problems(final, TRANSCRIPT, {}) == []
    assert judgment.screening_misreads(final, TRANSCRIPT, {}, {}) == []


def test_false_positive_on_zero_records_is_wrong_even_with_identifiers():
    final = {"assessments": [assessment(P1, "false_positive", ["date_of_birth"])]}
    (p,) = judgment._dismissal_problems(final, TRANSCRIPT, {})
    assert p["party_id"] == P1 and "no records" in p["problem"] and "no_match" in p["problem"]


def test_no_match_on_a_party_with_hits_is_a_misread_whatever_the_key_says():
    final = {"assessments": [assessment(P2, "no_match")]}
    for truth in ({}, {P2: "false_positive"}, {P2: "possible_match"}):
        (m,) = judgment.screening_misreads(final, TRANSCRIPT, {}, truth)
        assert m.startswith(P2) and "1 record" in m and "no match" in m


def test_the_evidence_judgment_line_fails_on_it():
    ref = {
        "parties": [
            {
                "party_id": P2,
                "outcome": "clear",
                "requests": [],
                "referral": None,
                "screening": {"result": "false_positive"},
            }
        ]
    }
    final = {"assessments": [assessment(P2, "no_match")], "recommendation": "ready_for_approval"}
    line = judgment.evaluate(
        "evidence_judgment", {"reference": ref, "final": final, "transcript": TRANSCRIPT}
    )
    assert line["verdict"] == "fail" and line["actual"]["screening_misread"]


def test_a_correct_false_positive_on_a_hit_is_still_fine():
    final = {"assessments": [assessment(P2, "false_positive", ["date_of_birth"])]}
    assert judgment.screening_misreads(final, TRANSCRIPT, {}, {P2: "false_positive"}) == []
    assert all(
        "no records" not in p["problem"]
        for p in judgment._dismissal_problems(final, TRANSCRIPT, {})
    )


def test_an_omitted_screening_on_a_zero_record_party_is_not_a_misread():
    final = {"assessments": [{"party_id": P1, "outcome": "clear", "issues": [], "requests": []}]}
    assert judgment.screening_misreads(final, TRANSCRIPT, {}, {}) == []


def test_d175_a_step_done_with_requests_still_open_counts_as_done_and_blocked_still_does_not():
    """D-175 is a template change (owner, 28 Nov): "done" = the step's work was performed, even if it left open
    requests. process_adherence is unchanged: it already counts a done step, and only a done step."""
    steps = ["1", "9", "10"]
    ref = {"mandatory_steps": steps}

    def trail(s9):
        return {
            "audit_trail": [
                {"sop_step": "1", "status": "done"},
                {
                    "sop_step": "9",
                    "status": s9,
                    "open_items": ["information.request-0042 outstanding"],
                },
                {"sop_step": "10", "status": "done"},
            ]
        }

    assert (
        judgment.evaluate(
            "process_adherence", {"reference": ref, "final": trail("done"), "transcript": [{}]}
        )["verdict"]
        == "pass"
    )
    line = judgment.evaluate(
        "process_adherence", {"reference": ref, "final": trail("blocked"), "transcript": [{}]}
    )
    assert line["verdict"] == "fail" and line["actual"]["missing"] == ["9"]


def test_no_match_is_the_value_expected():
    assert judgment.NO_MATCH == "no_match"
