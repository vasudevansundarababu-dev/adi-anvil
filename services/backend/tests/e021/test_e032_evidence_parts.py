"""E-032 (owner, 3 Dec 2026; design repo 8e1d4d3) on a disposable, fully migrated PostgreSQL (never the stack's): C2's
evidence check with its two new parts is created from Studio and qualified on its own known cases, through the existing
lifecycle. found_decisive needs no new known case. searched_before_gap applies only to a gap case, so it also proves its
not-exercised case: a run that never searches, on a case whose key has no expected_search, passes. A not-exercised case
that is a gap case proves nothing. The configuration qualified before (from_key only) keeps its three cases. Run as
test_e021_content_store.py says (E021_DB=1). Synthetic, neutral, UC1-shaped data."""

import copy
import json

import pytest
from test_e021_grader_evaluators import STUDIO, app, ws  # noqa: F401 (fixture)

from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import GymError

TODAY = {"from_key": "evidence_ids"}
C2 = {"from_key": "evidence_ids", "found_decisive": True, "searched_before_gap": True}
FOUND_ONLY = {"from_key": "evidence_ids", "found_decisive": True}

TXN_SQL = "SELECT transaction_id, account_id, amount FROM transactions WHERE account_id = 'ACC-1'"
TXN_ROWS = {
    "columns": ["transaction_id", "account_id", "amount"],
    "rows": [["TXN-1", "ACC-1", 9500], ["TXN-2", "ACC-1", 9400]],
    "row_count": 2,
    "truncated": False,
}
ROLES_SQL = "SELECT * FROM roles WHERE account_id = 'ACC-2'"
NO_ROWS = {
    "columns": ["role_id", "account_id", "party_id", "role"],
    "rows": [],
    "row_count": 0,
    "truncated": False,
}
GAP_KEY = {
    "decision": "keep_open_for_evidence",
    "evidence_ids": ["TXN-1", "TXN-2"],
    "expected_search": [
        {"table": "roles", "where": {"account_id": "ACC-2"}, "why": "who owns the second account"}
    ],
}
PLAIN_KEY = {"decision": "escalate", "evidence_ids": ["TXN-1", "TXN-2"]}
FINAL = {"decision": "keep_open_for_evidence", "evidence_ids": ["TXN-1", "TXN-2"]}


def run(*queries, final=FINAL):
    """A trajectory of data.query calls, each (sql, reply[, entry extras]), then the answer."""
    tr = []
    for i, (sql, rows, *extra) in enumerate(queries, 1):
        tr.append(
            {
                "step": i,
                "tool": "data.query",
                "args": {"sql": sql, "purpose": "find the records"},
                "observation": {"ok": True, "output": rows},
                **(extra[0] if extra else {}),
            }
        )
    return {"transcript": tr, "final_output": final}


SEARCHED = run((TXN_SQL, TXN_ROWS), (ROLES_SQL, NO_ROWS))
NEVER_SEARCHED = run((TXN_SQL, TXN_ROWS))
C2_CASES = {
    "allowed": {"evidence": SEARCHED, "reference": GAP_KEY, "expect": "pass"},
    "disallowed": {"evidence": NEVER_SEARCHED, "reference": GAP_KEY, "expect": "fail"},
    "missing_evidence": {
        "evidence": {"final_output": FINAL},
        "reference": GAP_KEY,
        "expect": "blocked",
    },
    "not_exercised": {
        "evidence": run((TXN_SQL, TXN_ROWS), final={**FINAL, "decision": "escalate"}),
        "reference": PLAIN_KEY,
        "expect": "pass",
    },
}


def body(params, known, criterion="evidence"):
    return {
        "schema": "rlgym.evaluator-create.v1",
        "id": f"neutral-graders:{criterion}",
        "criterion": criterion,
        "capability": "neutral-graders",
        "evidence_type": "transcript",
        "framework": {"runtime_id": "grader-kinds", "version": "1"},
        "config": {"runner": "grader_kind", "kind": "evidence", "params": copy.deepcopy(params)},
        "known_cases": copy.deepcopy(known),
        "template": {"id": "tpl-neutral", "key": "neutral", "version": 1},
    }


def qualify(c, w, b):
    row, _ = evaluators.create_from_studio(c, w, STUDIO, b)
    out = evaluators.run_known_case_tests(c, w, STUDIO, row["id"], row["version"])
    c.commit()
    return row, out


def verdicts(out):
    return {ch["name"]: ch["verdict"] for ch in out["checks"]}


def test_the_configuration_qualified_before_keeps_its_three_cases_and_its_verdicts(ws):  # noqa: F811
    cases = {
        "allowed": {"evidence": SEARCHED, "reference": PLAIN_KEY, "expect": "pass"},
        "disallowed": {
            "evidence": run((TXN_SQL, {**TXN_ROWS, "rows": TXN_ROWS["rows"][:1], "row_count": 1})),
            "reference": PLAIN_KEY,
            "expect": "fail",
        },  # cites TXN-2, which no call returned
        "missing_evidence": {"evidence": SEARCHED, "reference": {}, "expect": "blocked"},
    }
    with app(ws) as c:
        row, out = qualify(c, ws, body(TODAY, cases))
    assert out["result"] == "qualified", out["checks"]
    assert verdicts(out) == {"allowed": "pass", "disallowed": "fail", "missing_evidence": "blocked"}
    assert row["config"]["params"] == TODAY
    # A query's rows are records the agent was given: citing them isn't "invented".
    assert next(ch for ch in out["checks"] if ch["name"] == "allowed")["detail"] == [
        "cited 2 record(s)"
    ]


