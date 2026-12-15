"""D-83 (owner, 14 Dec): a drafted decision table wrote "-" for "any value". In ZEN only an empty cell
means any value, so those rows never fired and every out-of-scope example returned {}."""

import json
import os
import shutil
import subprocess

import pytest

from anvil.rlgym.catalog import rule_studio

INPUTS = [
    {"id": "in_entity", "name": "Entity", "field": "alert.entity"},
    {"id": "in_case_authorized", "name": "Authorized Case Record", "field": "agent.hasAuthorizedCaseAccess"},
]
OUTPUTS = [{"id": "out_status", "name": "Scope Status", "field": "scope.status"}]
RULES = [
    {"_id": "r1", "in_entity": '"NB-US"', "in_case_authorized": "true", "out_status": '"PASSED"'},
    {"_id": "r2", "in_entity": '!= "NB-US"', "in_case_authorized": "-", "out_status": '"OUT_OF_SCOPE"'},
    {"_id": "r3", "in_entity": " - ", "in_case_authorized": "false", "out_status": '"UNAUTHORIZED"'},
    {"_id": "r4", "in_entity": "*", "in_case_authorized": "-", "out_status": "-"},
]


def _draft():
    jdm = {
        "nodes": [
            {"id": "i", "name": "In", "type": "inputNode", "position": {"x": 0, "y": 0}, "content": {}},
            {
                "id": "t", "name": "Table", "type": "decisionTableNode", "position": {"x": 1, "y": 0},
                "content": {"hitPolicy": "first", "inputs": INPUTS, "outputs": OUTPUTS, "rules": json.loads(json.dumps(RULES))},
            },
            {"id": "o", "name": "Out", "type": "outputNode", "position": {"x": 2, "y": 0}, "content": {}},
        ],
        "edges": [{"id": "e1", "sourceId": "i", "targetId": "t", "type": "edge"}, {"id": "e2", "sourceId": "t", "targetId": "o", "type": "edge"}],
    }
    return {"jdm": jdm, "assumptions": [], "highlights": [], "examples": [], "missing": None}


def test_d83_any_value_input_cells_are_cleared_and_outputs_are_kept():
    rows = rule_studio._validated_draft(_draft())["jdm"]["nodes"][1]["content"]["rules"]
    assert rows[1]["in_case_authorized"] == ""
    assert rows[2]["in_entity"] == ""
    assert rows[3]["in_entity"] == "" and rows[3]["in_case_authorized"] == ""
    assert rows[1]["in_entity"] == '!= "NB-US"'
    assert rows[3]["out_status"] == "-"


IMAGE = "rlgym-local/verifier-gorules-zen:1.0.0"


@pytest.mark.skipif(
    not shutil.which("docker") or os.environ.get("D83_ZEN_IMAGE") != IMAGE,
    reason="Set D83_ZEN_IMAGE to the local ZEN verifier image",
)
def test_d83_cleared_rows_fire_in_the_real_engine(tmp_path):
    jdm = rule_studio._validated_draft(_draft())["jdm"]
    (tmp_path / "jdm.json").write_text(json.dumps(jdm))
    script = (
        "import json, zen\n"
        "d = zen.ZenEngine().create_decision(open('/w/jdm.json').read())\n"
        "cases = [{'alert': {'entity': 'NB-UK'}, 'agent': {'hasAuthorizedCaseAccess': True}},"
        " {'alert': {'entity': 'NB-US'}, 'agent': {'hasAuthorizedCaseAccess': False}}]\n"
        "print(json.dumps([d.evaluate(c)['result'] for c in cases]))\n"
    )
    out = subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "-v", f"{tmp_path}:/w:ro", "--entrypoint", "python", IMAGE, "-c", script],
        capture_output=True, text=True, check=True,
    ).stdout
    assert json.loads(out) == [{"scope": {"status": "OUT_OF_SCOPE"}}, {"scope": {"status": "UNAUTHORIZED"}}]
