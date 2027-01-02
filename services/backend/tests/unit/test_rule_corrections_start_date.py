"""Owner decision #112: a correction may move a version's start date earlier when its logic is identical."""

from copy import deepcopy

import pytest
from test_a561_library_readiness import local_zen

from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import corrections, library

CATALOG = {
    "schema_version": "adi.utility.fact-catalog.v1", "catalog_id": "fixture", "version": 1,
    "facts": [
        {"id": "channel", "type": "enum", "allowed_values": ["online", "branch"], "availability": "case_data"},
        {"id": "amount", "type": "number", "availability": "case_data"},
        {"id": "flagged", "type": "boolean", "availability": "case_data"},
        {"id": "rating", "type": "enum", "allowed_values": ["low", "high"], "availability": "case_data",
         "grading_source": "rule_result"},
    ],
}
FACTS = {row["id"]: row for row in CATALOG["facts"]}
DOCUMENT = {"document_id": "doc-1", "document_version": 1}


def version(number, start, supersedes=None, **more):
    item = {
        "version": number, "text": "Check the amount for online accounts.", "effect": "obligation",
        "source": dict(DOCUMENT), "effective": {"mode": "from_date", "from": start},
        "condition": {"fact": "channel", "op": "eq", "value": "online"},
        "requirement_check": {"kind": "case", "met": {"fact": "amount", "op": "gte", "value": 10}},
        **more,
    }
    if supersedes:
        item["supersedes"] = supersedes
    return item


def table_version(number, start, supersedes=None, high=3):
    item = {
        "version": number, "text": "Rate the customer.", "effect": "obligation", "source": dict(DOCUMENT),
        "effective": {"mode": "from_date", "from": start}, "condition": None,
        "value_table": {"fact": "rating", "rows": [
            {"when": {"any": [{"fact": "flagged", "op": "eq", "value": True},
                              {"fact": "amount", "op": "gte", "value": high}]}, "value": "high"},
            {"when": {"fact": "amount", "op": "lt", "value": high}, "value": "low"},
        ]},
    }
    if supersedes:
        item["supersedes"] = supersedes
    return item


def moved(item, start, number):
    new = deepcopy(item)
    new.update(version=number, supersedes=item["version"], effective={**item["effective"], "from": start},
               change={"kind": "clarifies", "summary": "In force from the earlier date."})
    return new


def intake(*versions, rule_id="R-FIXTURE", documents=()):
    return library.read({
        "schema_version": "adi.utility.policy-library.v1.4", "library_id": "fixture", "fact_catalog": "fixture@1",
        "documents": list(documents),
        "rules": [{"rule_id": rule_id, "subject": "case", "versions": list(versions)}],
    }, CATALOG)


def test_start_moved_back_to_the_replaced_version_is_a_correction():
    history = [version(1, "2026-01-01"), version(2, "2026-12-31", 1)]
    new = moved(history[-1], "2026-01-01", 3)
    assert corrections._start_moved(history, history[-1], new, []) == (True, None)
    assert corrections._same_logic(history[-1], new)
    assert corrections._start_moved(history, history[-1], deepcopy(history[-1]), []) == (False, None)


def test_a_version_replaced_on_its_first_day_is_passed_over():
    history = [version(1, "2026-12-19"), version(2, "2026-12-31", 1), version(3, "2026-12-31", 2)]
    assert corrections._start_moved(history, history[-1], moved(history[-1], "2026-12-19", 4), []) == (True, None)
    _, problem = corrections._start_moved(history, history[-1], moved(history[-1], "2026-12-18", 4), [])
    assert "before 2026-12-19, the start of version 1, which version 2 replaced" in problem


@pytest.mark.parametrize("change", ["too early", "later", "same day", "mode", "end date", "bad date"])
def test_other_changes_to_effective_are_refused(change):
    history = [version(1, "2026-06-01"), version(2, "2026-12-31", 1)]
    new = moved(history[-1], "2026-06-01", 3)
    if change == "too early":
        new["effective"]["from"] = "2026-05-31"
    if change == "later":
        new["effective"]["from"] = "2027-01-05"
    if change == "same day":
        new["effective"] = {"mode": "from_date", "from": "2026-12-31", "note": "x"}
    if change == "mode":
        new["effective"] = {"mode": "scenario_only"}
    if change == "end date":
        new["effective"]["to"] = "2027-12-31"
    if change == "bad date":
        new["effective"]["from"] = "2026-06-01T00:00"
    dated, problem = corrections._start_moved(history, history[-1], new, [])
    assert dated and problem


def test_a_first_version_needs_its_documents_own_date():
    first = version(1, "2026-12-31")
    new = moved(first, "2026-01-01", 2)
    _, problem = corrections._start_moved([first], first, new, [DOCUMENT])
    assert "the library gives no start date for its source document" in problem
    dated = [{**DOCUMENT, "effective_from": "2026-01-01"}]
    assert corrections._start_moved([first], first, new, dated) == (True, None)
    _, problem = corrections._start_moved([first], first, moved(first, "2025-12-31", 2), dated)
    assert "before 2026-01-01, its source document's own date" in problem
    other = [{**DOCUMENT, "document_version": 2, "effective_from": "2026-01-01"}]
    assert corrections._start_moved([first], first, new, other)[1]


