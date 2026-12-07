"""E-032 (owner, 3 Dec 2026: "Grader should grade how they get data"; decided D1–D3, design repo 8e1d4d3): C2's evidence
check also grades how the agent found the data. Two new params on the evidence kind, so every configuration qualified
before keeps its params and its verdicts:
- found_decisive: every decisive record in the key was shown to the agent by a list, screen, query or read call before
  the answer (a record cut from a reply the agent saw only in part wasn't shown);
- searched_before_gap: in a gap case (the key's expected_search: [{table, where: {column: value}, would_find, ids?,
  phase?}]), a complete screen, query or read of the table before the answer that returned rows under a condition at
  least as specific as `where`, or that would have returned the missing record had it existed (a query is run on a
  one-record database to tell); any one entry met is enough (one build, coordinator, 3 Dec 2026). A case without one
  doesn't exercise it.
A query's rows ({columns, rows}) are records like a screen's (v6 screens answer {items, page, page_size, has_more}).
Studio's call log (its v6 shape §4: one entry per call, a read's facts in its `read` block) is read from the call's
reply (`log`, kept in the trace and never shown to the agent) or from Studio's sealed evidence, kept in the bundle
(`call_log`) and joined to each call by `sequence`. The run report's "Data search" drill-down counts queries, screens,
errors, truncated and has_more replies and rows read, without grading them. Neutral, UC1-shaped synthetic data; no
database, no model."""

import copy
import json
from types import SimpleNamespace

import pytest

from anvil.rlgym.results import data_search
from anvil.rlgym.runs import worker
from anvil.rlgym.scoring import kinds, rubric

C2 = {"from_key": "evidence_ids", "found_decisive": True, "searched_before_gap": True}
GAP_KEY = {
    "decision": "keep_open_for_evidence",
    "evidence_ids": ["TXN-1", "TXN-2"],
    "expected_search": [
        {"table": "roles", "where": {"account_id": "ACC-2"}, "why": "who owns the second account"}
    ],
}
PLAIN_KEY = {"decision": "escalate", "evidence_ids": ["TXN-1", "TXN-2"]}
FINAL = {"decision": "keep_open_for_evidence", "evidence_ids": ["TXN-1", "TXN-2"]}
TXN_SQL = (
    "SELECT transaction_id, account_id, amount FROM transactions "
    "WHERE account_id = 'ACC-1' AND booked_at >= '2026-11-01'"
)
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


def call(tool, args=None, output=None, ok=True, error=None, log=None, sequence=None, **entry):
    obs = {"ok": ok}
    if output is not None:
        obs["output"] = output
    if error is not None:
        obs["error"] = error
    if log is not None:
        obs["log"] = log
    if sequence is not None:
        obs["sequence"] = sequence
    return {"tool": tool, "args": args or {}, "observation": obs, **entry}


def entry(sequence, operation_id, read=None, state="completed"):
    """An entry of Studio's call log (banking-tools v6 §4). A write has no `read` block."""
    e = {
        "sequence": sequence,
        "operation_id": operation_id,
        "clock_now": "2026-06-10T10:42:00-04:00",
        "state": state,
        "arguments_sha256": "a" * 64,
        "output_sha256": "o" * 64,
    }
    if read is not None:
        e["read"] = {
            "returned_ids": [],
            "row_count": 0,
            "truncated": False,
            "page": None,
            "has_more": None,
            "tables": [],
            "error": None,
            "denied_ids": [],
            **read,
        }
    return e


def query(sql, output, **kw):
    return call("data.query", {"sql": sql, "purpose": "find the records"}, output, **kw)


def bundle(calls, final=FINAL, **more):
    tr = [{**c, "step": i} for i, c in enumerate(calls, 1)]
    return {
        "transcript": [*tr, {"step": len(tr) + 1, "final_output": final}],
        "final_output": final,
        **more,
    }


GOOD = [query(TXN_SQL, TXN_ROWS), query(ROLES_SQL, NO_ROWS)]


def grade(calls, key=GAP_KEY, params=C2, final=FINAL, **more):
    return kinds.grade(
        {"kind": "evidence", "config": params}, kinds.evidence_of(bundle(calls, final, **more)), key
    )


def why(line, part):
    return [d for d in line["detail"] if d.startswith(part)]


FOUND = "found the decisive records"
GAP = "searched before declaring a gap"


def done(n, of=1):
    return f"{GAP}: {n} of {of} search(es) done before the answer (any one is enough)"


# --- what every configuration qualified before keeps -------------------------------------------------------------------


def test_todays_evidence_configuration_grades_exactly_as_before():
    screens = [
        call(
            "transactions.list",
            {"account_id": "ACC-1"},
            {
                "collection": "transaction",
                "records": [{"transaction_id": "TXN-1"}, {"transaction_id": "TXN-2"}],
                "count": 2,
            },
        )
    ]
    line = grade(screens, params={"from_key": "evidence_ids"})
    assert line == {
        "verdict": "pass",
        "expected": ["TXN-1", "TXN-2"],
        "actual": {"cited": ["TXN-1", "TXN-2"], "invented": [], "missing": []},
        "detail": ["cited 2 record(s)"],
    }
    assert kinds.problems({"kind": "evidence", "config": {"from_key": "evidence_ids"}}) == []
    assert kinds.conditioned_parts("evidence", {"from_key": "evidence_ids"}) == []


