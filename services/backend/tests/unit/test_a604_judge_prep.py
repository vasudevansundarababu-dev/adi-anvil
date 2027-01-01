from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym import integrations
from anvil.rlgym.catalog import datasets, eval_readiness, retirement
from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.judge import readiness as judge
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects import service as projects
from anvil.rlgym.suites import dataset_safety, dataset_suite
from anvil.rlgym.zen_grading import answers, readiness
from anvil.rlgym.zen_grading import service as zen


def _ctx():
    return SimpleNamespace(c=Mock(), ws="ws", actor=Actor("operator", "person", "Operator", "admin"))


def _dataset(version, *splits):
    document = {
        "bank": {"release_id": "release", "revision": version},
        "cases": [{"case_id": f"{version}-{i}", "case_kind": "application", "split": split}
                  for i, split in enumerate(splits)],
    }
    return {"id": f"data-{version}", "version": version, "document": document, "sha256": jcs_sha256(document)}


@pytest.fixture
def calibration(monkeypatch):
    ctx = _ctx()
    state = {"plan": "plan"}
    arrival = {"export_sha256": "export", "template": {"release_id": "release"}}
    items = [{"evaluator_id": 13, "step": "Decide"}]
    monkeypatch.setattr(readiness, "require_rules", lambda *_: state)
    monkeypatch.setattr(eval_readiness, "_arrived_pin", lambda *_: arrival)
    monkeypatch.setattr(eval_readiness, "verified_snapshot", lambda *_: ("compiled", "entries"))
    monkeypatch.setattr(zen, "judged_items", lambda *_: items)
    registry = Mock(side_effect=AssertionError("A V4 environment has no cases"))
    monkeypatch.setattr(integrations, "registry_get", registry)
    prepare = Mock()
    monkeypatch.setattr(judge, "prepare", prepare)
    return ctx, state, arrival, items, prepare, registry


def test_library_calibration_uses_the_newest_usable_dataset(monkeypatch, calibration):
    ctx, state, arrival, items, prepare, registry = calibration
    ready = _dataset(4, "teach", "locked_test", "check")
    ctx.c.execute.return_value.fetchall.return_value = [
        _dataset(6, "locked_test"), _dataset(5, "teach"), ready, _dataset(3, "teach"),
    ]
    check = Mock(side_effect=lambda *args: {"ready": args[3] == ready, "pin": {"check_receipt": "proof"}})
    monkeypatch.setattr(readiness, "dataset_part", check)
    read = Mock(side_effect=lambda *args: [
        {"case_id": case["case_id"], "records": {"fact": case["case_id"]}} for case in args[2]["cases"]
    ])
    monkeypatch.setattr(zen, "read_dataset_cases", read)
    load = Mock(side_effect=lambda *args: {"answer": args[-1]})
    monkeypatch.setattr(answers, "load", load)

    out = zen.act(ctx, "project", "prepare-calibration", {})

    assert out == {"work": items, "dataset": {"version": 4, "count": 3}}
    sql, params = ctx.c.execute.call_args.args
    assert "ORDER BY version DESC" in sql and params == ("ws", "project", "release")
    check.assert_called_with(ctx.c, "ws", "project", ready, state, arrival)
    assert read.call_args.args[-1]["bank"] == ready["document"]["bank"]
    prepare.assert_called_once_with(
        {"workspace_id": "ws", "project_id": "project", "export_id": "export", "actor_name": "Operator",
         "dataset_version_id": "data-4"},
        items, "compiled", "entries", cases=[
            {"case_id": case, "facts": {"fact": case}, "right_answer": {"answer": case}}
            for case in ("4-0", "4-2")
        ],
    )
    load.assert_called_with(ctx.c, "ws", "project", "proof", "4-2")
    registry.assert_not_called()


def test_library_calibration_refuses_without_a_usable_dataset(monkeypatch, calibration):
    ctx, _, _, _, prepare, registry = calibration
    ctx.c.execute.return_value.fetchall.return_value = [_dataset(2, "teach"), _dataset(1, "locked_test")]
    monkeypatch.setattr(readiness, "dataset_part", lambda *_: {"ready": False})
    with pytest.raises(GymError, match="No usable data set") as error:
        zen.act(ctx, "project", "prepare-calibration", {})
    assert error.value.code == "CONFLICT"
    prepare.assert_not_called()
    registry.assert_not_called()


def test_v4_bank_cases_never_use_the_environment_registry(monkeypatch):
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = {
        "version_id": "env", "registry": "registry", "release_id": "release",
    }
    registry = Mock()
    monkeypatch.setattr(integrations, "registry_get", registry)
    with pytest.raises(GymError, match="No usable data set"):
        judge.bank_cases(connection, "ws", "project")
    registry.assert_not_called()


@pytest.mark.parametrize("correction", [False, True])
def test_create_persists_the_given_suite_name(monkeypatch, correction):
    ctx = _ctx()
    pins = {
        "project": {}, "template": {}, "tasks": [], "environment": {"id": "env"}, "dataset": {},
        "scoring profile": {},
    }
    ctx.c.execute.return_value.fetchone.side_effect = [{"name": "Project default"}, None, {"version": 1}]
    monkeypatch.setattr(dataset_suite, "require_writable_project", lambda *_: None)
    monkeypatch.setattr(dataset_safety, "draft", lambda *_: {"revision": 0, "enabled": False})
    monkeypatch.setattr(dataset_safety, "pin", lambda *_: None)
    monkeypatch.setattr(datasets, "project_scope", lambda *_: ("release", []))
    monkeypatch.setattr(retirement, "require_release", lambda *_: None)
    monkeypatch.setattr(dataset_suite, "_parts", lambda *_: {k: {"ready": True, "pin": v} for k, v in pins.items()})
    monkeypatch.setattr(dataset_suite, "audit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(dataset_suite, "emit", lambda *_: None)
    refresh = Mock()
    monkeypatch.setattr(projects, "refresh_state", refresh)

    dataset_suite.create(ctx, "project", "dataset", previous_document=pins if correction else None,
                         name="  Weekly review  ")
    refresh.assert_called_once_with(ctx.c, ctx.ws, "project")

    inserts = {sql.split("(")[0].rstrip(): args for sql, args in
               (call.args for call in ctx.c.execute.call_args_list) if sql.startswith("INSERT INTO suites.suite")}
    assert inserts["INSERT INTO suites.suites"][3] == "Weekly review"
    assert inserts["INSERT INTO suites.suite_versions"][4] == "Weekly review"
