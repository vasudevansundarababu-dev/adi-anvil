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
    rec = {
        "kind": "studio-openenv",
        "image_ref": "engine:1",
        "image_digest": DIGEST,
        "port": 8080,
        "environment_key": "engine",
        "qualification": {
            "read_operation": "records.read",
            "fixtures": ["C-1"],
            "write_call": {"operation_id": "route.send"},
        },
    }
    return {
        "id": "engine-env@1",
        "image_digest": DIGEST,
        "seed_sha256": "c" * 64,
        "image_recipe": rec,
    }


OPERATIONS = [
    {
        "operation_id": "records.read",
        "effect": "read",
        "input_schema": {"type": "object", "properties": {"case_id": {"type": "string"}}},
    },
    {
        "operation_id": "route.send",
        "effect": "write",
        "input_schema": {"type": "object", "properties": {"route": {"type": "string"}}},
    },
    {
        "operation_id": "ledger.read",
        "effect": "read",
        "input_schema": {"type": "object", "properties": {"case_id": {"type": "string"}}},
    },
]


class ContentEngine:
    """The engine contract the RL Gym relies on: load `content` at reset, echo its hashes, answer reads from the case
    records, answer scripted calls by call number, report a broken fixture as environment_error."""

    def __init__(self, echo_tamper=None, broken_ledger=False, refuse_reset=None, reset_error=None):
        self.gen, self.resets, self.calls, self.case, self.script = 0, [], {}, None, []
        self.echo_tamper, self.broken_ledger = echo_tamper, broken_ledger
        self.refuse_reset, self.reset_error = refuse_reset, reset_error
        self.steps = 0

    def call(self, method, path, body=None):
        if path == "/reset" and self.refuse_reset:
            # Studio's error body (as the E-012 path reads it): code and details at the top level.
            return {
                "status": 409,
                "body": {"code": self.refuse_reset, "details": {"reason": self.refuse_reset}},
            }
        if path == "/reset":
            self.resets.append(body)
            self.gen += 1
            self.calls = {}
            c = (body or {}).get("content") or {}
            if c:
                self.case = (c.get("case") or {}).get("body")
                self.script = c.get("script") or []
            loaded = {}
            for name in ("environment_spec", "case", "library_revision"):
                if c.get(name):
                    loaded[f"{name}_sha256"] = content.content_sha256(c[name]["body"])
            if c.get("profiles"):
                loaded["profiles_sha256"] = [
                    content.content_sha256(p["body"]) for p in c["profiles"]
                ]
            for name in ("script", "clock", "refuse"):
                if name in c:
                    loaded[f"{name}_sha256"] = content.content_sha256(c[name])
            if self.echo_tamper:
                loaded[f"{self.echo_tamper}_sha256"] = "f" * 64
            # Studio's engine (app.py reset()): the echo of what it loaded (a sha256 per part, plus its own counts) is
            # at the top of the /reset answer, beside `observation`; a reset-time environment error is in the observation.
            obs = {
                "ready": True,
                "reset_generation": self.gen,
                "episode_id": f"ep-{self.gen}",
                **({"environment_error": self.reset_error} if self.reset_error else {}),
            }
            return {
                "status": 200,
                "body": {
                    "observation": obs,
                    **({"content": {**loaded, "scripted_calls": len(self.script)}} if c else {}),
                    "info": {"sealed_generation": self.gen - 1, "sealed_sha256": "e" * 64},
                },
            }
        if path == "/operations":
            return {"status": 200, "body": {"operations": OPERATIONS}}
        if path == "/state":
            return {
                "status": 200,
                "body": {
                    "reset_generation": self.gen,
                    "collections": (self.case or {}).get("collections"),
                },
            }
        if path == "/step":
            self.steps += 1
            op, args = body["action"]["operation_id"], body["action"]["arguments"]
            n = self.calls[op] = self.calls.get(op, 0) + 1
            if op == "records.read":
                rows = (self.case or {}).get("collections", {}).get("cases", [])
                out = {"records": [r for r in rows if r.get("case_id") == args.get("case_id")]}
            elif op == "route.send":
                scripted = next(
                    (s for s in self.script if s["operation_id"] == op and s["call_n"] == n), None
                )
                out = (scripted or {}).get("returns") or {"receipt": {"status": "accepted"}}
            elif op == "ledger.read" and self.broken_ledger:
                return {
                    "status": 200,
                    "body": {
                        "observation": {
                            "state": "failed",
                            "output": None,
                            "environment_error": "ledger fixture missing",
                        }
                    },
                }
            else:
                out = {"records": []}
            return {
                "status": 200,
                "body": {"observation": {"state": "completed", "output": out, "sequence": n}},
            }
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
    return openenv.OpenEnvSession(
        None,
        rec,
        None,
        bridge=openenv.Bridge(None, 8080, None, session=FakeTransport(engine)),
        library_revision=library_revision,
    )


