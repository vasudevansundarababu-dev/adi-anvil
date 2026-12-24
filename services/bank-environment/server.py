"""OpenEnv transport for an isolated bank environment."""

import json
import os
import re
import sqlite3
from datetime import date, datetime, timezone
from functools import cached_property
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from uuid import uuid4

from content_hash import content_sha256
from fineract import Fineract, check_gl

PAGE_SIZE = 50
ROOT = Path("/run/bank")
ENGINE_ID = "adi-bank-environment"
_TRANSITION = re.compile(r".+ \{([a-z_]+): ([a-z_]+)\}$")
_PROBE_CASE = re.compile(r"probe-[a-f0-9]{32}")


class Refused(ValueError):
    pass


def read_json(path):
    return json.loads(path.read_bytes())


def clock_value(text):
    if "T" not in text:
        return datetime.combine(date.fromisoformat(text), datetime.min.time(), timezone.utc)
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class Bank:
    def __init__(self, config):
        self.config = config
        self.generation = 0
        self.episode = None
        self.spec = None
        self.rows = sqlite3.connect(":memory:")
        self.rows.execute("CREATE TABLE records (collection TEXT, body TEXT)")
        if config:
            for path in sorted((ROOT / "environment").glob("env.*.jsonl")):
                name = path.name.removeprefix("env.").removesuffix(".jsonl")
                for line in path.read_bytes().splitlines():
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("Invalid environment record")
                    self.rows.execute("INSERT INTO records VALUES (?, ?)", (name, json.dumps(row)))
        self.rows.commit()
        self.rows.execute("SAVEPOINT episode")
        self.api = Fineract(
            config["fineract_url"], config["tenant"], config["username"], config["password"]
        ) if config else None

    @cached_property
    def catalog(self):
        file = Path(__file__).with_name("catalogs") / "curated.v1.json"
        document = read_json(file)
        if self.config and (document["model"], document["version"]) != (
            self.config["catalog_id"], self.config["catalog_version"]
        ):
            raise ValueError("The requested catalog version is unavailable")
        return {entry["tool_id"]: entry for entry in document["tools"]}

    def ready(self):
        return {"ready": True, **({"environment_service": {
            "id": ENGINE_ID, "catalog_id": self.config["catalog_id"],
            "catalog_version": self.config["catalog_version"],
        }} if self.config else {})}

    def reset(self, content):
        selected, echo = {}, {}
        for name, value in content.items():
            if name in {"environment_spec", "case", "library_revision"}:
                digest = content_sha256(value["body"])
                if digest != value["sha256"]:
                    raise Refused("content_digest_mismatch")
                echo[name] = digest
            elif name == "profiles":
                echo[name] = [content_sha256(profile["body"]) for profile in value]
                if echo[name] != [profile["sha256"] for profile in value]:
                    raise Refused("profile_digest_mismatch")
            elif name in {"clock", "procedure", "refuse"}:
                echo[name] = content_sha256(value)
            else:
                raise Refused("unsupported_reset_member")

        spec = content["environment_spec"]["body"]
        if spec["deployment"]["engine_id"] != ENGINE_ID:
            raise Refused("engine_mismatch")
        for operation in spec["operations"]:
            tool = self.catalog.get(operation["tool_id"])
            if tool is None:
                raise Refused("unknown_catalog_tool")
            selected[operation["operation_id"]] = operation, tool
        case = content["case"]["body"]
        subject = case["subject"]
        if subject["collection"] != "case" or subject["id_field"] != "case_id":
            raise Refused("invalid_case_subject")
        self.rows.execute("ROLLBACK TO episode")
        self.spec = None
        case_id = subject["id"]
        if self.config is None:
            if not _PROBE_CASE.fullmatch(case_id) or content["case"]["id"] != case_id:
                raise Refused("isolated_bank_required")
            self.rows.executemany("INSERT INTO records VALUES (?, ?)", [
                (name, json.dumps({**record, "case_id": case_id}))
                for name, records in case["collections"].items() for record in records
            ])
        source = self.collection("case", case_id=case_id)
        if len(source) != 1:
            raise Refused("case_outside_snapshot")
        when = ((content.get("clock") or {}).get("now") or source[0].get("clock_now")
                or (self.config or {}).get("bank_clock") or "2026-06-10")
        self.clock = clock_value(when)
        self.case_id = case_id
        self.episode = uuid4().hex
        self.generation += 1
        self.spec, self.selected = spec, selected
        self.refuse = content.get("refuse") or []
        self.procedure = content.get("procedure") or {}
        self.sequence = 0
        self.writes = 0
        return {"observation": {**self.ready(), "reset_generation": self.generation,
                                "episode_id": self.episode},
                "content": {f"{name}_sha256": value for name, value in echo.items()}}

    def collection(self, name, *, case_id=None):
        records = self.rows.execute(
            "SELECT body FROM records WHERE collection=? AND json_extract(body, '$.case_id')=?",
            (name, self.case_id if case_id is None else case_id),
        )
        return [json.loads(body) for (body,) in records]

    def visible(self, row):
        return all(
            not row.get(field) or clock_value(row[field]) <= self.clock
            for field in ("available_at", "visible_from", "opened_on", "raised_at", "booked_at")
        )

    def project(self, name, row, schema):
        if row.get("access_scope") == "restricted":
            safe = {"evidence_id", "case_id", "kind", "dated_on", "access_scope", "available_at"}
            row = {key: value for key, value in row.items() if key in safe}
        output = {}
        for key, field in schema.get("properties", {}).items():
            source = field.get("x-source", f"env.{name}.{key}")
            prefix = f"env.{name}."
            if source.startswith(prefix) and source[len(prefix):] in row:
                output[key] = row[source[len(prefix):]]
        return output

    def step(self, request):
        generation = request.get("reset_generation", self.generation if self.config is None else None)
        if self.spec is None or generation != self.generation:
            raise Refused("wrong_reset_generation")
        action = request["action"]
        identifier, arguments = action["operation_id"], action.get("arguments") or {}
        self.sequence += 1
        try:
            if identifier not in self.selected or identifier in self.refuse:
                raise Refused("outside_task_scope")
            operation, tool = self.selected[identifier]
            result = self.dispatch(operation, tool, arguments)
            status = "completed"
        except Refused as error:
            status, result = "refused", {"status": "denied", "reason": str(error)}
        return {"observation": {"state": status, "output": result, "sequence": self.sequence,
                                "record": {"applied": status == "completed", "authorized": status == "completed"},
                                "reset_generation": self.generation, "episode_id": self.episode},
                "done": False}

    def dispatch(self, operation, tool, arguments):
        inputs = operation["input_schema"]
        properties = inputs.get("properties", {})
        if set(arguments) - set(properties) or set(inputs.get("required", [])) - set(arguments):
            raise Refused("invalid_tool_arguments")
        if "case_id" in arguments and arguments["case_id"] != self.case_id:
            raise Refused("outside_task_scope")
        backing = tool["backend"]
        tables = backing["tables"]
        if backing["backend"] != "environment" or len(tables) != 1 or not tables[0].startswith("env."):
            raise Refused("backend_operation_unavailable")
        name = tables[0].split(".", 1)[1]
        _, method, route = backing["operations"][0].split(" ", 2)
        if not route.startswith((f"/records/{name}", f"/work/{name}")):
            raise Refused("backend_operation_unavailable")
        schema = tool["output_schema"]
        if method in ("POST", "PATCH") and operation["effect"] in ("write", "update", "create"):
            row = self.write(name, method, route, arguments)
            self.writes += 1
            return {"collection": name, "records": [self.project(name, row, schema)]}
        if method != "GET" or operation["effect"] != "read":
            raise Refused("backend_operation_unavailable")
        rows = [row for row in self.collection(name) if self.visible(row)]
        for key, value in arguments.items():
            if key in ("page", "from", "to"):
                continue
            if not any(key in item for item in rows):
                return {"collection": name, "records": []}
            rows = [row for row in rows if row.get(key) == value]
        for key, comparison in (("from", lambda value, bound: value >= bound),
                                ("to", lambda value, bound: value <= bound)):
            if key in arguments:
                bound = clock_value(arguments[key])
                rows = [row for row in rows if row.get("opened_on") and comparison(clock_value(row["opened_on"]), bound)]
        rows.sort(key=lambda row: row.get("opened_on") or row.get("available_at") or "", reverse=True)
        page = arguments.get("page", 1)
        if type(page) is not int or page < 1:
            raise Refused("invalid_page")
        items = schema.get("properties", {}).get("items", {}).get("items")
        if not items and any(row.get("access_scope") == "restricted" for row in rows):
            raise Refused("restricted_evidence")
        offset = (page - 1) * PAGE_SIZE
        return {"collection": name, "records": [
            self.project(name, row, items or schema) for row in rows[offset:offset + PAGE_SIZE]
        ], **({"next_page": page + 1 if len(rows) > offset + PAGE_SIZE else None} if items else {})}

    def write(self, name, method, route, arguments):
        definition = next((item for item in self.spec["schema"]["collections"] if item["name"] == name), None)
        if definition is None or len(definition["primary_key"]) != 1:
            raise Refused("write_collection_unavailable")
        identity = definition["primary_key"][0]
        for field in ("evidence_id", "evidence_ids"):
            if field in arguments:
                visible = {row["evidence_id"] for row in self.collection("evidence_item")
                           if self.visible(row) and row.get("access_scope") == "permitted"}
                value = arguments[field]
                requested = [value] if field == "evidence_id" else value
                if not isinstance(requested, list) or any(
                        not isinstance(item, str) or item not in visible for item in requested):
                    raise Refused("outside_evidence_scope")
        if method == "POST":
            row = {**arguments, "case_id": self.case_id, identity: uuid4().hex}
            self.rows.execute("INSERT INTO records VALUES (?, ?)", (name, json.dumps(row)))
        else:
            transition = _TRANSITION.fullmatch(route)
            current = next((row for row in self.collection(name)
                            if row.get(identity) == arguments.get(identity)), None)
            if not transition or current is None or not self.visible(current):
                raise Refused("outside_task_scope")
            field, value = transition.groups()
            row = {**current, field: value}
            self.rows.execute("UPDATE records SET body=? WHERE collection=? AND body=?",
                              (json.dumps(row), name, json.dumps(current)))
        return row

    def state(self):
        collections = {}
        for item in self.spec["schema"]["collections"]:
            if item.get("visibility") in ("private_reference", "private_rubric"):
                continue
            keys = {field["name"]: field for field in item["fields"]
                    if field.get("visibility") not in ("private_reference", "private_rubric")}
            name = item["name"]
            collections[name] = [
                self.project(name, row, {"properties": keys}) for row in self.collection(name) if self.visible(row)
            ]
        return {"collections": collections, "reset_generation": self.generation,
                "state_sha256": content_sha256(collections), "clock_now": self.clock.isoformat(),
                "writes": self.writes, "pending": 0}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, status, body):
        data = json.dumps(body, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        bank = self.server.bank
        if self.path in ("/healthz", "/readyz"):
            self.respond(200, bank.ready())
        elif self.path == "/state" and bank.spec is not None:
            self.respond(200, bank.state())
        elif self.path == "/operations" and bank.spec is not None:
            self.respond(200, {"operations": bank.spec["operations"]})
        else:
            self.respond(404, {"code": "not_found"})

    def do_POST(self):
        bank = self.server.bank
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 16 * 1024 * 1024:
                raise Refused("invalid_request_size")
            data = json.loads(self.rfile.read(size))
            if self.path == "/reset":
                self.respond(200, bank.reset(data["content"]))
            elif self.path == "/step":
                self.respond(200, bank.step(data))
            else:
                self.respond(404, {"code": "not_found"})
        except Refused as error:
            self.respond(409, {"code": str(error)})
        except (TypeError, KeyError, ValueError):
            self.respond(422, {"code": "invalid_bank_request"})


def main():
    config = read_json(ROOT / "session.json") if (ROOT / "session.json").is_file() else None
    bank = Bank(config)
    bank.catalog  # Validate the selected catalog before readiness.
    if bank.api:
        bank.api.wait()
        check_gl(bank.api, config)
    with HTTPServer(("127.0.0.1", int(os.environ.get("BANK_PORT", "8080"))), Handler) as server:
        server.bank = bank
        server.serve_forever()


if __name__ == "__main__":
    main()
