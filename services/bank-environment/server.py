"""OpenEnv transport for an isolated bank environment."""

import json
import os
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from functools import cached_property
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socket import AF_UNIX, SOCK_STREAM, socket
from urllib.error import URLError
from urllib.parse import parse_qsl, urlencode
from urllib.request import Request, urlopen
from uuid import uuid4
from zoneinfo import ZoneInfo

from content_hash import content_sha256
from fineract import Fineract, check_gl
from query_views import fact_records, library_rows, run_query, schema_for
from reads import BankReads, BusinessCheckRetry, Refused
from routing import (BUSINESS_CHECK, BUSINESS_CHECK_PATH, RULE_RUN, output_properties, read_mapping, record_collection,
                     record_key, scope_field, tool_route)

PAGE_SIZE = 50
ROOT = Path("/run/bank")
ENGINE_ID = "adi-bank-environment"
RULE_SOCKET = "/tmp/adi-rule.sock"
_TRANSITION = re.compile(r".+ \{([a-z_]+): ([a-z_]+)\}$")
_PROBE_CASE = re.compile(r"probe-[a-f0-9]{32}")
# Columns that name a party or an application by its external reference. A template's reads list the facts a step
# uses, not the keys that lead to them; a scoped read also serves these, but only where the value names one of the
# case's own parties or its application, so a reader can learn who is on the case and reach each party's records.
_CASE_REFERENCE = re.compile(
    r"public\.(?:m_client\.external_id|m_savings_account\.external_id"
    r"|[a-z_0-9]+\.(?:client_id|related_client_id|signer_client_id|savings_account_id))"
)
_EVENT_TIMES = (
    "available_at", "visible_from", "opened_on", "raised_at", "booked_at", "booking_date",
    "dated_on", "effective_from", "received_at", "submitted_at", "sent_at", "check_date",
    "hit_date", "signed_at", "filed_at",
    "acknowledged_at", "accepted_at", "decided_at", "run_at", "listed_on", "as_of",
    "issued_on", "issuance_date", "submittedon_date", "activatedon_date", "transaction_date",
    "txn_time", "transaction_time", "value_date", "release_at", "released_at", "designated_on",
    "valid_from", "retrieved_on", "signed_on", "verified_on", "recorded_on", "trigger_event_on",
)


def read_json(path):
    return json.loads(path.read_bytes())


class RuleUnavailable(RuntimeError):
    pass


