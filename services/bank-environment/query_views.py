"""Build read-only SQL views from projected, authorized episode rows."""

import json
from datetime import timezone
from functools import cache
from pathlib import Path
from urllib.error import URLError

import sqlquery
from reads import READERS, BankReads, Refused


@cache
def bank_entities():
    path = Path(__file__).with_name("domain_models") / "synthetic-bank.v1.json"
    return json.loads(path.read_bytes())["entities"]


def library_rows(bank, table):
    """Expose served text and public metadata from the pinned project library."""
    reader = BankReads(bank)
    if table in {"library_policies", "library_regulations"}:
        rows = []
        for rule in bank.library.get("rules", []):
            regulation = rule.get("kind") == "regulation"
            if regulation != (table == "library_regulations"):
                continue
            for version in rule["versions"]:
                effective = version.get("effective") or {}
                row = {key: rule[key] for key in ("rule_id", "title", "issuer", "kind", "jurisdiction") if key in rule}
                row.update({key: version[key] for key in ("version", "text", "text_sha256", "supersedes")
                            if key in version})
                row.update({"effective_from": effective.get("from"), "effective_mode": effective.get("mode")})
                if regulation:
                    row.update({"regulation_id": rule["rule_id"], "version": str(version["version"])})
                rows.append(row)
    else:
        rows = bank.library.get(table.removeprefix("library_"), [])
    return [row for row in rows if reader.allowed(table, row)]


def schema_for(bank, table=None):
    entities = [*bank_entities(), *bank.entities.values()]
    result = []
    for entity in entities:
        if table is not None and table not in {entity["name"], f"{entity['schema']}.{entity['table']}"}:
            continue
        fields = [field for field in entity["fields"]
                  if not field["name"].startswith("truth_")
                  and field.get("visibility") not in {"private_reference", "private_rubric"}]
        result.append({"table": entity["name"], "schema": entity["schema"], "source": entity["table"],
                       "columns": fields, "primary_key": entity["primary_key"]})
    if table is not None and not result:
        raise Refused("unknown_query_table")
    return result


def scoped_rows(bank, requested):
    reader = BankReads(bank)
    seen = {}
    for name in bank.entities:
        if f"env.{name}" not in requested:
            continue
        if name.startswith("library_"):
            seen[f"env.{name}"] = library_rows(bank, name)
        else:
            seen[f"env.{name}"] = [
                row if not bank.restricted(name, row) else {
                    key: row[key] for key in ("kind", "dated_on", "evidence_id", "access_scope") if key in row
                }
                for row in bank.collection(name) if bank.visible(row)
            ]
    if bank.api is None:
        return seen
    selectors = {"case_id": bank.case_id, "party_id": reader.subject,
                 "application_id": bank.scope.get("application_id")}
    # Use the same joins as the case tools. The SQL engine receives no API handle or database connection.
    for name, (tool, binding) in bank.catalog.items():
        if binding is None:
            continue
        mapping = binding[2]
        if isinstance(mapping, tuple) and len(mapping) == 2:
            table, parent = mapping
            qualified = f"public.{table}"
            if qualified not in requested or qualified in seen:
                continue
            rows = {}
            try:
                for party in sorted(reader.parties()):
                    if parent == "client":
                        ids = [reader.client(party)["id"]]
                    else:
                        ids = []
                        for external in reader.accounts(party):
                            kind, account = reader.account(external, party)
                            if kind == "savingsaccounts":
                                ids.append(account["id"])
                    for id_ in ids:
                        for row in reader.data_table(table, id_):
                            if row.get("document_id") is not None and reader.denied_document(row["document_id"]):
                                continue
                            rows[json.dumps(row, sort_keys=True, default=str)] = row
            except (URLError, TimeoutError, Refused):
                pass
            seen[qualified] = rows
            continue
        if not isinstance(mapping, dict):
            continue
        if requested.isdisjoint(mapping["tables"].split(" ; ")):
            continue
        args = {param["name"]: selectors[param["name"]] for param in tool["parameters"]
                if param["name"] in selectors and selectors[param["name"]] is not None}
        try:
            sources = getattr(reader, READERS[name])(mapping, args)
        except (KeyError, URLError, TimeoutError, Refused):
            # A query may still use the other sources if a dataset does not carry this optional table.
            continue
        for frame in sources:
            for table, row in frame.items():
                if not table.startswith("env.") and table in requested and row:
                    key = json.dumps(row, sort_keys=True, default=str)
                    seen.setdefault(table, {})[key] = row
    return {table: list(rows.values()) if isinstance(rows, dict) else rows for table, rows in seen.items()}


def views_for(bank, schema, rows):
    views = []
    for info in schema:
        columns = [(field["name"], field["type"]) for field in info["columns"]]
        source = rows.get(f"{info['schema']}.{info['source']}", ())
        access = {}
        if info["source"] == "evidence_item" and info["schema"] == "env":
            access = {"restricted": [bank.restricted("evidence_item", row) for row in source],
                      "key": "evidence_id", "scope": "access_scope",
                      "shown": frozenset({"kind", "dated_on", "evidence_id", "access_scope"})}
        views.append(sqlquery.Table(info["table"], columns, [
            [row.get(name) for name, _ in columns] for row in source
        ], **access))
    return views


def run_query(bank, arguments):
    sql = arguments["sql"]
    if not isinstance(sql, str) or not 0 < len(sql) <= 20_000:
        raise Refused("invalid_tool_arguments")
    schema = schema_for(bank)
    now = bank.clock.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        # Let SQLite resolve names and CTEs with empty views before any backing source is called.
        result = sqlquery.run(views_for(bank, schema, {}), sql, max_rows=200, timeout_ms=2000, now_utc=now)
        requested = {f"{row['schema']}.{row['source']}" for row in schema if row["table"] in result.tables}
        if requested:
            scoped = scoped_rows(bank, requested)
            result = sqlquery.run(views_for(bank, schema, scoped), sql, max_rows=200, timeout_ms=2000, now_utc=now)
    except sqlquery.QueryError as error:
        raise Refused(error.code) from None
    if result.denied:
        raise Refused("restricted_evidence")
    return {"status": "completed", "columns": result.columns, "rows": result.rows,
            "row_count": len(result.rows), "truncated": result.truncated}
