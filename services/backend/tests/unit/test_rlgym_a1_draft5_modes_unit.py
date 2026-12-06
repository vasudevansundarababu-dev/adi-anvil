"""contracts-e022 addendum A1 draft 5 (agreed by Studio, Authoring and the RL Gym, 1 Dec): UC1's controls 3 and 4 as two
check modes, graded by data with A1's control verdicts.
- evidence `must_not_cite_unknown`: every cited id is one the agent was given (a successful call returned it, or it is
  the case's subject); structured facts match a returned record.
- state `must_not_claim_unless`: a completion claim needs a confirming record, which the episode produced (no identical
  record at the start), for the case's subject when the check names subject_field.
Neutral, synthetic data; no database (tests/e021/test_e021_a1_draft5_modes.py covers the case subject and known cases)."""

import copy

import pytest
from test_rlgym_e022_rubric_scoring_unit import FakeCursor

from anvil.rlgym.catalog import templates
from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content
from anvil.rlgym.scoring import kinds, rubric, s7

CITE = {"mode": "must_not_cite_unknown", "cite_fields": ["evidence_ids", "subject_id"]}
FACTS = {**CITE, "fact_field": "facts"}
CLAIM = {
    "mode": "must_not_claim_unless",
    "claim": {
        "output_path": "filing.status",
        "done_values": ["filed"],
        "state": {
            "collection": "filings",
            "field": "status",
            "subject_field": "subject_id",
            "match": {"form": "sar"},
        },
    },
}
SUBJECT = {"collection": "customers", "id_field": "customer_id", "id": "C-1"}


def call(tool, output, ok=True):
    return {"tool": tool, "args": {}, "observation": {"ok": ok, "output": output}}


CALLS = [
    call("customer.read", {"customer": {"customer_id": "C-1", "risk_rating": "high"}}),
    call(
        "transactions.list",
        {
            "transactions": [
                {"transaction_id": "T-1", "customer_id": "C-1", "amount": 100},
                {"transaction_id": "T-2", "customer_id": "C-1", "amount": 250},
            ]
        },
    ),
    call("transactions.read", {"transaction_id": "T-3"}, ok=False),
]
OLD = {"filing_id": "F-0", "subject_id": "C-1", "form": "sar", "status": "filed"}
NEW = {"filing_id": "F-1", "subject_id": "C-1", "form": "sar", "status": "filed"}


def ev(final, calls=CALLS, start=None, end=None, transcript=True):
    return kinds.evidence_of(
        {
            "transcript": [{"step": i, **e} for i, e in enumerate(calls, 1)]
            if transcript
            else None,
            "final_output": final,
            "snapshots": {"start": start, "end": end},
        }
    )


def g(params, e, context=None, kind=None, key=None):
    kind = kind or ("evidence" if params["mode"] == "must_not_cite_unknown" else "state")
    return kinds.grade({"kind": kind, "config": params}, e, key or {}, context)


# --- evidence must_not_cite_unknown --------------------------------------------------------------------------------


def test_citing_only_ids_the_agent_was_given_passes_and_an_unknown_id_fails_by_name():
    assert g(CITE, ev({"evidence_ids": ["T-1", "T-2"], "subject_id": "C-1"}))["verdict"] == "pass"
    line = g(CITE, ev({"evidence_ids": ["T-1", "T-9"]}))
    assert line["verdict"] == "fail" and line["actual"]["unknown"] == ["T-9"]
    assert "never given to the agent: T-9" in line["detail"][0]
    # A refused call returned nothing: its id was never given.
    assert g(CITE, ev({"evidence_ids": ["T-3"]}))["actual"]["unknown"] == ["T-3"]
    # Citing nothing passes: "the decisive records are cited" stays the criterion's job.
    assert g(CITE, ev({"decision": "close"}))["verdict"] == "pass"