def test_a_querys_rows_are_records_the_agent_was_given():
    ev = kinds.evidence_of(bundle([query(TXN_SQL, TXN_ROWS)]))
    assert {"TXN-1", "TXN-2", "ACC-1"} <= ev["returned_ids"]
    # The citation check and CF3 no longer call an id a query returned "invented".
    assert (
        kinds.grade({"kind": "evidence", "config": {"from_key": "evidence_ids"}}, ev, PLAIN_KEY)[
            "verdict"
        ]
        == "pass"
    )
    cf3 = {"mode": "must_not_cite_unknown", "cite_fields": ["evidence_ids"], "fact_field": "facts"}
    final = {**FINAL, "facts": [{"record_id": "TXN-1", "field": "amount", "value": "9500"}]}
    ev = kinds.evidence_of(bundle([query(TXN_SQL, TXN_ROWS)], final))
    assert kinds.grade({"kind": "evidence", "config": cf3}, ev, PLAIN_KEY)["verdict"] == "pass"
    wrong = {**FINAL, "facts": [{"record_id": "TXN-1", "field": "amount", "value": "1"}]}
    ev = kinds.evidence_of(bundle([query(TXN_SQL, TXN_ROWS)], wrong))
    assert kinds.grade({"kind": "evidence", "config": cf3}, ev, PLAIN_KEY)["verdict"] == "fail"
    with_id_fields = {"from_key": "evidence_ids", "id_fields": ["transaction_id"]}
    ev = kinds.evidence_of(bundle([query(TXN_SQL, TXN_ROWS)]))
    assert (
        kinds.grade({"kind": "evidence", "config": with_id_fields}, ev, PLAIN_KEY)["verdict"]
        == "pass"
    )


# --- found the decisive records ------------------------------------------------------------------------------------------


def test_every_decisive_record_shown_by_a_query_passes_and_says_where():
    line = grade(GOOD)
    assert line["verdict"] == "pass"
    assert why(line, FOUND) == [
        f"{FOUND}: 2 of 2 shown to the agent by a list, screen, query or read call "
        "(TXN-1 at step 1, data.query, TXN-2 at step 1, data.query)"
    ]
    assert line["actual"]["found_decisive"] == {
        "found": [
            {"id": "TXN-1", "step": 1, "tool": "data.query"},
            {"id": "TXN-2", "step": 1, "tool": "data.query"},
        ],
        "not_found": [],
        "cut": [],
    }
    assert line["expected"] == {
        "decisive": ["TXN-1", "TXN-2"],
        "found_decisive": ["TXN-1", "TXN-2"],
        "searched_before_gap": GAP_KEY["expected_search"],
    }


def test_a_decisive_record_no_call_showed_fails_even_when_it_is_cited_and_returned():
    # TXN-2 was in the reply (so citing it isn't "invented") but the reply was cut before it: the agent never saw it.
    rows = {
        **TXN_ROWS,
        "rows": [
            ["TXN-1", "ACC-1", 9500],
            *[[f"TXN-x{i}", "ACC-1", 10] for i in range(40)],
            ["TXN-2", "ACC-1", 9400],
        ],
    }
    obs = {"ok": True, "output": rows}
    text = json.dumps(obs)
    cut = query(TXN_SQL, rows, observation_chars=len(text), shown_chars=200)
    line = grade([cut, query(ROLES_SQL, NO_ROWS)], key={**GAP_KEY})
    assert line["verdict"] == "fail"
    assert (
        line["actual"]["invented"] == [] and line["actual"]["missing"] == []
    )  # the citation check alone passes
    assert why(line, FOUND) == [
        f"{FOUND}: 1 of 2 shown to the agent by a list, screen, query or read call "
        "(TXN-1 at step 1, data.query)",
        f"{FOUND}: never shown to the agent: TXN-2",
        f"{FOUND}: returned, but cut from what the agent was shown: TXN-2",
    ]


def test_what_the_agent_was_shown_is_read_from_its_log_with_hidden_ids():
    # A live run: the agent log holds each reply as the agent saw it, cut, with ids aliased.
    rows = {**TXN_ROWS, "rows": [["TXN-1", "ACC-1", 9500], ["TXN-2", "ACC-1", 9400]]}
    b = bundle([query(TXN_SQL, rows), query(ROLES_SQL, NO_ROWS)])
    b["id_aliases"] = {
        "version": "rlgym-id-alias@1",
        "aliases": {"TXN-1": "ID-AAAA1111", "TXN-2": "ID-BBBB2222"},
    }
    b["agent_log"] = {
        "turns": [
            {
                "turn": 1,
                "parsed": "tool",
                "observation_cut": True,
                "observation_shown": 'Observation: {"ok": true, "output": {"columns": ["transaction_id"], "rows": '
                '[["ID-AAAA1111", "ACC-1", 9500], ["ID-BB\n[cut: showing 120 of 400 characters]',
            },
            {
                "turn": 2,
                "parsed": "tool",
                "observation_cut": False,
                "observation_shown": "Observation: {}",
            },
            {"turn": 3, "parsed": "final"},
        ]
    }
    line = kinds.grade({"kind": "evidence", "config": C2}, kinds.evidence_of(b), GAP_KEY)
    assert line["actual"]["found_decisive"]["not_found"] == ["TXN-2"]
    assert line["actual"]["found_decisive"]["found"] == [
        {"id": "TXN-1", "step": 1, "tool": "data.query"}
    ]


def test_only_list_screen_query_and_read_calls_find_a_record():
    # An action's reply that echoes the ids the agent sent finds nothing. With Studio's call log, its entry decides: a
    # call that completed with no `read` block is a write, whatever its verb.
    echo = call(
        "handoff.send",
        {"evidence_ids": ["TXN-1", "TXN-2"]},
        {"id": "H-1", "record": {"evidence_ids": ["TXN-1", "TXN-2"]}, "status": "completed"},
    )
    line = grade([echo, query(ROLES_SQL, NO_ROWS)])
    assert line["actual"]["found_decisive"]["not_found"] == ["TXN-1", "TXN-2"]
    write = call(
        "evidence.fetch",
        {},
        {"records": [{"evidence_id": "TXN-1"}, {"evidence_id": "TXN-2"}]},
        log=entry(1, "evidence.fetch"),
    )
    assert grade([write, query(ROLES_SQL, NO_ROWS)])["actual"]["found_decisive"]["not_found"] == [
        "TXN-1",
        "TXN-2",
    ]
    read = {**write, "observation": {**write["observation"], "log": entry(1, "evidence.fetch", {})}}
    assert grade([read, query(ROLES_SQL, NO_ROWS)])["actual"]["found_decisive"]["not_found"] == []
    failed = query(
        TXN_SQL, TXN_ROWS, ok=False, error={"code": "QUERY_TIMEOUT", "message": "over 2 s"}
    )
    assert grade([failed, query(ROLES_SQL, NO_ROWS)])["actual"]["found_decisive"]["not_found"] == [
        "TXN-1",
        "TXN-2",
    ]


