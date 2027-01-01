from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from anvil.rlgym.common import GymError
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


def test_complete_batch_reads_revisions_and_withdraws_pending_cross_checks(monkeypatch):
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:8212")
    monkeypatch.setenv("RLGYM_AUTHORING_ANVIL_KEY", "fixture")
    stored = {1: {"p1": True}}
    states = {SECOND["id"]: "pending", "exhausted": "pending", "refused": "refused", "delivered": "delivered"}

    def execute(sql, params):
        if "state='withdrawn'" in sql:
            assert params == (WS,) and "kind='cross_check' AND state='pending'" in sql
            for batch_id, state in states.items():
                if state == "pending":
                    states[batch_id] = "withdrawn"
            return
        if "b.state='pending'" in sql:
            assert "b.kind<>'cross_check'" in sql
            return SimpleNamespace(fetchall=lambda: [])
        if "b.state='delivered'" in sql:
            assert "b.kind<>'cross_check'" in sql
            return SimpleNamespace(fetchall=lambda: [FIRST])
        if "INSERT INTO catalog.judge_labels" in sql:
            revision = params[-1]
            added = revision not in stored
            stored.setdefault(revision, params[5].obj)
            return SimpleNamespace(rowcount=int(added))
        if "judge_approvals" in sql:
            return SimpleNamespace(fetchone=lambda: None)
        if "pg_advisory_xact_lock" in sql:
            return
        if "SELECT id FROM catalog.judge_sets" in sql:
            return SimpleNamespace(fetchall=lambda: [{"id": "set"}])
        if "SELECT l.*" in sql:
            assert "b.kind IN ('label', 'spot_check')" in sql
            return SimpleNamespace(fetchall=lambda: [
                {"batch_id": "first", "item_id": "n1", "labeller_id": "sme", "revision": r,
                 "labelled_at": datetime(2027, 1, 1, 0, 0, r, tzinfo=UTC), "kind": "label", "labels": marks}
                for r, marks in sorted(stored.items(), reverse=True)
            ])
        raise AssertionError(sql)  # In particular, no second-opinion INSERT.

    connection = SimpleNamespace(execute=execute, transaction=nullcontext)
    monkeypatch.setattr(link, "system_scope", lambda: nullcontext(connection))
    monkeypatch.setattr(link, "set_scope", lambda *_: None)
    monkeypatch.setattr(link, "all_workspaces", lambda _: [{"id": WS}])

    def respond(request):
        assert request.method == "GET" and request.url.path.endswith("/first/labels")
        assert request.url.params["history"] == "true"
        return httpx.Response(200, json={"labels": [label(3, False)],
                                        "revisions": [label(1, True), label(2, True), label(3, False)]})

    transport = httpx.MockTransport(respond)
    link.tick(transport)
    assert stored == {1: {"p1": True}, 2: {"p1": True}, 3: {"p1": False}}
    assert states == {"second": "withdrawn", "exhausted": "withdrawn", "refused": "refused", "delivered": "delivered"}
    assert cal.label_snapshot(connection, WS, SET) == (
        {"n1": {"p1": False}}, [{"item_id": "n1", "batch_id": "first", "labeller_id": "sme", "revision": 3}], 1,
    )
    assert link.read_labels(connection, WS, FIRST, transport) == 0


def test_refused_second_opinion_is_excluded_from_resends():
    connection = Mock()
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


def test_approval_pins_the_exam_revision_and_rejects_a_later_label(monkeypatch):
    pin = {"item_id": "n1", "batch_id": "first", "labeller_id": "sme", "revision": 2}
    version = {"id": "judge", "project_id": "project", "document": {}}
    exam = {"id": "exam", "sha256": "digest", "receipt": {"label_revisions": [pin]}}
    monkeypatch.setattr(cal, "pinned_threshold", lambda _: 0.8)
    monkeypatch.setattr(cal, "latest_approval", lambda *_: None)
    monkeypatch.setattr(cal, "calibration_state",
                        lambda *_, **__: {"anthropic": {"set": SET, "calibration": exam, "passed": True}})
    monkeypatch.setattr(cal, "audit", Mock())
    current = [pin]
    monkeypatch.setattr(cal, "label_snapshot", lambda *_: ({"n1": {"p1": False}}, current, 1))

    def execute(sql, params):
        if "FROM catalog.judge_versions" in sql:
            return SimpleNamespace(fetchone=lambda: version)
        if "INSERT INTO catalog.judge_approvals" in sql:
            return SimpleNamespace(fetchone=lambda: {"receipt": params[4].obj})
        assert "pg_advisory_xact_lock" in sql

    ctx = SimpleNamespace(c=SimpleNamespace(execute=execute), ws=WS,
                          actor=SimpleNamespace(profile="admin", id="admin", name="Fixture Admin",
                                                require_person=lambda: None))
    approved = cal.approve(ctx, version["id"])
    assert approved["receipt"]["anthropic"]["label_revisions"] == [pin]
    current = [{**pin, "revision": 3}]
    with pytest.raises(GymError, match="Labels changed since"):
        cal.approve(ctx, version["id"])
    assert approved["receipt"]["anthropic"]["label_revisions"] == [pin]


def test_spot_check_keeps_its_fallback_and_uses_a_label_when_present(monkeypatch):
    item = {"item_id": "spot", "origin": "spot_check", "designed": {"p1": True}}
    set_row = {**SET, "document": {"items": [item]}}
    spot_labels = {}
    monkeypatch.setattr(cal, "set_ids", lambda *_: ["set"])
    monkeypatch.setattr(cal, "_labels", lambda *_: {"label": {}, "spot_check": spot_labels})
    assert cal.label_snapshot(None, WS, set_row) == ({"spot": {"p1": True}}, [], 0)
    pin = {"item_id": "spot", "batch_id": "spot-batch", "labeller_id": "sme", "revision": 2}
    spot_labels["spot"] = {**pin, "labels": {"p1": False}}
    assert cal.label_snapshot(None, WS, set_row) == ({"spot": {"p1": False}}, [pin], 0)
