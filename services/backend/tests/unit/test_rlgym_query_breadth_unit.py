"""Query breadth (owner, 3 Dec 2026: "If it gets all the data then its agent fault"; the coordinator: shown in the run
report, not graded, no threshold, and a null is unknown, never inferred). Studio's call log gives each read's
`rows_matched`: the rows its SQL or filters matched in all, past data.query's 200-row cap and across a screen's pages.
The agent never sees it. Synthetic data; no database, no model."""

from types import SimpleNamespace

from anvil.rlgym.results import data_search
from anvil.rlgym.scoring import kinds


def call(tool, args, output, read=None, seq=1):
    obs = {"ok": True, "output": output}
    if read is not None:
        obs["log"] = {"sequence": seq, "operation_id": tool, "state": "completed", "read": read}
    return {"tool": tool, "args": args, "observation": obs}


def bundle(calls):
    tr = [{**c, "step": i} for i, c in enumerate(calls, 1)]
    return {"transcript": [*tr, {"step": len(tr) + 1, "final_output": {}}], "final_output": {}}


def read(n, matched, truncated=False, **more):
    return {
        "returned_ids": [],
        "row_count": n,
        "rows_matched": matched,
        "truncated": truncated,
        "page": None,
        "has_more": None,
        "tables": ["transactions"],
        "error": None,
        "denied": [],
        **more,
    }


ROWS = {
    "columns": ["transaction_id"],
    "rows": [[f"TX-{i}"] for i in range(200)],
    "row_count": 200,
    "truncated": True,
}
BROAD = call(
    "data.query", {"sql": "SELECT transaction_id FROM transactions"}, ROWS, read(200, 1834, True)
)
NARROW = call(
    "data.query",
    {"sql": "SELECT transaction_id FROM transactions WHERE account_id = 'ACC-2'"},
    {"columns": ["transaction_id"], "rows": [["TX-7"], ["TX-9"]], "row_count": 2},
    read(2, 2),
    seq=2,
)
OLD = call("data.query", {"sql": "SELECT * FROM transactions"}, ROWS)  # an older image: no call log
KEY = {"evidence_ids": ["TX-7", "TX-9"]}


def page(n):
    return call(
        "transactions.list",
        {"account_id": "ACC-2", "page": n},
        {
            "items": [{"transaction_id": f"TX-{n}-{i}"} for i in range(50)],
            "page": n,
            "page_size": 50,
            "has_more": n < 3,
        },
        read(50, 120, page=n, has_more=n < 3),
        seq=10 + n,
    )


def test_each_call_carries_rows_matched_from_the_call_log_only():
    calls = kinds.evidence_of(bundle([BROAD, NARROW]))["calls"]
    assert [(c["row_count"], c["rows_matched"]) for c in calls] == [(200, 1834), (2, 2)]
    # Without a call log it is unknown: never taken from the rows returned.
    assert kinds.evidence_of(bundle([OLD]))["calls"][0]["rows_matched"] is None
    # A null (the engine's time limit cut the count), or anything but a count, is unknown too.
    for bad in (None, -1, True, "1834"):
        q = call("data.query", {"sql": "SELECT 1 FROM transactions"}, ROWS, read(200, bad, True))
        assert kinds.evidence_of(bundle([q]))["calls"][0]["rows_matched"] is None


def test_a_query_that_matched_more_rows_than_it_returned_is_broad():
    m = data_search.episode_search(bundle([BROAD, NARROW]))
    assert (m["broad"], m["breadth_known"], m["broad_unknown"]) == (1, 2, 0)
    assert (m["rows_matched"], m["rows_matched_unknown"], m["rows_read"]) == (1836, 0, 202)


def test_a_screen_read_page_by_page_counts_what_it_matched_once():
    m = data_search.episode_search(bundle([page(1), page(2), page(3)]))
    assert (m["rows_matched"], m["rows_read"]) == (120, 150)
    assert (m["broad"], m["breadth_known"], m["broad_unknown"]) == (
        0,
        0,
        0,
    )  # no query, so none was broad
    # The same query sent twice is one read.
    assert data_search.episode_search(bundle([NARROW, NARROW, BROAD]))["rows_matched"] == 1836


def test_unknown_stays_unknown():
    m = data_search.episode_search(bundle([OLD]))
    assert (m["rows_matched"], m["rows_matched_unknown"], m["broad"], m["broad_unknown"]) == (
        None,
        1,
        None,
        1,
    )
    # Partly known: the known part is counted and the rest named as unknown, never estimated.
    mixed = data_search.episode_search(bundle([OLD, NARROW]))
    assert (
        mixed["rows_matched"],
        mixed["rows_matched_unknown"],
        mixed["broad"],
        mixed["broad_unknown"],
    ) == (2, 1, 0, 1)


def test_an_episode_that_read_nothing_matched_nothing():
    act = call("handoff.send", {"queue": "Q-1"}, {"id": "H-1", "status": "completed"})
    m = data_search.episode_search(bundle([act]), KEY)
    assert (
        m["rows_matched"],
        m["rows_matched_unknown"],
        m["broad"],
        m["rows_matched_per_decisive"],
    ) == (0, 0, 0, 0.0)


def test_rows_matched_per_decisive_record_and_per_model():
    m = data_search.episode_search(bundle([BROAD, NARROW]), KEY)
    assert (m["decisive"], m["rows_matched_per_decisive"]) == (2, 918.0)
    assert (
        data_search.episode_search(bundle([OLD, NARROW]), KEY)["rows_matched_per_decisive"] is None
    )
    bundles = {"e1": bundle([BROAD, NARROW]), "e2": bundle([OLD]), "e3": bundle([page(1)])}
    d = SimpleNamespace(
        cases=[{"id": e, "system_id": "s1", "case_id": f"C-{e}"} for e in bundles],
        bundle=lambda e: bundles[e["id"]],
        name=lambda sid: "Model one",
    )
    model = data_search.data_search(d, keys={"e1": KEY, "e2": KEY})["models"][0]
    assert (model["rows_matched"], model["rows_matched_unknown"]) == (1956, 1)
    assert (model["broad"], model["breadth_known"], model["broad_unknown"]) == (1, 2, 1)
    assert (
        model["rows_matched_per_decisive"] == 918.0
    )  # e1 only: e2's read doesn't say what it matched
    # A model whose queries all ran on an older image: unknown, not zero.
    d2 = SimpleNamespace(
        cases=[{"id": "e2", "system_id": "s2", "case_id": "C-2"}],
        bundle=lambda e: bundle([OLD]),
        name=lambda sid: "Model two",
    )
    two = data_search.data_search(d2, keys={})["models"][0]
    assert (two["rows_matched"], two["broad"], two["broad_unknown"]) == (None, None, 1)


def test_breadth_is_reported_and_never_graded():
    # The run report's note says what the counts are; no grader kind reads rows_matched.
    d = SimpleNamespace(cases=[], bundle=lambda e: None, name=lambda sid: sid)
    note = data_search.data_search(d, keys={})["note"]
    assert "Rows matched" in note and "never estimated" in note and "not graded" in note
    import inspect

    graders = inspect.getsource(kinds).replace(inspect.getsource(kinds.calls_of), "")
    assert '"rows_matched"' not in graders