def envelope(body, content_type, major=1, cid="x"):
    return {
        "schema_version": "adi.content.v1",
        "content_type": content_type,
        "id": cid,
        "version": "1",
        "sha256": content.content_sha256(body, content_type),
        "owner_app": "studio",
        "body_schema": f"urn:adi-labs:content:{content_type}:v{major}",
        "approval": {"state": "approved"},
        "pins": [],
        "body": body,
    }


CASE = {
    "subject": {"collection": "cases", "id_field": "case_id", "id": "C-1"},
    "collections": {"cases": [{"case_id": "C-1", "status": "open"}]},
}
SCRIPT = [
    {"operation_id": "route.send", "call_n": 1, "returns": {"receipt": {"status": "rejected"}}},
    {"operation_id": "route.send", "call_n": 2, "returns": {"receipt": {"status": "accepted"}}},
]
CLOCK = {"now": "2026-01-05T09:00:00", "time_zone": "UTC"}


def episode_content():
    return content.reset_content(
        envelope({"tools": ["records.read", "route.send"]}, "environment_spec", 2, "env"),
        envelope(CASE, "dataset_case", 1, "cases/C-1"),
        None,
        SCRIPT,
        CLOCK,
    )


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


EPISODE = {
    "id": "e1",
    "run_id": "r",
    "kind": "case",
    "system_id": "m",
    "case_id": "C-1",
    "task_id": "T1",
    "task_revision": 1,
    "attempt": 1,
    "tries": 1,
    "ts_prompt_id": None,
}
MANIFEST = {
    "manifest": {
        "models": [
            {
                "system_id": "m",
                "version": 1,
                "model_id": "mock/generic-reader-v1",
                "provider": "mock",
                "config_sha256": "x",
            }
        ],
        "execution_mode": "controlled_mock",
        "note": "synthetic",
        "environment": {"version_id": "engine-env@1"},
        "template": {
            "output_schema": {
                "type": "object",
                "required": ["decision"],
                "properties": {"decision": {"enum": ["escalate", "close"]}},
            }
        },
    },
    "manifest_sha256": "y",
}
INSTANCE = {"container": "c", "local_image_id": DIGEST, "env": _env()}


def run(engine, ec):
    return worker.execute(
        EPISODE,
        {"episode_timeout_s": 20},
        MANIFEST,
        INSTANCE,
        {"assignment": "Review the case."},
        lambda: session_for(engine),
        episode_content=ec,
    )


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
        worker.execute(
            EPISODE,
            {"episode_timeout_s": 20},
            MANIFEST,
            bridge_env,
            {"assignment": "x"},
            None,
            episode_content=episode_content(),
        )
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
    next(
        live_agent(
            call, "Review the case.", [], application_id="C-1", subject=subject, max_tool_calls=10
        )
    )
    user = sent[-1][1]["content"]
    assert "Under review: cases C-1" in user and "Application under review" not in user
    next(live_agent(call, "Review the application.", [], application_id="kj-1", max_tool_calls=10))
    assert "Application under review: kj-1" in sent[-1][1]["content"]


# --- per task (two projects of one template: India and US) ------------------------------------------------------


def _store(monkeypatch, *envelopes):
    """The content store, in memory: an envelope by its hash, and only under the pinned identity when one is asked."""
    store = {(e["content_type"], e["sha256"]): e for e in envelopes}

    def get(c, t, sha, ws=None, content_id=None, version=None):
        e = store.get((t, sha))
        if (
            e is not None
            and content_id is not None
            and (str(e["id"]), str(e["version"])) != (str(content_id), str(version))
        ):
            return None
        return e

    monkeypatch.setattr(content, "get", get)


