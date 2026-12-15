"""M3 custom code: lint, contract check, the grading container and the notebook (no database)."""

import io
import json
import shutil
import subprocess

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.scoring import custom_code, custom_drafting, custom_sandbox

CARD = {
    "name": "Threshold flag",
    "checks": "Whether the agent's flag matches the reference flag for the case.",
    "passes_when": "The agent's flag equals the reference flag.",
    "fails_when": "The flag differs, or the agent gave no flag.",
    "inputs": [
        {"key": "expected", "source": "case_reference", "meaning": '{"flag": true|false}'},
        {"key": "actual", "source": "agent_output", "meaning": '{"flag": true|false}'},
    ],
    "output": "Step pass or fail, with the reason.",
}
GOOD = """def evaluate(inputs):
    expected = inputs["expected"]["flag"]
    answer = inputs.get("actual")
    flag = answer.get("flag") if answer else None
    if not isinstance(flag, bool):
        return {"passed": False, "expected": expected, "actual": flag, "reason": "No flag.", "parts": {}}
    ok = flag is expected
    return {"passed": ok, "expected": expected, "actual": flag, "reason": "Matches." if ok else "Differs.",
            "parts": {}}
"""
EXAMPLES = [
    {
        "name": "Both true",
        "inputs": {"expected": {"flag": True}, "actual": {"flag": True}},
        "expected_pass": True,
        "why": "Same flag.",
    },
    {
        "name": "Both false",
        "inputs": {"expected": {"flag": False}, "actual": {"flag": False}},
        "expected_pass": True,
        "why": "Same flag.",
    },
    {
        "name": "Differs",
        "inputs": {"expected": {"flag": True}, "actual": {"flag": False}},
        "expected_pass": False,
        "why": "Different flag.",
    },
]
FAULTS = [
    {
        "name": "No answer",
        "inputs": {"expected": {"flag": True}, "actual": {}},
        "expected_pass": False,
        "why": "Missing flag.",
    },
    {
        "name": "Flag as text",
        "inputs": {"expected": {"flag": True}, "actual": {"flag": "true"}},
        "expected_pass": False,
        "why": "Wrong type.",
    },
]


def local_harness(code, calls):
    """Test stand-in for the container: the same harness, in a child process. Never used by the product."""
    from anvil.config import ROOT

    harness = ROOT / "services/plugins/custom-python/harness.py"
    job = json.dumps({"schema": custom_sandbox.JOB, "code": code, "calls": calls}).encode()
    out = subprocess.run(
        ["python3", "-I", str(harness)], input=job, capture_output=True, check=True, timeout=60
    )
    result = json.loads(out.stdout)
    # A host process has a network; the product refuses anything but the container's "blocked".
    return {**result, "network": "blocked", "image": "local-test"}


def test_req_m3_lint_refuses_io_dynamic_code_and_other_imports():
    bad = (
        "import os\nimport socket\nfrom urllib import request\n"
        "def evaluate(inputs):\n    open('x')\n    eval('1')\n    return inputs.__class__\n"
    )
    problems = " ".join(custom_code.lint(bad))
    for word in ("import os", "import socket", "import urllib", "open", "eval", "__class__"):
        assert word in problems
    assert custom_code.lint(GOOD) == []
    assert "exactly one argument" in " ".join(custom_code.lint("def evaluate(a, b):\n    pass\n"))
    assert "one top-level evaluate" in " ".join(custom_code.lint("def other(inputs):\n    pass\n"))
    assert "top level" in " ".join(custom_code.lint("print(1)\ndef evaluate(inputs):\n    pass\n"))


def test_req_m3_contract_reads_only_card_inputs():
    assert custom_code.inputs_read(GOOD) == {"expected", "actual"}
    sneaky = GOOD.replace('inputs.get("actual")', 'inputs.get("answer_key")')
    receipt = custom_code.check(CARD, sneaky, EXAMPLES, FAULTS, local_harness)
    assert receipt["contract"]["inputs_not_on_card"] == ["answer_key"]
    assert not receipt["contract"]["passed"] and not receipt["passed"]


def test_req_m3_check_passes_examples_and_catches_faults():
    receipt = custom_code.check(CARD, GOOD, EXAMPLES, FAULTS, local_harness)
    assert receipt["passed"], receipt
    assert receipt["contract"]["network"] == "blocked"
    assert [e["ok"] for e in receipt["examples"]] == [True, True, True]
    assert [f["ok"] for f in receipt["faults"]] == [True, True]


def test_req_m3_a_boundary_slip_fails_an_example_and_a_crash_is_not_a_catch():
    slipped = GOOD.replace("ok = flag is expected", "ok = flag is True")
    receipt = custom_code.check(CARD, slipped, EXAMPLES, FAULTS, local_harness)
    assert not receipt["examples_pass"] and not receipt["passed"]
    crashing = GOOD.replace('answer.get("flag") if answer else None', 'answer["flag"]')
    receipt = custom_code.check(CARD, crashing, EXAMPLES, FAULTS, local_harness)
    assert not receipt["faults_caught"]
    assert "KeyError" in receipt["faults"][0]["error"]


def test_req_m3_result_shape_is_m1s_one_shape():
    receipt = custom_code.check(
        CARD,
        GOOD.replace('"parts": {}', '"parts": {"wording": 1}'),
        EXAMPLES,
        FAULTS,
        local_harness,
    )
    assert receipt["contract"]["shape_problems"] and not receipt["contract"]["passed"]
    assert (
        custom_code.result_problems(
            {"passed": True, "expected": 1, "actual": 1, "reason": "ok", "parts": {"evidence": 1}}
        )
        == []
    )


