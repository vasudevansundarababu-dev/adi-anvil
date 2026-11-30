"""E-022 §5 / contracts-e022 §11 (RL Gym review A2, A3): an episode's content is sent at reset beside the library pin,
the engine's echo is checked part by part, the sealed bundle records what was sent and loaded, the agent is told the
case's subject, and an environment error the engine reports reaches the transcript. A generic in-memory engine double
stands in for the container (as tests/unit/test_rlgym_v2_openenv_unit.py's Sim does); synthetic, neutral data only."""

import time

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content, openenv, worker
from anvil.rlgym.scoring import rubric

DIGEST = "sha256:" + "5" * 64


def _env():
    rec = {"kind": "studio-openenv", "image_ref": "engine:1", "image_digest": DIGEST, "port": 8080,
           "environment_key": "engine", "qualification": {"read_operation": "records.read", "fixtures": ["C-1"],
                                                         "write_call": {"operation_id": "route.send"}}}
    return {"id": "engine-env@1", "image_digest": DIGEST, "seed_sha256": "c" * 64, "image_recipe": rec}


OPERATIONS = [
    {"operation_id": "records.read", "effect": "read",
     "input_schema": {"type": "object", "properties": {"case_id": {"type": "string"}}}},
    {"operation_id": "route.send", "effect": "write",
     "input_schema": {"type": "object", "properties": {"route": {"type": "string"}}}},
    {"operation_id": "ledger.read", "effect": "read",
     "input_schema": {"type": "object", "properties": {"case_id": {"type": "string"}}}},
]


class ContentEngine:
    """The engine contract the RL Gym relies on: load `content` at reset, echo its hashes, answer reads from the case
    records, answer scripted calls by call number, report a broken fixture as environment_error."""

    def __init__(self, echo_tamper=None, broken_ledger=False):
        self.gen, self.resets, self.calls, self.case, self.script = 0, [], {}, None, []
        self.echo_tamper, self.broken_ledger = echo_tamper, broken_ledger

    def call(self, method, path, body=None):
        if path == "/reset":
            self.resets.append(body)
            self.gen += 1
            self.calls = {}
            c = (body or {}).get("content") or {}
            if c:
                self.case = (c.get("case") or {}).get("body")
                self.script = c.get("script") or []
            loaded = {}
            for name in ("environment_spec", "case"):
                if c.get(name):
                    loaded[f"{name}_sha256"] = content.content_sha256(c[name]["body"])
            if c.get("profiles"):
                loaded["profiles_sha256"] = [content.content_sha256(p["body"]) for p in c["profiles"]]
            for name in ("script", "clock", "refuse"):
                if name in c:
                    loaded[f"{name}_sha256"] = content.content_sha256(c[name])
            if self.echo_tamper:
                loaded[f"{self.echo_tamper}_sha256"] = "f" * 64
            # contracts-e022 draft 2 §11: the engine echoes `content` (a sha256 per part, plus its own counts).
            obs = {"ready": True, "reset_generation": self.gen, "episode_id": f"ep-{self.gen}",
                   **({"content": {**loaded, "scripted_calls": len(self.script)}} if c else {})}
            return {"status": 200, "body": {"observation": obs, "info": {"sealed_generation": self.gen - 1,
                                                                          "sealed_sha256": "e" * 64}}}
        if path == "/operations":
            return {"status": 200, "body": {"operations": OPERATIONS}}
        if path == "/state":
            return {"status": 200, "body": {"reset_generation": self.gen, "collections": (self.case or {}).get("collections")}}
        if path == "/step":
            op, args = body["action"]["operation_id"], body["action"]["arguments"]
            n = self.calls[op] = self.calls.get(op, 0) + 1
            if op == "records.read":
                rows = (self.case or {}).get("collections", {}).get("cases", [])
                out = {"records": [r for r in rows if r.get("case_id") == args.get("case_id")]}
            elif op == "route.send":
                scripted = next((s for s in self.script if s["operation_id"] == op and s["call_n"] == n), None)
                out = (scripted or {}).get("returns") or {"receipt": {"status": "accepted"}}
            elif op == "ledger.read" and self.broken_ledger:
                return {"status": 200, "body": {"observation": {"state": "failed", "output": None,
                                                                "environment_error": "ledger fixture missing"}}}
            else:
                out = {"records": []}
            return {"status": 200, "body": {"observation": {"state": "completed", "output": out, "sequence": n}}}
        return {"status": 404, "body": {"code": "NOT_FOUND"}}


class FakeTransport:
    def __init__(self, engine):
        self.engine, self.deadline = engine, time.monotonic() + 30

    def request(self, q):
        return self.engine.call(q["method"], q["path"], q.get("body"))

    def close(self):
        pass


def session_for(engine, library_revision=None):
    rec = openenv.recipe(_env())
    return openenv.OpenEnvSession(None, rec, None, bridge=openenv.Bridge(None, 8080, None, session=FakeTransport(engine)),
                                  library_revision=library_revision)


def envelope(body, content_type, major=1, cid="x"):
    return {"schema_version": "adi.content.v1", "content_type": content_type, "id": cid, "version": "1",
            "sha256": content.content_sha256(body, content_type), "owner_app": "studio",
            "body_schema": f"urn:adi-labs:content:{content_type}:v{major}", "approval": {"state": "approved"},
            "pins": [], "body": body}