INDIA = envelope({"entity": "bank-india", "time_zone": "Asia/Kolkata"}, "profile", 1, "prj_a.india")
US = envelope({"entity": "bank-us", "time_zone": "America/New_York"}, "profile", 1, "prj_b.us")
LIB_IN = envelope(
    {
        "schema_version": "adi.utility.policy-library.v1.2",
        "fact_catalog": "aml.facts@1",
        "sops": [{"sop_id": "ESC-01", "text": "India"}],
    },
    "library_revision",
    2,
    "plx-india",
)
LIB_US = envelope(
    {
        "schema_version": "adi.utility.policy-library.v1.2",
        "fact_catalog": "aml.facts@1",
        "sops": [{"sop_id": "ESC-01", "text": "US"}],
    },
    "library_revision",
    2,
    "plx-us",
)
CASE_IN = envelope(CASE, "dataset_case", 1, "aml.C-01")
CASE_US = envelope({**CASE, "variant": "us"}, "dataset_case", 1, "aml.C-01-us")
SPEC = envelope({"tools": ["records.read", "route.send"]}, "environment_spec", 2, "env")
REFUSE = [{"operation_id": "rating.change", "reason": "Level 2 may not change a risk rating"}]
PER_TASK = {
    "content": {
        "environment_spec": content.ref(SPEC),
        "refuse": REFUSE,
        "tasks": {
            "T-IN@r1": {
                "profiles": [content.ref(INDIA)],
                "library_revision": content.ref(LIB_IN),
                "cases": {
                    "C-01": {
                        "case": content.ref(CASE_IN),
                        "script": SCRIPT,
                        "clock": {"now": "2026-11-12T09:30:00", "time_zone": "Asia/Kolkata"},
                    }
                },
            },
            "T-US@r3": {
                "profiles": [content.ref(US)],
                "library_revision": content.ref(LIB_US),
                "cases": {
                    "C-01": {
                        "case": content.ref(CASE_US),
                        "clock": {"now": "2026-11-12T09:30:00", "time_zone": "America/New_York"},
                    }
                },
            },
        },
    }
}


def test_each_episode_resets_with_its_own_tasks_profile_library_and_case(monkeypatch):
    _store(monkeypatch, SPEC, INDIA, US, LIB_IN, LIB_US, CASE_IN, CASE_US)
    india, sent_in = content.load_episode(
        None, "ws", PER_TASK, {"task_id": "T-IN", "task_revision": 1, "case_id": "C-01"}
    )
    us, sent_us = content.load_episode(
        None, "ws", PER_TASK, {"task_id": "T-US", "task_revision": 3, "case_id": "C-01"}
    )
    # Same case id, two tasks: each its own case, bank profile, library revision and clock; the run's parts are shared.
    assert india["case"]["id"] == "aml.C-01" and us["case"]["id"] == "aml.C-01-us"
    assert [p["id"] for p in india["profiles"]] == ["prj_a.india"] and [
        p["id"] for p in us["profiles"]
    ] == ["prj_b.us"]
    assert india["library_revision"]["body"]["sops"][0]["text"] == "India"
    assert sent_us["library_revision"] == LIB_US["sha256"] and sent_us["profiles"] == [US["sha256"]]
    assert (
        india["clock"]["time_zone"] == "Asia/Kolkata"
        and us["clock"]["time_zone"] == "America/New_York"
    )
    assert "script" in india and "script" not in us
    assert (
        india["refuse"] == us["refuse"] == REFUSE
        and india["environment_spec"] == us["environment_spec"]
    )


def test_a_task_with_content_but_none_for_the_case_or_a_missing_piece_is_blocked(monkeypatch):
    _store(monkeypatch, SPEC, INDIA, LIB_IN, CASE_IN, CASE_US, LIB_US)
    with pytest.raises(GymError) as e:
        content.load_episode(
            None, "ws", PER_TASK, {"task_id": "T-IN", "task_revision": 1, "case_id": "C-02"}
        )
    assert e.value.code == "CONTENT_BLOCKED" and "case C-02 of task T-IN" in e.value.message
    with pytest.raises(GymError) as e:  # US's profile is not stored
        content.load_episode(
            None, "ws", PER_TASK, {"task_id": "T-US", "task_revision": 3, "case_id": "C-01"}
        )
    assert e.value.code == "CONTENT_BLOCKED" and "profile prj_b.us" in e.value.message
    # Another revision of the task has no pinned content of its own: it is not given another revision's.
    other, _ = content.load_episode(
        None, "ws", PER_TASK, {"task_id": "T-IN", "task_revision": 2, "case_id": "C-01"}
    )
    assert "case" not in other and "profiles" not in other
    # A manifest without content (every KYC run) sends nothing.
    assert content.load_episode(
        None, "ws", {"tasks": []}, {"task_id": "K", "task_revision": 1, "case_id": "x"}
    ) == (None, {})


def test_a_case_ref_pins_its_dataset_case():
    ref = {
        "dataset_alias": "aml-cases",
        "dataset_version": 3,
        "case_id": "I01-05",
        "sha256": "b" * 64,
    }
    assert content.pin("dataset_case", ref) == {
        "content_type": "dataset_case",
        "id": "aml-cases.I01-05",
        "version": "3",
        "sha256": "b" * 64,
    }
    assert (
        content.pin("profile", {"id": "prj_a.india", "version": 2, "sha256": "c" * 64})["version"]
        == "2"
    )


