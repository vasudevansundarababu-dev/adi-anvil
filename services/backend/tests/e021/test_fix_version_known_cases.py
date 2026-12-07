"""The Fix version form adds known cases (owner, 3 Dec 2026, UC1 V4 C2 v2) on a disposable, fully migrated PostgreSQL
(never the stack's). A fix sent with `{"copy_of": <base case>, "expect": …}` gets that case's evidence and reference copied
on the server, so they never pass through the browser. The UC1 path: C2 v1 (from_key only) gets a fix with
found_decisive and searched_before_gap plus not_exercised copied from a non-gap case; it qualifies on its four cases. A copy
of a gap case proves nothing and fails, as E-032 says. Run as test_e021_content_store.py says (E021_DB=1). Synthetic."""

import copy

import pytest
from test_e021_grader_evaluators import STUDIO, app, ws  # noqa: F401 (fixture)
from test_e032_evidence_parts import (
    C2,
    C2_CASES,
    PLAIN_KEY,
    SEARCHED,
    TODAY,
    TXN_ROWS,
    TXN_SQL,
    body,
    run,
)

from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import Actor, GymError

ADMIN = Actor("admin-1-test", "person", "Admin One", "admin", True)
# v1 as Studio sent it, like UC1's: today's evidence check and its three cases on a key without expected_search, plus a
# fourth on a gap case.
V1_CASES = {
    "allowed": {"evidence": SEARCHED, "reference": PLAIN_KEY, "expect": "pass"},
    "disallowed": {
        "evidence": run((TXN_SQL, {**TXN_ROWS, "rows": TXN_ROWS["rows"][:1], "row_count": 1})),
        "reference": PLAIN_KEY,
        "expect": "fail",
    },  # cites TXN-2, which no call returned
    "missing_evidence": {"evidence": SEARCHED, "reference": {}, "expect": "blocked"},
    "gap": copy.deepcopy(C2_CASES["allowed"]),
}


def v1(c, w):
    row, _ = evaluators.create_from_studio(c, w, STUDIO, body(TODAY, V1_CASES))
    assert (
        evaluators.run_known_case_tests(c, w, STUDIO, row["id"], row["version"])["result"]
        == "qualified"
    )
    c.commit()
    return row


def fix(c, w, row, known):
    """The fix and its known-case tests, which create_fix_version runs."""
    res = evaluators.create_fix_version(
        c,
        w,
        ADMIN,
        row["id"],
        {
            "fix_of": row["version"],
            "reason": "E-032: found_decisive + searched_before_gap",
            "config": {"runner": "grader_kind", "kind": "evidence", "params": copy.deepcopy(C2)},
            "known_cases": known,
        },
    )
    return res["configuration"], res["known_case_test"]


def reset(c, w):
    c.rollback()
    c.execute("SELECT set_config('rlgym.workspace', %s, false)", (w,))


def test_not_exercised_copied_from_allowed_on_a_non_gap_key_qualifies_the_fix(ws):  # noqa: F811
    with app(ws) as c:
        row = v1(c, ws)
        new, out = fix(c, ws, row, {"not_exercised": {"copy_of": "allowed"}})
        stored = c.execute(
            "SELECT known_cases FROM catalog.evaluator_configurations WHERE id=%s AND version=%s",
            (new["id"], new["version"]),
        ).fetchone()["known_cases"]
    assert new["version"] == row["version"] + 1 and new["config"]["params"] == C2
    assert (
        stored["not_exercised"] == V1_CASES["allowed"]
    )  # copied in full, on the server; expects pass
    assert {k: stored[k] for k in V1_CASES} == V1_CASES  # the base's are kept
    assert out["result"] == "qualified", out["checks"]
    assert {ch["name"]: ch["verdict"] for ch in out["checks"]} == {
        "allowed": "pass",
        "disallowed": "fail",
        "missing_evidence": "blocked",
        "gap": "pass",
        "not_exercised": "pass",
    }


def test_without_not_exercised_the_fix_is_refused_as_before(ws):  # noqa: F811
    with app(ws) as c:
        row = v1(c, ws)
        with pytest.raises(GymError) as e:
            fix(c, ws, row, {})
    assert e.value.code == "VALIDATION_FAILED" and "known case 'not_exercised'" in e.value.message


def test_a_copy_of_a_gap_case_proves_nothing_and_fails_qualification(ws):  # noqa: F811
    with app(ws) as c:
        row = v1(c, ws)
        _, out = fix(c, ws, row, {"not_exercised": {"copy_of": "gap", "expect": "pass"}})
    assert out["result"] == "failed"
    ne = next(ch for ch in out["checks"] if ch["name"] == "not_exercised")
    assert ne["verdict"] == "pass" and ne["result"] == "fail"


@pytest.mark.parametrize(
    "known, says",
    [
        ({"not_exercised": {"copy_of": "nope"}}, "copy_of 'nope' is not a known case"),
        (
            {"not_exercised": {"copy_of": "allowed", "reference": {"decision": "x"}}},
            "takes only copy_of and expect",
        ),
        ({"not_exercised": {"copy_of": "allowed", "expect": "maybe"}}, "needs an expected verdict"),
    ],
)
def test_a_bad_copy_is_refused_and_nothing_is_written(ws, known, says):  # noqa: F811
    with app(ws) as c:
        row = v1(c, ws)
        with pytest.raises(GymError) as e:
            fix(c, ws, row, known)
        assert e.value.code == "VALIDATION_FAILED" and says in e.value.message, e.value.message
        reset(c, ws)
        n = c.execute(
            "SELECT count(*) n FROM catalog.evaluator_configurations WHERE id=%s", (row["id"],)
        ).fetchone()
    assert n["n"] == 1


def test_a_full_case_sent_with_the_fix_is_still_taken_as_sent(ws):  # noqa: F811
    with app(ws) as c:
        row = v1(c, ws)
        _, out = fix(c, ws, row, {"not_exercised": copy.deepcopy(C2_CASES["not_exercised"])})
    assert out["result"] == "qualified", out["checks"]
