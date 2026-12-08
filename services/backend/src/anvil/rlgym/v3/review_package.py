"""Build fixture review packages from the gold plan's actual actor-safe observations."""

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.v3.environment_actions import _MISSING, _POINTER, _result_value


def _membership(records):
    require(
        isinstance(records, list) and records,
        "CONTENT_BLOCKED",
        "The observed movement is not a record list",
    )
    groups, seen = {}, set()
    for row in records:
        require(
            isinstance(row, dict)
            and isinstance(row.get("movement_id"), str)
            and bool(row["movement_id"])
            and isinstance(row.get("id"), str)
            and bool(row["id"])
            and row["id"] not in seen
            and row.get("direction") in {"in", "out"},
            "CONTENT_BLOCKED",
            "Fixture movement reads need unique stable IDs and recognized directions",
        )
        seen.add(row["id"])
        groups.setdefault(row["movement_id"], {})[row["id"]] = row["direction"]
    return [
        {"id": key, "members": sorted(members)}
        for key, members in sorted(groups.items())
        if set(members.values()) == {"in", "out"}
    ]


def submission_refs(attachments):
    """Keep unique historical refs; scope a raw ID whenever it crosses collections."""
    counts = {}
    for _, record_id in attachments:
        counts[record_id] = counts.get(record_id, 0) + 1
    return [
        record_id if counts[record_id] == 1 else {"collection": collection, "record_id": record_id}
        for collection, record_id in sorted(attachments, key=lambda pair: (pair[1], pair[0]))
    ]


def _observed_value(selector, output, observations):
    declared = set(selector) - {"read_action", "transform"}
    if declared == {"result_path"} and observations is None:
        pointer = selector["result_path"]
        return _result_value(output, pointer) if isinstance(pointer, str) else _MISSING
    if (
        declared != {"result_field"}
        or observations is None
        or not isinstance(selector["result_field"], str)
    ):
        return _MISSING
    issued = observations.get(selector["result_field"], {})
    pointer = issued.get("locator")
    if not isinstance(pointer, str) or not _POINTER.fullmatch(pointer):
        return _MISSING
    actual = _result_value(output, pointer)
    if actual is _MISSING or "value" not in issued or jcs(actual) != jcs(issued["value"]):
        return _MISSING
    return actual


def build(metadata, readings, case_id, recommendation, *, observed_facts=None):
    """Use only declared sources already observed by this gold plan, with no grader inputs."""
    attached = {}
    for step, source in metadata["reads"].items():
        require(step in readings, "CONTENT_BLOCKED", "The approved review read was not observed")
        output = readings[step]
        rows = _result_value(output, source["records_path"])
        require(
            isinstance(rows, list) and rows and source.get("source_locator"),
            "CONTENT_BLOCKED",
            "The review read contains no complete identifiable evidence rows",
        )
        for row in rows:
            record_id = row.get(source["record_id_field"]) if isinstance(row, dict) else None
            require(
                isinstance(record_id, str) and record_id,
                "CONTENT_BLOCKED",
                "The observed review record has no stable ID",
            )
            ref = {
                "case_id": case_id,
                "collection": source["collection"],
                "evidence_id": record_id,
                "record_sha256": jcs_sha256(row),
            }
            key = (ref["collection"], record_id)
            require(
                attached.get(key, ref) == ref,
                "CONTENT_BLOCKED",
                "A review package observed conflicting records under one stable ID",
            )
            attached[key] = ref
    rationale = metadata["rationale"]
    rule_ids = (
        rationale["rule_ids_by_route"].get(recommendation)
        if "rule_ids_by_route" in rationale
        else rationale.get("rule_ids")
    )
    require(
        isinstance(rule_ids, list) and rule_ids and rationale["clauses"],
        "CONTENT_BLOCKED",
        "The observed decision route has no authored review rules and clauses",
    )
    facts = {}
    for check_id, source in rationale["facts"].items():
        action = source["read_action"]
        value = _observed_value(source, readings.get(action), (observed_facts or {}).get(action))
        require(
            value is not _MISSING and source.get("transform") in (None, "linked_membership"),
            "CONTENT_BLOCKED",
            "The review rationale has no verified actor observation for a required fact",
            check_id=check_id,
        )
        facts[check_id] = _membership(value) if source.get("transform") else value
    require(attached and facts, "CONTENT_BLOCKED", "The fixture review has no grounded package")
    return {
        "attachments": attached,
        "rationale": jcs(
            {
                "clauses": sorted(set(rationale["clauses"])),
                "rule_ids": sorted(set(rule_ids)),
                "facts": facts,
            }
        ),
        "evidence_refs": submission_refs(attached),
        "source_locators": sorted({read["source_locator"] for read in metadata["reads"].values()}),
    }
