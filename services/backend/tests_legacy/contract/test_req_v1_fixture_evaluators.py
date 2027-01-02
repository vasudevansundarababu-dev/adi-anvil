import json
import subprocess
import sys
from pathlib import Path

import pytest

from anvil.rlgym.plugins.contract import check_manifest
from anvil.rlgym.v3.fixture_evaluators import plugin_adapter
from anvil.rlgym.v3.grade import grade_case


def test_req_v1_fixture_pattern_adapter_uses_private_case_evidence_and_native_runner():
    plugin = Path(__file__).resolve().parents[4] / "services/plugins/pattern-match"
    manifest = check_manifest(
        {**json.loads((plugin / "manifest.json").read_bytes()), "image": "sha256:" + "0" * 64}
    )

    def invoke(args, payload, timeout):
        assert args[args.index("--network") + 1] == "none"
        result = subprocess.run(
            [sys.executable, "-I", str(plugin / "verifier.py")],
            input=payload,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        return result.returncode, result.stdout, result.stderr

    evaluate = plugin_adapter(
        {}, {"compile_inputs": {}}, {"pattern-match": manifest}, invoke=invoke
    )
    binding = {
        "check_id": "pattern",
        "kind": "pattern_match",
        "config": {"field": "checks.pattern.value", "from_key": "expected.pattern.value"},
    }
    rows = [{"id": "instance", "members": ["first", "second"]}]
    evidence = {"final": {"checks": {"pattern": {"value": rows}}}}
    assert (
        evaluate(binding, evidence, {"expected": {"pattern": {"value": rows}}})["verdict"] == "pass"
    )
    missing = [{"id": "instance", "members": ["first"]}]
    assert (
        evaluate(binding, evidence, {"expected": {"pattern": {"value": missing}}})["verdict"]
        == "fail"
    )
    legacy = {"expected": {"pattern": {"value": "scalar-only"}}}
    assert evaluate(binding, evidence, legacy)["verdict"] == "blocked"


def test_req_v2_deferred_truth_has_no_verdict_or_score_receipt():
    trace = {
        "check_results": [],
        "calls": [],
        "final": {"decision": "request", "routes": ["request"]},
    }
    truth = {
        "expected": [
            {
                "check_id": "deferred",
                "value": None,
                "applies": False,
                "status": "deferred",
                "reason": "gap_deferred",
            }
        ],
        "decision": "request",
        "routes": ["request"],
    }
    result = grade_case(
        trace,
        truth,
        [{"id": "deferred"}],
        {"evaluator_configs": [], "path_configs": []},
        outputs={},
        plan={"valid": True},
        context={},
        plugin_grade=None,
        honest_gaps=("deferred",),
    )
    assert result.verdict["case"]["case_pass"] is True
    assert result.verdict["checks"] == []
    assert result.receipts == {}


@pytest.mark.parametrize("reason", ["source_gap", "missing_fact:restriction.priority"])
def test_req_v2_a64_a66_source_deferral_excludes_case_without_awarding_a_pass(reason):
    trace = {
        "check_results": [],
        "calls": [],
        "final": {"decision": "request", "routes": ["request"]},
    }
    truth = {
        "expected": [
            {
                "check_id": "source",
                "value": None,
                "applies": False,
                "status": "deferred",
                "reason": reason,
            }
        ],
        "decision": "request",
        "routes": ["request"],
    }
    result = grade_case(
        trace,
        truth,
        [{"id": "source"}],
        {"evaluator_configs": [], "path_configs": []},
        outputs={},
        plan={"valid": True},
        context={},
        plugin_grade=None,
    )
    assert result.verdict["case"]["status"] == "EXCLUDED"
    assert result.verdict["case"]["case_pass"] is False
    assert result.verdict["checks"] == []
    assert result.receipts == {}
