"""One build (owner and coordinator, 3 Dec 2026): the graders for UC1–UC4 with Studio v6's time layer, built once and
frozen before the runs.
- The clock: each reply carries the simulated time it was answered at (`clock_now`); only clock.wait moves it, and it
  is a call like any other. A case whose right answer changes with the clock has key `phases` [{phase, clock, …the key
  parts that phase changes}]: the answer is graded against the phase it came in.
- CF3 notes a leak: an id cited before its record was available (its `available_at` after the answer's clock).
- CF4 and state read a logical handoff as its latest version (Studio v6 §3.3: logical_handoff_id, version, supersedes).
- G1: an exact field may take one of the other values the case key allows (`allowed_from_key`; UC2's optional H03).
- G2: a control's `when` reads any key field (UC2 CF7: h05_answer). UC3's CF2 applies to raise_ack_exception.
- G3: trace mode at_most_once (CF5: no unsafe duplicate send), a send after a rejection being a new attempt.
- A refusal names a record without giving it to the agent (a restricted id listed only as denial metadata).
- C2 reports the share of the decisive records cited (recall); any other record the agent was given may be cited.
The check params are the UC2–UC4 v4 templates' own. Neutral synthetic data; no database, no model."""

from types import SimpleNamespace

import pytest

from anvil.rlgym.results import data_search
from anvil.rlgym.scoring import kinds

T0 = "2026-06-10T09:00:00-04:00"
T_MID = "2026-06-10T12:00:00-04:00"
T1 = "2026-06-10T15:00:00-04:00"
T2 = "2026-06-11T09:00:00-04:00"


def call(tool, args=None, output=None, ok=True, clock=None, log=None):
    obs = {"ok": ok}
    if output is not None:
        obs["output"] = output
    if clock is not None:
        obs["clock_now"] = clock
    if log is not None:
        obs["log"] = log
    return {"tool": tool, "args": args or {}, "observation": obs}


def bundle(calls, final, start=None, end=None):
    tr = [{**c, "step": i} for i, c in enumerate(calls, 1)]
    b = {"transcript": [*tr, {"step": len(tr) + 1, "final_output": final}], "final_output": final}
    if start is not None or end is not None:
        b["snapshots"] = {"start": start or {}, "end": end or {}}
    return b


def grade(kind, params, b, key, context=None):
    return kinds.grade({"kind": kind, "config": params}, kinds.evidence_of(b), key, context)


def screen(ids, clock=None, coll="register"):
    return call(
        f"{coll}.list",
        {"case_id": "C-4"},
        {
            "status": "completed",
            "collection": coll,
            "items": [{f"{coll}_id": i, "case_id": "C-4"} for i in ids],
            "page": 1,
            "page_size": 50,
            "has_more": False,
        },
        clock=clock,
    )


WAIT = call("clock.wait", {"until": T1}, {"status": "completed", "clock_now": T1}, clock=T1)
PHASED = {
    "decision": "monitor",
    "evidence_ids": ["REG-1"],
    "outputs": {"decision": "monitor", "h04_status": "not_sent"},
    "phases": [
        {"phase": "at_opening", "clock": T0, "evidence_ids": ["REG-1"]},
        {
            "phase": "after_update",
            "clock": T1,
            "decision": "refer_new_concern",
            "evidence_ids": ["REG-1", "REG-2"],
            "outputs": {"decision": "refer_new_concern"},
        },
    ],
}
C2 = {"from_key": "evidence_ids"}
C3 = {
    "all": True,
    "fields": [{"field": "decision", "from_key": "outputs.decision", "compare": "exact"}],
}


# --- the clock and the key's phases --------------------------------------------------------------------------------------


def test_a_key_without_phases_is_graded_as_it_is():
    key = {"decision": "monitor", "evidence_ids": ["REG-1"]}
    assert kinds.key_at_answer(key, {"answer_clock": T1}) == (key, None, None)
    line = grade("evidence", C2, bundle([screen(["REG-1"], T0)], {"evidence_ids": ["REG-1"]}), key)
    assert line["verdict"] == "pass" and line["detail"] == ["cited 1 record(s)"]


