"""E-022: a v2 task's keys are stored for the grader only, scoped to the task revision and the environment version it
pins; the same key again is a no-op and a different one is refused (a correction is a new revision); the rubric is read
from a v2 private part, KYC's S7 from its keyed sections as before; KYC references keep Studio's scope."""

from anvil.rlgym.projects import task_keys

KEYS = [
    {
        "case_id": "I01-01",
        "case_ref": {
            "dataset_alias": "aml",
            "dataset_version": 3,
            "case_id": "I01-01",
            "sha256": "a" * 64,
        },
        "key": {"decision": "route_filing_review"},
    },
    {
        "case_id": "I01-05",
        "case_ref": None,
        "key": {
            "decision": "route_filing_review",
            "events": [{"operation_id": "route.send", "arguments_match": {"route": "H02"}}],
        },
    },
]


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


def test_keys_are_stored_task_scoped_for_the_grader_and_spread_for_key_paths():
    c = Cursor()
    assert task_keys.store(c, "ws", "I01", 3, "aml-uc2-openenv@1", KEYS) == []
    scope, case_id, ref = c.inserted[1][1], c.inserted[1][2], c.inserted[1][3].obj
    assert scope == "aml-uc2-openenv@1|task:I01@r3" and case_id == "I01-05"
    assert (
        ref["source"] == "authoring"
        and ref["decision"] == "route_filing_review"
        and ref["key"]["events"]
    )
    assert "case_ref" not in ref and c.inserted[0][3].obj["case_ref"]["dataset_alias"] == "aml"


def test_the_same_key_again_is_a_no_op_and_a_different_one_is_refused():
    first = Cursor()
    task_keys.store(first, "ws", "I01", 3, "e@1", KEYS)
    have = {(p[1], p[2]): {"reference_sha256": p[4]} for p in first.inserted}
    again = Cursor(have)
    assert task_keys.store(again, "ws", "I01", 3, "e@1", KEYS) == [] and again.inserted == []
    changed = [{**KEYS[0], "key": {"decision": "recommend_closure"}}, KEYS[1]]
    assert task_keys.store(Cursor(have), "ws", "I01", 3, "e@1", changed) == [
        "case I01-01: a different key is already stored for r3"
    ]


def test_the_rubric_is_read_from_a_v2_private_part_and_kycs_s7_as_before():
    rubric = {"criteria": [], "pass_mark": 1}
    assert task_keys.rubric_of({"schema": task_keys.PRIVATE_V2, "rubric": rubric}) is rubric
    s7 = {"criteria": [{"id": "a"}]}
    assert task_keys.rubric_of({"authored": {"sections": {"S7": s7}}}) is s7
    # A listed private section is no longer read (the interim stage-5 path is removed; v2 parts are the only source).
    assert (
        task_keys.rubric_of(
            {"authored": {"sections": [{"key": "r", "kind": "rubric", "content": s7}]}}
        )
        is s7
    )
    assert task_keys.rubric_of(None) is None and task_keys.rubric_of({}) is None


def test_kyc_keeps_studios_reference_scope_and_a_rubric_task_reads_its_own():
    manifest = {
        "environment": {"version_id": "kyc-judgment-openenv@4"},
        "tasks": [
            {"task_id": "K", "revision": 4, "scoring": {"source": "S7"}, "case_selector": {}},
            {
                "task_id": "I01",
                "revision": 3,
                "scoring": {"source": "rubric"},
                "case_selector": {"case_ids": ["I01-05"]},
            },
        ],
    }
    assert task_keys.reference_scope(
        manifest, {"task_id": "K", "task_revision": 4, "case_id": "kj-1"}
    ) == ("kyc-judgment-openenv@4")
    assert task_keys.reference_scope(
        manifest, {"task_id": "I01", "task_revision": 3, "case_id": "I01-05"}
    ) == ("kyc-judgment-openenv@4|task:I01@r3")
    c = Cursor({("kyc-judgment-openenv@4|task:I01@r3", "I01-05"): {"reference": {"decision": "x"}}})
    assert task_keys.reference_row(
        c, "ws", manifest, {"task_id": "I01", "task_revision": 3, "case_id": "I01-05"}
    ) == {"reference": {"decision": "x"}}
