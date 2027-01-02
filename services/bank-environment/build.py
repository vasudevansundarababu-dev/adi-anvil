"""Build the bank service offline and record the Docker image actually built."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from routing import RULE_RUN, output_properties, read_mapping, record_collection, record_key, tool_route

HERE = Path(__file__).resolve().parent
PYTHON_IMAGE = "sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e"
TAG = "rlgym-local/bank-environment:phase-c"

_NATIVE_READS = {
    "application.read": ("application", "application_id", ("application_id", "submitted_at")),
    "party.read": ("party", "party_id", ("party_id", "date_of_birth")),
    "relationships.list": ("relationships", "relationship_id",
                           ("relationship_id", "from_party_id", "to_party_id", "relationship_type")),
}


def native_collection(operation):
    name, key, query_fields = _NATIVE_READS[operation["tool_id"]]
    output = operation["output_schema"]["properties"]
    output = output.get("items", {}).get("items", {}).get("properties", output)
    fields = []
    for field, schema in output.items():
        if field.startswith("truth_") or schema.get("visibility") in {"private_reference", "private_rubric"}:
            continue
        kind = {"date": "date", "date-time": "datetime"}.get(schema.get("format"), schema.get("type"))
        fields.append({"name": field, "type": kind if kind not in (None, "array", "object") else "json",
                       **({"enum": schema["enum"]} if "enum" in schema else {})})
    paths = {field: output[field]["x-source"] for field in query_fields}
    table = paths[key].rsplit(".", 1)[0]
    if any(path.rsplit(".", 1)[0] != table for path in paths.values()):
        raise ValueError(f"Query projection for {name} must read from one source")
    return (
        {"name": name, "primary_key": [key], "fields": fields},
        {"collection": name, "source": table, "columns": {
            field: paths[field].rsplit(".", 1)[1] for field in paths
        }},
    )


def copy_catalogs(studio, schema, destination):
    curated_path = studio / "curated.v1.json"
    curated = json.loads(curated_path.read_bytes())
    curated_spec = json.loads((schema / "curated-tools.openapi.json").read_bytes())
    mapping = read_mapping(schema / "tool-api-mapping.csv")
    designed = {operation["operationId"] for path in curated_spec["paths"].values() for operation in path.values()}
    registered = {tool["tool_id"] for tool in curated["tools"]}
    if mapping.keys() != designed or designed != registered:
        raise ValueError("The active tool identities differ between Phase B and the Phase C tool mapping")
    for tool in curated["tools"]:
        entry = mapping[tool["tool_id"]]
        backing = tool["backend"]
        if (backing["operations"] != entry["operations"].split(" ; ")
                or backing["tables"] != entry["tables"].split(" ; ")
                or backing["backend"] != entry["backend"]):
            raise ValueError(f"The published route differs from the mapping for {tool['tool_id']}")
    for name in ("curated.v1.json", "raw.v2.json", "environment-schema.json"):
        shutil.copyfile(studio / name, destination / name)
    for path in studio.glob("curated.v*.json"):
        shutil.copyfile(path, destination / path.name)
    for name in ("curated-tools.openapi.json", "environment-service.openapi.json", "tool-api-mapping.csv"):
        shutil.copyfile(schema / name, destination / name)


def build(studio, schema, tag):
    source = HERE.parent / "backend/src"
    sys.path.insert(0, str(source))
    from anvil.rlgym.content_hash import content_sha256

    subprocess.run(["docker", "image", "inspect", PYTHON_IMAGE], stdout=subprocess.DEVNULL, check=True)
    with tempfile.TemporaryDirectory(prefix="rlgym-bank-image-") as work:
        context = Path(work)
        catalogs = context / "catalogs"
        catalogs.mkdir()
        copy_catalogs(studio, schema, catalogs)
        shutil.copyfile(source / "anvil/rlgym/content_hash.py", context / "content_hash.py")
        simulator = studio.parents[3] / "simulator/src/adi_simulator"
        models = context / "domain_models"
        models.mkdir()
        for name in ("sqlquery.py", "names.py"):
            shutil.copyfile(simulator / name, context / name)
        names = simulator / "domain_models" / "name-variants.v1.json"
        shutil.copyfile(names, models / names.name)
        for path in (simulator / "domain_models").glob("synthetic-bank.v*.json"):
            shutil.copyfile(path, models / path.name)
        for name in ("Dockerfile", "server.py", "fineract.py", "routing.py", "reads.py", "query_views.py"):
            shutil.copyfile(HERE / name, context / name)
        image = context / "image.id"
        subprocess.run([
            "docker", "build", "--pull=false", "--network=none", "--iidfile", str(image),
            "--build-arg", f"BANK_PYTHON_IMAGE={PYTHON_IMAGE}", "--tag", tag, str(context),
        ], check=True)
        digest = image.read_text().strip()
    inspected = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", tag], text=True,
    ).strip()
    if digest != inspected:
        raise ValueError("Docker's local image identity changed after the build")
    receipt = {
        "kind": "local_docker.receipt", "local_image_id": digest, "image": f"{tag}@{digest}",
        "pushed": False, "steps": [{"step": "build", "passed": True}, {"step": "digest", "passed": True}],
    }
    return {**receipt, "receipt_sha256": content_sha256(receipt)}


def _field_type(schema):
    kind = {"date": "date", "date-time": "datetime"}.get(schema.get("format"), schema.get("type"))
    return kind if kind in {"string", "integer", "number", "boolean", "date", "datetime"} else "json"


def record_collections(operations, routes, collections, primary_keys=None, named_keys=None):
    """Decision #109: give the collection of each bank read its key, so a record can be cited by it. The key is the
    field holding the id column of the table the records are rows of (routing.record_key), the first read's name for it;
    a later read that names the same column otherwise also serves it under the key's name. A read whose catalog entry
    names its record key (`record_key`, decision #142) uses that field. A collection the schema already declares keeps
    its own key; a read with no id field adds nothing."""
    declared = {row["name"] for row in collections}
    found = {}
    for operation in operations:
        route = routes.get(operation["tool_id"])
        name = record_collection(operation["tool_id"], route) if operation["effect"] == "read" else None
        own = (named_keys or {}).get(operation["tool_id"]) or record_key(operation["output_schema"], route, primary_keys)
        own = own if name and own in output_properties(operation["output_schema"]) else None
        if own is None or name in declared:
            continue
        entry = found.setdefault(name, {"name": name, "primary_key": [own], "fields": {}})
        properties = output_properties(operation["output_schema"])
        key = entry["primary_key"][0]
        if key != own:
            operation["output_schema"] = with_key(operation["output_schema"], key, own)
            properties = output_properties(operation["output_schema"])
        for field, schema in properties.items():
            if field.startswith("truth_") or schema.get("visibility") in {"private_reference", "private_rubric"}:
                continue
            entry["fields"].setdefault(field, {"name": field, "type": _field_type(schema)})
    for entry in found.values():
        collections.append({**entry, "fields": list(entry["fields"].values())})


def with_key(output_schema, key, own):
    """The output schema with `key` beside `own`: the same source column, under the collection's key name."""
    schema = json.loads(json.dumps(output_schema))
    properties = output_properties(schema)
    properties[key] = dict(properties[own])
    return schema


def bank_primary_keys(studio, catalog):
    """{schema.table: primary key column} of the bank model the catalog reads, for the tables whose key is one column."""
    name, _, version = catalog.get("read_model", catalog["model"]).partition("@")
    path = studio.parents[3] / "simulator/src/adi_simulator/domain_models" / f"{name}.v{version}.json"
    if not path.is_file():
        return {}
    model = json.loads(path.read_bytes())
    return {f"{entity['schema']}.{entity['table']}": entity["primary_key"] for entity in model["entities"]
            if "schema" in entity and "table" in entity and isinstance(entity.get("primary_key"), str)}


def catalog_spec(studio, schema, version=1):
    """Record only operations whose mapped routes the image can serve."""
    catalog = json.loads((studio / f"curated.v{version}.json").read_bytes())
    definitions = json.loads((studio / "environment-schema.json").read_bytes())["entities"]
    entities = {entity["table"]: entity for entity in definitions}
    mapping = read_mapping(schema / "tool-api-mapping.csv")
    operations, used, routes = [], {"case"}, {}
    for tool in catalog["tools"]:
        route = tool_route(tool, mapping, entities)
        routes[tool["tool_id"]] = route
        if route is None:
            if catalog.get("project_scoped_reads"):
                raise ValueError(f"No case-scoped route for {tool['tool_id']}")
            continue
        method, name, _ = route
        body = (tool.get("request_body") or {}).get("content", {}).get("application/json", {}).get("schema", {})
        parameters = tool["parameters"]
        inputs = {
            **body, "type": "object", "additionalProperties": False,
            "properties": {**body.get("properties", {}), **{p["name"]: p["schema"] for p in parameters}},
            "required": sorted(set(body.get("required", ())) | {p["name"] for p in parameters if p.get("required")}),
        }
        operations.append({
            "tool_id": tool["tool_id"], "operation_id": tool["tool_id"],
            "effect": "read" if method == "GET" or route[2] == RULE_RUN else "write",
            "collections": [name] if name else [],
            "input_schema": inputs, "output_schema": tool["output_schema"],
        })
        if name:
            used.add(name)

    collections = []
    for name in sorted(used):
        entity = entities[name]
        key = entity["primary_key"]
        fields = [{k: field[k] for k in ("name", "type") if k in field} for field in entity["fields"]]
        collections.append({"name": name, "primary_key": key if isinstance(key, list) else [key], "fields": fields})
    query = next((op for op in operations if op["tool_id"] == "data.query"), None)
    projections = []
    for operation in operations:
        if operation["effect"] == "read" and operation["tool_id"] in _NATIVE_READS:
            collection, projection = native_collection(operation)
            collections.append(collection)
            operation["collections"] = [collection["name"]]
            projections.append(projection)
    # Decision #131: a case-scoped catalog also keys its satellite reads' collections by their primary key.
    primary_keys = bank_primary_keys(studio, catalog) if catalog.get("project_scoped_reads") else None
    named_keys = {tool["tool_id"]: tool["record_key"] for tool in catalog["tools"] if tool.get("record_key")}
    record_collections(operations, routes, collections, primary_keys, named_keys)
    if query is not None:
        # The scoped form view identifies the owning savings account by its external reference.
        model = json.loads((studio.parents[3] / "simulator/src/adi_simulator/domain_models"
                            / "synthetic-bank.v1.json").read_bytes())
        form = next(entity for entity in model["entities"] if entity["table"] == "dt_application_form")
        key = form["primary_key"]
        registration = next(field for field in form["fields"] if field["name"] == "registration_type")
        collections.append({"name": form["name"], "primary_key": [key], "fields": [
            {"name": key, "type": "string"}, {"name": registration["name"], "type": registration["type"]},
        ]})
        projections.append({"collection": form["name"], "source": f"{form['schema']}.{form['table']}",
                            "columns": {key: key, registration["name"]: registration["name"]}})
        query["query_projections"] = projections
    return f"{catalog['model']}/{catalog['version']}", {
        "schema_version": "adi.utility.environment.v2", "key": catalog.get("key", "bank-tools"),
        "title": catalog.get("label", "Bank tools") if "key" in catalog else "Bank tools",
        "input": {"record_type": "case", "input_contract": {"type": "object"}},
        "schema": {"collections": collections}, "operations": operations,
        "runtime": {
            "protocol": "openenv.v1", "runtime_profile": "sandbox",
            "adapter": {"id": "openenv", "version": "1"}, "cpu": 1, "memory_mb": 512,
            "episode_limits": {}, "isolation": "per_episode", "network_policy": "allowlist",
            "health_check": {"path": "/healthz"},
        },
        "reset": {
            "strategy": "new_episode", "verify": [],
            "steps": ["seal_evidence", "stop_instance", "clear_writable_state", "clear_pending_work", "verify_readiness"],
        },
        "deployment": {"engine_id": "adi-bank-environment", "engine_version": "1.0.0"},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studio-catalogs", type=Path, required=True)
    parser.add_argument("--schema-api", type=Path, required=True)
    parser.add_argument("--tag", default=TAG)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--studio-record", type=Path)
    parser.add_argument("--catalog-version", type=int, default=1)
    args = parser.parse_args()
    receipt = build(args.studio_catalogs, args.schema_api, args.tag)
    with args.receipt.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")
    if args.studio_record:
        catalog, spec = catalog_spec(args.studio_catalogs, args.schema_api, args.catalog_version)
        with args.studio_record.open("x", encoding="utf-8") as stream:
            json.dump({"build_receipt": receipt, "port": 8080, "catalogs": {catalog: {"spec": spec}}}, stream, indent=2)
            stream.write("\n")


if __name__ == "__main__":
    main()
