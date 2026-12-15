"""D-84 (owner, 14 Dec): ZEN leaves null outputs out of its result, so rule examples whose expected
answer listed those fields as null failed even though the decision matched."""

import json
import os
import shutil
import subprocess

import pytest

from anvil.rlgym.catalog import rule_studio_zen
from anvil.rlgym.catalog.rule_studio_zen import without_nulls


def test_d84_missing_and_null_are_the_same():
    assert without_nulls({"action": None, "routing": None, "triggerStatus": "verified"}) == {"triggerStatus": "verified"}
    assert without_nulls({"scope": {"route": None}}) == {}
    assert without_nulls({"a": [1, None], "b": {"c": 0, "d": False, "e": ""}}) == {"a": [1, None], "b": {"c": 0, "d": False, "e": ""}}


def test_d84_check_vectors_passes_null_expected_and_still_fails_a_wrong_value(monkeypatch):
    replies = {"results": [{"result": {"triggerStatus": "verified"}}, {"result": {"triggerStatus": "verified"}}]}
    monkeypatch.setattr(rule_studio_zen, "run", lambda *args, **kwargs: replies)
    vectors = [
        {"name": "null fields", "input": {}, "expected": {"action": None, "routing": None, "triggerStatus": "verified"}},
        {"name": "wrong value", "input": {}, "expected": {"action": "escalate", "triggerStatus": "verified"}},
    ]
    out = rule_studio_zen.check_vectors({}, {}, vectors)
    assert [line["passed"] for line in out["examples"]] == [True, False]
    assert out["passed"] is False


IMAGE = "rlgym-local/verifier-gorules-zen:1.0.0"


@pytest.mark.skipif(
    not shutil.which("docker") or os.environ.get("D83_ZEN_IMAGE") != IMAGE,
    reason="Set D83_ZEN_IMAGE to the local ZEN verifier image",
)
def test_d84_real_engine_null_output_matches_null_expected(tmp_path):
    jdm = {
        "nodes": [
            {"id": "i", "name": "In", "type": "inputNode", "position": {"x": 0, "y": 0}, "content": {}},
            {"id": "t", "name": "T", "type": "decisionTableNode", "position": {"x": 1, "y": 0}, "content": {
                "hitPolicy": "first",
                "inputs": [{"id": "a", "name": "A", "field": "x"}],
                "outputs": [{"id": "o1", "name": "Action", "field": "action"}, {"id": "o2", "name": "Status", "field": "triggerStatus"}],
                "rules": [{"_id": "r", "a": "", "o1": "null", "o2": '"verified"'}],
            }},
            {"id": "o", "name": "Out", "type": "outputNode", "position": {"x": 2, "y": 0}, "content": {}},
        ],
        "edges": [{"id": "e1", "sourceId": "i", "targetId": "t", "type": "edge"}, {"id": "e2", "sourceId": "t", "targetId": "o", "type": "edge"}],
    }
    (tmp_path / "jdm.json").write_text(json.dumps(jdm))
    script = "import json, zen\nprint(json.dumps(zen.ZenEngine().create_decision(open('/w/jdm.json').read()).evaluate({'x': 1})['result']))\n"
    result = json.loads(subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "-v", f"{tmp_path}:/w:ro", "--entrypoint", "python", IMAGE, "-c", script],
        capture_output=True, text=True, check=True,
    ).stdout)
    assert "action" not in result
    assert without_nulls(result) == without_nulls({"action": None, "triggerStatus": "verified"})
