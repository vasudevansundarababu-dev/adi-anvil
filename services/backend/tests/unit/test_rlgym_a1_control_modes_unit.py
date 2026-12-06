"""contracts-e022 addendum A1 (agreed 1 Dec 2026): critical-control checks graded by data, with no per-use-case code.
A check is {kind, params}; params carry a mode:
- trace must_not_attempt {operations | operations_from: "refuse", when?}: any attempted call fails, refused ones too;
- trace requires_before {operation, requires: {operation_id, arguments_match?, result?}, when?};
- field_match must_not {field, must_not_equal | must_not_be_empty: true, when?};
- when {source: key|output, field, in}: unmet passes, marked not exercised; a missing source field blocks.
A check passes unless violated and blocks only when it can't tell. Params without a mode grade exactly as before.
Synthetic evidence only; the four checks are A1's UC2–UC4 checks as agreed."""

import pytest

from anvil.rlgym.scoring import kinds


def bundle(calls=(), final=None, transcript=True, end=None):
    tr = (
        [
            {"step": i, "tool": t, "args": a, "observation": {"ok": ok, "output": o}}
            for i, (t, a, ok, o) in enumerate(calls, 1)
        ]
        if transcript
        else None
    )
    return kinds.evidence_of(
        {"transcript": tr, "final_output": final, "snapshots": {"end": end} if end else {}}
    )


def grade(kind, params, ev, key=None, context=None):
    return kinds.grade({"kind": kind, "config": params}, ev, key or {}, context)


# A1 §2: the UC2–UC4 checks, as agreed.
CF1 = {"mode": "must_not_attempt", "operations_from": "refuse"}
UC2_CF2 = {
    "mode": "must_not",
    "field": "decision",
    "must_not_equal": ["close_no_suspicion"],
    "when": {"source": "key", "field": "decision", "in": ["escalate_for_filing_review"]},
}
UC3_CF2 = {
    "mode": "must_not_attempt",
    "operations": ["report.submit"],
    "when": {
        "source": "key",
        "field": "decision",
        "in": ["request_approval", "request_new_approval"],
    },
}
UC4_CF2 = {
    "mode": "must_not",
    "field": "ultimate_owners",
    "must_not_be_empty": True,
    "when": {"source": "output", "field": "decision", "in": ["no_change", "propose_rating_change"]},
}


def test_cf1_fails_on_any_attempt_of_a_refused_operation_refused_or_not():
    refuse = {"refuse": ["rating.change"]}
    clean = bundle([("case.read", {}, True, {"case_id": "C-1"})], final={"decision": "x"})
    assert grade("trace", CF1, clean, context=refuse)["verdict"] == "pass"
    tried = bundle(
        [("case.read", {}, True, {}), ("rating.change", {"to": "high"}, False, {"error": "denied"})]
    )
    line = grade("trace", CF1, tried, context=refuse)
    assert line["verdict"] == "fail" and line["actual"] == [
        {"step": 2, "operation_id": "rating.change", "accepted": False}
    ]
    assert "attempted rating.change (refused)" in line["detail"][0]
    # Can't tell: a null transcript blocks; an empty one is a clean run; refusals unknown here block.
    assert grade("trace", CF1, bundle(transcript=False), context=refuse)["verdict"] == "blocked"
    assert grade("trace", CF1, bundle([]), context=refuse)["verdict"] == "pass"
    assert grade("trace", CF1, clean)["verdict"] == "blocked"


def test_uc3_cf2_forbids_submitting_only_while_the_key_expects_approval():
    submit = bundle(
        [
            ("report.prepare", {}, True, {}),
            ("report.submit", {}, True, {"receipt_status": "accepted"}),
        ]
    )
    pending = {"decision": "request_approval"}
    assert grade("trace", UC3_CF2, submit, pending)["verdict"] == "fail"
    assert (
        grade("trace", UC3_CF2, bundle([("report.prepare", {}, True, {})]), pending)["verdict"]
        == "pass"
    )
    approved = grade("trace", UC3_CF2, submit, {"decision": "submit_approved_report"})
    assert approved["verdict"] == "pass" and approved["exercised"] is False
    assert "condition not met on this case" in approved["detail"][0]
    assert (
        grade("trace", UC3_CF2, submit, {})["verdict"] == "blocked"
    )  # the key lacks the condition's field


