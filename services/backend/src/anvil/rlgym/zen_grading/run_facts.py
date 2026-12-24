"""Read the case-data part of a pinned fact map from the restored tenant."""

from collections import Counter

from anvil.rlgym.common import require


def _references(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _references(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _references(child)


def _aliases(table, unique):
    schema, name = table.split(".", 1)
    return (table, f"{schema}__{name}", name) if unique[name] == 1 else (table, f"{schema}__{name}")


def _scope_columns(fields):
    columns = {}
    for path in fields:
        table, column = path.rsplit(".", 1)
        columns.setdefault(table, set()).add(column)
    return columns


def _table_aliases(tables):
    unique = Counter(table.split(".", 1)[1] for table in tables)
    candidates = [(alias, table) for table in tables for alias in _aliases(table, unique)]
    uses = Counter(alias for alias, _ in candidates)
    return {alias: table for alias, table in candidates if uses[alias] == 1}


def project_records(records, scope, *, collections=False):
    """Keep only scoped fields when grading saved records or legacy environment collections."""
    columns = _scope_columns(scope)
    aliases = (
        {table.removeprefix("env."): table for table in columns if table.startswith("env.")}
        if collections else _table_aliases(columns)
    )
    return {
        name: [{key: value for key, value in row.items() if key in columns[aliases[name]]} for row in rows]
        for name, rows in records.items() if name in aliases
    }


def load(bridge, generation, allowed, fact_map, catalog, needed):
    """Use the existing bank readers for just the map's case-data sources. Truth uses the label reader."""
    references = set()
    for key, entry in fact_map.get("facts", {}).items():
        if key not in needed or catalog.get(key, {}).get("availability") != "case_data":
            continue
        if entry.get("status") == "dataset_label" or entry.get("from") in {"dataset_label", "setup", "rule_statuses"}:
            continue
        references.update(_references(entry))
    references.update(_references(fact_map.get("party") or fact_map.get("party_collection")))
    aliases = _table_aliases(_scope_columns(allowed))
    source_tables = {
        table for alias, table in aliases.items()
        if any(ref == alias or ref.startswith(alias + ".") for ref in references)
    }
    requested = [path for path in allowed if path.rsplit(".", 1)[0] in source_tables]
    if not requested:
        return {}
    rows = scoped_records(bridge, generation, requested)
    return {alias: rows[table] for alias, table in aliases.items() if table in rows}


def scoped_records(bridge, generation, requested):
    """Read scoped records from the pinned tenant's existing evidence endpoint."""
    columns = _scope_columns(requested)
    if not columns:
        return {}
    reply = bridge.call("POST", "/fact-records", {"generation": generation, "fields": requested})
    rows = (reply.get("body") or {}).get("records")
    require(reply.get("status") == 200 and isinstance(rows, dict) and rows.keys() == columns.keys(),
            "CONTENT_BLOCKED", "The restored bank could not read the scoped fact sources")
    require(all(isinstance(items, list) and all(isinstance(row, dict) and row.keys() <= columns[table]
                for row in items) for table, items in rows.items()),
            "CONTENT_BLOCKED", "The restored bank returned facts outside the case Scope")
    return rows
