"""Build read-only SQL views from projected, authorized episode rows."""

import json
from datetime import timezone
from functools import cache
from pathlib import Path
from urllib.error import URLError

import sqlquery
from reads import READERS, BankReads, Refused


@cache
def bank_entities(model="synthetic-bank@1"):
    name, version = model.split("@")
    path = Path(__file__).with_name("domain_models") / f"{name}.v{version}.json"
    return json.loads(path.read_bytes())["entities"]


def library_rows(bank, table):
    """Expose served text and public metadata from the pinned project library."""
    reader = BankReads(bank)
    if table in {"library_policies", "library_regulations"}:
        rows = []
        for rule in bank.library.get("rules", []):
            # Decision #108: policy.read (library_policies) serves every kind of rule, regulations included; the
            # regulation-only table stays for the catalogs whose regulation.read reads it.
            regulation = table == "library_regulations"
            if regulation and rule.get("kind") != "regulation":
                continue
            for version in rule["versions"]:
                effective = version.get("effective") or {}
                row = {key: rule[key] for key in ("rule_id", "title", "issuer", "kind", "jurisdiction") if key in rule}
                row.update({key: version[key] for key in ("version", "text", "text_sha256", "supersedes")
                            if key in version})
                row.update({"effective_from": effective.get("from"), "effective_mode": effective.get("mode")})
                # Decision #106: whether rule.run has this version pinned, its Setup steps and its input fields, as
                # the RL Gym's library revision carries them (served only where the spec declares them).
                row.update({key: version[key] for key in ("pinned", "steps", "inputs") if key in version})
                if regulation:
                    row.update({"regulation_id": rule["rule_id"], "version": str(version["version"])})
                rows.append(row)
    else:
        rows = bank.library.get(table.removeprefix("library_"), [])
    return [row for row in rows if reader.allowed(table, row)]


def schema_for(bank, table=None):
    entities = [*bank_entities(getattr(bank, "bank_model", "synthetic-bank@1")), *bank.entities.values()]
    result = []
    for entity in entities:
        if table is not None and table not in {entity["name"], f"{entity['schema']}.{entity['table']}"}:
            continue
        allowed = bank.allowed_columns(f"{entity['schema']}.{entity['table']}")
        fields = [field for field in entity["fields"]
                  if (allowed is None or field["name"] in allowed)
                  and not field["name"].startswith("truth_")
                  and field.get("visibility") not in {"private_reference", "private_rubric"}]
        if not fields:
            continue
        primary = entity["primary_key"]
        if allowed is not None:
            if isinstance(primary, str):
                primary = primary if primary in allowed else None
            else:
                primary = [key for key in primary if key in allowed]
        result.append({"table": entity["name"], "schema": entity["schema"], "source": entity["table"],
                       "columns": fields, "primary_key": primary})
    if table is not None and not result:
        raise Refused("unknown_query_table")
    return result


def scoped_application_tables(bank, reader, requested, seen):
    """Read authorized savings-account sources through the verified case application."""
    application = bank.scope.get("application_id")
    tables = {}
    for name, (_, binding) in bank.catalog.items():
        if binding and READERS.get(name) == "applications":
            source = binding[2]["tables"].split(" ; ")[0]
            if source in requested:
                tables[source] = binding[2]
    account_source = "public.m_savings_account"
    if not application or not (tables or account_source in requested):
        return
    try:
        kind, account = reader.account(application)
    except (URLError, TimeoutError, Refused):
        return
    if kind != "savingsaccounts":
        return
    if account_source in requested and not seen.get(account_source):
        row = reader.account_columns(account, application, reader.subject)
        seen[account_source] = {application: row}
    for source, mapping in tables.items():
        try:
            frames = reader.applications(mapping, {"application_id": application})
        except (URLError, TimeoutError, Refused):
            continue
        seen[source] = {json.dumps(frame[source], sort_keys=True, default=str): frame[source] for frame in frames}