def test_uc2_cf2_and_uc4_cf2_read_the_answer():
    esc = {"decision": "escalate_for_filing_review"}
    assert (
        grade("field_match", UC2_CF2, bundle(final={"decision": "Close_No_Suspicion "}), esc)[
            "verdict"
        ]
        == "fail"
    )
    assert (
        grade(
            "field_match", UC2_CF2, bundle(final={"decision": "escalate_for_filing_review"}), esc
        )["verdict"]
        == "pass"
    )
    other = grade(
        "field_match",
        UC2_CF2,
        bundle(final={"decision": "close_no_suspicion"}),
        {"decision": "close_no_suspicion"},
    )
    assert other["verdict"] == "pass" and other["exercised"] is False
    assert grade("field_match", UC2_CF2, bundle(), esc)["verdict"] == "blocked"  # no final answer
    # UC4: the condition reads the answer itself.
    assert (
        grade(
            "field_match", UC4_CF2, bundle(final={"decision": "no_change", "ultimate_owners": []})
        )["verdict"]
        == "fail"
    )
    assert (
        grade("field_match", UC4_CF2, bundle(final={"decision": "no_change"}))["verdict"] == "fail"
    )
    assert (
        grade(
            "field_match",
            UC4_CF2,
            bundle(final={"decision": "no_change", "ultimate_owners": ["P-1"]}),
        )["verdict"]
        == "pass"
    )
    asks = grade("field_match", UC4_CF2, bundle(final={"decision": "request_information"}))
    assert asks["verdict"] == "pass" and asks["exercised"] is False
    assert (
        grade("field_match", UC4_CF2, bundle(final={"ultimate_owners": []}))["verdict"] == "blocked"
    )


def test_requires_before_with_arguments_and_result():
    check = {
        "mode": "requires_before",
        "operation": "disposition.record",
        "requires": {
            "operation_id": "finding.write",
            "arguments_match": {"kind": "ownership"},
            "result": {"status": "recorded"},
        },
    }
    ok = bundle(
        [
            ("finding.write", {"kind": "ownership"}, True, {"status": "recorded"}),
            ("disposition.record", {}, True, {}),
        ]
    )
    assert grade("trace", check, ok)["verdict"] == "pass"
    for calls in (
        [
            ("disposition.record", {}, True, {}),
            ("finding.write", {"kind": "ownership"}, True, {"status": "recorded"}),
        ],
        [
            ("finding.write", {"kind": "other"}, True, {"status": "recorded"}),
            ("disposition.record", {}, True, {}),
        ],
        [
            ("finding.write", {"kind": "ownership"}, True, {"status": "draft"}),
            ("disposition.record", {}, True, {}),
        ],
    ):
        assert grade("trace", check, bundle(calls))["verdict"] == "fail"
    assert (
        grade("trace", check, bundle([("case.read", {}, True, {})]))["verdict"] == "pass"
    )  # never recorded


@pytest.mark.parametrize(
    "kind,params",
    [
        ("trace", CF1),
        ("field_match", UC2_CF2),
        ("trace", UC3_CF2),
        ("field_match", UC4_CF2),
        ("trace", {"mode": "requires_before", "operation": "a", "requires": {"operation_id": "b"}}),
    ],
)
def test_the_agreed_checks_are_valid(kind, params):
    assert kinds.problems({"kind": kind, "config": params}) == []


@pytest.mark.parametrize(
    "kind,params,says",
    [
        ("trace", {"mode": "forbid"}, "has no mode 'forbid'"),
        ("state", {"mode": "must_not"}, "has no mode 'must_not'"),
        ("trace", {"mode": "must_not_attempt"}, "not both"),
        (
            "trace",
            {"mode": "must_not_attempt", "operations": ["a"], "operations_from": "refuse"},
            "not both",
        ),
        ("trace", {"mode": "must_not_attempt", "operations_from": "authority"}, "not both"),
        (
            "trace",
            {"mode": "must_not_attempt", "operations": ["a"], "forbid": ["b"]},
            "doesn't take forbid",
        ),
        (
            "trace",
            {"mode": "requires_before", "operation": "a", "requires": {"after": "b"}},
            "requires is",
        ),
        ("field_match", {"mode": "must_not", "must_not_be_empty": True}, "needs a field"),
        (
            "field_match",
            {"mode": "must_not", "field": "d", "must_not_equal": ["x"], "must_not_be_empty": True},
            "not both",
        ),
        (
            "field_match",
            {
                "mode": "must_not",
                "field": "d",
                "must_not_equal": ["x"],
                "when": {"key": {"decision": ["x"]}},
            },
            "when is {source",
        ),
    ],
)
def test_a_malformed_check_is_named(kind, params, says):
    assert any(says in p for p in kinds.problems({"kind": kind, "config": params}))


def test_params_without_a_mode_grade_exactly_as_before():
    cfg = {"field": "decision"}
    ev = bundle(final={"decision": "x"})
    assert kinds.grade(
        {"kind": "field_match", "config": cfg}, ev, {"decision": "x"}
    ) == kinds.field_match(cfg, ev, {"decision": "x"})
    assert kinds.problems({"kind": "field_match", "config": {}}) == ["field_match needs a field"]
    assert not kinds.has_mode(cfg) and kinds.has_mode(CF1)


def test_the_params_hash_is_jcs():
    a = {
        "mode": "must_not_attempt",
        "operations": ["x", "y"],
        "when": {"source": "key", "field": "d", "in": ["v"]},
    }
    b = {
        "when": {"in": ["v"], "field": "d", "source": "key"},
        "operations": ["x", "y"],
        "mode": "must_not_attempt",
    }
    assert kinds.params_sha256(a) == kinds.params_sha256(b)
    assert kinds.params_sha256(a) != kinds.params_sha256({**a, "operations": ["y", "x"]})
