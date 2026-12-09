"""Verify an authored read-only record lookup against its private release receipt."""

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects.export_v3 import Digest

_KEYS = {
    "collection",
    "table",
    "key_column",
    "case_column",
    "selector_column",
    "selector_value",
    "columns",
}
_IDENTIFIERS = ("collection", "table", "key_column", "case_column", "selector_column")
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,62}")


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["studio.scoped-record-query.v1"]
    case_id: str
    reset_sha256: Digest
    environment_spec_sha256: Digest
    action_id: str
    operation_id: Literal["data.query"]
    arguments_sha256: Digest
    query_scope_sha256: Digest
    row_count: Literal[0, 1]
    rows_sha256: Digest
    receipt_sha256: Digest


def _arguments(rule, case_id):
    columns = rule.get("columns")
    if not (
        rule.keys() == _KEYS
        and isinstance(columns, list)
        and columns
        and isinstance(rule.get("selector_value"), str)
        and rule["selector_value"]
        and all(
            isinstance(value, str) and _IDENTIFIER.fullmatch(value)
            for value in (*(rule[key] for key in _IDENTIFIERS), *columns)
        )
        and len(set(columns)) == len(columns)
        and {rule[key] for key in _IDENTIFIERS[2:]} <= set(columns)
    ):
        return None
    value = rule["selector_value"].replace("'", "''")
    subject = case_id.replace("'", "''")
    return {
        "sql": (
            f"SELECT {', '.join(columns)} FROM {rule['table']} "  # noqa: S608
            f"WHERE {rule['case_column']} = '{subject}' AND {rule['selector_column']} = '{value}' "
            f"ORDER BY {rule['key_column']}"
        )
    }


def _table_name(collection):
    name = collection.get("name", "")
    if collection.get("table"):
        return collection["table"]
    if name.endswith(("s", "x", "ch", "sh")):
        return f"{name}es"
    if name.endswith("y") and name[-2:-1] not in "aeiou":
        return f"{name[:-1]}ies"
    return f"{name}s"


def _verified_binding(case, subject, spec, action, binding, pin):
    rule = binding["scoped_record_query"]
    fields = binding.get("result_paths") or {}
    field = action.removeprefix("read:")
    args = (binding.get("arguments_by_case") or {}).get(case.case_id)
    parents = (spec["body"].get("schema") or {}).get("collections") or []
    collection = next((row for row in parents if row.get("name") == rule.get("collection")), {})
    visible = {
        row["name"]: row["type"]
        for row in collection.get("fields", ())
        if row.get("visibility") not in {"private_reference", "private_rubric"}
    }
    operations = spec["body"].get("operations") or []
    op = next((row for row in operations if row.get("operation_id") == pin.operation_id), {})
    source = subject["body"].get("collections", {}).get(rule.get("collection"))
    require(
        subject.get("sha256")
        == pin.reset_sha256
        == case.reset_digest
        == jcs_sha256(subject["body"])
        and spec.get("sha256") == pin.environment_spec_sha256 == jcs_sha256(spec["body"])
        and subject["body"].get("subject", {}).get("id") == pin.case_id == case.case_id
        and pin.action_id == action
        and pin.operation_id == binding.get("operation_id") == op.get("tool_id")
        and op.get("effect") == "read"
        and (op.get("handler") or {}).get("adapter_ref") == "adi.data.query.v1"
        and binding.get("effect_class") == "READ"
        and action.startswith("read:")
        and fields == {field: "/rows"}
        and field.startswith(f"{rule['collection']}.")
        and field.partition(".")[2] not in visible
        and args is not None
        and args == _arguments(rule, case.case_id)
        and jcs_sha256(args) == pin.arguments_sha256
        and jcs_sha256(rule) == pin.query_scope_sha256
        and rule["table"] == _table_name(collection)
        and all(visible.get(rule[key]) == "string" for key in _IDENTIFIERS[2:])
        and collection.get("primary_key") == [rule["key_column"]]
        and collection.get("access") is None
        and collection.get("visible_from") is None
        and all(column in visible for column in rule["columns"])
        and isinstance(source, list)
        and all(
            isinstance(row, dict) and row.get(rule["case_column"]) == case.case_id for row in source
        ),
        "HASH_MISMATCH",
        "The scoped record query differs from its exact released inputs",
    )
    selected = [row for row in source if row.get(rule["selector_column"]) == rule["selector_value"]]
    require(
        len(selected) == pin.row_count
        and all(
            all(row.get(column) is not None for column in rule["columns"])
            and isinstance(row[rule["key_column"]], str)
            and row[rule["key_column"]]
            for row in selected
        )
        and jcs_sha256([{column: row[column] for column in rule["columns"]} for row in selected])
        == pin.rows_sha256,
        "HASH_MISMATCH",
        "The scoped record query receipt differs from its exact released record set",
    )
    return {
        "field": next(iter(fields)),
        "rule": rule,
        "pin": pin,
        "json_columns": {key for key in rule["columns"] if visible[key] == "json"},
    }


