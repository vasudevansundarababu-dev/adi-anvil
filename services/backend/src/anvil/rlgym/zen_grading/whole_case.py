"""Read whole-case answer inputs from the verified, isolated tenant."""

import json
import logging
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from psycopg import sql

from anvil.rlgym.catalog import dataset_proof, grading_link_models, tenant_runtime
from anvil.rlgym.common import require
from anvil.rlgym.zen_grading import answers
from anvil.rlgym.zen_grading.case_membership import Membership

ENV_PATH = re.compile(r"environment/env\.([a-zA-Z_][a-zA-Z_0-9]*)\.jsonl")
CODE_TABLE = "public.m_code_value"
INTEGER_TYPES = {"smallint", "integer", "bigint"}
LIST_DICTIONARY = Path(__file__).with_name("bank-list-columns.v1.json")
log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _legacy_list_fields():
    return json.loads(LIST_DICTIONARY.read_text(encoding="utf-8"))["columns"]


def _list_columns(columns, model):
    declared = {
        (table, name)
        for table, names in _legacy_list_fields().items()
        for name in names
    }
    for entity in model["entities"]:
        table = f"{entity['schema']}.{entity['table']}"
        declared.update(
            (table, field["name"]) for field in entity.get("fields", ())
            if field.get("type") == "array" or field.get("list_of")
        )
    result = defaultdict(set)
    for table, name, data_type in columns:
        if data_type == "ARRAY" or (table, name) in declared:
            result[table].add(name)
    return result


def _code_columns(columns, foreign_keys, list_columns):
    targets = defaultdict(set)
    for table, names, target, keys in foreign_keys:
        for name in names:
            targets[table, name].add((target, tuple(keys), len(names)))

    result = defaultdict(set)
    code_target = {(CODE_TABLE, ("id",), 1)}
    for table, name, data_type in columns:
        if data_type not in INTEGER_TYPES and name not in list_columns.get(table, ()):
            continue
        declared = targets[table, name]
        # Unconstrained Fineract dropdowns and core code-value IDs have
        # dedicated names. An explicit non-code or conflicting link wins.
        if declared == code_target or (
            not declared and (
                name.endswith("_cv_id") or re.fullmatch(r".+_cd_.+", name)
            )
        ):
            result[table].add(name)
    return result


def _reject_json_constant(value):
    raise ValueError(f"Invalid JSON constant {value}")


def _list_value(value):
    if isinstance(value, str):
        try:
            value = json.loads(value, parse_constant=_reject_json_constant)
        except (ValueError, RecursionError):
            return None
    return value if isinstance(value, list) else None


def _code_values(value):
    return value if isinstance(value, list) else (value,)