def test_the_tasks_library_revision_is_sent_as_a_content_part_and_its_echo_checked(monkeypatch):
    _store(monkeypatch, SPEC, INDIA, LIB_IN, CASE_IN)
    ec = content.load_episode(
        None, "ws", PER_TASK, {"task_id": "T-IN", "task_revision": 1, "case_id": "C-01"}
    )
    engine = ContentEngine()
    bundle = worker.execute(
        {**EPISODE, "task_id": "T-IN", "case_id": "C-01"},
        {"episode_timeout_s": 20},
        MANIFEST,
        INSTANCE,
        {"assignment": "Review the case."},
        lambda: session_for(engine),
        episode_content=ec,
    )
    assert engine.resets[0]["content"]["library_revision"]["id"] == "plx-india"
    assert bundle["content"]["loaded"]["library_revision"] == LIB_IN["sha256"]
    with pytest.raises(GymError) as e:
        worker.execute(
            {**EPISODE, "task_id": "T-IN", "case_id": "C-01"},
            {"episode_timeout_s": 20},
            MANIFEST,
            INSTANCE,
            {"assignment": "x"},
            lambda: session_for(ContentEngine(echo_tamper="library_revision")),
            episode_content=ec,
        )
    assert e.value.code == "CONTENT_BLOCKED" and "library_revision" in e.value.message


# --- admission freezes each task's and each pair's content (content.freeze) -------------------------------------


def _private(tid, profile, library, *cases):
    return {
        "schema": "rlgym.task-private.v2",
        "bound_profile": content.ref(profile),
        "pins": {
            "profiles": [
                {
                    "id": profile["id"],
                    "version": int(profile["version"]),
                    "sha256": profile["sha256"],
                }
            ],
            "library_revision": {
                "id": library["id"],
                "version": int(library["version"]),
                "sha256": library["sha256"],
            },
            "environment": {"id": "engine-env", "version": 1},
            "dataset": {"alias": "aml", "version": 1},
        },
        "cases": list(cases),
    }


def _engine_case(cid, case_env, **extra):
    alias, _, dataset_case = case_env["id"].partition(".")
    return {
        "case_id": cid,
        "case_ref": {
            "dataset_alias": alias,
            "dataset_version": int(case_env["version"]),
            "case_id": dataset_case,
            "sha256": case_env["sha256"],
        },
        **extra,
    }


def test_admission_freezes_each_tasks_profiles_library_and_each_pairs_case(monkeypatch):
    from anvil.rlgym.runs import sampling

    india_case = envelope(CASE, "dataset_case", 1, "aml.C-01")
    us_case = envelope({**CASE, "variant": "us"}, "dataset_case", 1, "aml.C-01us")
    for e in (india_case, us_case):
        e["owner_app"] = "studio"
    _store(monkeypatch, INDIA, US, LIB_IN, LIB_US)  # Authoring's, stored at import
    served = {e["sha256"]: e for e in (india_case, us_case)}
    asked = []

    def studio(owner, sha):
        asked.append((owner, sha))
        return served[sha]

    monkeypatch.setattr(
        content, "put", lambda c, env, workspace_id=None, fetched_by="rlgym": content.ref(env)
    )
    tasks = [
        {
            "task_id": "T-IN",
            "revision": 1,
            "case_selector": {"case_ids": ["C-01"]},
            "private_v2": _private(
                "T-IN",
                INDIA,
                LIB_IN,
                _engine_case(
                    "C-01",
                    india_case,
                    script=SCRIPT,
                    clock={"now": "2026-11-12T09:30:00", "time_zone": "Asia/Kolkata"},
                ),
            ),
        },
        {
            "task_id": "T-US",
            "revision": 3,
            "case_selector": {"case_ids": ["C-01"]},
            "private_v2": _private("T-US", US, LIB_US, _engine_case("C-01", us_case)),
        },
    ]
    pairs, _ = sampling.own_pairs(tasks)
    part, problems = content.freeze(
        None,
        "ws",
        tasks,
        pairs,
        refuse=REFUSE,
        operations={"records.read", "route.send", "rating.change"},
        fetcher=studio,
    )
    assert problems == [] and [o for o, _ in asked] == ["studio", "studio"]
    assert part["refuse"] == REFUSE and set(part["tasks"]) == {"T-IN@r1", "T-US@r3"}
    india, us = part["tasks"]["T-IN@r1"], part["tasks"]["T-US@r3"]
    assert india["profiles"] == [content.ref(INDIA)] and us["library_revision"] == content.ref(
        LIB_US
    )
    assert india["cases"]["C-01"] == {
        "case": content.ref(india_case),
        "script": SCRIPT,
        "clock": {"now": "2026-11-12T09:30:00", "time_zone": "Asia/Kolkata"},
    }
    assert us["cases"]["C-01"] == {"case": content.ref(us_case)}
    # What admission froze is exactly what each episode loads.
    _store(monkeypatch, INDIA, US, LIB_IN, LIB_US, india_case, us_case)
    block, _ = content.load_episode(
        None, "ws", {"content": part}, {"task_id": "T-US", "task_revision": 3, "case_id": "C-01"}
    )
    assert block["case"]["body"]["variant"] == "us" and block["profiles"][0]["id"] == "prj_b.us"
    # KYC runs freeze nothing.
    assert content.freeze(
        None, "ws", [{"task_id": "K", "revision": 1, "case_selector": {}}], []
    ) == (None, [])