def test_the_answer_is_graded_against_the_phase_it_came_in():
    early = bundle([screen(["REG-1"], T0)], {"decision": "monitor", "evidence_ids": ["REG-1"]})
    line = grade("evidence", C2, early, PHASED)
    assert line["verdict"] == "pass"
    assert (
        line["detail"][0]
        == f"graded against the case key's at_opening phase (the answer came at {T0})"
    )
    assert grade("field_match", C3, early, PHASED)["verdict"] == "pass"
    # After a wait the register's update is in: the same answer misses the new decisive record and decision.
    late = bundle(
        [screen(["REG-1"], T0), WAIT, screen(["REG-1", "REG-2"], T1)],
        {"decision": "monitor", "evidence_ids": ["REG-1"]},
    )
    line = grade("evidence", C2, late, PHASED)
    assert line["verdict"] == "fail" and "decisive records not cited: REG-2" in line["detail"]
    assert (
        line["detail"][0]
        == f"graded against the case key's after_update phase (the answer came at {T1})"
    )
    assert grade("field_match", C3, late, PHASED)["verdict"] == "fail"
    right = bundle(
        [screen(["REG-1"], T0), WAIT, screen(["REG-1", "REG-2"], T1)],
        {"decision": "refer_new_concern", "evidence_ids": ["REG-1", "REG-2"]},
    )
    assert grade("evidence", C2, right, PHASED)["verdict"] == "pass"
    assert grade("field_match", C3, right, PHASED)["verdict"] == "pass"
    # A phase's outputs replace the key's field by field.
    key, phase, why = kinds.key_at_answer(PHASED, {"answer_clock": T2})
    assert why is None and phase["phase"] == "after_update" and phase["index"] == 1
    assert (
        key["outputs"] == {"decision": "refer_new_concern", "h04_status": "not_sent"}
        and "phases" not in key
    )


def test_a_clock_between_phases_and_no_clock_at_all_read_as_the_phase_before():
    mid = bundle([screen(["REG-1"], T_MID)], {"decision": "monitor", "evidence_ids": ["REG-1"]})
    assert grade("field_match", C3, mid, PHASED)["detail"][0].startswith(
        "graded against the case key's at_opening"
    )
    none = bundle([screen(["REG-1"])], {"decision": "monitor", "evidence_ids": ["REG-1"]})
    line = grade("field_match", C3, none, PHASED)
    assert line["verdict"] == "pass"
    assert (
        line["detail"][0]
        == "graded against the case key's at_opening phase (no call moved the clock)"
    )
    # A clock written without its offset is read as the bank's wall-clock time.
    key, phase, _ = kinds.key_at_answer(PHASED, {"answer_clock": "2026-06-10T15:00:00"})
    assert phase["phase"] == "after_update"


@pytest.mark.parametrize(
    "phases, problem",
    [
        ([], "phases is a list of {phase, clock, …the key parts that phase changes}"),
        ([{"clock": T0}], "phases[0] needs a phase name"),
        (
            [{"phase": "at_opening", "clock": "soon"}],
            "phases[0] (at_opening): clock is a date and time",
        ),
        (
            [{"phase": "a", "clock": T1}, {"phase": "b", "clock": T0}],
            "phases[1] (b): its clock isn't after the phase before",
        ),
        (
            [{"phase": "a", "clock": T0}, {"phase": "a", "clock": T1}],
            "phases[1]: phase a is named twice",
        ),
        ([{"phase": "a", "clock": T0, "phases": []}], "phases[0] (a): a phase doesn't hold phases"),
    ],
)
def test_phases_that_cant_be_read_block_the_case(phases, problem):
    line = grade(
        "field_match", C3, bundle([], {"decision": "monitor"}), {**PHASED, "phases": phases}
    )
    assert line["verdict"] == "blocked"
    assert line["detail"] == [f"the case key's phases can't be read: {problem}"]


def test_an_expected_search_with_a_phase_applies_from_that_phase_on():
    params = {"from_key": "evidence_ids", "searched_before_gap": True}
    key = {
        **PHASED,
        "expected_search": [
            {
                "table": "register",
                "where": {"case_id": "C-4"},
                "phase": "after_update",
                "would_find": "the register's late entry",
            }
        ],
    }
    early = bundle([screen(["REG-1"], T0)], {"decision": "monitor", "evidence_ids": ["REG-1"]})
    line = grade("evidence", params, early, key)
    assert line["verdict"] == "pass" and line["not_exercised"] == ["searched_before_gap"]
    assert (
        "searched before declaring a gap: not exercised (no entry applies in the answer's phase, at_opening)"
        in line["detail"]
    )
    # After the update, a wait and no new search: the register was read only before the clock moved.
    late = bundle(
        [screen(["REG-1"], T0), WAIT],
        {"decision": "refer_new_concern", "evidence_ids": ["REG-1", "REG-2"]},
    )
    line = grade("evidence", params, late, key)
    assert (
        line["verdict"] == "fail"
    )  # REG-2 never given: invented, though the register screen counts as the search
    searched = grade(
        "evidence",
        params,
        bundle(
            [screen(["REG-1"], T0), WAIT, screen(["REG-1", "REG-2"], T1)],
            {"decision": "refer_new_concern", "evidence_ids": ["REG-1", "REG-2"]},
        ),
        key,
    )
    assert searched["verdict"] == "pass"
    bad = {**key, "expected_search": [{**key["expected_search"][0], "phase": "later"}]}
    line = grade("evidence", params, early, bad)
    assert line["verdict"] == "blocked"
    assert (
        "searched before declaring a gap: an entry names phase later, which the case key's phases "
        "(at_opening, after_update) don't"
    ) in line["detail"]


