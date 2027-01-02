"""Compile supported dispatch from the published catalog and the API mapping."""

import csv
import re

_LOCAL_ROUTE = re.compile(
    r"environment (GET|POST|PATCH) /(?:records|work)/([a-z_][a-z_0-9]*)(?=[/? ]|$)"
)
_CLOCK_ROUTES = {"environment GET /clock/now", "environment POST /clock/wait"}
RULE_RUN = "rule.run"
BUSINESS_CHECK_PATH = "/checks/business"
BUSINESS_CHECK = f"responder POST {BUSINESS_CHECK_PATH} {{party_id}} -> 202 {{operation_id}}"
_DATA_TABLE = re.compile(
    r"getDatatableEntries GET /v1/datatables/\{datatable\}/\{apptableId\}"
    r" \(datatable=(dt_[a-z_0-9]+), apptableId=(client|savings account) id\)"
)
_SATELLITE_ROUTE = re.compile(r"PostgREST GET /([a-z_]+)\?([^ ]+) \(schema (compliance)\)")
_SATELLITE_TABLES = {"customer_request", "monitoring_scenario", "prior_filing", "risk_rating_history"}
_SCOPED_BY = {
    "queue": "entity_id",
    "form_field": "application_id",
    "document_image": "application_id",
}
_WORK_ACTIONS = {
    "environment POST /work/account_actions": "account_actions",
    "environment POST /work/rating_changes": "rating_changes",
}
_SPECIAL_ROUTES = {
    "environment GET /records/report?case_id=": ("GET", "report"),
    "environment GET /records/report/{report_id}": ("GET", "report"),
    "environment POST /screening/name": ("POST", None),
    "environment POST /data/query": ("POST", None),
    "environment GET /data/schema?table=": ("GET", None),
    "responder POST /checks/screening {party_id} -> 202 {operation_id}": ("POST", None),
    "responder POST /checks/identity {party_id} -> 202 {operation_id}": ("POST", None),
    "responder POST /checks/registry {owned_party_id} -> 202 {operation_id}": ("POST", None),
    BUSINESS_CHECK: ("POST", None),
    "responder GET /operations/{id}": ("GET", None),
}


def read_mapping(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return {row["tool"]: row for row in csv.DictReader(stream) if row["backend"] != "retired"}


def tool_route(tool, mapping, entities):
    if tool["tool_id"] == RULE_RUN and tool["backend"]["backend"] == "rlgym_rule_service":
        return "POST", None, RULE_RUN
    if tool.get("route_from_catalog"):
        backend = tool["backend"]
        return route_for({
            "tool": tool["tool_id"], "backend": backend["backend"],
            "tables": " ; ".join(backend["tables"]),
            "operations": " ; ".join(backend["operations"]),
            "savings_only": backend.get("savings_only", False),
        }, entities)
    return route_for(mapping[tool["tool_id"]], entities)


def route_for(mapping, entities):
    """Return only routes for which the service can enforce record ownership."""
    route = mapping["operations"]
    parts = route.split(" ; ")
    library = re.fullmatch(r"environment GET /library/([a-z]+)\?[a-z_]+=", route)
    if library and f"env.library_{library[1]}" in mapping["tables"].split(" ; "):
        return "GET", None, route
    if parts[0] in _SPECIAL_ROUTES:
        method, name = _SPECIAL_ROUTES[parts[0]]
        return method, name, parts[0]
    if route in _WORK_ACTIONS:
        return "POST", _WORK_ACTIONS[route], route
    if mapping["backend"] in {"fineract", "postgrest"}:
        from reads import READERS

        if mapping["tool"] in READERS:
            return "GET", None, mapping
    data_table = _DATA_TABLE.fullmatch(route)
    if mapping["backend"] == "fineract" and data_table:
        name, parent = data_table.groups()
        if mapping["tables"] == f"public.{name}":
            return "GET", None, (name, parent)
    satellite = _SATELLITE_ROUTE.fullmatch(route)
    if mapping["backend"] == "postgrest" and satellite:
        name, query, schema = satellite.groups()
        if name in _SATELLITE_TABLES and mapping["tables"] == f"{schema}.{name}":
            return "GET", None, (name, schema, query)
    if mapping["backend"] != "environment":
        return None
    if route in _CLOCK_ROUTES:
        return route.split()[1], None, route
    match = _LOCAL_ROUTE.match(route)
    if match is None:
        return None
    method, name = match.groups()
    entity = entities.get(name)
    if entity is None or mapping["tables"] != f"env.{name}":
        return None
    fields = {field["name"] for field in entity["fields"]}
    scope = _SCOPED_BY.get(name, "case_id")
    if scope not in fields or (scope != "case_id" and method != "GET"):
        return None
    return method, name, route


def scope_field(name):
    return _SCOPED_BY.get(name, "case_id")


def record_collection(tool_id, route):
    """Decision #109: the collection a bank read's records carry, as the readers name it: a curated Fineract read its
    tool's noun (`documents.list` -> documents), a Data Table or satellite read its table. None for the others (their
    collections are the environment's own, or they return no records)."""
    if route is None or route[0] != "GET" or route[1] is not None:
        return None
    target = route[2]
    if isinstance(target, dict):
        return tool_id.split(".", 1)[0]
    if isinstance(target, tuple):
        return target[0]
    return None


def record_source(route):
    """The table a bank read's records are rows of: a curated read's first table, a Data Table, a satellite table."""
    target = route[2] if route else None
    if isinstance(target, dict):
        return target["tables"].split(" ; ")[0]
    if isinstance(target, tuple) and len(target) == 2:
        return f"public.{target[0]}"
    if isinstance(target, tuple) and len(target) == 3:
        return f"{target[1]}.{target[0]}"
    return None


def output_properties(schema):
    properties = (schema or {}).get("properties", {})
    return properties.get("items", {}).get("items", {}).get("properties", properties)


def record_key(output_schema, route, primary_keys=None):
    """Decision #109: the output field that holds a record's own id, the `id` column of the table its records are rows
    of (an existing natural id, never a made-up one); for a satellite read, whose tables have no `id` column, its
    primary key as the bank model names it (decision #131). None when the read declares no such field."""
    source = record_source(route)
    if source is None:
        return None
    satellite = isinstance(route[2], tuple) and len(route[2]) == 3
    column = (primary_keys or {}).get(source, "id") if satellite else "id"
    names = [name for name, field in output_properties(output_schema).items()
             if field.get("x-source") == f"{source}.{column}"]
    return names[0] if len(names) == 1 else None
