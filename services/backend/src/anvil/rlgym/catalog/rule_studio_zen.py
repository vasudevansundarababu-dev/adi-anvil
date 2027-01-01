"""Evaluate decision models on the existing, pinned, offline ZEN image."""

import json
import subprocess

from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins import offline_session, runner
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.v3.dry_run import verifier_images

RUNNER = """
import json
import sys
import zen

job = json.load(sys.stdin)
engine = zen.ZenEngine()
try:
    decision = engine.create_decision(job["jdm"])
    decision.validate()
except Exception as error:
    json.dump({"error": str(error)[:500]}, sys.stdout)
    sys.exit(0)

results = []
for facts in job["inputs"]:
    try:
        evaluated = decision.evaluate(facts, {"trace": True})
        trace = []
        for node in sorted(evaluated["trace"].values(), key=lambda value: value["order"]):
            data = node.get("traceData") or {}
            index = data.get("index") if isinstance(data, dict) else None
            trace.append({"node": node["name"], "id": node["id"],
                          "row": index + 1 if isinstance(index, int) else None})
        result = {"result": evaluated["result"], "trace": trace}
        if job.get("trace_node") is not None:
            result["zen_trace"] = evaluated["trace"].get(job["trace_node"])
        results.append(result)
    except Exception as error:
        results.append({"error": str(error)[:500]})
json.dump({"results": results}, sys.stdout)
"""


def engine():
    return offline_session.resolve("gorules-zen", lambda: verifier_images({"gorules-zen"})["gorules-zen"])


def run(manifest, jdm, inputs, invoke=None, *, trace_node=None):
    require(manifest["image"].startswith("sha256:"), "CONTENT_BLOCKED", "Missing ZEN image pin")
    manifest = {**manifest, "entrypoint": ["python", "-c", RUNNER]}
    job = {"jdm": jcs(jdm), "inputs": inputs}
    if trace_node is not None:
        job["trace_node"] = trace_node
    try:
        payload = json.dumps(job).encode()
        if invoke is None:
            code, stdout, _ = offline_session.run(manifest, payload, 30)
        else:
            code, stdout, _ = invoke(runner.docker_args(manifest), payload, 30)
        response = json.loads(stdout) if code == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        response = None
    if not isinstance(response, dict):
        raise GymError("CONTENT_BLOCKED", "The offline ZEN container could not finish its checks.")
    if "error" not in response:
        results = response.get("results")
        require(
            isinstance(results, list) and len(results) == len(inputs),
            "CONTENT_BLOCKED",
            "The offline ZEN container returned an incomplete receipt.",
        )
    return response


def without_nulls(value):
    """D-84 (owner, 14 Dec): ZEN leaves an output that evaluates to null out of its result,
    so a missing field and a null field mean the same in rule checks. Drop both, and any
    object left empty by that."""
    if isinstance(value, dict):
        kept = {}
        for key, item in value.items():
            item = without_nulls(item)
            if item is not None and item != {}:
                kept[key] = item
        return kept
    if isinstance(value, list):
        return [without_nulls(item) for item in value]
    return value


def check_vectors(manifest, jdm, vectors, invoke=None):
    reply = run(manifest, jdm, [row["input"] for row in vectors], invoke=invoke)
    lines = [
        {
            **row,
            **result,
            "passed": "result" in result
            and jcs_sha256(without_nulls(result["result"])) == jcs_sha256(without_nulls(row["expected"])),
        }
        for row, result in zip(vectors, reply.get("results", []))
    ]
    return {
        "compile_error": reply.get("error"),
        "examples": lines,
        "passed": bool(lines) and all(line["passed"] for line in lines),
    }
