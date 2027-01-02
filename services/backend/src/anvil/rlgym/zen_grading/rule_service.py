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
from anvil.rlgym.zen_grading import compiler, party_roles
from anvil.rlgym.zen_grading.party_roles import PARTY_ROLES

ROUTE = "/rule.run"
RULE_KEY = re.compile(r"[^@\s]+@[0-9]+")
RESULTS = {
    "satisfied": "pass",
    "not_satisfied": "fail",
    "missing": "missing_information",
    "not_applicable": "not_applicable",
}
STATUS_BY_RESULT = {result: status for status, result in RESULTS.items()}
STATUS_BY_RESULT["missing_information"] = "missing_information"
BAD_INPUTS = {"refused": "bad_inputs", "message": "The rule request has invalid inputs."}


_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_TYPES = {
    "boolean": (bool,), "number": (int, float), "integer": (int,), "string": (str,), "enum": (str,),
    "date": (str,), "datetime": (str,), "date_time": (str,), "text": (str,),
}


def _typed(value, kind):
    """A value is of the fact's type, or null (unknown). A type the map does not list is not checked."""
    wanted = _TYPES.get(kind)
    if value is None or wanted is None:
        return True
    if isinstance(value, bool) and bool not in wanted:
        return False
    return isinstance(value, wanted)


def _named(label, names):
    """Only plain field names are repeated back: a refusal never echoes other text the caller sent."""
    names = sorted(str(n) for n in names)
    if not names:
        return None
    shown = [n for n in names if _NAME.fullmatch(n)]
    hidden = len(names) - len(shown)
    parts = shown + ([f"{hidden} other"] if hidden else [])
    return f"{label}: {', '.join(parts)}"


def _bad_inputs(*problems):
    """BAD_INPUTS, with what to change (decision #106): never a bank value, an expected input or a result."""
    said = [p for p in problems if p]
    if not said:
        return dict(BAD_INPUTS)
    return {"refused": "bad_inputs", "message": (BAD_INPUTS["message"] + " " + "; ".join(said) + ".")[:2000]}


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
        self, episode_id, pins, nodes, *, rule_status_inputs=None, episode_facts=(), invoke=None,
        input_types=None, party_aliases=None, input_values=None,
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
        # Decision #106: fact types, only to say which values a refused request gave in the wrong type.
        self._input_types = dict(input_types or {})
        # Decision #114.1: each fact's allowed values, so `party_role` reaches a table in the table's own words.
        self._input_values = {name: tuple(values) for name, values in (input_values or {}).items()
                              if isinstance(values, (list, tuple))}
        # Decision #106: the case's own parties, the id the agent sees (external) -> the id the case answer uses. A
        # call on either id of the same party of this case is recorded under the answer's id; nothing else maps.
        self._party_aliases = {}
        self.use_party_aliases(party_aliases)
        self._engine = None
        self._traces = {}
        self._lock = Lock()

    def use_party_aliases(self, aliases):
        """Set once the episode's environment has reset: {id the agent sees: id in the case answer}, this case only."""
        self._party_aliases = {
            seen: str(native) for seen, native in (aliases or {}).items()
            if isinstance(seen, str) and seen and native is not None and str(native) != seen
        }

    def party_aliases(self):
        """{id the agent sees: id in the case answer} for this case's parties (sealed with the episode, #114.3)."""
        return dict(self._party_aliases)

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
            fields = set(request) if isinstance(request, dict) else set()
            return _bad_inputs(
                _named("missing request fields", {"step", "rule", "party", "inputs"} - fields),
                _named("unknown request fields", fields - {"step", "rule", "party", "inputs"}),
            )
        key = request["rule"]
        if not isinstance(key, str) or not RULE_KEY.fullmatch(key):
            return {"refused": "no_version", "message": "Supply a rule id with its version."}
        if key not in self._rules:
            rule_id = key.split("@")[0]
            if rule_id in self._rule_ids:
                pinned = sorted(k for k in self._rules if k.split("@")[0] == rule_id)
                return {"refused": "unpinned_version",
                        "message": f"This version is not pinned. The pinned version is {', '.join(pinned)}."}
            return {
                "refused": "unknown_rule",
                "message": "That rule is unavailable in this episode.",
            }
        step, party, inputs = request["step"], request["party"], request["inputs"]
        problems = []
        if not isinstance(step, str) or not step.strip():
            problems.append("step must be the step's name or rule.run step key")
        if (
            not isinstance(party, dict)
            or set(party) != {"id", "role"}
            or not isinstance(party["id"], str)
            or not party["id"].strip()
        ):
            problems.append('party must be {"id": <the party\'s id in the case>, "role": <role>}')
        elif not isinstance(party["role"], str) or party_roles.canonical(party["role"]) not in PARTY_ROLES:
            problems.append("party role must be one of " + ", ".join(sorted(PARTY_ROLES)))
        if not isinstance(inputs, dict):
            problems.append("inputs must be an object of fact: value")
        if problems:
            return _bad_inputs(*problems)
        digest, node = self._rules[key]
        fields = {item["field"] for item in node["content"]["inputs"]}
        filled = fields & (self._rule_status_inputs.keys() | self._episode_facts)
        unknown = inputs.keys() - fields
        engine = inputs.keys() & (self._rule_status_inputs.keys() | self._episode_facts)
        # Decision #114.1: the party's role in either name (the case's own, or the RL Gym's) is the same role.
        role_clash = "party_role" in inputs and not party_roles.same(inputs["party_role"], party["role"])
        if unknown or engine or role_clash:
            return _bad_inputs(
                _named(f"inputs {key} does not take", unknown),
                _named("inputs the rule service fills itself (do not send)", engine),
                "party_role must equal the party's role (or leave it out)" if role_clash else None,
                _named("values of the wrong type", self._wrong_types(inputs)),
                _named(f"{key} takes", fields - filled - {"party_role"}),
            )
        try:
            jcs(inputs).encode()
        except (ValueError, TypeError, OverflowError, AttributeError, RecursionError):
            return _bad_inputs("input values must be JSON values (no NaN or infinity)",
                               _named("values of the wrong type", self._wrong_types(inputs)))
        party = {"id": self._party_aliases.get(party["id"], party["id"]), "role": party_roles.canonical(party["role"])}
        with self._lock:
            return self._evaluate(step, key, party, inputs, fields, digest, node)

    def _wrong_types(self, inputs):
        return {name for name, value in inputs.items()
                if not _typed(value, self._input_types.get(name))}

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
            effective["party_role"] = party_roles.table_value(party["role"], self._input_values.get("party_role"))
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
