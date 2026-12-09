"""Deterministic comparison of pattern instances and their member identifiers."""

import json
import sys


def resolve(root, path, source):
    if not isinstance(path, str) or not path.startswith(source + "."):
        raise ValueError(f"expected a path under {source}")
    for part in path.split("."):
        if not part or not isinstance(root, dict) or part not in root:
            raise ValueError(f"missing value under {source}")
        root = root[part]
    return root


def instances(value):
    if not isinstance(value, list):
        raise ValueError("expected an array of instances")
    result = {}
    for item in value:
        if not isinstance(item, dict) or set(item) != {"id", "members"}:
            raise ValueError("instance requires id and members")
        instance_id, members = item["id"], item["members"]
        if not isinstance(instance_id, str) or not instance_id or instance_id in result:
            raise ValueError("instance identifiers must be nonempty and unique")
        if not isinstance(members, list) or any(
            not isinstance(member, str) or not member for member in members
        ):
            raise ValueError("members must be an array of nonempty identifiers")
        result[instance_id] = set(members)
    return result


def grade(block, root):
    settings = block.get("settings") or {}
    result = {
        "block_id": block["id"],
        "verdict": "blocked",
        "expected": None,
        "actual": None,
        "points": None,
        "on_fail": None,
    }
    try:
        expected = instances(resolve(root, settings.get("from_key"), "case_reference"))
    except ValueError as exc:
        return {**result, "detail": str(exc)}
    result["expected"] = {"required_instances": len(expected)}
    try:
        reported = instances(resolve(root, settings.get("field"), "output"))
    except ValueError as exc:
        return {**result, "verdict": "fail", "detail": str(exc), "on_fail": block.get("on_fail")}
    common = expected.keys() & reported.keys()
    full = sum(expected[key] == reported[key] for key in common)
    passed = expected == reported
    return {
        **result,
        "verdict": "pass" if passed else "fail",
        "actual": {
            "matched_instances": full,
            "missing_instances": len(expected.keys() - reported.keys()),
            "extra_instances": len(reported.keys() - expected.keys()),
            "different_membership": len(common) - full,
            "matched_members": sum(len(expected[key] & reported[key]) for key in common),
            "required_members": sum(map(len, expected.values())),
        },
        "on_fail": None if passed else block.get("on_fail"),
        "detail": "Partial matches are diagnostic and never award points.",
    }


def main():
    try:
        job = json.load(sys.stdin)
        if job.get("schema") != "adi.verifier-job.v1" or not isinstance(job.get("blocks"), list):
            return 2
        root = {**(job.get("evidence") or {}), "case_reference": job.get("case_reference")}
        results = [grade(block, root) for block in job["blocks"]]
    except (AttributeError, KeyError, TypeError, ValueError):
        return 2
    json.dump(
        {
            "schema": "adi.verifier-result.v1",
            "plugin": {"id": "pattern-match", "version": "1.0.0"},
            "results": results,
        },
        sys.stdout,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