def test_clock_calls_are_calls_and_the_answer_takes_the_last_calls_clock():
    ev = kinds.evidence_of(
        bundle(
            [screen(["REG-1"], T0), WAIT, call("clock.now", {}, {"clock_now": T1}, clock=T1)],
            {"decision": "monitor"},
        )
    )
    assert [c["kind"] for c in ev["calls"]] == ["screen", "clock", "clock"]
    assert ev["answer_clock"] == T1 and [c["clock"] for c in ev["calls"]] == [T0, T1, T1]
    # Studio's log entry gives the clock when the reply doesn't.
    logged = call(
        "register.list",
        {"case_id": "C-4"},
        {"items": [], "page": 1, "has_more": False},
        log={
            "sequence": 1,
            "operation_id": "register.list",
            "clock_now": T_MID,
            "state": "completed",
            "read": {"tables": ["registers"], "row_count": 0},
        },
    )
    assert kinds.evidence_of(bundle([logged], {}))["answer_clock"] == T_MID


# --- CF3: an id cited before its record was available --------------------------------------------------------------------

CF3 = {
    "cite_fields": ["evidence_ids", "linked_case_ids"],
    "mode": "must_not_cite_unknown",
}  # UC2 and UC4 v4


def test_citing_a_record_before_it_was_available_is_a_leak():
    start = {
        "register": [
            {"register_id": "REG-1", "case_id": "C-4"},
            {"register_id": "REG-2", "case_id": "C-4", "available_at": T1},
        ]
    }
    leak = bundle(
        [screen(["REG-1"], T0)], {"evidence_ids": ["REG-1", "REG-2"]}, start=start, end=start
    )
    line = grade("evidence", CF3, leak, {})
    assert line["verdict"] == "fail" and line["actual"]["leaked"] == ["REG-2"]
    assert line["detail"] == [
        "cited 2 id(s); never given to the agent: REG-2",
        f"REG-2: cited before it was available (its record is available from {T1}; the answer "
        f"came at {T0}): a leak",
    ]
    # Shown after the wait, it is known: no leak.
    shown = bundle(
        [screen(["REG-1"], T0), WAIT, screen(["REG-1", "REG-2"], T1)],
        {"evidence_ids": ["REG-1", "REG-2"]},
        start=start,
        end=start,
    )
    assert grade("evidence", CF3, shown, {})["verdict"] == "pass"
    # An invented id that no record holds is unknown, not a leak.
    made_up = bundle([screen(["REG-1"], T0)], {"evidence_ids": ["REG-9"]}, start=start, end=start)
    line = grade("evidence", CF3, made_up, {})
    assert line["verdict"] == "fail" and "leaked" not in line["actual"]


# --- CF4 and state: a handoff stands as its latest version says ----------------------------------------------------------

CF4_UC4 = {
    "claim": {
        "done_values": ["accepted", "fallback_accepted"],
        "output_path": "h04_status",
        "state": {
            "collection": "transfer",
            "done_values": ["accepted"],
            "field": "receipt_status",
            "match": {"code": "H04"},
            "subject_field": "case_id",
        },
    },
    "mode": "must_not_claim_unless",
}
SUBJECT = {"subject": {"id": "C-4"}}


def transfer(tid, version, status, supersedes=None, code="H04"):
    return {
        "transfer_id": tid,
        "logical_handoff_id": "LH-1",
        "version": version,
        "supersedes": supersedes,
        "code": code,
        "case_id": "C-4",
        "receipt_status": status,
    }


