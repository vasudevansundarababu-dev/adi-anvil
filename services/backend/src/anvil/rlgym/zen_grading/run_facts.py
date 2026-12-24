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
    tables = {path.rsplit(".", 1)[0] for path in allowed}
    unique = Counter(table.split(".", 1)[1] for table in tables)
    source_tables = {
        table for table in tables if any(
            ref == alias or ref.startswith(alias + ".")
            for ref in references for alias in _aliases(table, unique)
        )
    }
    requested = [path for path in allowed if path.rsplit(".", 1)[0] in source_tables]
    if not requested:
        return {}
    reply = bridge.call("POST", "/fact-records", {"generation": generation, "fields": requested})
    rows = (reply.get("body") or {}).get("records")
    require(reply.get("status") == 200 and isinstance(rows, dict) and rows.keys() == source_tables,
            "CONTENT_BLOCKED", "The restored bank could not read the scoped fact sources")
    columns = {table: {path.rsplit(".", 1)[1] for path in requested if path.rsplit(".", 1)[0] == table}
               for table in source_tables}
    require(all(isinstance(items, list) and all(isinstance(row, dict) and row.keys() <= columns[table]
                for row in items) for table, items in rows.items()),
            "CONTENT_BLOCKED", "The restored bank returned facts outside the case Scope")
    return {alias: items for table, items in rows.items() for alias in _aliases(table, unique)}
