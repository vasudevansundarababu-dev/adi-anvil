"""One build (coordinator, 3 Dec 2026): what Authoring's v2 export may carry for UC1–UC4 with Studio's time layer.
- A case key may carry expected_search (C2's searched_before_gap), outputs_allowed (G1), phases (the key as it stands
  as the clock moves; each phase checked like a key) and any field its template's own checks read (G2: UC2 CF7's
  `when` on h05_answer). Any other part is still refused: no grader would read it.
- A case's script may be Studio v6's v2 object, kept exactly as Studio gave it; a key member anywhere in it is refused.
No database: the import's own checks, called directly."""

import pytest

from anvil.rlgym.projects import export_v2 as ex

FIELDS = {"decision", "edd_request", "urgent_route", "handoff_status"}
DECISIONS = {"route_for_filing_review", "keep_open_for_evidence", "refer_new_concern"}
T0, T1 = "2026-06-10T09:00:00-04:00", "2026-06-10T15:00:00-04:00"
PROFILE = {
    "declaredScale": {
        "criticalFailures": [
            {
                "id": "CF7",
                "check": {
                    "kind": "trace",
                    "params": {
                        "mode": "requires_before",
                        "operation": "disposition.record",
                        "requires": {
                            "arguments_match": {"code": "H05"},
                            "operation_id": "handoff.send",
                        },
                        "when": {"field": "h05_answer", "in": ["required"], "source": "key"},
                    },
                },
            },
            {
                "id": "CF3",
                "check": {
                    "kind": "evidence",
                    "params": {"mode": "must_not_cite_unknown", "cite_fields": ["evidence_ids"]},
                },
            },
        ],
        "criterionChecks": [
            {
                "id": "C3",
                "check": {
                    "kind": "field_match",
                    "params": {
                        "all": True,
                        "fields": [
                            {
                                "field": "edd_request",
                                "from_key": "outputs.edd_request",
                                "compare": "exact",
                                "allowed_from_key": "outputs_allowed.edd_request",
                            }
                        ],
                    },
                },
            }
        ],
    }
}
KEY = {
    "decision": "route_for_filing_review",
    "evidence_ids": ["EV-1"],
    "outputs": {"decision": "route_for_filing_review", "edd_request": "none"},
    "outputs_allowed": {"edd_request": ["request_h03"]},
    "expected_search": [
        {
            "table": "evidence_item",
            "where": {"case_id": "C-2"},
            "would_find": "the EDD reply",
            "ids": ["EV-9"],
            "phase": "after_update",
        }
    ],
    "h05_answer": "required",
    "phases": [
        {"phase": "at_opening", "clock": T0},
        {
            "phase": "after_update",
            "clock": T1,
            "evidence_ids": ["EV-1", "EV-9"],
            "outputs": {"edd_request": "request_h03"},
        },
    ],
}


def problems(key, read=None):
    return ex._key_problems(
        "C-2", key, DECISIONS, FIELDS, ex.template_key_fields(PROFILE) if read is None else read
    )


def test_the_template_names_the_key_fields_its_checks_read():
    assert ex.template_key_fields(PROFILE) == {"h05_answer", "outputs", "outputs_allowed"}
    assert ex.template_key_fields({}) == set()


def test_a_one_build_key_imports():
    assert problems(KEY) == []
    # A field no grader and no check of the template reads is refused, as before.
    assert problems({**KEY, "time_layer": {}}) == [
        "case C-2: expected.time_layer is not read by any grader"
    ]
    assert problems(KEY, read=set()) == ["case C-2: expected.h05_answer is not read by any grader"]


@pytest.mark.parametrize(
    "change, problem",
    [
        (
            {"outputs_allowed": {"edd_request": "request_h03"}},
            "expected.outputs_allowed is {output field: [the other values the case allows]}",
        ),
        (
            {"outputs_allowed": {"h03_reason": ["x"]}},
            "expected.outputs_allowed.h03_reason is not a field of the output contract",
        ),
        (
            {"expected_search": [{"table": "evidence_item"}]},
            "expected.expected_search[0] is not {table, where: {column: value}, would_find?, ids?: [record ids], phase?}",
        ),
        (
            {
                "phases": [
                    {"phase": "at_opening", "clock": T1},
                    {"phase": "after_update", "clock": T0},
                ]
            },
            "expected.phases[1] (after_update): its clock isn't after the phase before",
        ),
        (
            {"phases": [{"phase": "at_opening", "clock": T0, "decision": "fly"}]},
            "expected.phases[0] (at_opening).decision 'fly' is not in the output contract",
        ),
        (
            {"phases": [{"phase": "at_opening", "clock": T0, "h04_send": "yes"}]},
            "expected.phases[0] (at_opening).h04_send is not read by any grader",
        ),
        (
            {"phases": [{"phase": "at_opening", "clock": T0, "outputs": {"color": "red"}}]},
            "expected.phases[0] (at_opening).outputs.color is not a field of the output contract",
        ),
    ],
)
def test_a_one_build_part_in_the_wrong_shape_is_named(change, problem):
    assert problems({**KEY, **change}) == [f"case C-2: {problem}"]


def test_a_v2_script_imports_as_given_and_a_bad_one_is_named():
    script = {
        "script_version": 2,
        "clock": {"horizon": T1},
        "scripts": [
            {
                "operation": "report.submit",
                "match": {"report_id": "R-7"},
                "calls": [
                    {
                        "reply": "timeout",
                        "outcome": "unknown",
                        "then": [{"after": {"hours": 36}, "outcome": "accepted"}],
                    }
                ],
                "otherwise": "rejected",
            }
        ],
    }
    assert ex._script_problems("C-3", script) == []
    assert (
        ex._script_problems(
            "C-3",
            [{"operation_id": "report.submit", "call_n": 1, "returns": {"status": "completed"}}],
        )
        == []
    )
    assert ex._script_problems("C-3", {**script, "script_version": 3}) == [
        "case C-3: script_version 3 is not one the RL Gym sends (2)"
    ]
    assert ex._script_problems("C-3", {**script, "scripts": {}}) == [
        "case C-3: a v2 script's scripts must be a list"
    ]
    assert ex._script_problems("C-3", {**script, "scripts": [{"match": {}}]}) == [
        "case C-3: a v2 script entry has no operation"
    ]
    assert ex._script_problems("C-3", {**script, "clock": "2026-06-14"}) == [
        "case C-3: a v2 script's clock is {horizon}"
    ]
    keyed = {
        **script,
        "scripts": [{**script["scripts"][0], "calls": [{"outcome": "accepted", "expected": "x"}]}],
    }
    assert ex._script_problems("C-3", keyed) == [
        "case C-3: the script carries 'expected'; keys never go to the engine"
    ]
    assert ex._script_problems("C-3", {"scripts": []}) == [
        "case C-3: script must be a list (v1) or {script_version: 2, scripts} (v2)"
    ]