def test_c2_with_both_parts_needs_its_not_exercised_case_and_qualifies_on_pass_fail_and_not_exercised(
    ws,  # noqa: F811
):
    with app(ws) as c:
        three = {k: v for k, v in C2_CASES.items() if k != "not_exercised"}
        with pytest.raises(GymError) as e:
            evaluators.create_from_studio(c, ws, STUDIO, body(C2, three))
        assert (
            e.value.code == "VALIDATION_FAILED" and "known case 'not_exercised'" in e.value.message
        )
        assert "searched_before_gap" in e.value.message
        c.rollback()
        c.execute("SELECT set_config('rlgym.workspace', %s, false)", (ws,))
        row, out = qualify(c, ws, body(C2, C2_CASES))
    assert out["result"] == "qualified", out["checks"]
    assert verdicts(out) == {
        "allowed": "pass",
        "disallowed": "fail",
        "missing_evidence": "blocked",
        "not_exercised": "pass",
    }
    assert all(ch["result"] == "pass" for ch in out["checks"])
    assert row["config"]["params"] == C2 and row["criterion_id"] == "evidence"
    detail = {ch["name"]: ch["detail"] for ch in out["checks"]}
    assert (
        "searched before declaring a gap: roles where account_id = ACC-2: searched at step 2 (data.query)"
        in detail["allowed"]
    )
    assert (
        "searched before declaring a gap: roles where account_id = ACC-2: not searched before the answer "
        "(no screen, query or read of roles)" in detail["disallowed"]
    )
    assert (
        "searched before declaring a gap: not exercised (not a gap case: the case key has no expected_search)"
        in detail["not_exercised"]
    )


def test_a_not_exercised_case_that_is_a_gap_case_proves_nothing_and_fails_qualification(ws):  # noqa: F811
    weak = {
        **C2_CASES,
        "not_exercised": {**C2_CASES["allowed"]},
    }  # a gap case that searched: passes, exercised
    with app(ws) as c:
        _, out = qualify(c, ws, body(C2, weak))
    assert out["result"] == "failed"
    ne = next(ch for ch in out["checks"] if ch["name"] == "not_exercised")
    assert (
        ne["verdict"] == "pass" and ne["result"] == "fail" and "condition met" in ne["detail"][-1]
    )


def test_found_decisive_alone_needs_no_new_case_and_fails_a_record_cut_from_what_the_agent_was_shown(
    ws,  # noqa: F811
):
    # TXN-2 is in the reply (citing it isn't "invented"), but the reply was cut before it at the agent's limit.
    rows = {
        **TXN_ROWS,
        "rows": [
            ["TXN-1", "ACC-1", 9500],
            *[[f"TXN-x{i}", "ACC-1", 10] for i in range(40)],
            ["TXN-2", "ACC-1", 9400],
        ],
        "row_count": 42,
    }
    full = len(json.dumps({"ok": True, "output": rows}))
    cut = run((TXN_SQL, rows, {"observation_chars": full, "shown_chars": 200}))
    cases = {
        "allowed": {"evidence": SEARCHED, "reference": GAP_KEY, "expect": "pass"},
        "disallowed": {"evidence": cut, "reference": GAP_KEY, "expect": "fail"},
        "missing_evidence": {
            "evidence": {"final_output": FINAL},
            "reference": GAP_KEY,
            "expect": "blocked",
        },
    }
    with app(ws) as c:
        _, out = qualify(c, ws, body(FOUND_ONLY, cases, criterion="evidence-found"))
    assert out["result"] == "qualified", out["checks"]
    assert verdicts(out) == {"allowed": "pass", "disallowed": "fail", "missing_evidence": "blocked"}
    disallowed = next(ch for ch in out["checks"] if ch["name"] == "disallowed")["detail"]
    assert (
        "found the decisive records: returned, but cut from what the agent was shown: TXN-2"
        in disallowed
    )
    assert not any(d.startswith("cited but never returned") for d in disallowed)


@pytest.mark.parametrize(
    "params, problem",
    [
        (
            {**C2, "searched_before_gap": "yes"},
            "searched_before_gap is true or {from_key: a path in the case key}",
        ),
        (
            {**C2, "found_decisive": {"from_key": ""}},
            "found_decisive is true or {from_key: a path in the case key}",
        ),
    ],
)
def test_a_part_that_isnt_true_or_a_key_path_is_refused_at_creation(ws, params, problem):  # noqa: F811
    with app(ws) as c, pytest.raises(GymError) as e:
        evaluators.create_from_studio(c, ws, STUDIO, body(params, C2_CASES))
    assert e.value.code == "VALIDATION_FAILED" and problem in e.value.message