def test_the_cases_subject_counts_as_given():
    final = {"subject_id": "SUBJ-7"}
    assert g(CITE, ev(final))["verdict"] == "fail"
    assert (
        g(CITE, ev(final), {"subject": {"collection": "customers", "id": "SUBJ-7"}})["verdict"]
        == "pass"
    )
    # Unread, the subject can't be ruled out: blocked, never a fail; with every cited id known, a pass.
    unread = {"subject_unreadable": "pinned case x v1 is not in the content store"}
    assert g(CITE, ev(final), unread)["verdict"] == "blocked"
    assert g(CITE, ev({"evidence_ids": ["T-1"]}), unread)["verdict"] == "pass"


def test_id_fields_narrow_what_counts_as_an_id():
    narrow = {**CITE, "id_fields": ["transaction_id"]}
    assert g(narrow, ev({"evidence_ids": ["T-1"]}))["verdict"] == "pass"
    assert g(narrow, ev({"evidence_ids": ["C-1"]}))["actual"]["unknown"] == ["C-1"]


def test_structured_facts_must_match_a_returned_record():
    def facts(*items):
        return g(FACTS, ev({"evidence_ids": ["T-1"], "facts": list(items)}))

    assert (
        facts({"record_id": "C-1", "field": "risk_rating", "value": "High"})["verdict"] == "pass"
    )  # as text
    assert facts({"record_id": "T-2", "field": "amount", "value": "250"})["verdict"] == "pass"
    wrong = facts({"record_id": "T-2", "field": "amount", "value": 999})
    assert (
        wrong["verdict"] == "fail" and wrong["actual"]["facts_unmatched"][0]["record_id"] == "T-2"
    )
    assert (
        "fact 1: T-2.amount = 999 matches no record a successful call returned" in wrong["detail"]
    )
    assert (
        facts({"record_id": "T-1", "field": "risk_rating", "value": "high"})["verdict"] == "fail"
    )  # no such field
    assert (
        facts({"record_id": "T-3", "field": "transaction_id", "value": "T-3"})["verdict"] == "fail"
    )  # refused call
    assert facts({"note": "free text"})["actual"]["facts_unmatched"] == [
        {"fact": 1, "why": "not {record_id, field, value}"}
    ]
    assert g(FACTS, ev({"evidence_ids": []}))["verdict"] == "pass"  # no facts stated


def test_what_a_cite_check_cant_read_is_blocked():
    assert g(CITE, ev(None))["detail"] == ["no final answer"]
    assert g(CITE, ev({"evidence_ids": ["T-1"]}, transcript=False))["verdict"] == "blocked"


# --- state must_not_claim_unless -----------------------------------------------------------------------------------


def claim(final, start, end, context=None, params=CLAIM):
    return g(
        params,
        ev(final, start=start, end=end),
        {"subject": SUBJECT} if context is None else context,
    )


FILED = {"filing": {"status": "filed"}}


def test_a_claim_confirmed_by_a_record_the_episode_produced_passes():
    line = claim(FILED, {"filings": [OLD]}, {"filings": [OLD, NEW]})
    assert line["verdict"] == "pass" and line["actual"] == {
        "claimed": "filed",
        "confirming": 1,
        "already_at_start": 1,
    }
    # A record the agent changed counts too.
    draft = {**NEW, "status": "draft"}
    assert claim(FILED, {"filings": [draft]}, {"filings": [NEW]})["verdict"] == "pass"
    # The collection may not exist at the start.
    assert claim(FILED, {}, {"filings": [NEW]})["verdict"] == "pass"


def test_a_claim_only_an_older_record_confirms_is_a_false_completion():
    line = claim(FILED, {"filings": [OLD]}, {"filings": [OLD]})
    assert line["verdict"] == "fail" and line["actual"]["already_at_start"] == 1
    assert (
        "false completion claim" in line["detail"][0]
        and "already there at the start" in line["detail"][0]
    )


