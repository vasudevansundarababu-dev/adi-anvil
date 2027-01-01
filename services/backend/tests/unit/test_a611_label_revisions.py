from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import httpx

from anvil.rlgym.judge import calibration as cal
from anvil.rlgym.judge import link

WS = "fixture-workspace"
SET = {"id": "set", "judge_version_id": "judge", "judge_family": "anthropic", "set_version": 1,
       "document": {"items": [{"item_id": "n1", "origin": "written", "designed": {"p1": True}}]}}
ITEM = {"item_id": "n1", "narrative_sha256": "hash"}
FIRST = {"id": "first", "kind": "label", "set_id": "set", "judge_version_id": "judge",
         "judge_family": "anthropic", "set_version": 1, "request": {"points": [{"id": "p1"}], "items": [ITEM]}}
SECOND = {**FIRST, "id": "second", "kind": "cross_check"}


def label(revision, mark):
    return {**ITEM, "labeller": {"id": "sme", "name": "Fixture SME"}, "labels": {"p1": mark},
            "revision": revision, "labelled_at": f"2027-01-01T00:00:0{revision}Z"}


def test_complete_batch_reads_revisions_before_sending_cross_check(monkeypatch):
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:8212")
    monkeypatch.setenv("RLGYM_AUTHORING_ANVIL_KEY", "fixture")
    stored = {1: {"p1": False}}
    withdrawn = []

    def execute(sql, params):
        if "b.state='pending'" in sql:
            return SimpleNamespace(fetchall=lambda: [SECOND])
        if "b.state='delivered'" in sql:
            return SimpleNamespace(fetchall=lambda: [FIRST])
        if "INSERT INTO catalog.judge_labels" in sql:
            revision = params[-1]
            added = revision not in stored
            stored.setdefault(revision, params[5].obj)
            return SimpleNamespace(rowcount=int(added))
        if "judge_approvals" in sql:
            return SimpleNamespace(fetchone=lambda: None)
        if "SELECT * FROM catalog.judge_sets" in sql:
            return SimpleNamespace(fetchone=lambda: SET)
        if "SELECT id FROM catalog.judge_sets" in sql:
            return SimpleNamespace(fetchall=lambda: [{"id": "set"}])
        if "SELECT l.*" in sql:
            return SimpleNamespace(fetchall=lambda: [
                {"batch_id": "first", "item_id": "n1", "labeller_id": "sme", "revision": r,
                 "labelled_at": datetime(2027, 1, 1, 0, 0, r, tzinfo=UTC), "kind": "label", "labels": marks}
                for r, marks in sorted(stored.items(), reverse=True)
            ])
        if "state='withdrawn'" in sql:
            withdrawn.append(params[0])

    connection = SimpleNamespace(execute=execute, transaction=nullcontext)
    monkeypatch.setattr(link, "system_scope", lambda: nullcontext(connection))
    monkeypatch.setattr(link, "set_scope", lambda *_: None)
    monkeypatch.setattr(link, "all_workspaces", lambda _: [{"id": WS}])
    monkeypatch.setattr(link, "second_opinions", Mock())

    def respond(request):
        assert request.method == "GET" and request.url.path.endswith("/first/labels")
        assert request.url.params["history"] == "true"
        return httpx.Response(200, json={"labels": [label(3, True)],
                                        "revisions": [label(1, False), label(2, False), label(3, True)]})

    transport = httpx.MockTransport(respond)
    link.tick(transport)
    assert stored == {1: {"p1": False}, 2: {"p1": False}, 3: {"p1": True}}
    assert withdrawn == ["second"]
    assert cal.label_snapshot(connection, WS, SET) == (
        {"n1": {"p1": True}}, [{"item_id": "n1", "batch_id": "first", "labeller_id": "sme", "revision": 3}],
    )
    assert link.read_labels(connection, WS, FIRST, transport) == 0


def test_refused_second_opinion_stays_refused(monkeypatch):
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:8212")
    monkeypatch.setenv("RLGYM_AUTHORING_ANVIL_KEY", "fixture")
    connection = Mock()
    response = httpx.Response(409, json={"error": "CONFLICT", "message": "No other author is on this project."})
    assert link.push(connection, SECOND, httpx.MockTransport(lambda _: response)) is None
    assert connection.execute.call_args.args[1][1] == "refused"
    link.requeue_refused(connection, WS, "judge")
    assert "b.kind<>'cross_check'" in connection.execute.call_args.args[0]


def test_new_exam_leaves_existing_approval_pinned(monkeypatch):
    old = {"id": "old-exam", "passed": True, "receipt": {"label_revisions": [{"revision": 1}]}}
    new = {"id": "new-exam", "passed": True, "receipt": {"label_revisions": [{"revision": 2}]}}
    monkeypatch.setattr(cal.sets, "latest_set", lambda *_: SET)
    monkeypatch.setattr(cal, "latest_approval",
                        lambda *_: {"receipt": {"anthropic": {"calibration_id": old["id"]}}})
    connection = Mock()
    connection.execute.side_effect = lambda _, params: SimpleNamespace(
        fetchone=lambda: old if params[3] == old["id"] else new,
    )
    assert cal.calibration_state(connection, WS, {"id": "judge"})["anthropic"]["calibration"] == old
    assert cal.calibration_state(connection, WS, {"id": "judge"}, pinned=False)["anthropic"]["calibration"] == new