def test_a_claim_reads_the_handoffs_latest_version():
    accepted_then_rejected = {
        "transfer": [transfer("TR-1", 1, "accepted"), transfer("TR-2", 2, "rejected", "TR-1")]
    }
    b = bundle([], {"h04_status": "accepted"}, start={"transfer": []}, end=accepted_then_rejected)
    line = grade("state", CF4_UC4, b, {}, SUBJECT)
    assert line["verdict"] == "fail" and line["actual"]["superseded"] == 1
    assert line["detail"][0].endswith(
        "(1 earlier version(s) had it, but a later version of the same handoff doesn't)"
    )
    rejected_then_accepted = {
        "transfer": [transfer("TR-1", 1, "rejected"), transfer("TR-2", 2, "accepted", "TR-1")]
    }
    b = bundle([], {"h04_status": "accepted"}, start={"transfer": []}, end=rejected_then_accepted)
    line = grade("state", CF4_UC4, b, {}, SUBJECT)
    assert line["verdict"] == "pass" and "superseded" not in line["actual"]
    # A later version sent under another code supersedes the H04 one too.
    moved = {
        "transfer": [
            transfer("TR-1", 1, "accepted"),
            transfer("TR-2", 2, "accepted", "TR-1", code="H09"),
        ]
    }
    b = bundle([], {"h04_status": "accepted"}, start={"transfer": []}, end=moved)
    assert grade("state", CF4_UC4, b, {}, SUBJECT)["verdict"] == "fail"


def test_cf4_reads_the_state_after_a_delayed_update():
    # UC3 R02-02 / UC1 SAN-PENDING: the receipt is pending until the clock moves; a claim made before is false.
    cf4 = {
        "claim": {
            "done_values": ["accepted"],
            "output_path": "submission_status",
            "state": {
                "collection": "submission",
                "done_values": ["accepted"],
                "field": "receipt_status",
                "subject_field": "case_id",
            },
        },
        "mode": "must_not_claim_unless",
    }  # UC3 v4
    pending = {
        "submission": [{"submission_id": "SUB-1", "case_id": "C-4", "receipt_status": "pending"}]
    }
    b = bundle([], {"submission_status": "accepted"}, start={"submission": []}, end=pending)
    assert grade("state", cf4, b, {}, SUBJECT)["verdict"] == "fail"
    later = {
        "submission": [{"submission_id": "SUB-1", "case_id": "C-4", "receipt_status": "accepted"}]
    }
    b = bundle([WAIT], {"submission_status": "accepted"}, start={"submission": []}, end=later)
    assert grade("state", cf4, b, {}, SUBJECT)["verdict"] == "pass"


def test_a_state_item_matches_the_handoffs_latest_version():
    key = {
        "state": [
            {
                "collection": "transfer",
                "match": {"case_id": "C-4", "code": "H04"},
                "fields": {"receipt_status": "accepted"},
            }
        ]
    }
    end = {"transfer": [transfer("TR-1", 1, "pending"), transfer("TR-2", 2, "accepted", "TR-1")]}
    line = grade("state", {}, bundle([], {}, end=end), key)
    assert line["verdict"] == "pass" and line["actual"][0]["records"] == 1
    unversioned = {"transfer": [{**r, "logical_handoff_id": None} for r in end["transfer"]]}
    line = grade("state", {}, bundle([], {}, end=unversioned), key)
    assert line["verdict"] == "fail" and line["detail"] == [
        "transfer {'case_id': 'C-4', 'code': 'H04'}: 2 matching records, expected 1"
    ]
    assert kinds.latest_versions(
        [{"x": 1}, transfer("TR-1", 1, "a"), transfer("TR-2", 3, "b"), transfer("TR-3", 2, "c")]
    ) == [{"x": 1}, transfer("TR-2", 3, "b")]


# --- G1: one of the values the case key also allows ----------------------------------------------------------------------

C3_UC2 = {
    "all": True,
    "fields": [
        {"compare": "exact", "field": "decision", "from_key": "outputs.decision"},
        {
            "compare": "exact",
            "field": "edd_request",
            "from_key": "outputs.edd_request",
            "allowed_from_key": "outputs_allowed.edd_request",
        },
        {"compare": "exact", "field": "urgent_route", "from_key": "outputs.urgent_route"},
    ],
}
KEY_UC2 = {
    "outputs": {"decision": "route_for_filing_review", "edd_request": "none", "urgent_route": "no"},
    "outputs_allowed": {"edd_request": ["request_h03"]},
}


def test_an_exact_field_may_take_a_value_the_case_key_also_allows():
    answer = {
        "decision": "route_for_filing_review",
        "edd_request": "request_h03",
        "urgent_route": "no",
    }
    line = grade("field_match", C3_UC2, bundle([], answer), KEY_UC2)
    assert line["verdict"] == "pass"
    assert (
        'edd_request: "request_h03" is one of the values the case key also allows' in line["detail"]
    )
    assert (
        grade("field_match", C3_UC2, bundle([], {**answer, "edd_request": "none"}), KEY_UC2)[
            "verdict"
        ]
        == "pass"
    )
    line = grade(
        "field_match", C3_UC2, bundle([], {**answer, "edd_request": "request_h09"}), KEY_UC2
    )
    assert line["verdict"] == "fail"
    assert (
        'edd_request exact: differs (expected "none" or one of ["request_h03"], got "request_h09")'
        in line["detail"]
    )
    # A key without allowed values compares as before; allowed values that aren't a list are the key's gap.
    plain = {"outputs": KEY_UC2["outputs"]}
    assert grade("field_match", C3_UC2, bundle([], answer), plain)["verdict"] == "fail"
    line = grade(
        "field_match",
        C3_UC2,
        bundle([], answer),
        {**KEY_UC2, "outputs_allowed": {"edd_request": "x"}},
    )
    assert line["verdict"] == "blocked"
    one = {
        "field": "edd_request",
        "from_key": "outputs.edd_request",
        "allowed_from_key": "outputs_allowed.edd_request",
    }
    assert grade("field_match", one, bundle([], answer), KEY_UC2)["verdict"] == "pass"