def test_admission_names_every_content_problem(monkeypatch):
    from anvil.rlgym.runs import sampling

    keyed = envelope({**CASE, "expected": {"decision": "x"}}, "dataset_case", 1, "aml.C-02")
    nameless = envelope({"collections": {}}, "dataset_case", 1, "aml.C-03")
    for e in (keyed, nameless):
        e["owner_app"] = "studio"
    served = {e["sha256"]: e for e in (keyed, nameless)}

    def studio(owner, sha):
        if sha not in served:
            raise GymError("NOT_FOUND", "Studio has no content with sha256 " + sha[:12])
        return served[sha]

    _store(monkeypatch, INDIA)  # the library revision is missing from the store
    monkeypatch.setattr(
        content, "put", lambda c, env, workspace_id=None, fetched_by="rlgym": content.ref(env)
    )
    missing = {"id": "aml.C-04", "version": "1", "sha256": "9" * 64}
    task = {
        "task_id": "T-IN",
        "revision": 1,
        "case_selector": {"case_ids": ["C-02", "C-03", "C-04"]},
        "private_v2": _private(
            "T-IN",
            INDIA,
            LIB_IN,
            _engine_case(
                "C-02",
                keyed,
                script=[
                    {"operation_id": "teleport", "call_n": 1, "returns": {"status": "completed"}}
                ],
            ),
            _engine_case("C-03", nameless),
            _engine_case("C-04", missing),
        ),
    }
    pairs, _ = sampling.own_pairs([task])
    _, problems = content.freeze(
        None,
        "ws",
        [task],
        pairs,
        refuse=[{"operation_id": "fly", "reason": "no"}],
        operations={"records.read", "route.send"},
        fetcher=studio,
    )
    assert "task T-IN: its library_revision plx-india v1 is not in the content store" in problems
    assert (
        "task T-IN case C-02: the dataset case carries expected; keys never go to the engine"
        in problems
    )
    assert (
        "task T-IN case C-02: scripted operation teleport is not one the environment offers"
        in problems
    )
    assert (
        "task T-IN case C-03: the dataset case names no subject {collection, id} for the agent"
        in problems
    )
    assert any(p.startswith("task T-IN case C-04: Studio has no content") for p in problems)
    assert "the template refuses operation fly, which the environment doesn't offer" in problems


# --- contracts-e022 draft 3 ---------------------------------------------------------------------------------------


def test_a_refused_content_reset_and_an_environment_error_at_reset_stop_before_the_agent_runs():
    for engine, words in (
        (
            ContentEngine(refuse_reset="HASH_MISMATCH"),
            "refused the episode's content (HASH_MISMATCH",
        ),
        (
            ContentEngine(reset_error="case entity NB-US is not the profile's NB-IN"),
            "reported at reset: case entity NB-US",
        ),
    ):
        with pytest.raises(GymError) as e:
            run(engine, episode_content())
        assert e.value.code == "CONTENT_BLOCKED" and words in e.value.message
        assert engine.steps == 0  # the agent never ran: nothing was spent on a broken episode
    # Without content, a refused reset is still E-012's library error (KYC unchanged).
    s = session_for(
        ContentEngine(refuse_reset="library_revision_unavailable"),
        library_revision={"revision_id": "r", "number": 1, "sha256": "a" * 64},
    )
    with pytest.raises(GymError) as e:
        s.request({"op": "reset", "case_id": "kj-1", "inject": None})
    assert e.value.code == "LIBRARY_REVISION_BLOCKED"