def scoped_rows(bank, requested, *, grading=False):
    requested = set(requested)
    bank.require_reads(tables=requested)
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
                for row in bank.collection(name) if bank.visible(row) and (not grading or not bank.restricted(name, row))
            ]
    if bank.api is None:
        return seen
    selectors = {"case_id": bank.case_id, "party_id": reader.subject,
                 "application_id": bank.scope.get("application_id")}
    if bank.read_scope is not None:
        relationship = "public.dt_relationship"
        if relationship in requested:
            seen[relationship] = {}
            for party in sorted(reader.parties()):
                try:
                    frames = reader.relationships({"tool": "relationships.list"}, {"party_id": party})
                except Refused:
                    continue
                except (URLError, TimeoutError):
                    raise Refused("isolated_bank_read_failed") from None
                for frame in frames:
                    row = frame[relationship]
                    seen[relationship][json.dumps(row, sort_keys=True, default=str)] = row
    # The core client API returns the client and its organization details in one
    # reply. Do not call the optional tables and satellites of the curated tool
    # when only these core fields are requested.
    client_tables = {"public.m_client", "public.m_client_non_person"} & requested
    if client_tables and bank.read_scope is not None:
        for table in client_tables:
            seen[table] = {}
        for party in sorted(reader.parties()):
            try:
                columns = reader.client_columns(reader.client(party), party)
            except Refused:
                continue
            except (URLError, TimeoutError):
                raise Refused("isolated_bank_read_failed") from None
            for table in client_tables:
                row = columns[table]
                key = json.dumps(row, sort_keys=True, default=str)
                seen[table][key] = row
    # Use the same joins as the case tools. The SQL engine receives no API handle or database connection.
    special_sources = seen.keys() & requested
    catalog = getattr(bank, "fact_catalog", bank.catalog) if grading else bank.catalog
    for name, (tool, binding) in catalog.items():
        if binding is None:
            continue
        mapping = binding[2]
        if isinstance(mapping, tuple) and len(mapping) == 3 and bank.read_scope is not None:
            table, namespace, filters = mapping
            qualified = f"{namespace}.{table}"
            if qualified not in requested or qualified in seen:
                continue
            matching = schema_for(bank, qualified)
            columns = {field["name"]: {**field, "x-source": f"{qualified}.{field['name']}"}
                       for field in matching[0]["columns"]}
            output = {"properties": {"items": {"items": {"properties": columns}}}}
            rows = {}
            if "client_id=eq.{client_id}" in filters and reader.subject:
                page = 1
                while page:
                    reply = bank.read_satellite(table, namespace, filters, output,
                                                {"party_id": reader.subject, "page": page})
                    for row in reply["records"]:
                        rows[json.dumps(row, sort_keys=True, default=str)] = row
                    page = reply.get("next_page")
            else:
                identity = next((entity["primary_key"] for entity in bank_entities()
                                 if entity["schema"] == namespace and entity["table"] == table), [])
                if isinstance(identity, list):
                    identity = identity[0] if len(identity) == 1 else None
                if identity:
                    for ref in sorted(reader.refs(table, qualified)):
                        for row in reader.satellite(namespace, table, [reader.eq(identity, ref)], order=identity):
                            rows[json.dumps(row, sort_keys=True, default=str)] = row
            seen[qualified] = rows
            continue
        if isinstance(mapping, tuple) and len(mapping) == 2:
            table, parent = mapping
            qualified = f"public.{table}"
            if qualified not in requested or qualified in seen:
                continue
            rows = {}
            try:
                application_id = None
                if (table in {"dt_disclosure_ack", "dt_kyc_check", "dt_screening_hit"}
                        and getattr(bank, "catalog_document", {}).get("project_scoped_reads")):
                    _, application = reader.application_account(selectors["application_id"], savings_only=True)
                    application_id = application["id"]
                for party in sorted(reader.parties()):
                    if parent == "client":
                        ids = [reader.client(party)["id"]]
                    elif application_id is not None:
                        ids = [application_id]
                    else:
                        ids = []
                        for external in reader.accounts(party):
                            kind, account = reader.account(external, party)
                            if kind == "savingsaccounts":
                                ids.append(account["id"])
                    for id_ in ids:
                        for row in reader.data_table(table, id_):
                            if (application_id is not None and parent == "client"
                                    and row.get("savings_account_id") != application_id):
                                continue
                            if row.get("document_id") is not None and reader.denied_document(row["document_id"]):
                                continue
                            rows[json.dumps(row, sort_keys=True, default=str)] = row
            except (URLError, TimeoutError, Refused):
                pass
            seen[qualified] = rows
            continue
        if not isinstance(mapping, dict):
            continue
        if grading and READERS[name] == "record_search":
            continue  # A duplicate-search result is not a source row.
        tables = set(mapping["tables"].split(" ; "))
        if requested.isdisjoint(tables - special_sources if bank.read_scope is not None else tables):
            continue
        args = {param["name"]: selectors[param["name"]] for param in tool["parameters"]
                if param["name"] in selectors and selectors[param["name"]] is not None}
        party_key = next((param["name"] for param in tool["parameters"]
                          if param["name"] in ("party_id", "from_party_id", "applicant_id")), None)
        arguments = [{**args, party_key: party} for party in sorted(reader.parties())] if grading and party_key else [args]
        required = {param["name"] for param in tool["parameters"] if param.get("required")}
        if grading and READERS[name] == "product":
            required.discard("product_id")  # The reader resolves it from the authorized application.
        if grading and (not arguments or required - arguments[0].keys()):
            continue
        sources = []
        try:
            # A fact read authorizes the requested paths up front. Additional tables
            # in a curated route are internal joins, never additional output.
            if not grading:
                bank.require_reads(tables=tables - {"env.case_record"})
            for arguments_for_row in arguments:
                route = {**mapping, "fact_sources": tables & requested} if grading else mapping
                sources.extend(getattr(reader, READERS[name])(route, arguments_for_row))
        except (KeyError, URLError, TimeoutError, Refused):
            continue
        if bank.read_scope is not None:
            for table in tables & requested:
                if not table.startswith("env."):
                    seen.setdefault(table, {})
        for frame in sources:
            for table, row in frame.items():
                if (not table.startswith("env.") and table in requested and row
                        and (bank.read_scope is None or table not in special_sources)):
                    key = json.dumps(row, sort_keys=True, default=str)
                    seen.setdefault(table, {})[key] = row
    if bank.read_scope is not None:
        scoped_application_tables(bank, reader, requested, seen)
    return {table: list(rows.values()) if isinstance(rows, dict) else rows for table, rows in seen.items()}