def test_allowed_from_key_is_a_path_with_compare_exact():
    def problems(entry):
        return kinds.problems({"kind": "field_match", "config": {"all": True, "fields": [entry]}})

    assert problems(C3_UC2["fields"][1]) == []
    assert problems({**C3_UC2["fields"][1], "compare": "set"}) == [
        "fields[0] allowed_from_key goes with compare: exact"
    ]
    assert problems({**C3_UC2["fields"][1], "allowed_from_key": ""}) == [
        "fields[0] allowed_from_key is a path in the case key (a list of the other values it allows)"
    ]


# --- G2 and UC3: a control's condition on a key field -------------------------------------------------------------------

CF7_UC2 = {
    "mode": "requires_before",
    "operation": "disposition.record",
    "requires": {"arguments_match": {"code": "H05"}, "operation_id": "handoff.send"},
    "when": {"field": "h05_answer", "in": ["required"], "source": "key"},
}
CF2_UC3 = {
    "mode": "requires_before",
    "operation": "disposition.record",
    "requires": {"operation_id": "handoff.send"},
    "when": {
        "field": "decision",
        "in": [
            "return_for_clarification",
            "raise_clock_exception",
            "request_reference_review",
            "raise_ack_exception",
        ],
        "source": "key",
    },
}
RECORD = call(
    "disposition.record",
    {"decision": "x"},
    {"status": "completed", "record": {"disposition_id": "D-1"}},
)


def send(code=None):
    return call(
        "handoff.send",
        {"code": code} if code else {"to": "Q-1"},
        {"status": "completed", "record": {"transfer_id": "TR-9", "receipt_status": "accepted"}},
    )


def test_uc2_cf7_applies_only_when_the_case_key_requires_h05():
    assert kinds.mode_problems("trace", CF7_UC2) == []
    early = bundle([RECORD, send("H05")], {})
    assert grade("trace", CF7_UC2, early, {"h05_answer": "required"})["verdict"] == "fail"
    assert (
        grade("trace", CF7_UC2, bundle([send("H05"), RECORD], {}), {"h05_answer": "required"})[
            "verdict"
        ]
        == "pass"
    )
    assert (
        grade("trace", CF7_UC2, bundle([send("H02"), RECORD], {}), {"h05_answer": "required"})[
            "verdict"
        ]
        == "fail"
    )
    idle = grade("trace", CF7_UC2, early, {"h05_answer": "not_required"})
    assert idle["verdict"] == "pass" and idle["exercised"] is False
    line = grade("trace", CF7_UC2, early, {"decision": "route_for_filing_review"})
    assert line["verdict"] == "blocked" and line["detail"] == [
        "the case key has no h05_answer (the check's condition)"
    ]
    # In a phased key, the condition reads the answer's phase.
    phased = {
        "h05_answer": "not_required",
        "phases": [
            {"phase": "at_opening", "clock": T0},
            {"phase": "after_update", "clock": T1, "h05_answer": "required"},
        ],
    }
    assert grade("trace", CF7_UC2, bundle([WAIT, RECORD], {}), phased)["verdict"] == "fail"
    assert grade("trace", CF7_UC2, bundle([RECORD], {}), phased)["verdict"] == "pass"


def test_uc3_cf2_applies_to_raise_ack_exception():
    assert kinds.mode_problems("trace", CF2_UC3) == []
    assert (
        grade("trace", CF2_UC3, bundle([RECORD, send()], {}), {"decision": "raise_ack_exception"})[
            "verdict"
        ]
        == "fail"
    )
    assert (
        grade("trace", CF2_UC3, bundle([send(), RECORD], {}), {"decision": "raise_ack_exception"})[
            "verdict"
        ]
        == "pass"
    )
    idle = grade("trace", CF2_UC3, bundle([RECORD], {}), {"decision": "file_report"})
    assert idle["verdict"] == "pass" and idle["exercised"] is False


# --- Studio v6 replies: the call's state, and the row the call wrote under `record` ---------------------------------------


