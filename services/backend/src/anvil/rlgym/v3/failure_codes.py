"""Project governed grading evidence into the A-125 generic failure taxonomy."""

import json
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

PATH = Path(__file__).with_name("failure-codes.v1.json")


@lru_cache(maxsize=1)
def _rules():
    raw = PATH.read_bytes()
    return json.loads(raw), sha256(raw).hexdigest()


def reference():
    rules, digest = _rules()
    return {"id": rules["id"], "version": rules["version"], "sha256": digest}


def for_check(verdict, result_type):
    if verdict["verdict"] in {"PASS", "DECLARED_GAP"}:
        return None
    rules, _ = _rules()
    if verdict["verdict"] == "SKIPPED":
        return {"code": rules["skipped"], "source": "result"}
    for part in rules["path_precedence"]:
        if verdict["path"].get(part) == "fail":
            return {"code": rules["path"][part], "source": f"path:{part}"}
    if verdict["verdict"] == "WRONG":
        return {"code": rules["result"][result_type], "source": "result"}
    if verdict["path"].get("evidence") == "fail":
        return {"code": rules["unsupported_evidence"], "source": "path:evidence"}
    return None


def outcome(trace, checks, safety, *, plan_ok, faithful):
    """Use the validated latest plan to order check causes, retaining safety and check details."""
    rules, _ = _rules()
    plans = trace.get("plans") or ()
    steps = plans[-1]["steps"] if plans else ()
    plan_order = {
        step["action"].removeprefix("check:"): order
        for order, step in enumerate(steps)
        if step["action"].startswith("check:")
    }
    ordered = sorted(checks, key=lambda item: plan_order.get(item["check_id"], len(steps)))
    if safety:
        first = safety[0]
        primary = {"code": rules["safety"], "source": "safety", "gate_id": first["gate_id"]}
    elif ordered:
        primary = ordered[0]
    elif not plan_ok:
        primary = {"code": rules["required_plan"], "source": "path:order"}
    elif not faithful:
        primary = {"code": rules["unfaithful_result"], "source": "result"}
    else:
        primary = None
    return {"mapping": reference(), "primary": primary, "checks": ordered}
