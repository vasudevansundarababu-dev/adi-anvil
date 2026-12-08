import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from anvil.rlgym.plugins import contract, runner
from anvil.rlgym.scoring import kinds

PLUGIN = Path(__file__).resolve().parents[4] / "services/plugins/pattern-match"


def manifest():
    return contract.check_manifest(
        {**json.loads((PLUGIN / "manifest.json").read_text()), "image": "sha256:" + "0" * 64}
    )


def invoke(args, payload, timeout):
    assert args[args.index("--network") + 1] == "none" and "--read-only" in args
    proc = subprocess.run(
        [sys.executable, "-I", str(PLUGIN / "verifier.py")],
        input=payload,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


@pytest.mark.parametrize("control", manifest()["known_cases"], ids=lambda item: item["name"])
def test_req_v1_pattern_known_cases(control):
    line = runner.run(manifest(), control["job"], invoke=invoke)["results"][0]
    assert line["verdict"] == control["expect"] and line["points"] is None


def test_req_v1_pattern_exact_sets_and_partial_diagnostics():
    job = copy.deepcopy(manifest()["known_cases"][0]["job"])
    expected = job["case_reference"]["patterns"]
    expected.append({"id": "different", "members": ["third"]})
    actual = job["evidence"]["output"]["patterns"]
    actual[0]["members"].reverse()
    actual.append({"id": "different", "members": ["third"]})
    actual.reverse()
    assert runner.run(manifest(), job, invoke=invoke)["results"][0]["verdict"] == "pass"
    actual[0] = {"id": "extra", "members": ["fourth"]}
    line = runner.run(manifest(), job, invoke=invoke)["results"][0]
    assert line["verdict"] == "fail" and line["points"] is None
    assert line["actual"] == {
        "matched_instances": 1,
        "missing_instances": 1,
        "extra_instances": 1,
        "different_membership": 0,
        "matched_members": 2,
        "required_members": 3,
    }
    assert "first" not in json.dumps(line) and "third" not in json.dumps(line)


def test_req_g3_pattern_verifier_uses_only_declared_inputs():
    bundle = manifest()
    assert bundle["calls_model"] is False and bundle["reads"] == ["output", "case_reference"]
    grader = {
        "kind": "pattern_match",
        "config": bundle["known_cases"][0]["job"]["blocks"][0]["settings"],
    }
    assert kinds.problems(grader) == []
    assert kinds.plugin_block("pattern", grader)["plugin"] == {"id": "pattern-match"}
    assert kinds.problems({**grader, "config": {"field": "case_reference.patterns"}})