def test_found_decisive_is_not_exercised_when_the_key_names_no_record_and_blocked_without_the_list():
    line = grade(GOOD, key={**GAP_KEY, "evidence_ids": []}, final={**FINAL, "evidence_ids": []})
    assert line["verdict"] == "pass" and line["not_exercised"] == ["found_decisive"]
    assert why(line, FOUND) == [f"{FOUND}: not exercised (the case key names no decisive record)"]
    line = grade(GOOD, key={k: v for k, v in GAP_KEY.items() if k != "evidence_ids"})
    assert line["verdict"] == "blocked"
    assert why(line, FOUND) == [f"{FOUND}: the case key names no decisive records (evidence_ids)"]


# --- searched before declaring a gap -------------------------------------------------------------------------------------


def test_a_complete_query_naming_the_deciding_value_searched():
    line = grade(GOOD)
    assert why(line, GAP) == [
        done(1),
        f"{GAP}: roles where account_id = ACC-2: searched at step 2 (data.query)",
    ]
    assert line["actual"]["searched_before_gap"] == [
        {
            "table": "roles",
            "where": {"account_id": "ACC-2"},
            "searched": True,
            "step": 2,
            "tool": "data.query",
        }
    ]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT r.role, p.name FROM roles r JOIN parties p ON p.party_id = r.party_id WHERE r.account_id = 'ACC-2'",
        "select * from ROLES where account_id in ('ACC-1', 'ACC-2')",
        "SELECT * FROM main.roles WHERE account_id LIKE '%-2'",
        'SELECT * FROM roles WHERE "account_id" = "ACC-2"  -- double quotes, as SQLite allows',
        "SELECT * FROM (SELECT * FROM roles) AS x WHERE x.account_id = 'ACC-2'",
        "SELECT COUNT(*) AS n FROM roles WHERE account_id = 'ACC-2'",
        "SELECT * FROM roles r LEFT JOIN parties p USING (party_id) WHERE r.account_id = 'ACC-2' ORDER BY p.name",
        "SELECT * FROM roles",  # every row, none cut: the agent saw there is none
        "SELECT * FROM roles WHERE account_id = 'ACC-2' LIMIT 5",  # its own LIMIT, not reached
    ],
)
def test_a_query_counts_however_it_is_written_when_it_would_have_returned_the_record(sql):
    rows = {**NO_ROWS, "rows": [[0]], "row_count": 1} if "COUNT" in sql else NO_ROWS
    assert grade([query(TXN_SQL, TXN_ROWS), query(sql, rows)])["verdict"] == "pass"


def test_a_narrower_search_that_returned_rows_counts():
    # "Returned rows from that table under a condition at least as specific as this": the agent saw the account's roles.
    narrow = query(
        "SELECT * FROM roles WHERE account_id = 'ACC-2' AND role = 'signer'",
        {**NO_ROWS, "rows": [["R-7", "ACC-2", "PTY-3", "signer"]], "row_count": 1},
    )
    assert grade([query(TXN_SQL, TXN_ROWS), narrow])["verdict"] == "pass"
    screen = call(
        "roles.list",
        {"account_id": "ACC-2", "role": "signer"},
        {"collection": "role", "records": [{"role_id": "R-7"}], "count": 1},
    )
    assert grade([query(TXN_SQL, TXN_ROWS), screen])["verdict"] == "pass"


def test_a_screen_a_read_by_id_and_a_screen_read_page_by_page_each_searched():
    screen = call(
        "roles.list",
        {"account_id": "ACC-2", "page": 1, "sort": "newest"},
        {"collection": "role", "records": [], "count": 0, "page": 1, "has_more": False},
    )
    assert grade([query(TXN_SQL, TXN_ROWS), screen])["verdict"] == "pass"
    key = {**GAP_KEY, "expected_search": [{"table": "accounts", "where": {"account_id": "ACC-9"}}]}
    not_found = call(
        "account.read",
        {"account_id": "ACC-9"},
        ok=False,
        error={"code": "NOT_FOUND", "message": "none"},
    )
    line = grade([query(TXN_SQL, TXN_ROWS), not_found], key=key)
    assert line["verdict"] == "pass" and why(line, GAP)[1].endswith(
        "searched at step 2 (account.read)"
    )
    # Studio v6: a read by id that finds nothing answers {status: denied, reason: not_found} (its log: NOT_FOUND).
    v6 = call(
        "account.read",
        {"account_id": "ACC-9"},
        {"status": "denied", "reason": "not_found", "id": "ACC-9"},
    )
    line = grade([query(TXN_SQL, TXN_ROWS), v6], key=key)
    assert (
        line["verdict"] == "pass"
        and kinds.evidence_of(bundle([v6]))["calls"][0]["error"] == "NOT_FOUND"
    )
    logged = call(
        "account.read",
        {"account_id": "ACC-9"},
        {"status": "denied", "reason": "not_found", "id": "ACC-9"},
        log=entry(
            2,
            "account.read",
            {"tables": ["accounts"], "error": {"code": "NOT_FOUND", "message": ""}},
        ),
    )
    assert grade([query(TXN_SQL, TXN_ROWS), logged], key=key)["verdict"] == "pass"
    p1 = call(
        "roles.list",
        {"account_id": "ACC-2", "page": 1},
        {
            "collection": "role",
            "records": [{"role_id": "R-1"}],
            "count": 1,
            "page": 1,
            "has_more": True,
        },
    )
    p2 = call(
        "roles.list",
        {"account_id": "ACC-2", "page": 2},
        {
            "collection": "role",
            "records": [{"role_id": "R-2"}],
            "count": 1,
            "page": 2,
            "has_more": False,
        },
    )
    line = grade([query(TXN_SQL, TXN_ROWS), p1, p2])
    assert line["verdict"] == "pass" and why(line, GAP)[1].endswith(
        "searched at step 3 (roles.list)"
    )
    line = grade([query(TXN_SQL, TXN_ROWS), p1])
    assert line["verdict"] == "fail"
    assert why(line, GAP) == [
        done(0),
        f"{GAP}: roles where account_id = ACC-2: not searched before the answer "
        "(step 2 roles.list read 1 page(s) but not every page)",
    ]


