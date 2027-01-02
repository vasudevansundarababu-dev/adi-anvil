"""Owner decision #113: any change to a published rule reaches grading without a task change; a new rule key does not.

Test data is made here, outside any database (P25)."""

from copy import deepcopy

import pytest
from test_a561_library_readiness import local_zen
from zen_grading_fixture import FACT_MAP, PLAN, case, library_v14

from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import answers, corrections, library
from anvil.rlgym.zen_grading import service as zen

CATALOG = {
    "schema_version": "adi.utility.fact-catalog.v1", "catalog_id": "fixture.facts", "version": 1,
    "owner": {"kind": "project_scope", "id": "fixture"},
    "facts": [
        {"id": "process", "type": "enum", "availability": "case_data", "allowed_values": ["onboarding", "review"]},
        {"id": "applicant_age", "type": "number", "availability": "case_data"},
        {"id": "id_number", "type": "string", "availability": "case_data"},
        {"id": "proof_age_days", "type": "number", "availability": "case_data"},
        {"id": "guardian_present", "type": "boolean", "availability": "case_data"},
        {"id": "document_kinds", "type": "enum", "availability": "case_data", "cardinality": "many",
         "allowed_values": ["photo_id", "proof", "screening_result"]},
        {"id": "agent_flagged", "type": "boolean", "availability": "episode_evidence"},
        {"id": "agent_referred", "type": "boolean", "availability": "episode_evidence"},
    ],
}
RULE = "R-PROOF-AGE"


def state():
    return {"library": {"library": library_v14(), "fact_catalog": CATALOG, "requirements": None}}


def latest(lib, rule_id=RULE):
    return next(r for r in lib["rules"] if r["rule_id"] == rule_id)["versions"][-1]


def changed(lib, edit, rule_id=RULE):
    new = deepcopy(latest(lib, rule_id))
    new.update(version=new["version"] + 1, supersedes=new["version"],
               change={"kind": "tightens", "summary": "Fixture change."})
    edit(new)
    return new


def body(lib, versions, documents=None):
    rev = lib["export"]["library_revision"]
    published = {rid: {**deepcopy(v), "correction": True,
                       "approval": {"state": "approved", "approval_id": "a2", "approved_by": "admin",
                                    "approved_at": "2027-01-02T00:00:00Z"}} for rid, v in versions.items()}
    return {"library_id": lib["library_id"], "source_revision": rev, "library_export": {"library_revision": rev + 1},
            "bundle": {"rules": [{"rule_id": rid, "supersedes": v["supersedes"], "version": v}
                                 for rid, v in versions.items()]},
            "published_versions": published, **({"documents": documents} if documents is not None else {})}


def threshold(value):
    def edit(version):
        version["requirement_check"]["met"]["value"] = value
        version["text"] = f"Proof of address is at most {value} days old."
    return edit


def answer_key(lib, plan):
    intake = library.read(lib, CATALOG, None)
    batch = answers.CaseBatch([case("fresh", proof="2026-11-25"), case("older", proof="2026-11-01"),
                               case("none", proof=None)])
    return zen.evaluate_dataset(intake, plan, FACT_MAP, batch, local_zen())["expected"]


def test_a_changed_threshold_is_accepted_compiles_and_changes_the_answer_key():
    held = state()
    lib = held["library"]["library"]
    new = changed(lib, threshold(10))
    revised, catalog, replacements, dates = corrections._revised_library(held, body(lib, {RULE: new}))
    assert replacements == {f"{RULE}@1": f"{RULE}@2"} and dates == {}
    intake = library.read(revised, catalog, None)
    report = zen.compile_library(intake, local_zen())["rules"]
    assert corrections.refusals(intake, report, replacements) == []
    before = answer_key(lib, PLAN)
    plan = deepcopy(PLAN)
    plan["steps"][0]["rules"] = [replacements.get(k, k) for k in plan["steps"][0]["rules"]]
    after = answer_key(revised, plan)
    assert before["older"]["rules"][f"{RULE}@1"]["status"] == "satisfied"
    assert after["older"]["rules"][f"{RULE}@2"]["status"] == "not_satisfied"
    changes = corrections.observed_changes(before, after, replacements)
    assert changes == {RULE: {"from": f"{RULE}@1", "to": f"{RULE}@2", "cases": [
        {"case": "older", "before": "satisfied", "after": "not_satisfied"}]}}