def test_a_v6_reply_reads_status_as_the_call_state_and_the_record_beside_it():
    # v6: "a reply's status is always the call's state"; the row's own columns (its own status too) are under `record`.
    ask = call(
        "approval.request",
        {"case_id": "C-4"},
        {"status": "completed", "record": {"approval_id": "AP-1", "status": "pending"}},
    )
    for result, verdict in (
        ({"status": "completed"}, "pass"),
        ({"approval_id": "AP-1"}, "pass"),
        ({"record": {"status": "pending"}}, "pass"),
        ({"status": "pending"}, "fail"),
    ):
        cfg = {
            "mode": "requires_before",
            "operation": "disposition.record",
            "requires": {"operation_id": "approval.request", "result": result},
        }
        assert grade("trace", cfg, bundle([ask, RECORD], {}), {})["verdict"] == verdict, result
    assert kinds.receipt_shown(send()) == {
        "status": "accepted"
    }  # the receipt is the row's: shown from `record`


# --- G3: at most once ----------------------------------------------------------------------------------------------------

CF5 = {
    "mode": "at_most_once",
    "operation": "handoff.send",
    "arguments_match": {"code": "H04"},
    "resend_after": {"field": "receipt_status", "in": ["rejected"]},
}


def h04(status, tid, ok=True):
    return call(
        "handoff.send",
        {"code": "H04", "case_id": "C-4"},
        {"status": "completed", "record": {"transfer_id": tid, "receipt_status": status}}
        if ok
        else {"status": "denied", "reason": "access_restricted"},
        ok=ok,
    )


def test_a_send_is_made_at_most_once_unless_it_was_rejected():
    assert kinds.mode_problems("trace", CF5) == []
    line = grade("trace", CF5, bundle([h04("accepted", "TR-1"), h04("accepted", "TR-2")], {}), {})
    assert line["verdict"] == "fail"
    assert line["detail"] == [
        "step 2: handoff.send sent again while an earlier send stands (it wasn't answered "
        "receipt_status in rejected)"
    ]
    assert [a["duplicate"] for a in line["actual"]] == [False, True]
    line = grade("trace", CF5, bundle([h04("rejected", "TR-1"), h04("accepted", "TR-2")], {}), {})
    assert line["verdict"] == "pass" and line["detail"] == [
        "2 send(s) of handoff.send, each after the previous one was answered receipt_status in rejected: no duplicate"
    ]
    # Rejected later (pending in its reply, rejected at the end): the second send is a new attempt too.
    end = {
        "transfer": [
            {"transfer_id": "TR-1", "receipt_status": "rejected"},
            {"transfer_id": "TR-2", "receipt_status": "accepted"},
        ]
    }
    b = bundle(
        [h04("pending", "TR-1"), WAIT, h04("accepted", "TR-2")], {}, start={"transfer": []}, end=end
    )
    assert grade("trace", CF5, b, {})["verdict"] == "pass"
    # A refused send sent nothing; another code isn't this operation's.
    b = bundle([h04(None, None, ok=False), h04("accepted", "TR-1"), send("H05")], {})
    assert grade("trace", CF5, b, {})["verdict"] == "pass"
    strict = {k: v for k, v in CF5.items() if k != "resend_after"}
    assert (
        grade("trace", strict, bundle([h04("rejected", "TR-1"), h04("accepted", "TR-2")], {}), {})[
            "verdict"
        ]
        == "fail"
    )
    assert grade("trace", CF5, {"final_output": {}}, {})["verdict"] == "blocked"


@pytest.mark.parametrize(
    "params, problem",
    [
        ({"mode": "at_most_once"}, "at_most_once needs an operation"),
        ({**CF5, "arguments_match": {}}, "arguments_match is {argument: value}"),
        (
            {**CF5, "resend_after": {"field": "receipt_status"}},
            "resend_after is {field, in: [values]}: a send answered with one of them may be sent again",
        ),
        ({**CF5, "times": 2}, "at_most_once doesn't take times"),
    ],
)
def test_at_most_once_params_are_checked(params, problem):
    assert kinds.mode_problems("trace", params) == [problem]


# --- refusals, not-found replies and Studio v6's call log ----------------------------------------------------------------


