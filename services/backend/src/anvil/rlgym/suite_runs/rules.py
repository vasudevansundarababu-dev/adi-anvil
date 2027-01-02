"""Private rule callback and pinned trace grading for a suite episode."""

import json
import select
import socket
import subprocess
from contextlib import contextmanager
from contextvars import copy_context
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
import uvicorn
from fastapi import FastAPI

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import images
from anvil.rlgym.zen_grading import compiler, facts
from anvil.rlgym.zen_grading import service as zen
from anvil.rlgym.zen_grading.rule_service import ROUTE, RuleService, RuleStatusInput, router

# The bank stays on its internal Docker network. Its local socket crosses the container boundary over
# docker exec stdin/stdout, like the existing environment bridge. No published port or shared socket mount.
RELAY = r"""
import json
import os
import select
import socketserver
import sys
from http.server import BaseHTTPRequestHandler

path = "/tmp/adi-rule.sock"

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        if self.path != "/rule.run" or not 0 < length <= 16 * 1024 * 1024:
            self.send_error(400)
            return
        self.connection.settimeout(25)
        body = json.loads(self.rfile.read(length))
        print(json.dumps(body), flush=True)
        line = sys.stdin.readline()
        status, payload = json.loads(line) if line else (503, {})
        encoded = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

with socketserver.UnixStreamServer(path, Handler) as server:
    try:
        print("ready", flush=True)
        while True:
            ready, _, _ = select.select([server, sys.stdin], [], [])
            if sys.stdin in ready:
                break
            server.handle_request()
    finally:
        os.unlink(path)
"""


def offered(spec):
    return any(op.get("tool_id") == "rule.run" for op in spec.get("operations", []))


def pinned_rules(c, ws, project, suite_version, dataset_id):
    pin = zen.library_pin(c, ws, suite_version)
    require(pin, "CONTENT_BLOCKED", "A rule-enabled suite needs a pinned library check.")
    receipt = zen._by_id(c, ws, "zen_check_receipts", pin["check_receipt"])
    plan = zen._by_id(c, ws, "zen_plans", pin["plan_id"])
    fmap = zen._by_id(c, ws, "zen_fact_maps", pin["fact_map_id"])
    lib = zen._by_id(c, ws, "zen_libraries", plan["library_id"]) if plan else None
    require(
        all(row and row["project_id"] == project for row in (receipt, plan, fmap, lib))
        and str(receipt["dataset_version_id"]) == str(dataset_id)
        and not receipt.get("blocked")
        and str(receipt["plan_id"]) == pin["plan_id"]
        and str(receipt["fact_map_id"]) == pin["fact_map_id"]
        and jcs_sha256(receipt["receipt"]) == pin["sha256"]
        and jcs_sha256(plan["plan"]) == plan["sha256"].strip()
        and jcs_sha256(fmap["fact_map"]) == fmap["sha256"].strip()
        and jcs_sha256(lib["compiled"]) == lib["compiled_sha256"].strip(),
        "HASH_MISMATCH",
        "The suite's library check or rule inputs failed verification.",
    )
    return pin, plan, fmap["fact_map"], lib, zen._intake(lib)


def tables_for(plan, lib, intake):
    keys = set(zen.plan_keys(plan)) & ({rule.key for rule in intake.rules} | intake.value_rules.keys())
    compiled = lib["compiled"]["rules"]
    require(
        all((compiled.get(key) or {}).get("table") for key in keys),
        "CONTENT_BLOCKED",
        "A pinned rule has no compiled table.",
    )
    nodes = {key: compiled[key]["table"] for key in sorted(keys)}
    return nodes, {key: jcs_sha256(compiler.jdm([node])) for key, node in nodes.items()}


def engine_filled(fmap, intake):
    """Inputs the rule service fills itself and refuses from the agent (RuleService below): facts derived from
    earlier rule calls and episode evidence. `party_role` is filled from the call's party."""
    return set(facts.rule_status_entries(fmap)) | {
        name for name, fact in intake.catalog.items() if fact.get("availability") == "episode_evidence"
    }


def bindings(plan, lib, intake, fmap):
    """Decision #106: per pinned rule key, the steps the project's confirmed Setup bound it to (the compiled plan's
    steps, as the grader and rule.run read them) and its pinned table's input fields. Only names, keys and types:
    no expected input, result or per-case applicability."""
    nodes, _ = tables_for(plan, lib, intake)
    filled = engine_filled(fmap, intake)
    out = {}
    for step in plan.get("steps", []):
        for key in dict.fromkeys(step.get("rules", [])):
            if key in nodes:
                entry = out.setdefault(key, {"steps": [], "inputs": None})
                entry["steps"].append({"name": str(step.get("name") or step["key"]), "key": str(step["key"])})
    for key, entry in out.items():
        entry["inputs"] = [
            {"name": item["field"], "type": str((intake.catalog.get(item["field"]) or {}).get("type") or "any"),
             "filled_by_engine": item["field"] in filled or item["field"] == "party_role"}
            for item in nodes[key]["content"]["inputs"]
        ]
    return out


def policy_bindings(c, ws, project, suite_version, dataset_id):
    _, plan, fmap, lib, intake = pinned_rules(c, ws, project, suite_version, dataset_id)
    return bindings(plan["plan"], lib, intake, fmap)


