"""Replay fixed, typed projections through the registered scoped SQL operation."""

import re
from dataclasses import dataclass

from anvil.rlgym.common import require

_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]*", re.ASCII)
_TYPES = {"string": str, "date": str, "datetime": str, "integer": int, "boolean": bool, "number": float}


@dataclass(frozen=True)
class Projection:
    operation: str
    collection: str
    source: str
    keys: tuple
    columns: dict
    types: dict

    @property
    def paths(self):
        return {f"{self.source}.{column}" for column in self.columns.values()}

    def arguments(self):
        columns = ", ".join(f'"{column}" AS "{name}"' for name, column in self.columns.items())
        table = self.source.split(".")[1]
        return {"sql": f'SELECT {columns} FROM "{table}"'}

    def records(self, rows):
        records, seen = [], set()
        for raw in rows:
            row = {}
            for field, column in self.columns.items():
                value = raw.get(column)
                if value is None:
                    continue
                kind = self.types[field]
                if field in self.keys and kind == "string" and type(value) is int:
                    value = str(value)
                if kind == "boolean" and type(value) is int and value in (0, 1):
                    value = bool(value)
                expected = (float, int) if kind == "number" else (_TYPES[kind],)
                require(type(value) in expected, "CONTENT_BLOCKED",
                        f"Invalid query fact: {self.collection}.{field}")
                row[field] = value
            require(all(key in row for key in self.keys), "CONTENT_BLOCKED",
                    f"The query projection {self.collection} returned a row without its key")
            identity = tuple(row[key] for key in self.keys)
            require(identity not in seen, "CONTENT_BLOCKED",
                    f"The query projection {self.collection} returned duplicate keys")
            seen.add(identity)
            records.append(row)
        return records

    def replay_records(self, output):
        fields = list(self.columns)
        rows = output.get("rows")
        require(output.get("status") == "completed" and output.get("truncated") is False
                and output.get("columns") == fields and isinstance(rows, list)
                and output.get("row_count") == len(rows)
                and all(isinstance(row, list) and len(row) == len(fields) for row in rows),
                "CONTENT_BLOCKED", f"The query projection {self.collection} returned incomplete evidence")
        return self.records([dict(zip(self.columns.values(), row, strict=True)) for row in rows])


def projections(spec, scope):
    if scope is None:
        return []
    allowed = set(scope)
    collections = {entry["name"]: entry for entry in spec["schema"]["collections"]}
    result = []
    for operation in spec["operations"]:
        if operation.get("tool_id") != "data.query":
            continue
        for entry in operation.get("query_projections", []):
            name, source, columns = entry["collection"], entry["source"], entry["columns"]
            definition = collections[name]
            keys = tuple(definition["primary_key"])
            types = {field["name"]: field["type"] for field in definition["fields"]
                     if field.get("visibility") not in {"private_reference", "private_rubric"}}
            require(len(source.split(".")) == 2
                    and all(_IDENTIFIER.fullmatch(part) for part in (*source.split("."), *columns, *columns.values()))
                    and set(keys) <= columns.keys() <= types.keys()
                    and all(types[field] in _TYPES and not field.startswith("truth_")
                            and not column.startswith("truth_") for field, column in columns.items())
                    and len(set(columns.values())) == len(columns),
                    "CONTENT_BLOCKED", f"Invalid query projection for {name}")
            scoped = {field: columns[field] for field in sorted(columns) if f"{source}.{columns[field]}" in allowed}
            if set(keys) <= scoped.keys() and scoped.keys() - set(keys):
                result.append(Projection(operation["operation_id"], name, source, keys, scoped, types))
    return result
