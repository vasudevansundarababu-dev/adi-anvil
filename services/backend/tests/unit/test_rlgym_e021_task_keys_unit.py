"""Stage 5: Authoring's per-project export carries each task's own cases, hidden keys and rubric in its private part.
Case IDs go to the selector; keys are stored for the grader only, scoped to the task revision; a bad rubric or a
missing key blocks the task; KYC references keep their scope."""

from anvil.rlgym.projects import task_keys

RUBRIC = {"key": "rubric", "title": "Rubric", "kind": "rubric", "content": {
    "scale": {"kind": "all_or_zero", "points": 25, "max": 50, "pass_at": 50},
    "criteria": [{"id": "decision", "points": 25, "grader": {"kind": "field_match", "config": {"field": "decision"}}},
                 {"id": "handoff", "points": 25, "grader": {"kind": "trace", "config": {"from_key": "events"}}}]}}
CASES = {"key": "cases", "title": "Test cases", "kind": "cases", "content": {"cases": [
    {"case_id": "I01-01", "fixture": {"base_case": "INV-101"}, "key": {"decision": "route_filing_review"}},
    {"case_id": "I01-05", "fixture": {"base_case": "INV-101", "change": "H02 rejects"},
     "key": {"decision": "route_filing_review", "events": [{"operation_id": "route.send", "arguments_match": {"route": "H02"}}]}}]}}
PRIVATE = {"authored": {"sections": [CASES, RUBRIC]}}
TASK = {"task_id": "I01", "revision": 3}


class Cursor:
    def __init__(self, have=None):
        self.have, self.inserted = have or {}, []

    def execute(self, sql, params):
        self.last = (sql, params)
        if sql.startswith("INSERT"):
            self.inserted.append(params)
        return self

    def fetchone(self):
        sql, params = self.last
        return self.have.get((params[1], params[2]))


def test_cases_keys_and_rubric_are_read_from_the_private_part():
    cases, rubric, problems = task_keys.read(PRIVATE)
    assert problems == [] and [c["case_id"] for c in cases] == ["I01-01", "I01-05"]
    assert cases[1]["key"]["events"][0]["operation_id"] == "route.send" and rubric["scale"]["kind"] == "all_or_zero"


def test_keys_are_stored_task_scoped_for_the_grader_and_spread_for_key_paths():
    c = Cursor()
    cases, _, _ = task_keys.read(PRIVATE)
    assert task_keys.store(c, "ws", TASK, cases, {"environment_version": "aml-uc2-openenv@1"}) == []
    scope, case_id, ref = c.inserted[1][1], c.inserted[1][2], c.inserted[1][3].obj
    assert scope == "aml-uc2-openenv@1|task:I01@r3" and case_id == "I01-05"
    assert ref["source"] == "authoring" and ref["decision"] == "route_filing_review" and ref["key"]["events"]


def test_the_same_key_again_is_a_no_op_and_a_different_one_is_refused():
    cases, _, _ = task_keys.read(PRIVATE)
    first = Cursor()
    task_keys.store(first, "ws", TASK, cases, {"environment_version": "e@1"})
    have = {(p[1], p[2]): {"reference_sha256": p[4]} for p in first.inserted}
    again = Cursor(have)
    assert task_keys.store(again, "ws", TASK, cases, {"environment_version": "e@1"}) == [] and again.inserted == []
    changed = [{**cases[0], "key": {"decision": "recommend_closure"}}, cases[1]]
    assert task_keys.store(Cursor(have), "ws", TASK, changed, {"environment_version": "e@1"}) == [
        "case I01-01: a different key is already stored for r3"]


def test_problems_block_the_task():
    no_key = {"authored": {"sections": [{**CASES, "content": {"cases": [{"case_id": "X-1"}]}}, RUBRIC]}}
    assert task_keys.read(no_key)[2] == ["case X-1 has no hidden key"]
    assert task_keys.read({"authored": {"sections": [CASES]}})[2] == ["the task has cases but no rubric"]
    bad = {**RUBRIC, "content": {**RUBRIC["content"], "criteria": [
        {"id": "decision", "points": 50, "grader": {"kind": "vibes"}}]}}
    assert task_keys.read({"authored": {"sections": [CASES, bad]}})[2] == ["rubric decision: unknown grader kind 'vibes'"]
    assert task_keys.store(Cursor(), "ws", TASK, task_keys.read(PRIVATE)[0], {}) == [
        "the export pins no environment_version for the task's cases"]


def test_kyc_private_parts_have_no_own_cases_and_keep_studios_reference_scope():
    assert task_keys.read({"authored": {"sections": {"S7": {"criteria": []}}}}) == ([], None, [])
    manifest = {"environment": {"version_id": "kyc-judgment-openenv@4"},
                "tasks": [{"task_id": "K", "revision": 4, "scoring": {"source": "S7"}, "case_selector": {}},
                          {"task_id": "I01", "revision": 3, "scoring": {"source": "rubric"},
                           "case_selector": {"case_ids": ["I01-05"]}}]}
    assert task_keys.reference_scope(manifest, {"task_id": "K", "task_revision": 4, "case_id": "kj-1"}) == "kyc-judgment-openenv@4"
    assert task_keys.reference_scope(manifest, {"task_id": "I01", "task_revision": 3, "case_id": "I01-05"}) == (
        "kyc-judgment-openenv@4|task:I01@r3")


def test_pins_per_task_override_the_exports():
    assert task_keys.pins_of({"pins": {"environment_version": "a@1", "library_revision": 2}},
                             {"pins": {"environment_version": "a@2"}}) == {"environment_version": "a@2", "library_revision": 2}