@pytest.mark.parametrize("start", ["2025-06-01", "2027-03-01"])
def test_an_effective_date_moves_either_way_with_or_without_other_changes(start):
    held = state()
    lib = held["library"]["library"]

    def edit(version):
        version["effective"] = {"mode": "from_date", "from": start}
        threshold(45)(version)
    new = changed(lib, edit)
    _, _, replacements, dates = corrections._revised_library(held, body(lib, {RULE: new}))
    assert dates == {f"{RULE}@2": {"was": "2026-01-01", "now": start}}


@pytest.mark.parametrize("edit", [
    lambda v: v.update(condition=None),
    lambda v: v["requirement_check"].update(critical=True),
    lambda v: v["requirement_check"].update(met={"fact": "proof_age_days", "op": "lt", "value": 90}),
    lambda v: v.update(text="Reworded."),
])
def test_values_conditions_flags_and_text_are_all_accepted(edit):
    held = state()
    lib = held["library"]["library"]
    new = changed(lib, edit)
    revised, catalog, replacements, _ = corrections._revised_library(held, body(lib, {RULE: new}))
    intake = library.read(revised, catalog, None)
    assert corrections.refusals(intake, zen.compile_library(intake, local_zen())["rules"], replacements) == []


def test_a_new_rule_key_is_refused_and_pointed_to_the_task():
    held = state()
    lib = held["library"]["library"]
    new = changed(lib, lambda v: None)
    payload = body(lib, {"R-BRAND-NEW": new})
    with pytest.raises(GymError, match="R-BRAND-NEW is a new rule. A new rule the agent must follow goes through "
                                       "the task."):
        corrections._revised_library(held, payload)


def test_a_rule_that_does_not_compile_is_refused():
    held = state()
    lib = held["library"]["library"]
    new = changed(lib, lambda v: v["requirement_check"].update(met={"fact": "no_such_fact", "op": "present"}))
    revised, catalog, replacements, _ = corrections._revised_library(held, body(lib, {RULE: new}))
    intake = library.read(revised, catalog, None)
    failed = corrections.refusals(intake, zen.compile_library(intake, local_zen())["rules"], replacements)
    assert len(failed) == 1 and failed[0].startswith(f"{RULE}@2: ") and "no_such_fact" in failed[0]


def test_the_change_must_be_the_next_version_of_the_current_one():
    held = state()
    lib = held["library"]["library"]
    new = changed(lib, threshold(10))
    new.update(version=3)
    with pytest.raises(GymError, match="must replace its current version"):
        corrections._revised_library(held, body(lib, {RULE: new}))
    new = changed(lib, threshold(10))
    payload = body(lib, {RULE: new})
    payload["published_versions"][RULE]["effective"] = {"mode": "from_date", "from": "2020-01-01"}
    with pytest.raises(GymError, match="does not match the version sent"):
        corrections._revised_library(held, payload)


def test_document_dates_arrive_with_the_change_but_documents_stay_the_same():
    held = state()
    lib = held["library"]["library"]
    new = changed(lib, threshold(10))
    dated = [{**doc, "effective_from": "2026-01-01"} for doc in lib["documents"]]
    revised, *_ = corrections._revised_library(held, body(lib, {RULE: new}, dated))
    assert revised["documents"][0]["effective_from"] == "2026-01-01"
    other = [{**doc, "sha256": "f" * 64} for doc in lib["documents"]]
    with pytest.raises(GymError, match="keep the library's documents"):
        corrections._revised_library(held, body(lib, {RULE: new}, other))


def test_fact_map_changes_only_for_the_changed_rules_and_never_a_setup_binding():
    current = {"facts": {"amount": {"from": "field", "path": "case.amount"},
                         "window": {"from": "expr", "expr": {"const": 30}},
                         "process": {"from": "setup", "value": "onboarding"}}}
    amended = deepcopy(current)
    amended["facts"]["amount"]["path"] = "case.corrected_amount"
    amended["facts"]["window"]["expr"]["const"] = 1
    corrections._check_fact_map(current, amended, {"amount", "window"})
    with pytest.raises(GymError, match="no changed rule reads"):
        corrections._check_fact_map(current, amended, {"amount"})
    bound = deepcopy(current)
    bound["facts"]["process"]["value"] = "review"
    with pytest.raises(GymError, match="Setup binding"):
        corrections._check_fact_map(current, bound, {"process"})