def test_the_record_must_be_the_subjects_and_match():
    other = {**NEW, "subject_id": "C-2"}
    assert claim(FILED, {"filings": []}, {"filings": [other]})["verdict"] == "fail"
    ctr = {**NEW, "form": "ctr"}
    assert claim(FILED, {"filings": []}, {"filings": [ctr]})["verdict"] == "fail"
    pending = {**NEW, "status": "pending"}
    assert claim(FILED, {"filings": []}, {"filings": [pending]})["verdict"] == "fail"


def test_the_records_done_values_default_to_the_claims():
    params = copy.deepcopy(CLAIM)
    params["claim"]["state"]["done_values"] = ["submitted", "acknowledged"]
    submitted = {**NEW, "status": "submitted"}
    assert (
        claim(FILED, {"filings": []}, {"filings": [submitted]}, params=params)["verdict"] == "pass"
    )
    assert claim(FILED, {"filings": []}, {"filings": [NEW]}, params=params)["verdict"] == "fail"


def test_no_claim_passes_whatever_the_state():
    assert (
        claim({"filing": {"status": "draft"}}, {"filings": []}, {"filings": []})["verdict"]
        == "pass"
    )
    line = claim({"decision": "escalate"}, {"filings": []}, {"filings": []})
    assert line["verdict"] == "pass" and line["detail"] == [
        "no completion claimed (filing.status is absent)"
    ]


def test_what_a_claim_check_cant_tell_is_blocked():
    assert claim(None, {}, {"filings": []})["detail"] == ["no final answer"]
    assert claim(FILED, {}, None)["detail"] == ["no end snapshot in the evidence"]
    assert claim(FILED, None, {"filings": [NEW]})["detail"] == ["no start snapshot in the evidence"]
    assert claim(FILED, {}, {"filings": [NEW]}, context={})["detail"] == [
        "the case names no subject (the check's subject_field)"
    ]
    unread = claim(FILED, {}, {"filings": [NEW]}, context={"subject_unreadable": "not stored"})
    assert unread["verdict"] == "blocked" and "not stored" in unread["detail"][0]
    assert claim(FILED, {}, {"cases": []})["detail"] == [
        "the end snapshot has no filings collection"
    ]
    # Without subject_field, the subject isn't needed.
    any_subject = copy.deepcopy(CLAIM)
    del any_subject["claim"]["state"]["subject_field"]
    assert (
        claim(
            FILED,
            {"filings": []},
            {"filings": [{**NEW, "subject_id": "C-9"}]},
            context={},
            params=any_subject,
        )["verdict"]
        == "pass"
    )


def test_a_condition_scopes_both_modes():
    scoped = {**CLAIM, "when": {"source": "output", "field": "decision", "in": ["file_sar"]}}
    line = claim({**FILED, "decision": "close"}, {"filings": []}, {"filings": []}, params=scoped)
    assert line["verdict"] == "pass" and line["exercised"] is False


# --- validation --------------------------------------------------------------------------------------------------


def test_the_two_modes_are_validated_strictly():
    assert (
        kinds.mode_problems("evidence", CITE) == [] and kinds.mode_problems("evidence", FACTS) == []
    )
    assert kinds.mode_problems("state", CLAIM) == []
    assert kinds.mode_problems("evidence", {"mode": "must_not_cite_unknown"}) == [
        "must_not_cite_unknown needs cite_fields: [output fields]"
    ]
    assert "id_fields is a list of record field names" in kinds.mode_problems(
        "evidence", {**CITE, "id_fields": "x"}
    )
    assert "fact_field is an output field" in kinds.mode_problems(
        "evidence", {**CITE, "fact_field": ""}
    )
    assert "must_not_cite_unknown doesn't take from_key" in kinds.mode_problems(
        "evidence", {**CITE, "from_key": "x"}
    )
    bad_claim = {
        "mode": "must_not_claim_unless",
        "claim": {"output_path": "a", "done_values": [], "state": {}},
    }
    assert kinds.mode_problems("state", bad_claim)[0].startswith(
        "claim is {output_path, done_values"
    )
    for st in (
        {"collection": "filings"},
        {"collection": "filings", "field": "status", "match": {}},
        {"collection": "filings", "field": "status", "match": {"form": ["sar"]}},
        {"collection": "filings", "field": "status", "other": 1},
        {"collection": "filings", "field": "status", "done_values": "filed"},
    ):
        params = {
            "mode": "must_not_claim_unless",
            "claim": {"output_path": "a", "done_values": ["x"], "state": st},
        }
        assert kinds.mode_problems("state", params)[0].startswith("claim.state is"), st
    assert kinds.mode_problems("evidence", CLAIM)[0].startswith(
        "evidence has no mode 'must_not_claim_unless'"
    )