def test_admission_freezes_the_environment_spec_and_checks_each_cases_canonical_model(monkeypatch):
    from anvil.rlgym.runs import sampling

    model = [
        {
            "content_type": "canonical_model",
            "id": "banking-canonical",
            "version": "2",
            "sha256": "m" * 64,
        }
    ]
    spec = {
        **envelope(
            {
                "deployment": {"engine_id": "shared"},
                "input": {
                    "library": {
                        "format": "adi.utility.policy-library.v1.2",
                        "fact_catalog_version": "aml.facts@1",
                    }
                },
            },
            "environment_spec",
            2,
            "aml-uc2-env",
        ),
        "pins": model,
    }
    same = {**envelope(CASE, "dataset_case", 1, "aml.C-01"), "owner_app": "studio", "pins": model}
    older = {
        **envelope({**CASE, "v": 1}, "dataset_case", 1, "aml.C-02"),
        "owner_app": "studio",
        "pins": [{**model[0], "version": "1"}],
    }
    _store(monkeypatch, INDIA, LIB_IN)
    served = {e["sha256"]: e for e in (same, older)}
    monkeypatch.setattr(
        content, "put", lambda c, env, workspace_id=None, fetched_by="rlgym": content.ref(env)
    )
    task = {
        "task_id": "T-IN",
        "revision": 1,
        "case_selector": {"case_ids": ["C-01", "C-02"]},
        "private_v2": _private(
            "T-IN", INDIA, LIB_IN, _engine_case("C-01", same), _engine_case("C-02", older)
        ),
    }
    pairs, _ = sampling.own_pairs([task])
    part, problems = content.freeze(
        None, "ws", [task], pairs, fetcher=lambda o, sha: served[sha], environment_spec=spec
    )
    assert part["environment_spec"] == content.ref(spec)
    assert problems == [
        "task T-IN case C-02: the dataset case is on banking-canonical@1, the environment on "
        "banking-canonical@2"
    ]
    _, problems = content.freeze(
        None,
        "ws",
        [task],
        pairs[:1],
        fetcher=lambda o, sha: served[sha],
        environment_spec={**spec, "pins": []},
    )
    assert problems == [
        "the environment spec aml-uc2-env v1 pins no canonical model, so its cases' data can't be "
        "checked against it"
    ]


def test_accepts_content_is_read_from_the_mirror_or_the_live_record(monkeypatch):
    from anvil.rlgym import integrations

    pin = {"id": "aml-uc2-env", "version": "1", "sha256": "s" * 64}
    assert content.accepts({"id": "v@1", "accepts_content": {"environment_spec": pin}}) == (
        {"environment_spec": pin},
        None,
    )
    monkeypatch.setattr(integrations, "registry_get", lambda path, **kw: {"id": "v@1"})
    assert content.accepts({"id": "v@1"}) == (None, None)  # a baked image (KYC)

    def down(path, **kw):
        raise GymError("REGISTRY_UNAVAILABLE", "Studio's registry is not answering; try again")

    monkeypatch.setattr(integrations, "registry_get", down)
    assert content.accepts({"id": "v@1"}) == (None, "Studio's registry is not answering; try again")


def test_a_flat_receipt_names_its_id():
    from anvil.rlgym.scoring import kinds

    flat = {
        "observation": {
            "output": {"status": "completed", "receipt_status": "rejected", "receipt_id": "R-1"}
        }
    }
    assert kinds.receipt_shown(flat) == {"status": "rejected", "id": "R-1"}
    ack = {"observation": {"output": {"receipt_status": "accepted", "acknowledgement_id": "A-9"}}}
    assert kinds.receipt_shown(ack) == {"status": "accepted", "id": "A-9"}
    assert kinds.receipt_shown({"observation": {"output": {"status": "completed"}}}) is None


def test_the_library_rule_is_the_engines_same_major_earlier_minor_same_fact_catalog():
    """Studio's stage 6 design (G5): v1.1 under v1.2 (v1.2 only adds optional sops[]); another major, a later minor or
    another fact catalog would be refused at every reset, so admission refuses the run first."""
    rule = {"format": "adi.utility.policy-library.v1.2", "fact_catalog_version": "aml.facts@1"}

    def lib(fmt, catalog="aml.facts@1"):
        return {"schema_version": fmt, "fact_catalog": catalog}

    assert content.library_problem(lib("adi.utility.policy-library.v1.2"), rule) is None
    assert content.library_problem(lib("adi.utility.policy-library.v1.1"), rule) is None
    assert "earlier minor" in content.library_problem(lib("adi.utility.policy-library.v1.3"), rule)
    assert "earlier minor" in content.library_problem(lib("adi.utility.policy-library.v2.0"), rule)
    assert "earlier minor" in content.library_problem(lib("other.library.v1.1"), rule)
    assert "fact catalog 'kyc.facts@1'" in content.library_problem(
        lib("adi.utility.policy-library.v1.2", "kyc.facts@1"), rule
    )
    assert "names no input.library" in content.library_problem(
        lib("adi.utility.policy-library.v1.2"), None
    )