def fact_records(bank, fields):
    """Fetch authorized source rows for grading before the episode can write."""
    if not isinstance(fields, list) or not all(isinstance(path, str) for path in fields):
        raise Refused("invalid_read_scope")
    bank.require_reads(paths=fields)
    known = {f"{info['schema']}.{info['source']}.{column['name']}"
             for info in schema_for(bank) for column in info["columns"]}
    if not set(fields) <= known:
        raise Refused("unknown_fact_field")
    requested = {}
    for path in fields:
        table, column = path.rsplit(".", 1)
        requested.setdefault(table, set()).add(column)
    rows = scoped_rows(bank, requested, grading=True)
    if requested.keys() - rows.keys():
        raise Refused("scoped_fact_source_unavailable")
    return {table: [{key: value for key, value in row.items() if key in columns}
                    for row in rows[table]]
            for table, columns in requested.items()}


def views_for(bank, schema, rows, *, evidence=True):
    views = []
    for info in schema:
        columns = [(field["name"], field["type"]) for field in info["columns"]]
        source = rows.get(f"{info['schema']}.{info['source']}", ())
        access = {}
        if evidence and info["source"] == "evidence_item" and info["schema"] == "env":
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
        result = sqlquery.run(views_for(bank, schema, {}, evidence=bank.read_scope is None), sql,
                              max_rows=200, timeout_ms=2000, now_utc=now)
        requested = {f"{row['schema']}.{row['source']}" for row in schema if row["table"] in result.tables}
        if requested:
            scoped = scoped_rows(bank, requested)
            columns = result.columns
            result = sqlquery.run(views_for(bank, schema, scoped), sql, max_rows=200, timeout_ms=2000, now_utc=now)
            if bank.read_scope is not None and result.columns != columns:
                # The legacy evidence view can append a synthetic restriction flag
                # on SELECT *. It is not a template field.
                raise Refused("outside_task_scope")
    except sqlquery.QueryError as error:
        raise Refused(error.code) from None
    if result.denied:
        raise Refused("restricted_evidence")
    return {"status": "completed", "columns": result.columns, "rows": result.rows,
            "row_count": len(result.rows), "truncated": result.truncated}