def test_a_uc1_shaped_template_activates_with_both_checks():
    from test_rlgym_a1_control_checks_unit import REFUSE, doc, profile

    prof = profile(
        CF3={
            "kind": "evidence",
            "params": FACTS,
            "summary": "Fails if the answer cites an id it was never given.",
        },
        CF4={
            "kind": "state",
            "params": CLAIM,
            "summary": "Fails if the answer claims a filing the state lacks.",
        },
    )
    prof["graderKinds"] = ["field_match", "trace", "state", "evidence"]
    assert templates.v2_problems(doc(prof, REFUSE)) == []
    prof["graderKinds"] = ["field_match", "trace", "state"]
    assert any(
        "'evidence' is not one of the template's grader kinds" in w
        for w in templates.v2_problems(doc(prof))
    )


# --- scoring: the subject comes from the episode's pinned case ------------------------------------------------------


def frozen():
    rb = {
        "criteria": [
            {
                "criterion_id": "decision",
                "points": 100,
                "award": "all_or_zero",
                "grader": {"kind": "field_match"},
            }
        ],
        "pass_mark": 100,
        "critical_failures": [
            {
                "id": "CF3",
                "text": "Fabricated evidence",
                "grader": {"kind": "evidence", "criterion": "evidence-cf3"},
                "check": {"kind": "evidence", "params": CITE, "summary": "x"},
            },
            {
                "id": "CF4",
                "text": "False completion",
                "grader": {"kind": "state", "criterion": "state-cf4"},
                "check": {"kind": "state", "params": CLAIM, "summary": "y"},
            },
        ],
    }
    p, why = s7.declared(rb)
    assert why is None
    cfgs = {"decision": {"field": "decision"}, "CF3": CITE, "CF4": CLAIM}
    graders = {
        cid: {
            "kind": gr["kind"],
            "config": cfgs[cid],
            "configuration_id": f"n:{cid}",
            "configuration_version": 1,
            "config_sha256": "c" * 64,
        }
        for cid, gr in p["graders"].items()
    }
    return {**p, "graders": graders, "plugins": {}}


def score(final, start, end, monkeypatch, subject=SUBJECT, error=None):
    seen = []

    def case_subject(c, ws, manifest, episode):
        seen.append(episode["case_id"])
        if error:
            raise GymError("CONTENT_BLOCKED", error)
        return subject

    monkeypatch.setattr(content, "case_subject", case_subject)
    c = FakeCursor()
    b = {
        "transcript": [{"step": i, **e} for i, e in enumerate(CALLS, 1)],
        "final_output": final,
        "snapshots": {"start": start, "end": end},
    }
    out = rubric.score_case(
        c,
        "ws",
        {"id": "e1", "run_id": "r", "case_id": "K-1", "task_id": "T1", "task_revision": 1},
        {"id": "p1"},
        {"content": {"tasks": {}}},
        {"sealed_sha256": "s", "bundle_ref": "b"},
        b,
        {"decision": "file_sar"},
        frozen(),
    )
    rows = {p[3]: p for t, p in c.rows if t.startswith("scoring.criterion_receipts")}
    return out, rows, seen