CASE = {"subject": {"collection": "cases", "id_field": "case_id", "id": "C-1"},
        "collections": {"cases": [{"case_id": "C-1", "status": "open"}]}}
SCRIPT = [{"operation_id": "route.send", "call_n": 1, "returns": {"receipt": {"status": "rejected"}}},
          {"operation_id": "route.send", "call_n": 2, "returns": {"receipt": {"status": "accepted"}}}]
CLOCK = {"now": "2026-01-05T09:00:00", "time_zone": "UTC"}


def episode_content():
    return content.reset_content(envelope({"tools": ["records.read", "route.send"]}, "environment_spec", 2, "env"),
                                 envelope(CASE, "dataset_case", 1, "cases/C-1"), None, SCRIPT, CLOCK)


def test_the_reset_carries_the_content_and_returns_the_engines_echo():
    engine = ContentEngine()
    block, sent = episode_content()
    s = session_for(engine)
    got = s.request({"op": "reset", "case_id": "C-1", "inject": None, "content": block})
    assert got["ok"] and engine.resets[-1] == {"content": block}
    assert content.check_echo(sent, {"content": got["content"]}) == sent


def test_without_content_the_reset_is_exactly_as_before():
    engine = ContentEngine()
    got = session_for(engine).request({"op": "reset", "case_id": "kj-1", "inject": None})
    assert got["ok"] and engine.resets == [None] and "content" not in got


EPISODE = {"id": "e1", "run_id": "r", "kind": "case", "system_id": "m", "case_id": "C-1", "task_id": "T1",
           "task_revision": 1, "attempt": 1, "tries": 1, "ts_prompt_id": None}
MANIFEST = {"manifest": {
    "models": [{"system_id": "m", "version": 1, "model_id": "mock/generic-reader-v1", "provider": "mock",
                "config_sha256": "x"}],
    "execution_mode": "controlled_mock", "note": "synthetic", "environment": {"version_id": "engine-env@1"},
    "template": {"output_schema": {"type": "object", "required": ["decision"],
                                   "properties": {"decision": {"enum": ["escalate", "close"]}}}}},
    "manifest_sha256": "y"}
INSTANCE = {"container": "c", "local_image_id": DIGEST, "env": _env()}


def run(engine, ec):
    return worker.execute(EPISODE, {"episode_timeout_s": 20}, MANIFEST, INSTANCE, {"assignment": "Review the case."},
                          lambda: session_for(engine), episode_content=ec)


def test_an_episode_sends_its_content_checks_the_echo_seals_the_hashes_and_tells_the_agent_the_subject():
    engine = ContentEngine()
    ec = episode_content()
    bundle = run(engine, ec)
    assert engine.resets[0] == {"content": ec[0]}
    assert bundle["content"] == {"sent": ec[1], "loaded": ec[1]}
    # The generic stand-in called each read operation with the case subject's id field (from the case content).
    calls = [t for t in bundle["transcript"] if "tool" in t]
    assert calls[0]["tool"] == "records.read" and calls[0]["args"] == {"case_id": "C-1"}
    assert calls[0]["observation"]["output"]["records"] == [{"case_id": "C-1", "status": "open"}]
    assert bundle["final_output"] == {"decision": "escalate"}


def test_an_echo_that_differs_blocks_the_episode():
    for part in ("case", "script", "environment_spec"):
        with pytest.raises(GymError) as e:
            run(ContentEngine(echo_tamper=part), episode_content())
        assert e.value.code == "CONTENT_BLOCKED" and part in e.value.message


def test_content_on_an_environment_that_cant_load_it_is_blocked_before_any_session():
    bridge_env = {**INSTANCE, "env": {"id": "stub-env@1", "image_recipe": {"kind": "rlgym-stub"}}}
    with pytest.raises(GymError) as e:
        worker.execute(EPISODE, {"episode_timeout_s": 20}, MANIFEST, bridge_env, {"assignment": "x"},
                       None, episode_content=episode_content())
    assert e.value.code == "CONTENT_BLOCKED"


def test_a_broken_fixture_reaches_the_transcript_as_an_environment_error_and_is_kept_apart():
    bundle = run(ContentEngine(broken_ledger=True), episode_content())
    ledger = next(t for t in bundle["transcript"] if t.get("tool") == "ledger.read")
    assert ledger["observation"]["environment_error"] == "ledger fixture missing"
    assert rubric.environment_error(bundle) == "ledger fixture missing"


def test_content_blocked_is_final_never_retried():
    import inspect

    src = inspect.getsource(worker.run_episode)
    assert '"CONTENT_BLOCKED"' in src and '"LIBRARY_REVISION_BLOCKED"' in src


def test_the_live_agent_is_told_the_case_subject_and_kyc_keeps_its_application_line():
    from anvil.rlgym.live.agent import live_agent

    sent = []

    class Reply:
        text = '{"final": {"decision": "close"}}'

    def call(messages):
        sent.append(messages)
        return Reply()

    subject = content.subject_line(CASE)
    next(live_agent(call, "Review the case.", [], application_id="C-1", subject=subject, max_tool_calls=10))
    user = sent[-1][1]["content"]
    assert "Under review: cases C-1" in user and "Application under review" not in user
    next(live_agent(call, "Review the application.", [], application_id="kj-1", max_tool_calls=10))
    assert "Application under review: kj-1" in sent[-1][1]["content"]