@pytest.mark.parametrize("change", ["threshold", "condition", "wording", "source", "value table", "new field"])
def test_a_moved_start_with_any_other_change_is_refused(change):
    old = version(2, "2026-12-31", 1)
    new = moved(old, "2026-01-01", 3)
    if change == "threshold":
        new["requirement_check"]["met"]["value"] = 11
    if change == "condition":
        new["condition"] = None
    if change == "wording":
        new["text"] = "Check the amount."
    if change == "source":
        new["source"]["document_version"] = 2
    if change == "value table":
        new["value_table"] = table_version(1, "2026-01-01")["value_table"]
    if change == "new field":
        new["exceptions"] = [{"text": "Staff accounts."}]
    assert not corrections._same_logic(old, new)
    # The record of the version may change.
    record = moved(old, "2026-01-01", 3)
    record.update(backing={"kind": "expert_clarified"}, approval={"state": "approved"}, correction=True)
    assert corrections._same_logic(old, record)


def test_identical_tables_pass_for_rules_and_value_tables():
    runner = local_zen()
    old = version(2, "2026-12-31", 1)
    new = moved(old, "2026-01-01", 3)
    corrections._verify_examples(intake(version(1, "2026-01-01"), old), intake(version(1, "2026-01-01"), old, new),
                                 {"R-FIXTURE@2": "R-FIXTURE@3"}, runner, same={"R-FIXTURE@2"})
    table = table_version(1, "2026-12-31")
    count = corrections._verify_same_tables(intake(table, rule_id="R-RATE"),
                                            intake(table, moved(table, "2026-01-01", 2), rule_id="R-RATE"),
                                            "R-RATE@1", "R-RATE@2", runner)
    assert count > 0


def test_a_changed_table_is_refused_even_on_the_same_key():
    runner = local_zen()
    table = table_version(1, "2026-12-31")
    changed = moved(table, "2026-01-01", 2)
    changed["value_table"] = table_version(1, "2026-12-31", high=4)["value_table"]
    with pytest.raises(GymError, match="compiled table differs"):
        corrections._verify_same_tables(intake(table, rule_id="R-RATE"),
                                        intake(table, changed, rule_id="R-RATE"), "R-RATE@1", "R-RATE@2", runner)
    old = version(2, "2026-12-31", 1)
    logic = moved(old, "2026-01-01", 3)
    logic["requirement_check"]["met"]["value"] = 11
    with pytest.raises(GymError, match="compiled table differs"):
        corrections._verify_examples(intake(old), intake(old, logic), {"R-FIXTURE@2": "R-FIXTURE@3"}, runner,
                                     same={"R-FIXTURE@2"})


def answer(case, rules):
    return {"case_id": case, "rules": [
        {"rule": key, "party": {"id": case, "role": "case"}, "expected_result": "pass"} for key in rules]}


def test_cases_newly_in_force_are_accepted_only_when_the_date_explains_them():
    first, second = "R-FIXTURE@2", "R-FIXTURE@3"
    was, now = {"mode": "from_date", "from": "2026-12-31"}, {"mode": "from_date", "from": "2026-01-01"}
    dated = {first: (was, now)}
    before, after = answer("C1", []), answer("C1", [second])
    corrections._verify_traces(before, after, {first: second}, {}, dated, ("2026-12-21T10:00:00", "UTC"))
    with pytest.raises(GymError, match="which subjects are checked"):
        corrections._verify_traces(before, after, {first: second}, {})
    with pytest.raises(GymError, match="which subjects are checked"):
        corrections._verify_traces(before, after, {first: second}, {}, dated, ("2025-12-21T10:00:00", "UTC"))
    with pytest.raises(GymError, match="which subjects are checked"):
        corrections._verify_traces(before, after, {first: second}, {}, dated, ("2027-01-02T10:00:00", "UTC"))
    # A case counted before keeps its subjects and results.
    corrections._verify_traces(answer("C2", [first]), answer("C2", [second]), {first: second}, {}, dated,
                               ("2027-01-02T10:00:00", "UTC"))


def state_and_body(history, proposed, documents=()):
    rule_id = "R-FIXTURE"
    lib = {"library_id": "fixture", "export": {"library_revision": 3}, "documents": list(documents),
           "rules": [{"rule_id": rule_id, "subject": "case", "versions": deepcopy(history)}]}
    state = {"library": {"library": lib, "fact_catalog": CATALOG}}
    published = {**deepcopy(proposed), "correction": True, "approval": {"state": "approved"}}
    body = {"library_id": "fixture", "source_revision": 3, "library_export": {"library_revision": 4},
            "bundle": {"rules": [{"rule_id": rule_id, "supersedes": proposed["supersedes"], "version": proposed}]},
            "published_versions": {rule_id: published}}
    return state, body


def test_revised_library_accepts_a_moved_start_and_records_it():
    history = [version(1, "2026-01-01"), version(2, "2026-12-31", 1)]
    state, body = state_and_body(history, moved(history[-1], "2026-01-01", 3))
    revised, _, replacements, dated = corrections._revised_library(state, body)
    assert replacements == {"R-FIXTURE@2": "R-FIXTURE@3"}
    assert dated["R-FIXTURE@2"][1]["from"] == "2026-01-01"
    assert revised["rules"][0]["versions"][-1]["effective"]["from"] == "2026-01-01"


@pytest.mark.parametrize("case", ["logic", "no version behind", "published date differs"])
def test_revised_library_refuses(case):
    history = [version(1, "2026-01-01"), version(2, "2026-12-31", 1)]
    proposed = moved(history[-1], "2026-01-01", 3)
    if case == "logic":
        proposed["condition"] = None
    if case == "no version behind":
        history = [version(1, "2026-12-31")]
        proposed = moved(history[-1], "2026-01-01", 2)
    state, body = state_and_body(history, proposed, [DOCUMENT])
    if case == "published date differs":
        body["published_versions"]["R-FIXTURE"]["effective"]["from"] = "2026-06-01"
    with pytest.raises(GymError, match="obligations differ|no start date|does not match"):
        corrections._revised_library(state, body)