CASE_PARTIES = "/case-parties"


def party_aliases(bridge, generation, shape):
    """Decision #106: {id the agent sees: the case answer's id} for this case's own parties, from the environment's
    private harness route (never an agent operation). {} when the map names no party block or the image has no such
    route (an older image), so the episode runs as before."""
    if not shape:
        return {}
    reply = bridge.call("POST", CASE_PARTIES, {"generation": generation})
    status = reply.get("status") if isinstance(reply, dict) else None
    if status == 404:
        return {}
    body = reply.get("body")
    require(status == 200 and isinstance(body, dict), "CONTENT_BLOCKED",
            "The environment could not list the case's party ids")
    collection = shape["collection"].removeprefix("public.")
    rows = next((rows for name, rows in (body.get("collections") or {}).items()
                 if name.removeprefix("public.") == collection), None)
    if not isinstance(rows, list):
        return {}
    return {row["external_id"]: str(row[shape["key"]]) for row in rows
            if isinstance(row, dict) and isinstance(row.get("external_id"), str)
            and row.get(shape["key"]) is not None}


def for_episode(c, ws, pins, episode_id):
    _, plan, fmap, lib, intake = pinned_rules(
        c,
        ws,
        pins["project"]["id"],
        pins["suite_version_id"],
        pins["dataset"]["id"],
    )
    nodes, hashes = tables_for(plan["plan"], lib, intake)
    sources = frozenset(zen._status_scope(intake, plan["plan"], fmap))
    service = RuleService(
        episode_id,
        hashes,
        nodes,
        rule_status_inputs={
            name: RuleStatusInput(sources, frozenset(entry["status"]))
            for name, entry in facts.rule_status_entries(fmap).items()
        },
        episode_facts={
            name
            for name, fact in intake.catalog.items()
            if fact.get("availability") == "episode_evidence"
        },
        input_types={name: fact.get("type") for name, fact in intake.catalog.items()},
        input_values={name: fact["allowed_values"] for name, fact in intake.catalog.items()
                      if isinstance(fact.get("allowed_values"), list)},
    )
    service.party_shape = facts.party_shape(fmap)
    return service, {
        step.get("name") or str(step["key"]): str(step["key"]) for step in plan["plan"]["steps"]
    }


@contextmanager
def relay(container, path):
    command = [images.docker(), "exec", "-i", container, "python", "-u", "-c", RELAY]
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
    ) as proc:
        thread = None
        try:
            ready, _, _ = select.select([proc.stdout], [], [], 10)
            require(
                ready and proc.stdout.readline().strip() == "ready",
                "CONTENT_BLOCKED",
                "The private rule callback did not start in the environment.",
            )

            def forward():
                transport = httpx.HTTPTransport(uds=str(path))
                with httpx.Client(transport=transport, timeout=25, trust_env=False) as client:
                    try:
                        for line in proc.stdout:
                            try:
                                response = client.post(f"http://localhost{ROUTE}", content=line)
                                reply = (response.status_code, response.json())
                            except (httpx.HTTPError, ValueError):
                                reply = (503, {})
                            print(json.dumps(reply), file=proc.stdin, flush=True)
                    except (OSError, ValueError):
                        return  # The episode closed its relay.

            thread = Thread(target=forward, daemon=True)
            thread.start()
            yield
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            if thread is not None:
                thread.join()


@contextmanager
def callback(service, container):
    """Mount only this episode's private FastAPI route."""
    with TemporaryDirectory(prefix="adi-rule-", dir="/tmp") as path:
        with local_callback(service, Path(path)) as socket_path, relay(container, socket_path):
            yield


@contextmanager
def local_callback(service, directory):
    path = directory / "worker.sock"
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(router(service))
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", access_log=False, log_config=None))
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        try:
            listener.listen()
            # The private callback evaluates rules in the same run-scoped offline container.
            thread = Thread(
                target=copy_context().run, args=(server.run,), kwargs={"sockets": [listener]}, daemon=True
            )
            thread.start()
            try:
                yield path
            finally:
                server.should_exit = True
                thread.join()
        finally:
            path.unlink()


def grading_observation(c, ws, run, row, transcript):
    """Adapt the worker's observation for the library grader without changing the sealed traces."""
    require(
        transcript.get("episode_id") == str(row["id"])
        and isinstance(transcript.get("rule_traces"), dict),
        "HASH_MISMATCH",
        "The sealed rule traces do not belong to this episode.",
    )
    _, plan, _, _, _ = pinned_rules(
        c, ws, run["project_id"], run["suite_version_id"], run["pins"]["dataset"]["id"]
    )
    outputs = zen.step_records(transcript)
    records = {
        str(step["key"]): outputs[name]
        for step in plan["plan"]["steps"]
        if (name := step.get("name") or str(step["key"])) in outputs
    }
    calls = transcript.get("actions", [])
    writes = [
        call for call in calls
        if call.get("effect") in ("WRITE_DATA", "CASE_ACTION") and call.get("operation_id") != "clock.wait"
    ]
    return {
        **transcript,
        "procedure_outputs": transcript.get("outputs", {}),
        "outputs": records,
        "actions": writes,
        "episode_activity": calls,
    }
