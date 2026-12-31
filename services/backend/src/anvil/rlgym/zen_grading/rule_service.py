"""Run the suite's pinned decision tables on the inputs supplied in one episode."""

import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from time import perf_counter_ns

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from anvil.rlgym.catalog import rule_studio_zen
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.zen_grading import compiler

ROUTE = "/rule.run"
RULE_KEY = re.compile(r"[^@\s]+@[0-9]+")
PARTY_ROLES = frozenset(
    {"applicant", "joint_owner", "custodian", "minor", "beneficial_owner", "business", "case"}
)
RESULTS = {
    "satisfied": "pass",
    "not_satisfied": "fail",
    "missing": "missing_information",
    "not_applicable": "not_applicable",
}
STATUS_BY_RESULT = {result: status for status, result in RESULTS.items()}
STATUS_BY_RESULT["missing_information"] = "missing_information"
BAD_INPUTS = {"refused": "bad_inputs", "message": "The rule request has invalid inputs."}


@dataclass(frozen=True)
class RuleStatusInput:
    """Suite configuration for a fact derived from prior calls to the listed rules."""

    rules: frozenset[str]
    statuses: frozenset[str]  # satisfied, not_satisfied, missing_information, not_applicable


class RuleService:
    """One instance per episode, built from the trusted suite's pins and compiler nodes.

    Pins hash the canonical JSON of the standalone JDM, including its input/output nodes.
    The transport gets only request(); the episode owner reads traces() when sealing.
    """

    def __init__(
        self, episode_id, pins, nodes, *, rule_status_inputs=None, episode_facts=(), invoke=None
    ):
        if not isinstance(episode_id, str) or not episode_id.strip():
            raise ValueError("An episode id is required.")
        self._episode_id = episode_id
        self._rules = {}
        for key, digest in pins.items():
            node = deepcopy(nodes.get(key))
            if (
                not RULE_KEY.fullmatch(key)
                or not node
                or node["type"] != "decisionTableNode"
                or node["id"] != compiler.node_id(key)
                or node["name"] != key
                or jcs_sha256(compiler.jdm([node])) != digest
            ):
                raise ValueError("A compiled table does not match the suite's rule pin.")
            self._rules[key] = (digest, node)
        self._rule_ids = {key.split("@")[0] for key in self._rules}
        self._rule_status_inputs = dict(rule_status_inputs or {})
        self._episode_facts = frozenset(episode_facts)
        self._invoke = invoke
        self._engine = None
        self._traces = {}
        self._lock = Lock()

    def traces(self):
        """Return a detached copy, indexed by evaluation id, for the episode owner."""
        with self._lock:
            return deepcopy(self._traces)

    def request(self, envelope):
        """Handle the Studio forwarder's contract §3 envelope and return its reply body."""
        if (
            not isinstance(envelope, dict)
            or set(envelope) != {"episode_id", "tool", "request"}
            or envelope["episode_id"] != self._episode_id
            or envelope["tool"] != "rule.run"
        ):
            return dict(BAD_INPUTS)
        request = envelope["request"]
        if not isinstance(request, dict) or set(request) != {"step", "rule", "party", "inputs"}:
            return dict(BAD_INPUTS)
        key = request["rule"]
        if not isinstance(key, str) or not RULE_KEY.fullmatch(key):
            return {"refused": "no_version", "message": "Supply a rule id with its version."}
        if key not in self._rules:
            if key.split("@")[0] in self._rule_ids:
                return {"refused": "unpinned_version", "message": "This version is not pinned."}
            return {
                "refused": "unknown_rule",
                "message": "That rule is unavailable in this episode.",
            }
        step, party, inputs = request["step"], request["party"], request["inputs"]
        if (
            not isinstance(step, str)
            or not step.strip()
            or not isinstance(party, dict)
            or set(party) != {"id", "role"}
            or not isinstance(party["id"], str)
            or not party["id"].strip()
            or not isinstance(party["role"], str)
            or party["role"] not in PARTY_ROLES
            or not isinstance(inputs, dict)
        ):
            return dict(BAD_INPUTS)
        digest, node = self._rules[key]
        fields = {item["field"] for item in node["content"]["inputs"]}
        if (
            inputs.keys() - fields
            or inputs.keys() & (self._rule_status_inputs.keys() | self._episode_facts)
            or "party_role" in inputs
            and inputs["party_role"] != party["role"]
        ):
            return dict(BAD_INPUTS)
        try:
            jcs(inputs).encode()
        except (ValueError, TypeError, OverflowError, AttributeError, RecursionError):
            return dict(BAD_INPUTS)
        with self._lock:
            return self._evaluate(step, key, party, inputs, fields, digest, node)

    def _status_input(self, spec, party):
        latest = {
            trace["rule"]: STATUS_BY_RESULT[trace["result"]]
            for trace in self._traces.values()
            if trace["party"] == party and trace["rule"] in spec.rules
        }
        if not latest:
            return None
        return any(status in spec.statuses for status in latest.values())

    def _evaluate(self, step, key, party, inputs, fields, digest, node):
        effective = deepcopy(inputs)
        if "party_role" in fields:
            effective["party_role"] = party["role"]
        for fact in fields & self._rule_status_inputs.keys():
            effective[fact] = self._status_input(self._rule_status_inputs[fact], party)

        started = perf_counter_ns()
        nid = node["id"]
        if self._engine is None:
            self._engine = rule_studio_zen.engine()
        report = rule_studio_zen.run(
            self._engine,
            compiler.jdm([node]),
            [effective],
            invoke=self._invoke,
            trace_node=nid,
        )
        line = (report.get("results") or [{}])[0]
        raw = (line.get("result") or {}).get(nid)
        is_value_table = node["content"]["outputs"][0]["name"] == "value"
        result = (raw if raw is not None else "missing_information") if is_value_table else RESULTS.get(raw)
        trace = line.get("zen_trace")
        index = (trace.get("traceData") or {}).get("index") if isinstance(trace, dict) else None
        if (
            "result" not in line
            or not isinstance(result, str)
            or type(index) is not int
            or not 0 <= index < len(node["content"]["rules"])
        ):
            raise GymError("CONTENT_BLOCKED", "The pinned rule evaluation did not complete.")
        seq = len(self._traces) + 1
        evaluation_id = f"E-{self._episode_id}-{seq}"
        self._traces[evaluation_id] = {
            "schema": "adi.rule-trace.v1",
            "evaluation_id": evaluation_id,
            "episode_id": self._episode_id,
            "seq": seq,
            "step": step,
            "rule": key,
            "table_sha256": digest,
            "party": dict(party),
            "inputs": effective,
            "result": result,
            "matched_row": index + 1,
            "zen_trace": trace,
            "at": datetime.now(UTC).isoformat(),
            "ms": (perf_counter_ns() - started) // 1_000_000,
        }
        # The environment's pinned tool contract accepts status codes. The
        # derivation itself belongs to the sealed trace that the grader reads.
        reply = "pass" if is_value_table and raw is not None else result
        return {"evaluation_id": evaluation_id, "result": reply}


def router(service: RuleService):
    """Mount on the worker's private environment callback transport for this episode."""
    routes = APIRouter()

    @routes.post(ROUTE)
    async def run_rule(request: Request):
        try:
            envelope = await request.json()
        except ValueError:
            return dict(BAD_INPUTS)
        try:
            return await run_in_threadpool(service.request, envelope)
        except GymError:
            raise HTTPException(503, "The rule service is unavailable.") from None

    return routes