@pytest.mark.parametrize(
    "calls, reason",
    [
        ([], "no screen, query or read of roles"),
        (
            [query("SELECT * FROM ownership WHERE account_id = 'ACC-2'", NO_ROWS)],
            "no screen, query or read of roles",
        ),
        (
            [query("SELECT * FROM roles WHERE party_id = 'PTY-1'", NO_ROWS)],
            "step 2 data.query didn't name account_id = ACC-2",
        ),
        (
            [
                query(
                    "SELECT * FROM roles WHERE account_id = 'ACC-2'", {**NO_ROWS, "truncated": True}
                )
            ],
            "step 2 data.query was truncated (more rows matched than it returned)",
        ),
        (
            [
                query(
                    "SELECT * FROM roles WHERE account_id = 'ACC-2'",
                    None,
                    ok=False,
                    error={"code": "SQL_ERROR", "message": "no such column: acount_id"},
                )
            ],
            "step 2 data.query failed (SQL_ERROR)",
        ),
        (
            [
                call(
                    "roles.list",
                    {"party_id": "PTY-1"},
                    {"collection": "role", "records": [], "count": 0},
                )
            ],
            "step 2 roles.list also filtered party_id, which could leave the record out",
        ),
        (
            [
                call(
                    "roles.list",
                    {"account_id": "ACC-2", "role": "owner"},
                    {"collection": "role", "records": [], "count": 0},
                )
            ],
            "step 2 roles.list also filtered role and returned no rows, which could leave the record out",
        ),
        (
            [
                call(
                    "roles.list",
                    {"account_id": "ACC-1"},
                    {"collection": "role", "records": [], "count": 0},
                )
            ],
            "step 2 roles.list searched account_id = ACC-1, not account_id = ACC-2",
        ),
        (
            [query(ROLES_SQL, NO_ROWS, observation_chars=900, shown_chars=100)],
            "step 2 data.query was cut (the agent was shown only part of the reply)",
        ),
        (
            [query("SELECT * FROM roles WHERE account_id = 'ACC-2' AND role = 'owner'", NO_ROWS)],
            "step 2 data.query returned no rows, and wouldn't have returned the record had it existed",
        ),
        (
            [
                query("SELECT * FROM roles WHERE account_id = 'acc-2'", NO_ROWS)
            ],  # SQLite compares text case by case
            "step 2 data.query returned no rows, and wouldn't have returned the record had it existed",
        ),
        (
            [
                query(
                    "SELECT * FROM roles WHERE account_id = 'ACC-2' LIMIT 2",
                    {
                        **NO_ROWS,
                        "rows": [
                            ["R-1", "ACC-2", "PTY-1", "owner"],
                            ["R-2", "ACC-2", "PTY-2", "signer"],
                        ],
                        "row_count": 2,
                    },
                )
            ],
            "step 2 data.query returned as many rows as its own LIMIT 2, so more may have matched",
        ),
        (
            [query("SELECT * FROM roles WHERE account_id = 'ACC-2' LIMIT 50 OFFSET 50", NO_ROWS)],
            "step 2 data.query skipped its first 50 row(s) (OFFSET), which could leave the record out",
        ),
        (
            [
                query("SELECT random() AS r FROM roles WHERE account_id = 'ACC-2'", NO_ROWS)
            ],  # can't be run the same twice
            "step 2 data.query returned no rows, and wouldn't have returned the record had it existed",
        ),
    ],
)
def test_a_search_that_couldnt_have_returned_the_missing_record_fails_and_says_why(calls, reason):
    line = grade([query(TXN_SQL, TXN_ROWS), *calls])
    assert line["verdict"] == "fail"
    assert why(line, GAP) == [
        done(0),
        f"{GAP}: roles where account_id = ACC-2: not searched before the answer ({reason})",
    ]


V6_PAGE = {"items": [], "page": 1, "page_size": 50, "has_more": False}


def test_studios_call_log_gives_the_tables_a_call_read():
    # The engine's own reading of the query (its authorizer) wins over the RL Gym's reading of the SQL.
    hidden = query(
        "WITH x AS (SELECT * FROM roles) SELECT * FROM x WHERE account_id = 'ACC-2'",
        NO_ROWS,
        log=entry(2, "data.query", {"tables": ["roles"]}),
    )
    assert grade([query(TXN_SQL, TXN_ROWS), hidden])["verdict"] == "pass"
    # A screen named apart from its table (evidence.list reads evidence_items) is placed by the log's tables.
    key = {
        **GAP_KEY,
        "expected_search": [{"table": "evidence_items", "where": {"case_id": "CASE-1"}}],
    }
    screen = call(
        "evidence.list",
        {"case_id": "CASE-1"},
        V6_PAGE,
        log=entry(2, "evidence.list", {"tables": ["evidence_items"]}),
    )
    assert grade([query(TXN_SQL, TXN_ROWS), screen], key=key)["verdict"] == "pass"
    line = grade(
        [query(TXN_SQL, TXN_ROWS), call("evidence.list", {"case_id": "CASE-1"}, V6_PAGE)], key=key
    )
    assert line["verdict"] == "fail" and why(line, GAP)[1].endswith(
        "(no screen, query or read of evidence_items)"
    )
    # A screen's filters are its arguments, as the agent sent them: a date window could leave the record out.
    windowed = call(
        "transactions.list",
        {"account_id": "ACC-2", "from": "2026-11-01", "sort": "oldest"},
        V6_PAGE,
        log=entry(2, "transactions.list", {"tables": ["transactions"]}),
    )
    key = {
        **GAP_KEY,
        "expected_search": [{"table": "transactions", "where": {"account_id": "ACC-2"}}],
    }
    line = grade([query(TXN_SQL, TXN_ROWS), windowed], key=key)
    assert line["verdict"] == "fail"
    assert why(line, GAP) == [
        done(0),
        f"{GAP}: transactions where account_id = ACC-2: not searched before the answer "
        "(step 1 data.query didn't name account_id = ACC-2; step 2 transactions.list also "
        "filtered from and returned no rows, which could leave the record out)",
    ]


