"""Confirm historic evidence without promoting archive scores into v3 truth."""

import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from anvil.rlgym.v3.grade import grade_case

TEST_ROOT = Path(__file__).resolve().parents[1]
VERDICT = TEST_ROOT.parents[2] / "contracts/studio-v3/schemas/verdict.v1.schema.json"
ROWS = json.loads((TEST_ROOT / "fixtures/legacy/run-0279/episodes.json").read_bytes())


@pytest.mark.parametrize(
    ("episode", "expected_score"),
    tuple(zip(ROWS, [(100, True, False), (25, False, False), (0, False, True)], strict=True)),
    ids=[row["episode_id"] for row in ROWS],
)
def test_req_v4_req_v5_legacy_trace_metadata_excludes_unsupported_checks(episode, expected_score):
    score = episode["legacy_score"]
    assert (score["score"], score["passed"], score["refused"]) == expected_score
    assert episode["sealed"]["synthetic"] is False
    assert re.fullmatch(r"[0-9a-f]{64}", episode["sealed"]["sha256"])
    assert any(
        row["outcome"] == "sealed" and row["try"] == episode["sealed"]["try"]
        for row in episode["execution_attempts"]
    )
    unavailable = {
        "plans": "No plan.v1 was recorded by the legacy harness.",
        "calls": "Effects, touched fields and returned values are absent from the SQL projection.",
        "events": "The seal metadata has no case and reviewer event sequence.",
        "facts": "No result pointers or grounded fact citations occur in the SQL projection.",
    }
    missing_reasons = [reason for field, reason in unavailable.items() if field not in episode]
    assert len(missing_reasons) == len(unavailable)

    # Grade only the exclusion branch. These empty values encode unavailable input and are never persisted.
    def unexpected_plugin(*args):
        pytest.fail("Excluded legacy inputs reached an evaluator")

    result = grade_case(
        {"calls": [], "check_results": [], "final": {"decision": "unavailable", "routes": []}},
        {"expected": [], "decision": None, "routes": []},
        [],
        {"evaluator_configs": [], "path_configs": []},
        outputs={},
        plan={
            "valid": False,
            "adherence": {
                "coverage": 0,
                "unplanned_reads": 0,
                "unplanned_writes": 0,
                "order_ok": False,
                "replans_without_trigger": 0,
            },
        },
        context={},
        plugin_grade=unexpected_plugin,
        harness_fault=bool(missing_reasons),
    )
    Draft202012Validator(json.loads(VERDICT.read_bytes())).validate(result.verdict)
    assert result.verdict["case"]["status"] == "EXCLUDED"
    assert result.verdict["case"]["faithful"] is False
    assert result.verdict["checks"] == [] and result.receipts == {}
