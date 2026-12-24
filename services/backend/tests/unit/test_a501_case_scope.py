"""A-501 binds an exact approved revision and limits the restored fact reads."""

from unittest.mock import Mock

import pytest

from anvil.rlgym.catalog import case_scope
from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content
from anvil.rlgym.zen_grading import run_facts

TEMPLATE = {"steps": [{"reads": ["env.form.answer", "public.customer.name"]},
                      {"reads": ["env.form.date", "env.form.answer"]}]}


def test_a501_legacy_and_untasked_cases_use_the_template_columns():
    assert case_scope.fields(TEMPLATE, {"scope": "Old free-text note"}) == [
        "env.form.answer", "env.form.date", "public.customer.name",
    ]
    assert case_scope.fields(TEMPLATE, {"scopeRecordKinds": []}) == []
    assert case_scope.fields(TEMPLATE, {"scopeRecordKinds": ["env.form"]}) == [
        "env.form.answer", "env.form.date",
    ]
    with pytest.raises(GymError, match="record kinds"):
        case_scope.fields(TEMPLATE, {"scopeRecordKinds": ["public.other"]})


def test_a501_uses_the_exact_approved_revision(monkeypatch):
    monkeypatch.setattr(case_scope, "approved_tasks", lambda *args: {
        ("task-1", 4): {"scopeRecordKinds": ["env.form"]},
        ("task-2", 1): {"scopeRecordKinds": ["public.customer"]},
    })
    suite = {"project": {"id": "project", "export_sha256": "digest"}}
    bound = {"task_id": "task-1", "task_revision": 4}
    assert case_scope.for_case(None, "workspace", suite, bound, TEMPLATE) == [
        "env.form.answer", "env.form.date",
    ]
    with pytest.raises(GymError, match="exact approved task revision"):
        case_scope.for_case(None, "workspace", suite, {**bound, "task_revision": 5}, TEMPLATE)


def test_a501_fact_builder_never_requests_a_table_outside_scope():
    bridge = Mock()
    bridge.call.return_value = {"status": 200, "body": {"records": {"env.form": [{"answer": "yes"}]}}}
    fact_map = {"facts": {
        "response": {"from": "field", "path": "form.answer"},
        "name": {"from": "field", "path": "public__customer.name"},
        "truth_hidden": {"from": "dataset_label", "reads": ["public.labels.hidden"]},
    }}
    catalog = dict.fromkeys(fact_map["facts"], {"availability": "case_data"})
    args = (bridge, 3, ["env.form.answer", "public.labels.hidden"], fact_map, catalog, catalog)
    assert run_facts.load(*args)["form"] == [{"answer": "yes"}]
    bridge.call.assert_called_once_with("POST", "/fact-records", {"generation": 3, "fields": ["env.form.answer"]})
    bridge.call.return_value["body"]["records"]["env.form"][0]["extra"] = "out of scope"
    with pytest.raises(GymError, match="outside the case Scope"):
        run_facts.load(*args)


def test_a501_reset_requires_a_scope_echo_even_for_empty_scope():
    block, sent = content.reset_content(read_scope=[])
    assert block == {"read_scope": []}
    with pytest.raises(GymError, match="read_scope"):
        content.check_echo(sent, {"content": {}})
    assert content.check_echo(sent, {"content": {"read_scope_sha256": sent["read_scope"]}}) == sent