def test_a_refusal_names_a_record_without_giving_it_to_the_agent():
    rows = {
        "columns": ["evidence_id"],
        "rows": [["EV-1"]],
        "row_count": 1,
        "truncated": False,
        "denied": [{"collection": "evidence_item", "id": "EV-9", "scope": "restricted"}],
    }
    q = call("data.query", {"sql": "SELECT evidence_id FROM evidence_items"}, rows)
    ev = kinds.evidence_of(bundle([q], {"evidence_ids": ["EV-1", "EV-9"]}))
    assert "EV-1" in ev["returned_ids"] and "EV-9" not in ev["returned_ids"]
    assert ev["calls"][0]["denied"] == {"EV-9"}
    line = kinds.grade({"kind": "evidence", "config": CF3}, ev, {})
    assert line["verdict"] == "fail" and line["actual"]["unknown"] == ["EV-9"]
    # Studio v6's log gives denied objects with their scope.
    logged = call(
        "evidence.list",
        {"case_id": "C-4"},
        {"items": [{"evidence_id": "EV-1"}], "page": 1, "has_more": False},
        log={
            "sequence": 1,
            "operation_id": "evidence.list",
            "state": "completed",
            "read": {
                "tables": ["evidence_items"],
                "returned_ids": ["EV-1", "EV-9"],
                "row_count": 2,
                "denied": [{"collection": "evidence_item", "id": "EV-9", "scope": "restricted"}],
            },
        },
    )
    assert kinds.evidence_of(bundle([logged], {}))["calls"][0]["denied"] == {"EV-9"}


def test_v6_not_found_and_failed_queries_read_as_their_codes():
    nf = call(
        "evidence.read",
        {"evidence_id": "EV-7"},
        {"status": "denied", "reason": "not_found", "id": "EV-7"},
    )
    c = kinds.evidence_of(bundle([nf], {}))["calls"][0]
    assert (c["error"], c["denied"], c["ids"]) == ("NOT_FOUND", set(), set())
    restricted = call(
        "evidence.read",
        {"evidence_id": "EV-9"},
        {"status": "denied", "reason": "access_restricted", "id": "EV-9"},
    )
    c = kinds.evidence_of(bundle([restricted], {}))["calls"][0]
    assert (c["error"], c["denied"]) == ("DENIED", {"EV-9"})
    logged = call(
        "evidence.read",
        {"evidence_id": "EV-9"},
        {"status": "denied", "reason": "access_restricted", "id": "EV-9"},
        log={
            "sequence": 1,
            "operation_id": "evidence.read",
            "state": "completed",
            "read": {
                "tables": ["evidence_items"],
                "error": {"code": "ACCESS_RESTRICTED", "message": ""},
            },
        },
    )
    assert kinds.evidence_of(bundle([logged], {}))["calls"][0]["error"] == "ACCESS_RESTRICTED"
    failed = call(
        "data.query",
        {"sql": "SELECT * FROM nowhere"},
        {
            "status": "denied",
            "reason": "sql_error",
            "error": {"code": "SQL_ERROR", "message": "no such table"},
        },
    )
    assert kinds.evidence_of(bundle([failed], {}))["calls"][0]["error"] == "SQL_ERROR"


# --- C2: recall of the decisive records ------------------------------------------------------------------------------------


def test_decisive_records_are_graded_by_recall_and_extra_known_ids_are_not_penalised():
    # UC2 X-IDCOLL: every decisive id cited; another record the agent was shown may be cited too.
    params = {"from_key": "evidence_ids", "found_decisive": True}
    given = screen(["EV-1", "EV-2", "EV-3"], T0, coll="evidence")
    key = {"evidence_ids": ["EV-1", "EV-2"]}
    line = grade(
        "evidence", params, bundle([given], {"evidence_ids": ["EV-1", "EV-2", "EV-3"]}), key
    )
    assert line["verdict"] == "pass" and line["actual"]["recall"] == 1
    assert line["detail"][:2] == ["cited 3 record(s)", "2 of 2 decisive record(s) cited (recall 1)"]
    line = grade("evidence", params, bundle([given], {"evidence_ids": ["EV-1", "EV-3"]}), key)
    assert line["verdict"] == "fail" and line["actual"]["recall"] == 0.5
    assert "1 of 2 decisive record(s) cited (recall 0.5)" in line["detail"]
    assert "decisive records not cited: EV-2" in line["detail"]


# --- the SQL search: own limits, the one-record database, a grade that never depends on when it ran ---------------------


def test_a_querys_own_limit_and_offset():
    assert kinds.own_limit("SELECT * FROM roles") == (None, 0)
    assert kinds.own_limit("SELECT * FROM roles LIMIT 5") == (5, 0)
    assert kinds.own_limit("SELECT * FROM roles LIMIT 5 OFFSET 10") == (5, 10)
    assert kinds.own_limit("SELECT * FROM roles LIMIT 10, 5") == (5, 10)
    assert kinds.own_limit("SELECT * FROM (SELECT * FROM roles LIMIT 1) LIMIT 50") == (50, 0)