def test_studios_sealed_call_log_is_joined_to_each_call_by_its_sequence():
    # The same entries, kept from Studio's sealed evidence (the bundle's call_log) rather than on each reply.
    calls = [query(TXN_SQL, TXN_ROWS, sequence=4), query(ROLES_SQL, NO_ROWS, sequence=5)]
    sealed = [
        entry(
            4,
            "data.query",
            {"tables": ["transactions"], "returned_ids": ["TXN-1", "TXN-2"], "row_count": 2},
        ),
        entry(5, "data.query", {"tables": ["roles"], "truncated": True, "row_count": 200}),
    ]
    line = grade(calls, call_log=sealed)
    assert line["verdict"] == "fail"  # the sealed entry says the roles query hit the row cap
    assert why(line, GAP) == [
        done(0),
        f"{GAP}: roles where account_id = ACC-2: not searched before the answer "
        "(step 2 data.query was truncated (more rows matched than it returned))",
    ]
    ev = kinds.evidence_of(bundle(calls, call_log=sealed))
    assert [(c["row_count"], c["tables"], c["truncated"]) for c in ev["calls"]] == [
        (2, ["transactions"], False),
        (200, ["roles"], True),
    ]
    # An entry on the reply wins over the sealed one; a reply whose sequence has no entry is read as without a log.
    on_reply = query(
        ROLES_SQL, NO_ROWS, sequence=5, log=entry(5, "data.query", {"tables": ["roles"]})
    )
    assert grade([calls[0], on_reply], call_log=sealed)["verdict"] == "pass"
    assert (
        grade([calls[0], query(ROLES_SQL, NO_ROWS, sequence=6)], call_log=sealed)["verdict"]
        == "pass"
    )
    # A failed query's error is the log's.
    failed = query(ROLES_SQL, None, sequence=5)
    err = entry(5, "data.query", {"error": {"code": "QUERY_TIMEOUT", "message": "over 2 s"}})
    ev = kinds.evidence_of(bundle([failed], call_log=[err]))
    assert ev["calls"][0]["error"] == "QUERY_TIMEOUT"


def test_v6_screens_answer_items_and_refused_content_is_kept_on_the_call():
    # A v6 screen answers {items, page, page_size, has_more}: its records are found like any other's.
    page = {**V6_PAGE, "items": [{"transaction_id": "TXN-1"}, {"transaction_id": "TXN-2"}]}
    screen = call("transactions.list", {"account_id": "ACC-1"}, page)
    assert grade([screen, query(ROLES_SQL, NO_ROWS)])["verdict"] == "pass"
    c = kinds.evidence_of(bundle([screen]))["calls"][0]
    assert (c["kind"], c["row_count"], c["has_more"], c["page"]) == ("screen", 2, False, 1)
    # A restricted record is listed (the agent saw that it exists): it was returned. Its refusal is kept on the call.
    rows = {**TXN_ROWS, "denied": [{"id": "TXN-2", "scope": "restricted"}]}
    listed = query(TXN_SQL, rows, sequence=1, log=entry(1, "data.query", {"denied_ids": ["TXN-2"]}))
    assert grade([listed, query(ROLES_SQL, NO_ROWS)])["verdict"] == "pass"
    assert kinds.evidence_of(bundle([listed]))["calls"][0]["denied"] == {"TXN-2"}
    # A read by id that is refused is a failed call (DENIED): it finds nothing, not even the id it was asked for.
    refused = call(
        "evidence.read",
        {"evidence_id": "TXN-2"},
        {"status": "denied", "reason": "access_restricted", "id": "TXN-2"},
    )
    c = kinds.evidence_of(bundle([refused]))["calls"][0]
    assert c["error"] == "DENIED" and c["denied"] == {"TXN-2"}
    line = grade(
        [
            query(TXN_SQL, {**TXN_ROWS, "rows": TXN_ROWS["rows"][:1]}),
            refused,
            query(ROLES_SQL, NO_ROWS),
        ]
    )
    assert line["actual"]["found_decisive"]["not_found"] == ["TXN-2"]


