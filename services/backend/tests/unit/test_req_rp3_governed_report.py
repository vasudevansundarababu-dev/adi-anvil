from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import governed


def test_req_rp3_req_rp4_req_v6_sealed_result_path_plan_and_sme_decision_remain_separate():
    import json

    fixture = (
        Path(__file__).parents[4]
        / "contracts/studio-v3/fixtures/v3/aml-uc1/verdict.pass.expected.json"
    )
    verdict = json.loads(fixture.read_bytes())
    rows = [
        {"episode_id": "second", "document": verdict, "record_sha256": jcs_sha256(verdict)},
        {"episode_id": "first", "document": verdict, "record_sha256": "0" * 64},
    ]
    database = Mock()
    database.execute.return_value.fetchall.return_value = rows
    data = SimpleNamespace(
        c=database,
        ws="workspace",
        run={"id": "run"},
        manifest={"data_plan": {"case_ids": ["a", "b"]}},
        episodes=[
            {"id": "second", "kind": "case", "case_id": "b", "system_id": "fixture", "attempt": 1},
            {"id": "first", "kind": "case", "case_id": "a", "system_id": "fixture", "attempt": 1},
        ],
        sme_items={},
        bundle=lambda episode: None,
    )
    before = governed.project(data)
    data.sme_items["second"] = {
        "decision": "grader_wrong",
        "rationale": "Sample review",
        "criterion_id": None,
        "decided_at": None,
    }
    after = governed.project(data)
    assert [row["episode_id"] for row in after["rows"]] == ["first", "second"]
    assert before["verdict_counts"] == after["verdict_counts"]
    assert before["plan_matrix"] == after["plan_matrix"]
    assert after["rows"][0]["checks"]["status"] == "unavailable"
    assert before["rows"][1]["checks"] == after["rows"][1]["checks"] == verdict["checks"]
    assert after["rows"][1]["sme_judgment"]["decision"] == "grader_wrong"
    assert database.execute.call_count == 2  # Both projections only read the sealed report rows.


def test_req_rp6_compare_identifies_mismatched_and_missing_version_pins():
    first = {
        "effective_binding": {
            "template": {"key": "t", "version": 2},
            "project": {"values_revision": 3, "values_sha256": "a" * 64},
            "held_out_set_sha256": "b" * 64,
        },
    }
    second = {
        "effective_binding": {
            "template": {"key": "t", "version": 4},
            "project": {"values_revision": 3},
            "held_out_set_sha256": "c" * 64,
        },
    }
    expected = [(("t", 2), ("t", 4)), ((3, "a" * 64), (3, None)), (("b" * 64,), ("c" * 64,))]
    assert [tuple(pins) for _, _, pins in governed.comparable_pins(first, second)] == expected
    assert not governed.comparable_pins({}, {})