class RuleCallback(HTTPConnection):
    def connect(self):
        self.sock = socket(AF_UNIX, SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(RULE_SOCKET)


def run_rule(episode_id, arguments):
    if episode_id is None:
        raise RuleUnavailable
    client = RuleCallback("localhost", timeout=25)
    try:
        envelope = {"episode_id": episode_id, "tool": RULE_RUN, "request": arguments}
        client.request("POST", "/rule.run", json.dumps(envelope), {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            raise RuleUnavailable
        reply = json.loads(response.read(4097))
    except (OSError, HTTPException, ValueError):
        raise RuleUnavailable from None
    finally:
        client.close()
    if isinstance(reply, dict):
        if (reply.keys() == {"evaluation_id", "result"}
                and isinstance(reply["evaluation_id"], str) and reply["evaluation_id"]
                and reply["result"] in ("pass", "fail", "missing_information", "not_applicable")):
            return reply
        if (reply.keys() == {"refused", "message"} and isinstance(reply["message"], str)
                and reply["refused"] in ("unpinned_version", "unknown_rule", "no_version", "bad_inputs")):
            return reply
    raise RuleUnavailable


def library_match(row, key, value):
    """A library read's filter. `step` (decision #106) keeps the rows whose Setup steps include that step, by name or by
    rule.run step key; every other argument is equality on the row's field."""
    if key == "step":
        return any(isinstance(step, dict) and value in (step.get("name"), step.get("key"))
                   for step in row.get("steps") or ())
    return row.get(key) == value


def clock_value(text, zone=timezone.utc):
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=zone)


def field_value(value, schema):
    if schema.get("format") == "date" and isinstance(value, list) and len(value) == 3:
        return date(*value).isoformat()
    if isinstance(value, dict) and {"id", "code", "value"} <= value.keys():
        return value["code"]
    if schema.get("type") == "string" and type(value) is int:
        return str(value)
    return value


class Bank:
    def __init__(self, config, *, probe_catalog=None):
        self.config = config
        self.probe_catalog = probe_catalog
        self.generation = 0
        self.episode = None
        self.spec = None
        self.read_scope = None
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
    def entities(self):
        file = Path(__file__).with_name("catalogs") / "environment-schema.json"
        return {entity["table"]: entity for entity in read_json(file)["entities"]}

    @property
    def catalog_pin(self):
        if self.config:
            return self.config["catalog_id"], self.config["catalog_version"]
        return self.probe_catalog

    @cached_property
    def catalog_document(self):
        return self.load_catalog(self.catalog_pin)

    @staticmethod
    def load_catalog(pin):
        version = pin[1] if pin else 1
        if type(version) is not int or version < 1:
            raise Refused("catalog_unavailable")
        file = Path(__file__).with_name("catalogs") / f"curated.v{version}.json"
        try:
            document = read_json(file)
        except FileNotFoundError:
            raise Refused("catalog_unavailable") from None
        if pin and (document["model"], document["version"]) != pin:
            raise Refused("catalog_unavailable")
        return document

    def catalog_bindings(self, document):
        mapping = read_mapping(Path(__file__).with_name("catalogs") / "tool-api-mapping.csv")
        return {
            entry["tool_id"]: (entry, tool_route(entry, mapping, self.entities))
            for entry in document["tools"]
        }

    @cached_property
    def catalog(self):
        return self.catalog_bindings(self.catalog_document)

    @cached_property
    def fact_catalog(self):
        pin = self.catalog_document.get("fact_reader_catalog")
        if not pin:
            return self.catalog
        return {**self.catalog_bindings(self.load_catalog(tuple(pin))), **self.catalog}

    @property
    def bank_model(self):
        return self.catalog_document.get("read_model", self.catalog_document["model"])

    def ready(self):
        pin = self.catalog_pin
        return {"ready": True, **({"environment_service": {
            "id": ENGINE_ID, "catalog_id": pin[0], "catalog_version": pin[1],
        }} if pin else {})}

    def reset(self, content, *, rule_episode_id=None):
        self.rule_episode_id = None
        if rule_episode_id is not None and (
            not isinstance(rule_episode_id, str) or not rule_episode_id
            or RULE_RUN not in self.catalog
        ):
            raise Refused("invalid_rule_episode")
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
            elif name in {"clock", "procedure", "refuse", "read_scope"}:
                echo[name] = content_sha256(value)
            else:
                raise Refused("unsupported_reset_member")

        spec = content["environment_spec"]["body"]
        if spec["deployment"]["engine_id"] != ENGINE_ID:
            raise Refused("engine_mismatch")
        catalog = self.catalog
        for operation in spec["operations"]:
            binding = catalog.get(operation["tool_id"])
            if binding is None:
                raise Refused("unknown_catalog_tool")
            if binding[1] is None:
                raise Refused("backend_operation_unavailable")
            selected[operation["operation_id"]] = operation, *binding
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
        paths = content.get("read_scope")
        if "read_scope" in content and (
            not isinstance(paths, list) or not all(
                isinstance(path, str) and re.fullmatch(r"[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+", path)
                for path in paths
            )
        ):
            raise Refused("invalid_read_scope")
        self.read_scope = None if paths is None else frozenset(paths)
        self.scope = {"case_id": case_id}
        source = self.collection("case")
        if len(source) != 1:
            raise Refused("case_outside_snapshot")
        self.scope = {**source[0], "case_id": case_id}
        clock = content.get("clock") or {}
        when = (clock.get("now") or source[0].get("clock_now")
                or (self.config or {}).get("bank_clock") or "2026-06-10")
        self.zone = ZoneInfo(clock.get("time_zone") or (self.config or {}).get("time_zone") or "UTC")
        self.clock = clock_value(when, self.zone)
        self.horizon = clock_value(clock["horizon"], self.zone) if clock.get("horizon") else None
        self.case_id = case_id
        self.episode = uuid4().hex
        self.generation += 1
        self.spec, self.selected = spec, selected
        self.refuse = content.get("refuse") or []
        self.procedure = content.get("procedure") or {}
        self.sequence = 0
        self.writes = 0
        self.checks = {}
        self.library = content.get("library_revision", {}).get("body") or {}
        self.rule_episode_id = rule_episode_id
        return {"observation": {**self.ready(), "reset_generation": self.generation,
                                "episode_id": self.episode},
                "content": {f"{name}_sha256": value for name, value in echo.items()}}

    def allowed_columns(self, table):
        if self.read_scope is None:
            return None
        return {path.rsplit(".", 1)[1] for path in self.read_scope if path.rsplit(".", 1)[0] == table}

    def require_reads(self, *, tables=(), paths=()):
        if self.read_scope is None:
            return
        if any(not self.allowed_columns(table) for table in tables) or not set(paths) <= self.read_scope:
            raise Refused("outside_task_scope")

    def require_tool_scope(self, tool, binding):
        method, name, route = binding
        if self.read_scope is None or route in (
            "environment POST /data/query", "environment GET /data/schema?table=",
        ):
            return
        tables = set()
        if isinstance(route, dict):
            tables.update(route["tables"].split(" ; "))
        elif isinstance(route, tuple):
            tables.add(f"{route[1] if len(route) == 3 else 'public'}.{route[0]}")
        elif name and method == "GET":
            tables.add(f"env.{name}")
            if name == "report":
                tables.add("env.approval_record")
        elif isinstance(route, str) and route.startswith("environment GET /library/"):
            tables.add("env.library_" + route.split("/library/", 1)[1].split("?", 1)[0])
        elif route == "environment POST /screening/name":
            tables.add("compliance.watchlist_entry")
        elif route == BUSINESS_CHECK:
            tables.add("public.dt_kyc_check")
        elif isinstance(route, str) and route.startswith("responder POST /checks/"):
            kind = route.split("/checks/", 1)[1].split()[0]
            tables.add("public." + {
                "screening": "dt_screening_hit", "identity": "dt_kyc_check", "registry": "dt_ownership_link",
            }[kind])
        schema = tool["result_schema"] if route == BUSINESS_CHECK else tool["output_schema"]
        properties = schema.get("properties", {})
        if "items" in properties:
            properties = properties["items"].get("items", {}).get("properties", {})
        paths = {
            item.get("x-source", f"env.{name}.{key}" if name else "")
            for key, item in properties.items()
        }
        paths = {path for path in paths if re.fullmatch(r"\w+\.\w+\.\w+", path)}
        if method == "GET" or tables:
            # Case links are authorization metadata unless a tool actually returns their fields.
            tables.discard("env.case_record")
            self.require_reads(tables=tables, paths=paths)

    def collection(self, name):
        field = scope_field(name)
        value = self.scope.get(field)
        if not isinstance(value, str) or not value:
            return []
        records = self.rows.execute(
            "SELECT body FROM records WHERE collection=? AND json_extract(body, ?)=?",
            (name, f"$.{field}", value),
        )
        return [json.loads(body) for (body,) in records]

    def visible(self, row):
        return all(
            not row.get(field) or clock_value(row[field], self.zone) <= self.clock
            for field in _EVENT_TIMES
        )

    def event_time(self, row):
        dates = (clock_value(row[field], self.zone) for field in _EVENT_TIMES if row.get(field))
        return max(dates, default=datetime.min.replace(tzinfo=timezone.utc))

    @staticmethod
    def restricted(name, row):
        return (row.get("access_scope") == "restricted"
                or (name == "evidence_item" and row.get("access_scope") != "permitted"))

    def project(self, name, row, schema):
        if self.restricted(name, row):
            safe = {"kind", "dated_on"}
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
            operation, tool, route = self.selected[identifier]
            result = self.dispatch(operation, tool, route, arguments)
            status = "completed"
        except BusinessCheckRetry as error:
            status = "refused"
            result = {"status": "denied", "reason": error.code, "http_status": error.status}
        except Refused as error:
            status, result = "refused", {"status": "denied", "reason": str(error)}
        return {"observation": {"state": status, "output": result, "sequence": self.sequence,
                                "record": {"applied": status == "completed", "authorized": status == "completed"},
                                "reset_generation": self.generation, "episode_id": self.episode},
                "done": False}

    def dispatch(self, operation, tool, binding, arguments):
        if binding[2] == RULE_RUN:
            if operation["effect"] != "read":
                raise Refused("backend_operation_unavailable")
            return run_rule(self.rule_episode_id, arguments)
        inputs = operation["input_schema"]
        properties = inputs.get("properties", {})
        if set(arguments) - set(properties) or set(inputs.get("required", [])) - set(arguments):
            raise Refused("invalid_tool_arguments")
        expected_types = {"string": (str,), "integer": (int,), "number": (int, float),
                          "boolean": (bool,), "array": (list,), "object": (dict,)}
        for key, value in arguments.items():
            field = properties[key]
            expected = expected_types.get(field.get("type"))
            if expected and type(value) not in expected:
                raise Refused("invalid_tool_arguments")
            if "enum" in field and value not in field["enum"]:
                raise Refused("invalid_tool_arguments")
        schema = tool["output_schema"]
        method, name, route = binding
        references = set()
        keys = self.record_keys(tool, binding)
        if (self.read_scope is not None and self.catalog_document.get("project_scoped_reads")
                and method == "GET" and (isinstance(route, (dict, tuple)) or name)):
            scoped = self.with_fields(
                self.scoped_output(schema, collection=name, derived_scope=tool.get("derived_scope")), keys)
            schema = self.with_fields(
                self.scoped_output(schema, collection=name, derived_scope=tool.get("derived_scope"), references=True),
                keys)
            references = set(self.output_fields(schema)) - set(self.output_fields(scoped))
        else:
            self.require_tool_scope(tool, binding)
            schema = self.with_fields(schema, keys)
        result = self.serve(operation, tool, binding, schema, arguments)
        return self.case_references(result, references) if references else result

    def record_keys(self, tool, binding):
        """Decision #109: {field: definition} for the key the environment's schema declares for the collection of this
        bank read's records. The key is served beside the fields the read scope allows (it is the row's own id and
        opens no other read), so every record can be cited by it. A read whose own name for the id column differs
        serves it under the key's name too. {} for a spec that declares no key for the collection (older specs)."""
        collection = record_collection(tool["tool_id"], binding)
        if collection is None:
            return {}
        declared = next((row for row in ((self.spec or {}).get("schema") or {}).get("collections", [])
                         if row.get("name") == collection), None)
        if declared is None:
            return {}
        properties = output_properties(tool["output_schema"])
        own = record_key(tool["output_schema"], binding)
        keys = {}
        for key in declared.get("primary_key") or ():
            if key in properties:
                keys[key] = properties[key]
            elif own is not None:
                keys[key] = properties[own]
        return keys

    @staticmethod
    def with_fields(schema, fields):
        if not fields:
            return schema
        properties = schema.get("properties", {})
        items = properties.get("items")
        if items is not None and "items" in items:
            return {**schema, "properties": {**properties, "items": {
                **items, "items": Bank.with_fields(items["items"], fields)}}}
        return {**schema, "properties": {**properties, **fields}}

    @staticmethod
    def output_fields(schema):
        properties = schema.get("properties", {})
        return properties.get("items", {}).get("items", {}).get("properties", properties)

    def case_references(self, result, names):
        """Keep a reference field added beside the read scope only where it names the case's own party or application."""
        known = BankReads(self).parties() | {self.scope.get("application_id")}
        records = [result, *(row for key in ("records", "items") for row in result.get(key) or ())]
        for record in records:
            if isinstance(record, dict):
                for field in names & record.keys():
                    if not isinstance(record[field], str) or record[field] not in known:
                        del record[field]
        return result

    def serve(self, operation, tool, binding, schema, arguments):
        method, name, route = binding
        if "case_id" in arguments and arguments["case_id"] != self.case_id:
            raise Refused("outside_task_scope")
        effect = "read" if method == "GET" else "write"
        if operation["effect"] != effect:
            raise Refused("backend_operation_unavailable")
        reads = BankReads(self)
        if isinstance(route, dict):
            return reads.dispatch(route, schema, arguments)
        if route == BUSINESS_CHECK:
            return reads.business_check(tool, arguments)
        if isinstance(route, str) and route.startswith("responder "):
            return reads.respond(route, arguments)
        if route == "environment POST /screening/name":
            return reads.screen(arguments)
        if route == "environment POST /data/query":
            return run_query(self, arguments)
        if route == "environment GET /data/schema?table=":
            return {"tables": schema_for(self, arguments.get("table"))}
        if isinstance(route, str) and route.startswith("environment GET /library/"):
            table = "library_" + route.split("/library/", 1)[1].split("?", 1)[0]
            rows = [{f"env.{table}": row} for row in library_rows(self, table)
                    if all(library_match(row, key, value) for key, value in arguments.items())]
            return reads.project(tool["tool_id"], schema, arguments, rows)
        if name == "report":
            return reads.reports(schema, arguments)
        if name is None:
            if isinstance(route, tuple) and len(route) == 2:
                return self.read_data_table(*route, schema, arguments)
            if isinstance(route, tuple):
                return self.read_satellite(*route, schema, arguments)
            return self.clock_operation(method, arguments)
        field = scope_field(name)
        if field in arguments and arguments[field] != self.scope.get(field):
            raise Refused("outside_task_scope")
        if method in ("POST", "PATCH"):
            if name == "rating_changes":
                reads.authorize_action(reads.client, arguments["party_id"])
            elif name == "account_actions":
                reads.authorize_action(reads.account, arguments["account_id"])
            row = self.write(name, method, route, arguments)
            self.writes += 1
            return {"collection": name, "records": [self.project(name, row, schema)]}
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
                bound = clock_value(arguments[key], self.zone)
                if key == "to" and "T" not in arguments[key]:
                    bound += timedelta(days=1, microseconds=-1)
                rows = [row for row in rows if self.event_time(row).year > 1
                        and comparison(self.event_time(row), bound)]
        rows.sort(key=self.event_time, reverse=True)
        page = arguments.get("page", 1)
        if type(page) is not int or page < 1:
            raise Refused("invalid_page")
        items = schema.get("properties", {}).get("items", {}).get("items")
        if (not items or any(key in arguments for key in ("document_id", "evidence_id"))) and any(
            self.restricted(name, row) for row in rows
        ):
            raise Refused("restricted_evidence")
        offset = (page - 1) * PAGE_SIZE
        return {"collection": name, "records": [
            self.project(name, row, items or schema) for row in rows[offset:offset + PAGE_SIZE]
        ], **({"next_page": page + 1 if len(rows) > offset + PAGE_SIZE else None} if items else {})}

    def scoped_output(self, schema, *, collection=None, derived_scope=None, references=False):
        properties = schema.get("properties", {})
        items = properties.get("items")
        if items is not None:
            return {**schema, "properties": {**properties, "items": {
                **items, "items": self.scoped_output(
                    items["items"], collection=collection, derived_scope=derived_scope, references=references,
                ),
            }}}
        allowed = {name: field for name, field in properties.items()
                   if field.get("x-source", f"env.{collection}.{name}") in self.read_scope}
        if not allowed:
            raise Refused("outside_task_scope")
        if derived_scope and set(derived_scope) <= self.read_scope:
            allowed.update({name: field for name, field in properties.items()
                            if field.get("x-source", "").startswith("derived:")})
        if references:
            # Only beside a field the read scope allows: a reference never opens a read the scope leaves out.
            allowed.update({name: field for name, field in properties.items()
                            if _CASE_REFERENCE.fullmatch(str(field.get("x-source", "")))})
        return {**schema, "properties": allowed}

    def read_data_table(self, table, parent, schema, arguments):
        if self.api is None:
            raise Refused("isolated_bank_required")
        subject = self.scope.get("subject_party_id")
        application = self.scope.get("application_id")
        party = arguments.get("party_id", arguments.get("applicant_id", subject))
        account = arguments.get("account_id", arguments.get("application_id"))
        linked_parties = {row["record_ref"] for row in self.collection("case_record")
                          if row.get("record_type") == "m_client" and self.visible(row)}
        if not isinstance(party, str) or party not in linked_parties | {subject}:
            raise Refused("outside_task_scope")
        if "application_id" in arguments and account != application:
            raise Refused("outside_task_scope")
        scoped_reads = self.catalog_document.get("project_scoped_reads")
        if scoped_reads and table in {"dt_kyc_check", "dt_screening_hit"}:
            if not application or account not in (None, application):
                raise Refused("outside_task_scope")
            account = application
        scoped_application = (
            account is not None and account == application and scoped_reads
        )
        reader = BankReads(self)
        try:
            client_id = self.api.external("clients", party)["id"]
            account_id = None
            if account is not None:
                resource = self.api.external("savingsaccounts", account)
                if resource["clientId"] != client_id and not (scoped_application and parent == "client"):
                    raise Refused("outside_task_scope")
                account_id = resource["id"]
            parent_id = client_id if parent == "client" else account_id
            if type(parent_id) is not int or parent_id < 1:
                raise Refused("outside_task_scope")
            rows = (
                reader.data_table(table, parent_id) if scoped_application else self.api.data_table(table, parent_id)
            )
        except (URLError, TimeoutError):
            raise Refused("isolated_bank_read_failed") from None
        prefix = f"public.{table}."
        result = []
        for row in rows:
            if not scoped_application:
                row = {key: field_value(value, {"format": "date"} if key in _EVENT_TIMES else {})
                       for key, value in row.items()}
                if not reader.allowed(table, row):
                    continue
            if parent == "client" and account_id is not None and row.get("savings_account_id") != account_id:
                continue
            normalized = {**row, "client_id": party}
            if parent == "savings account" or account_id is not None:
                normalized["savings_account_id"] = account
            if row.get("signer_client_id") == client_id:
                normalized["signer_client_id"] = party
            elif "signer_client_id" in normalized:
                del normalized["signer_client_id"]
            result.append(normalized)
        output = self.project_bank_rows(table, prefix, result, schema, arguments)
        if scoped_application and "items" in schema.get("properties", {}):
            output["items"] = output["records"]
        return output

    def read_satellite(self, table, namespace, query, schema, arguments):
        url = (self.config or {}).get("postgrest_url")
        if not url:
            raise Refused("isolated_satellite_unavailable")
        bounds = {**arguments}
        page = arguments.get("page", 1)
        if type(page) is not int or page < 1:
            raise Refused("invalid_page")
        offset = (page - 1) * PAGE_SIZE
        clauses = parse_qsl(query, keep_blank_values=True)
        client_filter = ("client_id", "eq.{client_id}") in clauses
        try:
            if client_filter:
                subject = self.scope.get("subject_party_id")
                if not subject or arguments.get("party_id", arguments.get("customer_id")) != subject:
                    raise Refused("outside_task_scope")
                bounds["client_id"] = self.api.external("clients", subject)["id"]
            order = next((value for key, value in clauses if key == "order"), None)
            filters = []
            for key, expression in clauses:
                if key == "order":
                    continue
                match = re.fullmatch(r"eq\.\{(\w+)\}", expression)
                if not match:
                    raise Refused("backend_operation_unavailable")
                value = bounds.get(match[1])
                if value is None:
                    continue
                if type(value) not in (str, int) or not re.fullmatch(r"[A-Za-z0-9_.:-]+", str(value)):
                    raise Refused("invalid_tool_arguments")
                filters.append((key, f"eq.{value}"))
            items = schema.get("properties", {}).get("items", {}).get("items")
            fields = (items or schema).get("properties", {})
            prefix = f"{namespace}.{table}."
            columns = [f["x-source"].removeprefix(prefix) for f in fields.values()
                       if f.get("x-source", "").startswith(prefix)]
            if order:
                order_field = order.split(".", 1)[0]
                if order_field in _EVENT_TIMES:
                    columns.append(order_field)
                    filters.append((order_field, f"lte.{self.clock.astimezone(self.zone).date().isoformat()}"
                                    if order_field == "effective_from" else f"lte.{self.clock.isoformat()}"))
                filters.append(("order", order))
            filters.append(("select", ",".join(sorted(set(columns)))))
            request = Request(f"{url}/{table}?{urlencode(filters)}", headers={
                "Accept-Profile": namespace, "Range-Unit": "items", "Range": f"{offset}-{offset + PAGE_SIZE}",
            })
            with urlopen(request, timeout=10) as response:
                rows = json.load(response)
            if client_filter:
                rows = [{**row, "client_id": self.scope["subject_party_id"]} for row in rows]
        except (URLError, TimeoutError):
            raise Refused("isolated_bank_read_failed") from None
        result = self.project_bank_rows(table, prefix, rows, schema, {**arguments, "page": 1})
        if result.get("next_page"):
            result["next_page"] = page + 1
        return result

    def project_bank_rows(self, collection, prefix, rows, schema, arguments):
        items = schema.get("properties", {}).get("items", {}).get("items")
        fields = (items or schema).get("properties", {})
        result = []
        for row in rows:
            if not self.visible(row) or self.restricted(collection, row):
                continue
            projected = {}
            for key, definition in fields.items():
                source = definition.get("x-source", "")
                column = source.removeprefix(prefix)
                if source.startswith(prefix) and column in row:
                    projected[key] = field_value(row[column], definition)
                elif source == "derived: client":
                    projected[key] = "client"
            if "kind" not in arguments or projected.get("kind") == arguments["kind"]:
                result.append((self.event_time(row), projected))
        result.sort(key=lambda item: item[0], reverse=True)
        page = arguments.get("page", 1)
        if type(page) is not int or page < 1:
            raise Refused("invalid_page")
        offset = (page - 1) * PAGE_SIZE
        return {"collection": collection, "records": [row for _, row in result[offset:offset + PAGE_SIZE]],
                **({"next_page": page + 1 if len(result) > offset + PAGE_SIZE else None} if items else {})}

    def clock_operation(self, method, arguments):
        if method == "GET":
            return {"now": self.clock.astimezone(self.zone).isoformat(), "time_zone": self.zone.key}
        if len(arguments) != 1:
            raise Refused("invalid_clock_wait")
        unit, value = next(iter(arguments.items()))
        if unit == "until" and isinstance(value, str):
            target = clock_value(value, self.zone)
        elif unit in ("minutes", "hours") and type(value) is int and value > 0:
            minutes = value * (60 if unit == "hours" else 1)
            if minutes > 10080:
                raise Refused("outside_clock_horizon")
            target = self.clock.astimezone(timezone.utc) + timedelta(minutes=minutes)
        else:
            raise Refused("invalid_clock_wait")
        elapsed = target.astimezone(timezone.utc) - self.clock.astimezone(timezone.utc)
        if not self.horizon or target > self.horizon or not timedelta(0) < elapsed <= timedelta(days=7):
            raise Refused("outside_clock_horizon")
        self.clock = target.astimezone(self.zone)
        return {"now": self.clock.isoformat()}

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
            identifier = arguments.get(identity, self.case_id if identity == "case_id" else None)
            current = next((row for row in self.collection(name)
                            if identifier is not None and row.get(identity) == identifier), None)
            if not transition or current is None or not self.visible(current) or self.restricted(name, current):
                raise Refused("outside_task_scope")
            field, value = transition.groups()
            row = {**current, field: value}
            self.rows.execute("UPDATE records SET body=? WHERE collection=? AND body=?",
                              (json.dumps(row), name, json.dumps(current)))
        return row

    def written_collections(self):
        """The collections the spec's write operations write to: where the agent's own writes land."""
        return {name for operation in (self.spec or {}).get("operations", [])
                if operation.get("effect") not in (None, "read")
                for name in operation.get("collections") or () if isinstance(name, str)}

    def state(self):
        """The episode's public end state, for the grader (never an agent operation). The read scope limits what the
        agent reads; decision #114.2: the collections the agent writes to are kept whole, so the grader sees what the
        agent wrote. Every other collection keeps the read scope's cut."""
        collections = {}
        written = self.written_collections()
        for item in self.spec["schema"]["collections"]:
            if item.get("visibility") in ("private_reference", "private_rubric"):
                continue
            keys = {field["name"]: field for field in item["fields"]
                    if field.get("visibility") not in ("private_reference", "private_rubric")}
            name = item["name"]
            columns = None if name in written else self.allowed_columns(f"env.{name}")
            if columns is not None:
                keys = {key: value for key, value in keys.items() if key in columns}
                if not keys:
                    continue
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
        data = json.dumps(body, allow_nan=False, default=float).encode()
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
                self.respond(200, bank.reset(data["content"], rule_episode_id=data.get("rule_episode_id")))
            elif self.path == "/fact-records":
                if bank.spec is None or bank.read_scope is None or data.get("generation") != bank.generation:
                    raise Refused("wrong_reset_generation")
                self.respond(200, {"records": fact_records(bank, data["fields"])})
            elif self.path == "/case-parties":
                if bank.spec is None or data.get("generation") != bank.generation:
                    raise Refused("wrong_reset_generation")
                self.respond(200, {"collections": {"public.m_client": BankReads(bank).case_party_ids()}})
            elif self.path == "/step":
                self.respond(200, bank.step(data))
            elif self.path == BUSINESS_CHECK_PATH:
                self.start_business_check(bank, data)
            else:
                self.respond(404, {"code": "not_found"})
        except RuleUnavailable:
            self.respond(503, {"code": "rule_service_unavailable"})
        except Refused as error:
            self.respond(409, {"code": str(error)})
        except (TypeError, KeyError, ValueError):
            self.respond(422, {"code": "invalid_bank_request"})

    def start_business_check(self, bank, arguments):
        identifier = next((name for name, (_, _, binding) in getattr(bank, "selected", {}).items()
                           if binding[2] == BUSINESS_CHECK), None)
        if bank.spec is None or identifier is None:
            self.respond(404, {"code": "not_found"})
            return
        if not isinstance(arguments, dict):
            raise Refused("invalid_tool_arguments")
        observation = bank.step({
            "reset_generation": bank.generation,
            "action": {"operation_id": identifier, "arguments": arguments},
        })["observation"]
        output = observation["output"]
        if observation["state"] == "completed":
            self.respond(202, output)
        else:
            self.respond(output.get("http_status", 409), {"code": output["reason"]})


def main():
    config = read_json(ROOT / "session.json") if (ROOT / "session.json").is_file() else None
    probe_catalog = None
    if config is None and "BANK_PROBE_CATALOG_VERSION" in os.environ:
        probe_catalog = (os.environ["BANK_PROBE_CATALOG_ID"], int(os.environ["BANK_PROBE_CATALOG_VERSION"]))
    bank = Bank(config, probe_catalog=probe_catalog)
    if probe_catalog is None:
        bank.catalog  # Validate the normal service catalog before readiness.
    if bank.api:
        bank.api.wait()
        try:
            check_gl(bank.api, config)
        except Exception:
            print("Bank service startup: GL check failed", file=sys.stderr)
            raise
    with HTTPServer(("127.0.0.1", int(os.environ.get("BANK_PORT", "8080"))), Handler) as server:
        server.bank = bank
        server.serve_forever()


if __name__ == "__main__":
    main()