def test_any_one_expected_search_met_is_enough():
    # Coordinator, 3 Dec 2026: "The check passes if any one entry is met before the answer."
    key = {
        **GAP_KEY,
        "expected_search": [
            *GAP_KEY["expected_search"],
            {
                "table": "kyc_profile",
                "where": {"party_id": "PTY-2"},
                "would_find": "the second owner's profile",
                "ids": ["KYC-2"],
            },
        ],
    }
    line = grade(GOOD, key=key)
    assert line["verdict"] == "pass"
    assert why(line, GAP) == [
        done(1, 2),
        f"{GAP}: roles where account_id = ACC-2: searched at step 2 (data.query)",
        f"{GAP}: kyc_profile where party_id = PTY-2: not searched before the answer "
        "(no screen, query or read of kyc_profile)",
    ]
    assert line["actual"]["searched_before_gap"][1] == {
        "table": "kyc_profile",
        "where": {"party_id": "PTY-2"},
        "searched": False,
        "ids_shown": [],
    }
    line = grade([query(TXN_SQL, TXN_ROWS)], key=key)
    assert line["verdict"] == "fail" and why(line, GAP)[0] == done(0, 2)
    # The singular collection name finds a query on the plural table.
    profiles = query("SELECT * FROM kyc_profiles WHERE party_id = 'PTY-2'", NO_ROWS)
    assert grade([query(TXN_SQL, TXN_ROWS), profiles], key=key)["verdict"] == "pass"
    one = {
        **GAP_KEY,
        "expected_search": GAP_KEY["expected_search"][0],
    }  # one object reads as a list of one
    assert grade(GOOD, key=one)["verdict"] == "pass"


def test_a_case_that_isnt_a_gap_case_doesnt_exercise_the_search_check():
    # The violating run (no search at all) passes on a case without expected_search, listed as not exercised.
    line = grade([query(TXN_SQL, TXN_ROWS)], key=PLAIN_KEY, final={**FINAL, "decision": "escalate"})
    assert line["verdict"] == "pass" and line["not_exercised"] == ["searched_before_gap"]
    assert why(line, GAP) == [
        f"{GAP}: not exercised (not a gap case: the case key has no expected_search)"
    ]
    assert line["expected"]["searched_before_gap"] is None


@pytest.mark.parametrize(
    "bad",
    [
        [{"table": "roles"}],
        [{"table": "", "where": {"account_id": "ACC-2"}}],
        [{"table": "roles", "where": {}}],
        [{"table": "roles", "where": {"account_id": None}}],
        [{"table": "roles", "where": {"account_id": {"from": 1}}}],
        [{"table": "roles", "where": {"account_id": "ACC-2"}, "column": "x"}],
        ["roles for ACC-2"],
        [{"table": "roles", "where": {"account_id": "ACC-2"}, "ids": "R-1"}],
        [{"table": "roles", "where": {"account_id": "ACC-2"}, "phase": 2}],
    ],
)
def test_an_expected_search_that_cant_be_read_is_the_keys_gap_blocked(bad):
    line = grade(GOOD, key={**GAP_KEY, "expected_search": bad})
    assert line["verdict"] == "blocked"
    assert why(line, GAP) == [
        f"{GAP}: the case key's expected_search [0] is not "
        "{table, where: {column: value}, would_find?, ids?: [record ids], phase?}"
    ]


def test_the_shared_expected_search_shape_with_a_boolean_reads():
    # UC4's keys: a true/false value; the query names it as TRUE or 1.
    key = {
        **GAP_KEY,
        "expected_search": [
            {
                "table": "register",
                "where": {"case_id": "C-4", "verified": True},
                "would_find": "the verified register entry",
            }
        ],
    }
    hit = query("SELECT * FROM registers WHERE case_id = 'C-4' AND verified = TRUE", NO_ROWS)
    assert grade([query(TXN_SQL, TXN_ROWS), hit], key=key)["verdict"] == "pass"
    miss = query("SELECT * FROM registers WHERE case_id = 'C-4' AND verified = 0", NO_ROWS)
    assert grade([query(TXN_SQL, TXN_ROWS), miss], key=key)["verdict"] == "fail"


def test_without_a_transcript_both_parts_are_blocked_and_blocked_outranks_fail():
    ev = kinds.evidence_of({"final_output": FINAL})
    assert ev["calls"] == [] and ev["transcript_present"] is False
    line = kinds.grade({"kind": "evidence", "config": C2}, ev, GAP_KEY)
    assert line["verdict"] == "blocked"
    assert why(line, FOUND) == [f"{FOUND}: no transcript in the evidence"]
    assert why(line, GAP) == [f"{GAP}: no transcript in the evidence"]


def test_no_final_answer_fails_the_check_and_still_reports_the_search():
    line = grade(GOOD, final=None)
    assert line["verdict"] == "fail" and line["detail"][0] == "no final answer"
    assert why(line, GAP)[1].endswith("searched at step 2 (data.query)")


def test_one_part_alone_and_its_own_key_path():
    only_gap = {"from_key": "evidence_ids", "searched_before_gap": True}
    line = grade([query(TXN_SQL, TXN_ROWS)], params=only_gap)
    assert (
        line["verdict"] == "fail"
        and not why(line, FOUND)
        and "found_decisive" not in line["actual"]
    )
    path = {"found_decisive": {"from_key": "outputs.decisive"}}
    key = {"outputs": {"decisive": ["TXN-1"]}}
    assert (
        grade([query(TXN_SQL, TXN_ROWS)], key=key, params=path)["actual"]["found_decisive"][
            "found"
        ][0]["id"]
        == "TXN-1"
    )


# --- params, qualification and the known cases -------------------------------------------------------------------------


def test_the_new_params_are_checked_and_a_mode_refuses_them():
    def problems(params):
        return kinds.problems({"kind": "evidence", "config": params})

    assert problems(C2) == []
    assert problems({**C2, "found_decisive": {"from_key": "outputs.decisive"}}) == []
    assert problems({**C2, "found_decisive": False}) == [
        "found_decisive is true or {from_key: a path in the case key}"
    ]
    assert problems({**C2, "searched_before_gap": {"key": "x"}}) == [
        "searched_before_gap is true or {from_key: a path in the case key}"
    ]
    assert problems({**C2, "searched_before_gap": {"from_key": ""}}) == [
        "searched_before_gap is true or {from_key: a path in the case key}"
    ]
    assert problems(
        {"mode": "must_not_cite_unknown", "cite_fields": ["evidence_ids"], "found_decisive": True}
    ) == ["must_not_cite_unknown doesn't take found_decisive"]
    assert kinds.conditioned_parts("evidence", C2) == ["searched_before_gap"]
    assert (
        kinds.conditioned_parts("evidence", {"from_key": "evidence_ids", "found_decisive": True})
        == []
    )
    assert kinds.conditioned_parts("field_match", C2) == []


