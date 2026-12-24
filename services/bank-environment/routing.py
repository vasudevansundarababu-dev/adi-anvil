"""Compile supported dispatch from the published catalog and the API mapping."""

import csv
import re


_LOCAL_ROUTE = re.compile(
    r"environment (GET|POST|PATCH) /(?:records|work)/([a-z_][a-z_0-9]*)(?=[/? ]|$)"
)
_CLOCK_ROUTES = {"environment GET /clock/now", "environment POST /clock/wait"}
_DATA_TABLE = re.compile(
    r"getDatatableEntries GET /v1/datatables/\{datatable\}/\{apptableId\}"
    r" \(datatable=(dt_[a-z_0-9]+), apptableId=(client|savings account) id\)"
)
_SATELLITE_ROUTE = re.compile(r"PostgREST GET /([a-z_]+)\?([^ ]+) \(schema (compliance)\)")
_SATELLITE_TABLES = {"monitoring_scenario", "prior_filing", "risk_rating_history"}
_SCOPED_BY = {
    "queue": "entity_id",
    "form_field": "application_id",
    "document_image": "application_id",
}


def read_mapping(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return {row["tool"]: row for row in csv.DictReader(stream) if row["backend"] != "retired"}


def route_for(mapping, entities):
    """Return only routes for which the service can enforce record ownership."""
    route = mapping["operations"]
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