def prepare(case, prepared, bindings, receipts, steps):
    """Resolve only compiled scoped reads that this case's authored plan actually dispatches."""
    reset, _ = prepared
    scoped = {}
    for action in steps:
        binding = bindings.get(action) or {}
        if "scoped_record_query" not in binding:
            continue
        raw = receipts.get(action)
        try:
            if not isinstance(raw, dict) or type(raw.get("row_count")) is not int:
                raise ValueError("receipt count")
            pin = Receipt.model_validate(raw)
            if (
                jcs_sha256({key: value for key, value in raw.items() if key != "receipt_sha256"})
                != pin.receipt_sha256
            ):
                raise ValueError("receipt digest")
            scoped[action] = _verified_binding(
                case, reset["case"], reset["environment_spec"], action, binding, pin
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            raise GymError(
                "HASH_MISMATCH", "The scoped record query lacks an exact released receipt"
            ) from None
    return scoped


def normalize(scoped, output):
    """Project actor-visible rows only from a complete native reply matching its independent pin."""
    rule, pin = scoped["rule"], scoped["pin"]
    columns = rule["columns"]
    values = output.get("rows") if isinstance(output, dict) else None
    require(
        isinstance(output, dict)
        and output.get("status") == "completed"
        and output.get("columns") == columns
        and type(output.get("row_count")) is int
        and output["row_count"] == pin.row_count
        and output.get("truncated") is False
        and "denied" not in output
        and isinstance(output.get("returned_ids"), list)
        and all(isinstance(value, str) for value in output["returned_ids"])
        and bool(output["returned_ids"]) == bool(values)
        and isinstance(values, list)
        and len(values) == pin.row_count
        and all(isinstance(row, list) and len(row) == len(columns) for row in values),
        "CONTENT_BLOCKED",
        "The scoped record query did not return its complete native readback",
    )
    rows = [dict(zip(columns, row, strict=True)) for row in values]
    for row in rows:
        for key in scoped["json_columns"]:
            raw = row[key]
            try:
                row[key] = json.loads(raw)
            except (TypeError, ValueError):
                raise GymError(
                    "CONTENT_BLOCKED", "The scoped record query returned malformed JSON"
                ) from None
    try:
        rows_digest = jcs_sha256(rows)
    except (UnicodeError, ValueError):
        raise GymError(
            "CONTENT_BLOCKED", "The scoped record query returned malformed JSON"
        ) from None
    require(
        all(
            row[rule["case_column"]] == pin.case_id
            and row[rule["selector_column"]] == rule["selector_value"]
            for row in rows
        )
        # Native returned_ids includes every recognized ID in each row, including the case ID.
        and {row[rule["key_column"]] for row in rows} <= set(output["returned_ids"])
        and rows_digest == pin.rows_sha256,
        "HASH_MISMATCH",
        "The scoped record query returned different observations from its qualified source",
    )
    return {scoped["field"]: rows}