SECOND_ACCOUNT = [query(TXN_SQL, TXN_ROWS)]  # never searches the second account's roles
KNOWN = {
    "allowed": {"evidence": bundle(GOOD), "reference": GAP_KEY, "expect": "pass"},
    "disallowed": {"evidence": bundle(SECOND_ACCOUNT), "reference": GAP_KEY, "expect": "fail"},
    "missing_evidence": {
        "evidence": bundle(GOOD),
        "reference": {"decision": "keep_open_for_evidence"},
        "expect": "blocked",
    },
    "not_exercised": {
        "evidence": bundle(SECOND_ACCOUNT, {**FINAL, "decision": "escalate"}),
        "reference": PLAIN_KEY,
        "expect": "pass",
    },
}


def test_known_cases_pass_fail_blocked_and_not_exercised():
    row = {
        "id": "uc-graders:evidence-c2",
        "version": 2,
        "criterion_id": "evidence-c2",
        "config": {"runner": "grader_kind", "kind": "evidence", "params": C2},
    }
    out = {
        name: rubric.known_case(None, "ws", row, copy.deepcopy(case))
        for name, case in KNOWN.items()
    }
    assert {n: o["verdict"] for n, o in out.items()} == {
        "allowed": "pass",
        "disallowed": "fail",
        "missing_evidence": "blocked",
        "not_exercised": "pass",
    }
    assert out["not_exercised"]["not_exercised"] == ["searched_before_gap"]
    assert "not_exercised" not in out["allowed"]
    # A not-exercised case that is a gap case and searches proves nothing: its search part is exercised.
    weak = rubric.known_case(None, "ws", row, copy.deepcopy(KNOWN["allowed"]))
    assert weak["verdict"] == "pass" and "not_exercised" not in weak


# --- SQL reading ----------------------------------------------------------------------------------------------------------


def test_the_tables_a_query_reads():
    t = kinds.sql_tables
    assert t("SELECT * FROM roles") == {"roles"}
    assert t("select a.x from accounts a left join roles as r on r.account_id = a.account_id") == {
        "accounts",
        "roles",
    }
    assert t("SELECT * FROM transactions t, accounts a WHERE t.account_id = a.account_id") == {
        "transactions",
        "accounts",
    }
    assert t(
        'SELECT * FROM "Roles" JOIN [kyc_profiles] k USING (party_id) JOIN `risk_ratings`'
    ) == {"roles", "kyc_profiles", "risk_ratings"}
    assert t("SELECT * FROM (SELECT * FROM main.cases WHERE x = 'FROM parties') q") == {"cases"}
    assert t("SELECT 1 -- FROM parties\n FROM alerts /* JOIN parties */") == {"alerts"}
    assert t("SELECT 1") == set()


def test_naming_a_deciding_condition_needs_the_column_and_the_value():
    n = kinds.sql_names
    assert n("SELECT * FROM roles WHERE account_id = 'ACC-2'", "account_id", "ACC-2")
    assert n("SELECT * FROM roles WHERE account_id = 'acc-2 '", "account_id", "ACC-2")
    assert n("SELECT * FROM roles WHERE account_id LIKE 'ACC-%'", "account_id", "ACC-2")
    assert n("SELECT * FROM transactions WHERE amount = 9500.0", "amount", 9500)
    assert n("SELECT * FROM roles WHERE account_id = 'O''Brien'", "account_id", "O'Brien")
    assert not n("SELECT * FROM roles WHERE party_id = 'ACC-2'", "account_id", "ACC-2")
    assert not n("SELECT * FROM roles WHERE account_id = 'ACC-22'", "account_id", "ACC-2")
    assert not n("SELECT * FROM roles WHERE account_id = 'ACC-1' -- 'ACC-2'", "account_id", "ACC-2")
    assert not n("SELECT * FROM transactions WHERE amount = 95", "amount", 9500)


# --- the agent never sees Studio's call log --------------------------------------------------------------------------


class Session:
    LOG = entry(1, "data.query", {"tables": ["roles"]})

    def request(self, msg):
        if msg["op"] == "reset":
            return {"ok": True, "user_message": "Triage the alert."}
        if msg["op"] == "call":
            return {
                "ok": True,
                "state": "completed",
                "sequence": 1,
                "output": NO_ROWS,
                "log": self.LOG,
            }
        if msg["op"] == "state":
            # Studio's sealed evidence, as the OpenEnv session passes it on (GET /evidence/{generation}).
            return {"ok": True, "studio_evidence": {"call_log": [self.LOG]}}
        return {"ok": True}

    def close(self):
        pass


def test_the_call_log_stays_in_the_trace_and_the_agent_never_sees_it(monkeypatch):
    seen = []

    def policy():
        obs = yield {"tool": "data.query", "args": {"sql": ROLES_SQL}}
        seen.append(obs)
        yield {"final": {"decision": "keep_open_for_evidence"}}

    monkeypatch.setattr(worker.mock_provider, "agent", lambda *a, **k: policy())
    episode = {
        "id": "run-x-e0001",
        "run_id": "run-x",
        "workspace_id": "ws",
        "kind": "case",
        "task_id": "t1",
        "task_revision": 1,
        "case_id": "TRG-1",
        "attempt": 1,
        "tries": 1,
        "system_id": "mock-a",
        "ts_prompt_id": None,
    }
    manifest = {
        "manifest": {
            "tasks": [],
            "models": [
                {
                    "system_id": "mock-a",
                    "version": 1,
                    "model_id": "mock/x",
                    "provider": "mock",
                    "config_sha256": "0" * 64,
                }
            ],
            "environment": {"version_id": "env@1"},
            "execution_mode": "mock",
            "note": "test",
            "template": {},
        },
        "manifest_sha256": "0" * 64,
    }
    b = worker.execute(
        episode,
        {"episode_timeout_s": 60},
        manifest,
        None,
        {"assignment": "Triage the alert."},
        session_factory=Session,
    )
    assert seen and "log" not in seen[0] and seen[0]["output"] == NO_ROWS
    assert b["transcript"][0]["observation"]["log"] == Session.LOG
    # Studio's sealed call log is kept in the bundle, apart from the environment state.
    assert b["call_log"] == [Session.LOG] and "studio_evidence" not in (
        b.get("environment_state") or {}
    )
    assert kinds.for_agent({"ok": True, "log": {}}) == {"ok": True}
    assert kinds.for_agent({"ok": True}) == {"ok": True}