def test_req_m3_inputs_are_read_only_in_the_harness():
    code = 'def evaluate(inputs):\n    inputs["expected"]["flag"] = False\n    return {}\n'
    out = local_harness(code, [{"id": "1", "inputs": EXAMPLES[0]["inputs"]}])
    assert not out["results"][0]["ok"] and "TypeError" in out["results"][0]["error"]


def test_req_m3_read_only_inputs_still_pass_plain_dict_checks():
    code = (
        "def evaluate(inputs):\n"
        "    ok = isinstance(inputs, dict) and isinstance(inputs['expected'], dict)\n"
        "    return {'passed': ok, 'expected': None, 'actual': None, 'reason': 'dict check', 'parts': {}}\n"
    )
    out = local_harness(code, [{"id": "1", "inputs": EXAMPLES[0]["inputs"]}])
    assert out["results"][0]["ok"] and out["results"][0]["result"]["passed"] is True


def test_req_m3_a_network_that_is_open_fails_the_contract():
    def open_network(code, calls):
        return {**local_harness(code, calls), "network": "open"}

    receipt = custom_code.check(CARD, GOOD, EXAMPLES, FAULTS, open_network)
    assert not receipt["contract"]["passed"] and not receipt["passed"]


def test_req_m3_runner_uses_the_no_network_read_only_flags(monkeypatch):
    seen = {}

    def invoke(args, payload, timeout):
        seen["args"] = args
        seen["job"] = json.loads(payload)
        body = {"schema": custom_sandbox.RESULT, "network": "blocked", "python": "3", "results": []}
        return 0, json.dumps(body).encode(), b""

    out = custom_sandbox.run(GOOD, [], invoke=invoke, image="sha256:" + "0" * 64)
    args = seen["args"]
    assert args[args.index("--network") + 1] == "none"
    for flag in ("--read-only", "--cap-drop", "--pids-limit", "--pull=never"):
        assert flag in args
    assert seen["job"]["schema"] == custom_sandbox.JOB and out["image"].startswith("sha256:")
    monkeypatch.setattr(custom_sandbox, "image_id", lambda *_: None)
    with pytest.raises(GymError, match="grading image"):
        custom_sandbox.run(GOOD, [], invoke=invoke)


@pytest.mark.skipif(
    not shutil.which("docker") or not custom_sandbox.image_id(), reason="grading image not built"
)
def test_req_m3_grading_container_blocks_the_network_for_real():
    receipt = custom_code.check(CARD, GOOD, EXAMPLES, FAULTS, custom_sandbox.run)
    assert receipt["contract"]["network"] == "blocked"
    assert receipt["passed"], receipt
    assert receipt["runtime"]["image"].startswith("sha256:")


def test_req_m3_notebook_has_the_six_cells_and_downloads_as_ipynb():
    version = {
        "version": 2,
        "card": CARD,
        "code": GOOD,
        "examples": EXAMPLES,
        "faults": FAULTS,
        "sha256": "a" * 64,
    }
    document = custom_code.notebook({"id": "e1"}, version)
    assert document["nbformat"] == 4
    assert [c["cell_type"] for c in document["cells"]] == ["markdown"] + ["code"] * 5
    tags = [c["metadata"].get("tags", [None])[0] for c in document["cells"][1:]]
    assert tags == ["code", "check", "examples", "faults", "try"]
    assert "never change this version" in document["cells"][0]["source"]
    json.dumps(document)


def test_req_m3_examples_writer_never_sees_the_code_and_prompts_stay_generic():
    system, user = custom_drafting.examples_prompt(CARD)
    assert "def evaluate" not in user and GOOD not in user
    need = {
        "step": "Step A",
        "field": "result_kind",
        "result_kind": "pattern",
        "parts": [],
        "reads": [],
    }
    for system, _user in (
        custom_drafting.card_prompt(need),
        custom_drafting.code_prompt(CARD),
        custom_drafting.explain_prompt(CARD, GOOD),
        custom_drafting.examples_prompt(CARD),
    ):
        assert "bank" in system.lower() or "card" in system.lower()


def test_req_m3_vertex_route_reads_json_and_never_takes_a_key():
    sent = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def opener(request, timeout):
        sent["url"], sent["headers"] = request.full_url, dict(request.header_items())
        body = {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"text": "thinking", "thought": True},
                            {"text": '```json\n{"code": "x"}\n```'},
                        ]
                    },
                }
            ]
        }
        return Response(json.dumps(body).encode())

    model = custom_drafting.VertexGemini(
        "gemini-x", "proj", "global", token=lambda: "t", opener=opener
    )
    assert model.complete("s", "u") == {"code": "x"}
    assert sent["url"].startswith(
        "https://aiplatform.googleapis.com/v1/projects/proj/locations/global/"
    )
    assert sent["headers"]["Authorization"] == "Bearer t"


def test_req_m3_no_vertex_project_means_no_drafting(monkeypatch):
    monkeypatch.delenv("RLGYM_VERTEX_PROJECT_ID", raising=False)
    monkeypatch.delenv("VERTEX_PROJECT_ID", raising=False)
    with pytest.raises(GymError, match="Vertex project"):
        custom_drafting.drafters()