def test_a_library_format_without_a_minor_is_minor_0():
    """Studio's G5 (confirmed 30 Nov): "adi.utility.policy-library.v1" counts as minor 0, as the spec's format or the
    revision's."""
    rule = {"format": "adi.utility.policy-library.v1.2", "fact_catalog_version": "aml.facts@1"}

    def lib(fmt):
        return {"schema_version": fmt, "fact_catalog": "aml.facts@1"}

    assert content.library_problem(lib("adi.utility.policy-library.v1"), rule) is None
    v1 = {**rule, "format": "adi.utility.policy-library.v1"}
    assert content.library_problem(lib("adi.utility.policy-library.v1"), v1) is None
    assert content.library_problem(lib("adi.utility.policy-library.v1.0"), v1) is None
    assert "earlier minor" in content.library_problem(lib("adi.utility.policy-library.v1.1"), v1)
    assert "earlier minor" in content.library_problem(lib("adi.utility.policy-library.v2"), rule)
    assert "earlier minor" in content.library_problem(lib("adi.utility.policy-library.vX"), rule)


def test_a_task_binding_no_profile_is_refused_where_the_spec_makes_the_bank_from_one(monkeypatch):
    """Studio's G2 (confirmed 30 Nov): with a profile_map the engine needs exactly one profile and refuses a reset
    without one (profile_part_missing), so admission names the task instead of letting every episode be blocked."""
    from anvil.rlgym.runs import sampling

    model = [
        {
            "content_type": "canonical_model",
            "id": "banking-canonical",
            "version": "2",
            "sha256": "m" * 64,
        }
    ]
    case_env = {
        **envelope(CASE, "dataset_case", 1, "aml.C-01"),
        "owner_app": "studio",
        "pins": model,
    }
    _store(monkeypatch, LIB_IN)
    monkeypatch.setattr(
        content, "put", lambda c, env, workspace_id=None, fetched_by="rlgym": content.ref(env)
    )
    private = _private("T-IN", INDIA, LIB_IN, _engine_case("C-01", case_env))
    private = {
        **private,
        "bound_profile": None,
        "pins": {k: v for k, v in private["pins"].items() if k != "profiles"},
    }
    task = {
        "task_id": "T-IN",
        "revision": 1,
        "case_selector": {"case_ids": ["C-01"]},
        "private_v2": private,
    }
    pairs, _ = sampling.own_pairs([task])

    def spec(body):
        return {**envelope(body, "environment_spec", 2, "aml-uc2-env"), "pins": model}

    library = {
        "input": {
            "library": {
                "format": "adi.utility.policy-library.v1.2",
                "fact_catalog_version": "aml.facts@1",
            }
        }
    }
    banked = spec(
        {**library, "profile_map": {"bank_entity": {"rows": ".", "fields": {"entity": "entity"}}}}
    )
    part, problems = content.freeze(
        None, "ws", [task], pairs, fetcher=lambda o, sha: case_env, environment_spec=banked
    )
    assert problems == [
        "task T-IN: the environment makes its bank from a profile (its spec has a profile_map), but "
        "the task binds none"
    ]
    assert part["tasks"]["T-IN@r1"]["profiles"] == []
    # Without a profile_map the engine makes no bank from a profile, so a task without one is fine.
    _, problems = content.freeze(
        None, "ws", [task], pairs, fetcher=lambda o, sha: case_env, environment_spec=spec(library)
    )
    assert problems == []