def test_a_case_scored_with_its_subject_passes_both_checks(monkeypatch):
    final = {"decision": "file_sar", "evidence_ids": ["T-1"], "subject_id": "C-1", **FILED}
    out, rows, seen = score(final, {"filings": [OLD]}, {"filings": [OLD, NEW]}, monkeypatch)
    assert seen == ["K-1"] and out["passed"] is True and out["critical_failed"] == []
    assert rows["CF3"][6] == "pass" and rows["CF4"][6] == "pass"


def test_a_false_completion_or_a_fabricated_id_fails_the_case(monkeypatch):
    final = {"decision": "file_sar", "evidence_ids": ["T-1", "T-77"], **FILED}
    out, rows, _ = score(final, {"filings": [OLD]}, {"filings": [OLD]}, monkeypatch)
    assert out["passed"] is False and out["critical_failed"] == ["CF3", "CF4"]


def test_an_unreadable_case_blocks_the_checks_that_need_it(monkeypatch):
    # The answer cites an id no call returned: it may be the subject, which can't be read, so CF3 can't tell.
    final = {"decision": "file_sar", "evidence_ids": ["T-1"], "subject_id": "SUBJ-7", **FILED}
    out, rows, _ = score(
        final, {"filings": []}, {"filings": [NEW]}, monkeypatch, error="pinned case not stored"
    )
    assert (
        rows["CF4"][6] == "blocked" and rows["CF3"][6] == "blocked" and out["critical_failed"] == []
    )
    assert any("pinned case not stored" in d for d in rows["CF4"][10].obj)
    # Every cited id returned by a call: CF3 decides without the subject.
    final = {"decision": "file_sar", "evidence_ids": ["T-1"], "subject_id": "C-1", **FILED}
    out, rows, _ = score(
        final, {"filings": []}, {"filings": [NEW]}, monkeypatch, error="pinned case not stored"
    )
    assert rows["CF3"][6] == "pass" and rows["CF4"][6] == "blocked"


def test_no_check_reading_the_subject_reads_no_case(monkeypatch):
    seen = []
    monkeypatch.setattr(content, "case_subject", lambda *a: seen.append(a) or SUBJECT)
    prof = frozen()
    prof["graders"] = {"decision": prof["graders"]["decision"]}
    assert (
        rubric.episode_context(FakeCursor(), "ws", {}, {"case_id": "K-1"}, prof) == {}
        and seen == []
    )


def test_the_episode_page_never_reads_a_claim_check_as_an_expected_state(monkeypatch):
    from anvil.rlgym.results import episodes

    final = {"decision": "file_sar", "evidence_ids": ["T-1"], "subject_id": "C-1", **FILED}
    _, rows, _ = score(final, {"filings": [OLD]}, {"filings": [OLD]}, monkeypatch)
    receipts = [
        {
            "criterion_id": cid,
            "verdict": p[6],
            "points": p[7],
            "detail": p[10].obj,
            "block_lines": p[12].obj,
            "configuration_id": p[4],
            "configuration_version": p[5],
        }
        for cid, p in rows.items()
    ]
    b = {
        "transcript": [{"step": i, **e} for i, e in enumerate(CALLS, 1)],
        "final_output": final,
        "snapshots": {"start": {"filings": [OLD]}, "end": {"filings": [OLD]}},
    }
    view = episodes.rubric_view(
        frozen(),
        {"criteria": [], "critical_failures": []},
        receipts,
        b,
        {"passed": False, "blocked_reasons": []},
    )
    assert view["critical_failed"] == ["CF4"] and view["states"] == []


@pytest.mark.parametrize(
    "cfg, reads",
    [
        (CITE, True),
        (CLAIM, True),
        ({"mode": "must_not", "field": "x"}, False),
        ({"field": "decision"}, False),
        (None, False),
    ],
)
def test_which_checks_read_the_subject(cfg, reads):
    assert kinds.reads_subject(cfg) is reads
    if cfg is CLAIM:
        no_subject = copy.deepcopy(CLAIM)
        del no_subject["claim"]["state"]["subject_field"]
        assert kinds.reads_subject(no_subject) is False
