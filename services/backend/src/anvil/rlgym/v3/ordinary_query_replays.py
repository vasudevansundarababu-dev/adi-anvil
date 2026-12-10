"""Verify private Studio query receipts against the environment's exact dataset snapshot."""

import sqlite3

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.query_result_equivalence import verified_reference

_NATIVE_ARRAY = "native_record_array"
_RECEIPT_KEYS = {
    "environment_version_id",
    "dataset_snapshot_sha256",
    "query",
    "key_columns",
    "output_path",
    "truth_path",
    "relation",
    "receipt_sha256",
}
_NATIVE_ARRAY_KEYS = (_RECEIPT_KEYS - {"query"}) | {"kind", "selector"}


def prepare(inputs, environment, envelope, case_truth, load_snapshot):
    """Return replay inputs and per-check unavailable evidence for the selected case."""
    declarations = inputs.get("query_replays") or {}
    expected = {
        row["check_id"]: row
        for row in case_truth["expected"]
        if row["applies"] and row.get("status") not in {"deferred", "not_applicable"}
    }
    replays, invalid = {}, []
    snapshots = {}
    for binding in envelope["evaluator_configs"]:
        cid, config = binding["check_id"], binding["config"]
        if binding["kind"] != "query_result_equivalence" or cid not in expected:
            continue
        receipt = declarations.get(cid)
        if not isinstance(receipt, dict) or load_snapshot is None:
            invalid.append({"check_id": cid, "reason": "missing_replay_receipt"})
            continue
        native_array = receipt.get("kind") == _NATIVE_ARRAY
        valid_keys = _NATIVE_ARRAY_KEYS if native_array else _RECEIPT_KEYS
        if set(receipt) != valid_keys or receipt["receipt_sha256"] != jcs_sha256(
            {name: value for name, value in receipt.items() if name != "receipt_sha256"}
        ):
            invalid.append({"check_id": cid, "reason": "receipt_digest_mismatch"})
            continue
        digest = receipt["dataset_snapshot_sha256"]
        if (
            digest != environment.get("dataset_sha256")
            or receipt["environment_version_id"] != environment.get("environment_version_id")
            or receipt["key_columns"] != config["key_columns"]
            or receipt["output_path"] != config["field"]
            or receipt["truth_path"] != config["from_key"]
        ):
            invalid.append({"check_id": cid, "reason": "replay_scope_mismatch"})
            continue
        if digest not in snapshots:
            try:
                snapshots[digest] = load_snapshot(digest)
            except GymError:
                snapshots[digest] = None
        snapshot = snapshots[digest]
        if not isinstance(snapshot, dict) or jcs_sha256(snapshot) != digest:
            invalid.append({"check_id": cid, "reason": "snapshot_digest_mismatch"})
            continue
        try:
            if native_array:
                replay = _native_array_replay(snapshot, receipt, inputs, environment, case_truth)
            else:
                replay = _relation(snapshot, receipt)
            verified_reference(config, replay, expected[cid]["value"])
        except (KeyError, TypeError, ValueError, sqlite3.Error):
            invalid.append({"check_id": cid, "reason": "replay_reference_unverified"})
            continue
        replays[config["from_key"]] = replay
    return replays, tuple(invalid)


def _native_array_replay(snapshot, receipt, inputs, environment, truth):
    selector = receipt["selector"]
    if not isinstance(selector, dict) or set(selector) != {
        "operation_id",
        "primary_key",
        "record_id",
        "column",
        "field",
    }:
        raise ValueError("Unexpected native record selector")
    if any(not isinstance(value, str) or not value for value in selector.values()):
        raise ValueError("Native record selector needs exact identifiers")
    field, key, column = selector["field"], selector["primary_key"], selector["column"]
    collection = receipt["relation"]["collection"]
    case_id = truth["case_id"]
    action = environment["by_type"][inputs["row_type"]][f"read:{field}"]
    arguments = action.get("arguments") or (action.get("arguments_by_case") or {}).get(case_id)
    if (
        selector["record_id"] != case_id
        or field != f"{collection}.{column}"
        or receipt["relation"] != {"collection": collection, "columns": [key, column]}
        or action["operation_id"] != selector["operation_id"]
        or action["effect_class"] != "READ"
        or arguments != {"id": case_id}
        or (action.get("result_fields") or {}).get(field)
        != {
            "collection": collection,
            "column": column,
            "primary_key": key,
            "value_type": "json",
        }
    ):
        raise ValueError("Native record array differs from its exact qualified read")
    projected = _project(snapshot, receipt["relation"])
    return {
        "kind": _NATIVE_ARRAY,
        "selector": selector,
        "snapshot": projected,
        "snapshot_sha256": jcs_sha256(projected),
    }


def _project(snapshot, relation):
    if set(relation) != {"collection", "columns"}:
        raise ValueError("Unexpected replay relation")
    table, columns = relation["collection"], relation["columns"]
    if (
        not isinstance(columns, list)
        or not columns
        or any(not isinstance(column, str) or not column for column in columns)
        or len(set(columns)) != len(columns)
    ):
        raise ValueError("Invalid replay relation columns")
    rows = snapshot["collections"][table]
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or set(columns) - row.keys() for row in rows
    ):
        raise ValueError("Snapshot lacks a declared replay projection")
    return {
        "table": table,
        "columns": columns,
        "rows": [{field: row[field] for field in columns} for row in rows],
    }


def _relation(snapshot, receipt):
    projected = _project(snapshot, receipt["relation"])
    return {
        "snapshot": projected,
        "snapshot_sha256": jcs_sha256(projected),
        "query": receipt["query"],
    }
