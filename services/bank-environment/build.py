"""Build the bank service offline and record the Docker image actually built."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from routing import read_mapping, route_for

HERE = Path(__file__).resolve().parent
PYTHON_IMAGE = "sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e"
TAG = "rlgym-local/bank-environment:phase-c"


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
        for name in ("name-variants.v1.json", "synthetic-bank.v1.json"):
            shutil.copyfile(simulator / "domain_models" / name, models / name)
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


def catalog_spec(studio, schema):
    """Record only operations whose mapped routes the image can serve."""
    catalog = json.loads((studio / "curated.v1.json").read_bytes())
    definitions = json.loads((studio / "environment-schema.json").read_bytes())["entities"]
    entities = {entity["table"]: entity for entity in definitions}
    mapping = read_mapping(schema / "tool-api-mapping.csv")
    operations, used = [], {"case"}
    for tool in catalog["tools"]:
        route = route_for(mapping[tool["tool_id"]], entities)
        if route is None:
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
            "effect": "read" if method == "GET" else "write", "collections": [name] if name else [],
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
    return f"{catalog['model']}/{catalog['version']}", {
        "schema_version": "adi.utility.environment.v2", "key": "bank-tools", "title": "Bank tools",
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
    args = parser.parse_args()
    receipt = build(args.studio_catalogs, args.schema_api, args.tag)
    with args.receipt.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")
    if args.studio_record:
        catalog, spec = catalog_spec(args.studio_catalogs, args.schema_api)
        with args.studio_record.open("x", encoding="utf-8") as stream:
            json.dump({"build_receipt": receipt, "port": 8080, "catalogs": {catalog: {"spec": spec}}}, stream, indent=2)
            stream.write("\n")


if __name__ == "__main__":
    main()