class TenantRows:
    def __init__(self, tenant):
        self.command = [
            "exec", tenant["database"], "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1",
            "-U", "postgres", "-d", tenant["tenant"], "-c",
        ]
        self.columns = defaultdict(set)
        self.column_types = []
        for schema, table, column, data_type in self._query(
            """SELECT json_build_array(table_schema, table_name, column_name, data_type)
               FROM information_schema.columns"""
        ):
            name = f"{schema}.{table}"
            self.columns[name].add(column)
            self.column_types.append((name, column, data_type))
        self.unique_keys = defaultdict(set)
        for schema, table, columns in self._query(
            """SELECT json_build_array(n.nspname, t.relname, array_agg(a.attname ORDER BY k.position))
               FROM pg_index i JOIN pg_class t ON t.oid = i.indrelid
               JOIN pg_namespace n ON n.oid = t.relnamespace
               CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY k(attnum, position)
               JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = k.attnum
               WHERE i.indisunique AND i.indisvalid AND i.indpred IS NULL AND i.indexprs IS NULL
                 AND k.position <= i.indnkeyatts
               GROUP BY i.indexrelid, n.nspname, t.relname"""
        ):
            self.unique_keys[f"{schema}.{table}"].add(tuple(columns))
        self.read = lru_cache(maxsize=4096)(self._read)

    def _code_columns(self, model, list_columns):
        required = {"id", "code_value"}
        if not self.columns.get(CODE_TABLE, set()).issuperset(required):
            return {}
        foreign_keys = self._query(
            """SELECT json_build_array(
                   sn.nspname || '.' || s.relname, array_agg(sa.attname ORDER BY k.position),
                   tn.nspname || '.' || t.relname, array_agg(ta.attname ORDER BY k.position))
               FROM pg_constraint fk
               JOIN pg_class s ON s.oid = fk.conrelid JOIN pg_namespace sn ON sn.oid = s.relnamespace
               JOIN pg_class t ON t.oid = fk.confrelid JOIN pg_namespace tn ON tn.oid = t.relnamespace
               CROSS JOIN LATERAL unnest(fk.conkey, fk.confkey) WITH ORDINALITY k(source, target, position)
               JOIN pg_attribute sa ON sa.attrelid = s.oid AND sa.attnum = k.source
               JOIN pg_attribute ta ON ta.attrelid = t.oid AND ta.attnum = k.target
               WHERE fk.contype = 'f'
               GROUP BY fk.oid, sn.nspname, s.relname, tn.nspname, t.relname"""
        )
        for entity in model["entities"]:
            table = f"{entity['schema']}.{entity['table']}"
            for link in entity.get("foreign_keys", ()):
                names, keys = link["columns"], link["target_columns"]
                foreign_keys.append((
                    table, (names,) if isinstance(names, str) else names,
                    link["table"], (keys,) if isinstance(keys, str) else keys,
                ))
        return _code_columns(self.column_types, foreign_keys, list_columns)

    def row_values(self, model, cases, guard):
        list_columns = _list_columns(self.column_types, model)
        code_columns = self._code_columns(model, list_columns)
        overlays = {}
        malformed = Counter()
        code_values = []
        for case in cases:
            for table, rows in case["records"].items():
                for row in rows:
                    key = id(row)
                    list_names = row.keys() & list_columns.get(table, ())
                    for name in list_names:
                        raw = row[name]
                        if raw is None or isinstance(raw, list):
                            continue
                        value = _list_value(raw)
                        if value is None:
                            malformed[table, name] += 1
                        else:
                            overlays.setdefault(key, {})[name] = value
                    for name in row.keys() & code_columns.get(table, ()):
                        value = overlays.get(key, {}).get(name, row[name])
                        if isinstance(value, list) or (name not in list_names and type(value) is int):
                            code_values.append((table, key, name, value))
        for (table, name), count in sorted(malformed.items()):
            log.warning("Whole-case grading kept invalid list values for %s.%s (%d rows)", table, name, count)
        if overlays:
            guard.require_response(list(overlays.values()))

        ids = {
            item
            for _, _, _, value in code_values
            for item in _code_values(value)
            if type(item) is int
        }
        labels = {}
        if ids:
            query = sql.SQL("SELECT json_build_array(id, code_value) FROM {} WHERE id = ANY({})").format(
                sql.Identifier(*CODE_TABLE.split(".")), sql.Literal(sorted(ids)),
            )
            labels = dict(self._query(query.as_string()))
            guard.require_response(list(labels.values()))
        unknown = Counter()
        for table, key, name, value in code_values:
            if type(value) is int:
                overlays.setdefault(key, {})[name] = labels.get(value)
            else:
                unknown[table, name] += sum(type(item) is int and item not in labels for item in value)
                overlays.setdefault(key, {})[name] = [
                    labels.get(item) if type(item) is int else item for item in value
                ]
        for (table, name), count in sorted(unknown.items()):
            if count:
                log.warning("Whole-case grading found unknown list code IDs for %s.%s (%d items)", table, name, count)
        return overlays

    def _query(self, query):
        output = tenant_runtime._docker([*self.command, f"BEGIN READ ONLY; {query}; ROLLBACK;"])
        return [json.loads(line) for line in output.splitlines()]

    def _read(self, table, columns, key):
        if not columns or not self.columns.get(table, set()).issuperset(columns):
            return []
        # Textual inventory refs may name a native key with a different SQL type.
        # A text comparison avoids guessing the type or issuing a failing cast.
        conditions = sql.SQL(" AND ").join(
            sql.SQL("{}::text = {}").format(sql.Identifier(column), sql.Literal(str(value)))
            for column, value in zip(columns, key, strict=True)
        )
        query = sql.SQL("SELECT row_to_json(t) FROM {} AS t WHERE {} ORDER BY row_to_json(t)::text").format(
            sql.Identifier(*table.split(".", 1)), conditions,
        )
        return self._query(query.as_string())


def _sidecars(tenant):
    result = {}
    for file in tenant["manifest"]["files"]:
        path = file["path"]
        if match := ENV_PATH.fullmatch(path):
            with (tenant["directory"] / path).open() as stream:
                result[match[1]] = [json.loads(line) for line in stream if line.strip()]
    return result


def _local_records(sidecars, case):
    rows = {}
    for name, candidates in sidecars.items():
        owned = [
            row for row in candidates
            if row.get("access_scope") != "restricted"
            and (name != "evidence_item" or row.get("access_scope") == "permitted")
            and (row.get("case_id") == case["case_id"] or (
                "case_id" not in row and case.get("application_id")
                and row.get("application_id") == case["application_id"]
            ))
        ]
        if owned:
            rows[f"env.{name}"] = owned
    return rows


def read(ctx, project, document):
    """Return one model-pinned batch for Stage A. The runtime never serves these rows."""
    bank = document["bank"]
    released = grading_link_models.for_bank(ctx.c, bank)
    membership = Membership(released.model)
    guard = dataset_proof.snapshot_guard(ctx, project, bank)
    require(guard, "CONTENT_BLOCKED", "Whole-case grading needs a pinned tenant snapshot")
    rows = []
    with tenant_runtime.restore(bank, guard, database_only=True) as tenant:
        source = TenantRows(tenant)
        sidecars = _sidecars(tenant)
        inventory = defaultdict(list)
        for case in sidecars.get("case", []):
            inventory[case["case_id"]].append(case)
        for case in document["cases"]:
            case_id = case["case_id"]
            root = inventory.get(case_id, [])
            require(len(root) == 1, "HASH_MISMATCH", "The grading case does not identify one pinned bank case")
            require(case.get("revision", bank["revision"]) == bank["revision"], "HASH_MISMATCH",
                    "The grading case revision differs from the pinned tenant")
            records = _local_records(sidecars, root[0])
            anchors, parties = membership.anchors(root[0], records.get("env.case_record", []), source.read)
            require(anchors, "CONTENT_BLOCKED", "The pinned case has no native graph anchors")
            records.update(membership.select(anchors, parties, source.read))
            guard.require_response(records)
            rows.append({
                "case_id": case_id, "case_kind": case.get("case_kind") or case.get("kind"), "records": records,
            })
        row_values = source.row_values(released.model, rows, guard)
    return answers.CaseBatch(rows, link_model=released, unique_keys=source.unique_keys, row_values=row_values)