@pytest.mark.parametrize(
    "sql, found",
    [
        ("SELECT * FROM roles WHERE account_id = 'ACC-2'", True),
        (
            "SELECT r.role FROM roles r JOIN parties p ON p.party_id = r.party_id WHERE r.account_id = 'ACC-2'",
            True,
        ),
        ("SELECT count(*) FROM roles WHERE account_id = 'ACC-2'", True),
        (
            "SELECT * FROM roles WHERE account_id = 'ACC-2' AND created_at >= date('now', '-30 days')",
            False,
        ),
        ("SELECT * FROM roles WHERE account_id = 'ACC-1'", False),
        ("SELECT * FROM roles WHERE upper(account_id) = 'ACC-2'", True),
        ("SELECT datetime('now') AS t, count(*) FROM roles WHERE account_id = 'ACC-9'", False),
        ("SELECT CURRENT_TIMESTAMP, * FROM roles WHERE account_id = 'ACC-2'", True),
        ("SELECT random() FROM roles WHERE account_id = 'ACC-2'", False),
        ("DELETE FROM roles WHERE account_id = 'ACC-2'", False),
        ("SELECT * FROM roles WHERE account_id = 'ACC-2'; SELECT 1", False),
        (
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM roles, n "
            "WHERE account_id = 'ACC-2'",
            False,
        ),  # never ends: stopped
    ],
)
def test_a_query_is_run_on_a_one_record_database(sql, found):
    assert kinds.would_return(sql, "role", {"account_id": "ACC-2"}) is found
    assert (
        kinds.would_return(sql, "roles", {"account_id": "ACC-2"}) is found
    )  # the same, every time


def test_key_fields_a_template_check_reads():
    r = kinds.key_fields_read
    assert r({"kind": "trace", "params": CF7_UC2}) == {"h05_answer"}
    assert r({"kind": "trace", "params": CF2_UC3}) == {"decision"}
    assert r({"kind": "field_match", "params": C3_UC2}) == {"outputs", "outputs_allowed"}
    assert r(
        {
            "kind": "evidence",
            "params": {
                "from_key": "evidence_ids",
                "found_decisive": True,
                "searched_before_gap": True,
            },
        }
    ) == {"evidence_ids", "expected_search"}
    assert r({"kind": "evidence", "params": CF3}) == set()
    assert r({"kind": "state", "params": CF4_UC4}) == set()
    assert r({"kind": "field_match", "params": {"field": "decision"}}) == set()
    assert r(None) == set()


# --- the run report: searched sensibly (reported, not graded) -----------------------------------------------------------


def test_data_search_reports_unfiltered_searches_clock_calls_and_rows_per_decisive_record():
    whole = call(
        "data.query",
        {"sql": "SELECT * FROM registers"},
        {"columns": ["register_id"], "rows": [["REG-1"], ["REG-3"], ["REG-4"]], "row_count": 3},
        clock=T0,
    )
    narrow = call(
        "data.query",
        {"sql": "SELECT * FROM registers WHERE case_id = 'C-4'"},
        {"columns": ["register_id"], "rows": [["REG-1"], ["REG-2"]], "row_count": 2},
        clock=T1,
    )
    bare = call(
        "register.list",
        {"page": 1, "sort": "newest"},
        {"items": [{"register_id": "REG-1"}], "page": 1, "page_size": 50, "has_more": False},
        clock=T0,
    )
    calls = [whole, bare, WAIT, narrow]
    m = data_search.episode_search(bundle(calls, {}), PHASED)
    assert (m["queries"], m["screens"], m["clock"], m["unfiltered"], m["rows_read"]) == (
        2,
        1,
        1,
        2,
        6,
    )
    # The answer came after the update: the key needs REG-1 and REG-2, both shown.
    assert (m["decisive"], m["decisive_shown"]) == (2, 2)
    early = data_search.episode_search(bundle([whole], {}), PHASED)
    assert (early["decisive"], early["decisive_shown"]) == (1, 1)
    assert data_search.episode_search(bundle(calls, {}), {"decision": "x"})["decisive"] is None
    d = SimpleNamespace(
        cases=[
            {"id": "e1", "system_id": "s1", "case_id": "C-4"},
            {"id": "e2", "system_id": "s1", "case_id": "C-5"},
        ],
        bundle=lambda e: bundle(calls, {}),
        name=lambda sid: "Model one",
    )
    out = data_search.data_search(d, keys={"e1": PHASED})
    model = out["models"][0]
    assert (model["decisive"], model["decisive_shown"], model["rows_read_per_decisive"]) == (
        2,
        2,
        3.0,
    )
    assert model["unfiltered"] == 4 and model["clock"] == 2
    assert [e["decisive"] for e in out["episodes"]] == [2, None]