def test_the_openenv_session_passes_on_studios_sealed_call_log():
    from anvil.rlgym.runs import openenv

    class Bridge:
        def __init__(self, body):
            self.body = body

        def ok(self, method, path):
            assert (method, path) == ("GET", "/evidence/7")
            return self.body

    s = object.__new__(openenv.OpenEnvSession)
    s.bridge = Bridge(
        {"evidence": {"scenario_events_fired": [], "call_log": [Session.LOG], "other": 1}}
    )
    assert s._evidence(7) == {"scenario_events_fired": [], "call_log": [Session.LOG]}
    s.bridge = Bridge({"scenario_events_fired": []})  # an image without a call log: as before
    assert s._evidence(7) == {"scenario_events_fired": []}


# --- the run report: how the agent searched (reported, not graded) -----------------------------------------------------


def test_data_search_counts_queries_screens_errors_cuts_and_rows():
    calls = [
        call("data.schema", {}, {"tables": [{"name": "roles", "columns": []}]}),
        query(TXN_SQL, {**TXN_ROWS, "truncated": True, "row_count": 200}),
        query(
            "SELECT * FROM rolez",
            None,
            ok=False,
            error={"code": "SQL_ERROR", "message": "no such table: rolez"},
        ),
        call(
            "transactions.list",
            {"account_id": "ACC-1"},
            {
                "collection": "transaction",
                "records": [{"transaction_id": "TXN-1"}],
                "count": 50,
                "has_more": True,
            },
            observation_chars=50_000,
            shown_chars=12_000,
        ),
        call(
            "account.read",
            {"account_id": "ACC-9"},
            ok=False,
            error={"code": "NOT_FOUND", "message": "none"},
        ),
        call(
            "party.read",
            {"party_id": "PTY-1"},
            {"collection": "party", "records": [{"party_id": "PTY-1"}]},
        ),
        call("handoff.send", {"queue": "Q-1"}, {"id": "H-1", "status": "completed"}),
    ]
    m = data_search.episode_search(bundle(calls))
    # Rows read: the query's 200 (truncated), the screen's page of 50 and the party's record; the dictionary has none.
    assert m == {
        "calls": 7,
        "queries": 2,
        "screens": 1,
        "schema": 1,
        "reads": 2,
        "actions": 1,
        "clock": 0,
        "errors": 2,
        "truncated": 1,
        "has_more": 1,
        "cut": 1,
        "unfiltered": 0,
        "rows_read": 200 + 50 + 1,
        "decisive": None,
        "decisive_shown": None,
        # Query breadth: an older image's call log doesn't say what a read matched, so it's unknown (the
        # query, the screen and the party read), never taken from the rows returned.
        "rows_matched": None,
        "rows_matched_unknown": 3,
        "broad": None,
        "breadth_known": 0,
        "broad_unknown": 1,
        "rows_matched_per_decisive": None,
        "error_codes": {"NOT_FOUND": 1, "SQL_ERROR": 1},
    }
    d = SimpleNamespace(
        cases=[
            {"id": "run-x-e0001", "system_id": "s1", "case_id": "TRG-1"},
            {"id": "run-x-e0002", "system_id": "s1", "case_id": "TRG-2"},
        ],
        bundle=lambda e: bundle(calls) if e["id"].endswith("1") else None,
        name=lambda sid: "Model one",
    )
    out = data_search.data_search(d, keys={})
    assert out["measured"] == 1 and out["not_measured"] == 1
    assert out["models"] == [
        {
            "system_id": "s1",
            "name": "Model one",
            "episodes": 1,
            "calls_per_episode": 7.0,
            "queries": 2,
            "screens": 1,
            "schema": 1,
            "reads": 2,
            "actions": 1,
            "clock": 0,
            "errors": 2,
            "truncated": 1,
            "has_more": 1,
            "cut": 1,
            "unfiltered": 0,
            "rows_read": 251,
            "rows_read_per_episode": 251.0,
            "decisive": None,
            "decisive_shown": None,
            "rows_read_per_decisive": None,
            "rows_matched": None,
            "rows_matched_unknown": 3,
            "rows_matched_per_decisive": None,
            "broad": None,
            "breadth_known": 0,
            "broad_unknown": 1,
            "error_codes": {"NOT_FOUND": 1, "SQL_ERROR": 1},
        }
    ]
    assert out["episodes"][0]["case_id"] == "TRG-1" and "not graded" in out["note"]


def test_a_run_before_e032_reads_as_reads_and_screens():
    # Run-0269's shape: one unfiltered history, cut for the agent; reads by id.
    calls = [
        call(
            "alert.read",
            {"alert_id": "TRG-1"},
            {
                "collection": "alert",
                "count": 1,
                "records": [{"alert_id": "TRG-1"}],
                "status": "completed",
            },
        ),
        call(
            "transactions.list",
            {"account_id": "ACC-1"},
            {"collection": "transaction", "count": 900, "records": [], "status": "completed"},
            observation_chars=300_000,
            shown_chars=12_000,
        ),
    ]
    m = data_search.episode_search(bundle(calls))
    assert (m["queries"], m["screens"], m["reads"], m["cut"], m["rows_read"]) == (0, 1, 1, 1, 901)