def test_only_the_tasks_bound_profile_is_sent_and_a_task_binding_none_is_named(monkeypatch):
    from anvil.rlgym.runs import sampling

    _store(monkeypatch, INDIA, US, LIB_IN)
    monkeypatch.setattr(
        content, "put", lambda c, env, workspace_id=None, fetched_by="rlgym": content.ref(env)
    )
    case_env = {**envelope(CASE, "dataset_case", 1, "aml.C-01"), "owner_app": "studio"}
    private = _private("T-IN", INDIA, LIB_IN, _engine_case("C-01", case_env))
    private["pins"]["profiles"].append(
        {"id": US["id"], "version": 1, "sha256": US["sha256"]}
    )  # two pinned, one bound
    task = {
        "task_id": "T-IN",
        "revision": 1,
        "case_selector": {"case_ids": ["C-01"]},
        "private_v2": private,
    }
    pairs, _ = sampling.own_pairs([task])
    part, problems = content.freeze(None, "ws", [task], pairs, fetcher=lambda o, sha: case_env)
    assert problems == [] and part["tasks"]["T-IN@r1"]["profiles"] == [content.ref(INDIA)]
    unbound = {**task, "private_v2": {**private, "bound_profile": None}}
    _, problems = content.freeze(None, "ws", [unbound], pairs, fetcher=lambda o, sha: case_env)
    assert problems == [
        "task T-IN: it binds none of its pinned profiles, so no bank can be sent at reset"
    ]


def test_a_5xx_at_a_content_reset_is_the_engines_own_failure_and_is_retried():
    class Down(ContentEngine):
        def call(self, method, path, body=None):
            if path == "/reset":
                return {"status": 503, "body": {"code": "UNAVAILABLE"}}
            return super().call(method, path, body)

    with pytest.raises(RuntimeError) as e:
        run(Down(), episode_content())
    assert "HTTP 503" in str(e.value) and not isinstance(e.value, GymError)


# --- one build (owner, 3 Dec 2026; Studio v6 §2): a case's v2 script ----------------------------------------------------

SCRIPT_V2 = {
    "script_version": 2,
    "clock": {"horizon": "2026-11-14T18:00:00-05:00"},
    "scripts": [
        {
            "operation": "route.send",
            "match": {"route": "primary"},
            "calls": [
                {
                    "reply": "timeout",
                    "outcome": "unknown",
                    "then": [{"after": {"hours": 36}, "outcome": "accepted"}],
                }
            ],
            "otherwise": "rejected",
            "note": "the primary route answers late",
        }
    ],
}


def test_a_v2_script_is_frozen_and_sent_exactly_as_given_and_its_operations_are_checked(
    monkeypatch,
):
    from anvil.rlgym.runs import sampling

    case_env = envelope(CASE, "dataset_case", 1, "aml.C-01")
    case_env["owner_app"] = "studio"
    _store(monkeypatch, INDIA, LIB_IN)
    monkeypatch.setattr(
        content, "put", lambda c, env, workspace_id=None, fetched_by="rlgym": content.ref(env)
    )
    task = {
        "task_id": "T-IN",
        "revision": 1,
        "case_selector": {"case_ids": ["C-01"]},
        "private_v2": _private(
            "T-IN", INDIA, LIB_IN, _engine_case("C-01", case_env, script=SCRIPT_V2)
        ),
    }
    pairs, _ = sampling.own_pairs([task])
    part, problems = content.freeze(
        None,
        "ws",
        [task],
        pairs,
        operations={"records.read", "route.send"},
        fetcher=lambda owner, sha: case_env,
    )
    assert problems == [] and part["tasks"]["T-IN@r1"]["cases"]["C-01"]["script"] == SCRIPT_V2
    _, problems = content.freeze(
        None, "ws", [task], pairs, operations={"records.read"}, fetcher=lambda owner, sha: case_env
    )
    assert problems == [
        "task T-IN case C-01: scripted operation route.send is not one the environment offers"
    ]
    block, sent = content.reset_content(case=case_env, script=SCRIPT_V2)
    assert block["script"] == SCRIPT_V2 and sent["script"] == content.content_sha256(SCRIPT_V2)
    assert content.script_operations(SCRIPT_V2) == ["route.send"]
    assert content.script_operations(SCRIPT) == [s["operation_id"] for s in SCRIPT]
    assert (
        content.script_operations(None) == []
        and content.script_operations({"script_version": 2}) == []
    )


@pytest.mark.parametrize("member", ["answer", "expected", "key", "keys", "critical_controls"])
def test_a_v2_script_holding_a_key_member_anywhere_is_never_sent(member):
    case_env = envelope(CASE, "dataset_case", 1, "aml.C-01")
    deep = {
        **SCRIPT_V2,
        "scripts": [
            {
                **SCRIPT_V2["scripts"][0],
                "calls": [{"outcome": "accepted", "then": [{"outcome": "x", member: "y"}]}],
            }
        ],
    }
    with pytest.raises(GymError) as e:
        content.reset_content(case=case_env, script=deep)
    assert "carries a key field" in e.value.message
    assert content.key_member(deep) == member and content.key_member(SCRIPT_V2) is None
