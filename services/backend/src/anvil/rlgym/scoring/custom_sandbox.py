"""Runs custom evaluator code only in the no-network grading container (EVALS-DESIGN section 5).

The image is pinned by its local id. It runs with the generic plug-in runner's flags: no network, read-only root,
non-root user, no capabilities, CPU, memory and process limits. The harness inside makes the inputs read-only.
"""

import json
import subprocess

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins import runner

IMAGE = "rlgym-local/custom-python:1"
NOTEBOOK_IMAGE = "rlgym-local/custom-python-notebook:1"
JOB = "adi.custom-eval-job.v1"
RESULT = "adi.custom-eval-result.v1"
TIMEOUT_SECONDS = 60


def image_id(name=IMAGE, inspect=subprocess.run):
    try:
        found = inspect(
            ["docker", "image", "inspect", "--format", "{{.Id}}", name],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return found if found.startswith("sha256:") else None


def manifest(image):
    return {
        "id": "custom-python",
        "version": "1",
        "image": image,
        "entrypoint": ["python", "-I", "/app/harness.py"],
        "timeout_seconds": TIMEOUT_SECONDS,
    }


def _docker(args, payload, timeout):
    process = subprocess.run(
        ["docker", *args], input=payload, capture_output=True, timeout=timeout + 10, check=False
    )
    return process.returncode, process.stdout, process.stderr


def run(code, calls, *, invoke=None, image=None):
    """→ adi.custom-eval-result.v1 with the pinned image id. Refuses when the grading image is missing."""
    image = image or image_id()
    if not image:
        raise GymError(
            "CONFLICT",
            f"The grading image {IMAGE} is not built on this machine, so custom code cannot run.",
        )
    args = runner.docker_args(manifest(image))
    payload = json.dumps({"schema": JOB, "code": code, "calls": calls}).encode()
    try:
        status, stdout, stderr = (invoke or _docker)(args, payload, TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return {
            "schema": RESULT,
            "network": None,
            "results": [],
            "load_error": "The run timed out.",
        }
    if status != 0:
        message = stderr.decode(errors="replace")[-300:].strip() or f"exit {status}"
        return {"schema": RESULT, "network": None, "results": [], "load_error": message}
    try:
        out = json.loads(stdout)
    except ValueError:
        out = None
    if not isinstance(out, dict) or out.get("schema") != RESULT:
        return {"schema": RESULT, "network": None, "results": [], "load_error": "No valid result."}
    return {**out, "image": image, "flags": [arg for arg in args if arg.startswith("--")]}
