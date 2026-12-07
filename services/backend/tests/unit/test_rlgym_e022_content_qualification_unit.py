"""Studio's stage 6 (G1, G3, G6; agreed with the RL Gym 30 Nov): a content-at-reset version runs Studio's shared engine,
which has no environment until a content reset. The RL Gym qualifies it with the content its record names
(`accepts_content.qualification {case, profile}`), admits it on `ready` alone (its identity is its image and its
per-reset echo), and seals each content episode with the episode's own content. KYC's baked images are unchanged.
A generic in-memory engine double stands in for the container; synthetic, neutral data only."""

import contextlib
import time

import pytest

from anvil.rlgym.catalog import registry
from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content, openenv, worker

DIGEST = "sha256:" + "7" * 64
MODEL = {
    "content_type": "canonical_model",
    "id": "test-canonical",
    "version": "2",
    "sha256": "0" * 64,
}
OPERATIONS = [
    {
        "operation_id": "case.read",
        "effect": "read",
        "input_schema": {"type": "object", "properties": {"case_id": {"type": "string"}}},
    },
    {
        "operation_id": "evidence.request",
        "effect": "write",
        "input_schema": {
            "type": "object",
            "properties": {"case_id": {"type": "string"}, "item": {"type": "string"}},
        },
    },
]


def envelope(body, content_type, cid, major=1, pins=(MODEL,), owner="studio"):
    return {
        "schema_version": "adi.content.v1",
        "content_type": content_type,
        "id": cid,
        "version": "1",
        "sha256": content.content_sha256(body, content_type),
        "owner_app": owner,
        "body_schema": f"urn:adi-labs:content:{content_type}:v{major}",
        "approval": {"state": "approved"},
        "pins": list(pins),
        "body": body,
    }


SPEC = envelope(
    {
        "deployment": {"engine_id": "test-engine", "engine_version": "1", "image_digest": DIGEST},
        "input": {"clock_field": "case.clock_now"},
    },
    "environment_spec",
    "test-env",
    major=2,
)
CASE = envelope(
    {
        "subject": {"collection": "case", "id_field": "case_id", "id": "R-17"},
        "collections": {"case": [{"case_id": "R-17", "entity_id": "BANK-T", "status": "open"}]},
    },
    "dataset_case",
    "test-cases.R-17",
)
PROFILE = envelope(
    {
        "name": "Test Bank",
        "entity": "BANK-T",
        "jurisdiction": "ZZ",
        "time_zone": "UTC",
        "currency": "XTS",
    },
    "profile",
    "studio.test-bank",
    pins=(),
)
ACCEPTS = {
    "environment_spec": {k: SPEC[k] for k in ("id", "version", "sha256")},
    "qualification": {
        "case": {k: CASE[k] for k in ("id", "version", "sha256")},
        "profile": {k: PROFILE[k] for k in ("id", "version", "sha256")},
    },
}
STORE = {e["sha256"]: e for e in (SPEC, CASE, PROFILE)}


def _recipe(**extra):
    # Studio's G6: the shared engine's recipe keeps qualification.read_operation and write_call; it names no baked
    # environment key and no fixtures.
    return {
        "kind": "studio-openenv",
        "image_ref": "test-engine:1",
        "image_digest": DIGEST,
        "port": 8080,
        "qualification": {
            "read_operation": "case.read",
            "write_call": {
                "operation_id": "evidence.request",
                "arguments": {"case_id": "R-17", "item": "probe"},
            },
        },
        **extra,
    }


ENV = {
    "id": "test-env@1",
    "image_digest": DIGEST,
    "seed_sha256": "c" * 64,
    "image_recipe": _recipe(),
}


def load(content_type, ref):
    env = content.verify(STORE[ref["sha256"]], content_type, ref["sha256"])
    assert str(env["id"]) == str(ref["id"]) and str(env["version"]) == str(ref["version"])
    return env


def qual():
    return content.qualification(ACCEPTS, ENV, load)


class SharedEngine:
    """Studio's shared engine as the RL Gym relies on it (stage 6 G1–G3): no environment until a content reset; a content
    reset loads the spec, the case's rows and the profile's bank, echoes every part, and makes the same state from the
    same content; an empty reset is refused, since there is nothing to reset to."""

    def __init__(
        self,
        refuse=None,
        fail_status=None,
        entity_error=None,
        echo_tamper=None,
        keeps_writes=False,
        reads_nothing=False,
        write_noop=False,
    ):
        self.gen, self.loaded, self.writes, self.resets = 0, None, [], []
        self.refuse, self.fail_status, self.entity_error, self.echo_tamper = (
            refuse,
            fail_status,
            entity_error,
            echo_tamper,
        )
        self.keeps_writes, self.reads_nothing, self.write_noop = (
            keeps_writes,
            reads_nothing,
            write_noop,
        )

    def _state(self):
        return content.content_sha256({"loaded": self.loaded, "writes": self.writes})

    def call(self, method, path, body=None):
        if path == "/healthz":
            return {"status": 200, "body": {"status": "ok"}}
        if path == "/readyz":
            return {"status": 200, "body": {"ready": True, "reset_generation": self.gen}}
        if path == "/operations":
            return {"status": 200, "body": {"operations": OPERATIONS if self.loaded else []}}
        if path == "/state":
            return {
                "status": 200,
                "body": {
                    "reset_generation": self.gen,
                    "writes": len(self.writes),
                    "pending": 0,
                    "state_sha256": self._state(),
                    "collections": (self.loaded or {}).get("collections"),
                },
            }
        if path == "/reset":
            self.resets.append(body)
            if self.fail_status is not None:
                return {
                    "status": self.fail_status,
                    **(
                        {"body": {"code": "INTERNAL"}}
                        if self.fail_status
                        else {"error": "URLError"}
                    ),
                }
            c = (body or {}).get("content") or {}
            if not c.get("environment_spec"):
                return {
                    "status": 409,
                    "body": {
                        "code": "SCHEMA_INVALID",
                        "message": "no environment to reset to",
                        "details": {"reason": "content_invalid"},
                    },
                }
            if self.refuse:
                return {
                    "status": 409,
                    "body": {"code": "CONFLICT", "details": {"reason": self.refuse}},
                }
            sealed, self.gen = self.gen, self.gen + 1
            bank = c["profiles"][0]["body"]
            self.loaded = {
                "collections": {
                    **c["case"]["body"]["collections"],
                    "bank_entity": [{"entity": bank["entity"]}],
                }
            }
            if not self.keeps_writes:
                self.writes = []
            echo = {
                f"{n}_sha256": content.content_sha256(c[n]["body"])
                for n in ("environment_spec", "case")
            }
            echo["profiles_sha256"] = [content.content_sha256(p["body"]) for p in c["profiles"]]
            if self.echo_tamper:
                echo[f"{self.echo_tamper}_sha256"] = "f" * 64
            # As Studio's engine answers (app.py reset()): readiness as the observation (an entity mismatch inside it), the
            # echo of what it loaded at the top, beside it.
            obs = {
                "ready": True,
                "reset_generation": self.gen,
                "episode_id": f"ep-{self.gen}",
                **({"environment_error": self.entity_error} if self.entity_error else {}),
            }
            return {
                "status": 200,
                "body": {
                    "observation": obs,
                    "library_revision": None,
                    "content": echo,
                    "reward": None,
                    "done": False,
                    "info": {
                        "sealed_generation": sealed,
                        "sealed_sha256": "e" * 64,
                        "sealed_tool_events": 0,
                    },
                },
            }
        if path == "/step":
            if not self.loaded:
                return {"status": 409, "body": {"code": "CONFLICT", "message": "no environment"}}
            op, args = body["action"]["operation_id"], body["action"].get("arguments") or {}
            if op == "case.read":
                rows = (
                    []
                    if self.reads_nothing
                    else [
                        r
                        for r in self.loaded["collections"].get("case", [])
                        if r.get("case_id") == args.get("case_id")
                    ]
                )
                out = {"status": "completed", "records": rows}
            elif op == "evidence.request":
                if not self.write_noop:
                    self.writes.append(args)
                out = {"status": "completed"}
            else:
                return {
                    "status": 422,
                    "body": {"code": "UNDECLARED_TOOL", "message": f"{op} is not declared"},
                }
            return {
                "status": 200,
                "body": {
                    "observation": {"state": "completed", "output": out, "sequence": 1},
                    "done": False,
                },
            }
        return {"status": 404, "body": {"code": "NOT_FOUND"}}


class FakeTransport:
    def __init__(self, engine):
        self.engine, self.deadline = engine, time.monotonic() + 30

    def request(self, q):
        return self.engine.call(q["method"], q["path"], q.get("body"))

    def close(self):
        pass


def bridge(engine):
    return openenv.Bridge(None, 8080, None, session=FakeTransport(engine))


def checks_on(engine):
    rec = openenv.recipe(ENV, content_at_reset=True)
    return openenv.run_checks(bridge(engine), ENV, rec, qualification=qual())


# --- the recipe and the start ----------------------------------------------------------------------------------


def test_a_shared_engines_recipe_needs_no_baked_environment_or_fixtures():
    with pytest.raises(GymError) as e:
        openenv.recipe(ENV)
    assert e.value.code == "VALIDATION_FAILED"
    assert e.value.details["missing"] == ["environment_key", "qualification.fixtures"]
    rec = openenv.recipe(ENV, content_at_reset=True)
    assert rec["qualification"]["read_operation"] == "case.read" and rec["ready_path"] == "/readyz"
    # Everything else is checked as for any recipe.
    with pytest.raises(GymError) as e:
        openenv.recipe(
            {**ENV, "image_recipe": _recipe(qualification={"read_operation": "case.read"})},
            content_at_reset=True,
        )
    assert e.value.details["missing"] == ["qualification.write_call"]
    with pytest.raises(GymError) as e:
        openenv.recipe({**ENV, "image_digest": "sha256:" + "8" * 64}, content_at_reset=True)
    assert e.value.code == "HASH_MISMATCH"


def test_a_shared_engine_is_admitted_on_ready_alone_and_a_baked_image_as_before():
    rec = openenv.recipe(ENV, content_at_reset=True)
    assert openenv.admit(ENV, rec, {"ready": True}, content_at_reset=True) == {}
    baked = {
        **ENV,
        "image_recipe": _recipe(
            environment_key="kyc-env",
            qualification={
                "read_operation": "application.read",
                "fixtures": ["a-1"],
                "write_call": {"operation_id": "finding.write"},
            },
        ),
    }
    brec = openenv.recipe(baked)
    assert set(openenv.admit(baked, brec, {"ready": True})) == {"environment_key", "seed_sha256"}


def test_the_image_check_asks_only_whether_the_shared_engines_image_is_here(monkeypatch):
    from anvil.rlgym.suites import environment

    seen = []
    monkeypatch.setattr(openenv, "local_image_id", lambda ref: seen.append(ref) or "sha256:x")
    assert environment._image_here(ENV) is True and seen == ["test-engine:1"]


# --- what it is qualified with -----------------------------------------------------------------------------------


def test_qualification_content_is_the_spec_case_and_profile_only():
    q = qual()
    assert set(q["block"]) == {"environment_spec", "case", "profiles"}
    assert q["sent"] == {
        "environment_spec": SPEC["sha256"],
        "case": CASE["sha256"],
        "profiles": [PROFILE["sha256"]],
    }
    assert q["subject"] == {"collection": "case", "id_field": "case_id", "id": "R-17"}
    assert q["refs"] == {
        "environment_spec": content.ref(SPEC),
        "case": content.ref(CASE),
        "profile": content.ref(PROFILE),
    }
    # A dataset case named by a plain reference is pinned as given (a task's case_ref keeps its own form).
    assert content.pin("dataset_case", ACCEPTS["qualification"]["case"]) == content.ref(CASE)


@pytest.mark.parametrize(
    "accepted, version, store, says",
    [
        (
            {"environment_spec": ACCEPTS["environment_spec"]},
            ENV,
            STORE,
            "qualification.case is missing",
        ),
        (
            {
                **ACCEPTS,
                "qualification": {
                    **ACCEPTS["qualification"],
                    "profile": {"id": "p", "version": "1", "sha256": "XYZ"},
                },
            },
            ENV,
            STORE,
            "qualification.profile needs an id, a version and a sha256",
        ),
        (
            ACCEPTS,
            {**ENV, "image_digest": "sha256:" + "9" * 64},
            STORE,
            "but the version's image is",
        ),
        (
            ACCEPTS,
            ENV,
            {**STORE, CASE["sha256"]: {**CASE, "pins": []}},
            "The qualification case is on no canonical",
        ),
        (
            ACCEPTS,
            ENV,
            {**STORE, CASE["sha256"]: {**CASE, "body": {"collections": {}}}},
            "names no subject",
        ),
    ],
)
def test_qualification_content_problems_are_named_before_any_container(
    accepted, version, store, says
):
    def loader(content_type, ref):
        env = store[ref["sha256"]]
        return {**env, "sha256": content.content_sha256(env["body"], content_type)}

    with pytest.raises(GymError) as e:
        content.qualification(accepted, version, loader)
    assert e.value.code == "VALIDATION_FAILED" and says in e.value.message


def test_registry_names_why_a_version_cant_be_qualified_with_content(monkeypatch):
    fetched = []

    @contextlib.contextmanager
    def scope(*_):
        yield "cursor"

    monkeypatch.setattr("anvil.rlgym.common.system_scope", scope)

    def fetch(c, owner, content_type, ref, workspace_id=None, fetched_by=None, fetcher=None):
        fetched.append((c, owner, content_type, workspace_id, fetched_by))
        return load(content_type, ref)

    monkeypatch.setattr(content, "fetch", fetch)
    # A baked image: nothing to send.
    monkeypatch.setattr(content, "accepts", lambda v: (None, None))
    assert registry._qualification_content(ENV) == (None, None)
    # A shared engine: its qualification content, fetched from Studio by hash into the shared store.
    monkeypatch.setattr(content, "accepts", lambda v: (ACCEPTS, None))
    q, refused = registry._qualification_content(ENV)
    assert refused is None and q["sent"] == qual()["sent"]
    assert {f[1:] for f in fetched} == {
        ("studio", t, None, "qualification")
        for t in ("environment_spec", "dataset_case", "profile")
    }
    # The record can't be read: never guessed to be a baked image; infrastructure (an Admin may re-qualify).
    monkeypatch.setattr(
        content, "accepts", lambda v: (None, "Studio's registry is not answering; try again")
    )
    _, (checks, failure) = registry._qualification_content(ENV)
    assert failure == "infrastructure" and checks[0]["name"] == "qualification_content"
    # Content Studio doesn't serve is the version's defect; Studio not answering is infrastructure.
    monkeypatch.setattr(content, "accepts", lambda v: (ACCEPTS, None))
    for code, failure_class in (
        ("NOT_FOUND", "environment_defect"),
        ("HASH_MISMATCH", "environment_defect"),
        ("REGISTRY_UNAVAILABLE", "infrastructure"),
    ):

        def broken(*a, _code=code, **k):
            raise GymError(_code, f"{_code} from Studio")

        monkeypatch.setattr(content, "fetch", broken)
        _, (checks, failure) = registry._qualification_content(ENV)
        assert failure == failure_class and checks[0]["evidence"]["error"] == f"{code} from Studio"
        assert checks[0]["likely_cause"] == (
            openenv.CONTENT_LIKELY_CAUSE["qualification_content"]
            if failure_class == "environment_defect"
            else "Studio's registry record or content API can't be reached"
        )


# --- the checks --------------------------------------------------------------------------------------------------


def test_content_qualification_passes_on_an_engine_that_loads_and_restores_its_content():
    engine = SharedEngine()
    checks, failure = checks_on(engine)
    assert [c["name"] for c in checks] == [
        "identity",
        "health",
        "content_reset",
        "subject_read",
        "write_state",
        "reset",
        "state_cleared",
        "pending_cleared",
    ]
    assert failure is None and all(c["result"] == "pass" for c in checks)
    # Two resets, each with exactly the qualification content; never an empty one.
    block = qual()["block"]
    assert engine.resets == [{"content": block}, {"content": block}]
    identity = checks[0]["evidence"]
    assert identity["mismatches"] == {} and identity["content"] == qual()["refs"]
    read = next(c for c in checks if c["name"] == "subject_read")["evidence"]
    assert read["read_by"] == "case_id" and read["found"] == ["R-17"]
    reset = next(c for c in checks if c["name"] == "reset")["evidence"]
    assert reset["generation"] == {"before": 1, "after": 2} and reset["loaded"] == qual()["sent"]


def test_a_refused_content_reset_fails_qualification_with_the_engines_reason():
    checks, failure = checks_on(SharedEngine(refuse="engine_mismatch"))
    assert failure == "environment_defect" and checks[-1]["name"] == "content_reset"
    assert checks[-1]["evidence"] == {
        "status": 409,
        "generation": None,
        "reason": "engine_mismatch",
    }
    assert checks[-1]["likely_cause"] == openenv.CONTENT_LIKELY_CAUSE["content_reset"]


def test_an_entity_mismatch_or_an_echo_that_differs_fails_the_content_reset():
    checks, failure = checks_on(
        SharedEngine(entity_error="entity_mismatch: R-17 is BANK-T's, the profile BANK-U")
    )
    assert failure == "environment_defect" and checks[-1]["name"] == "content_reset"
    assert checks[-1]["evidence"]["environment_error"].startswith("entity_mismatch")
    checks, failure = checks_on(SharedEngine(echo_tamper="case"))
    ev = checks[-1]["evidence"]
    assert failure == "environment_defect" and checks[-1]["name"] == "content_reset"
    assert (
        "case" in ev["echo"]
        and ev["sent"] == {"case": CASE["sha256"]}
        and ev["loaded"] == {"case": "f" * 64}
    )


def test_a_5xx_or_unanswered_content_reset_is_infrastructure_in_qualification_and_in_a_run():
    for status in (503, 0):
        with pytest.raises(RuntimeError):
            checks_on(SharedEngine(fail_status=status))
        s = openenv.OpenEnvSession(
            None,
            openenv.recipe(ENV, content_at_reset=True),
            None,
            bridge=bridge(SharedEngine(fail_status=status)),
        )
        with pytest.raises(RuntimeError):
            s.request(
                {"op": "reset", "case_id": "C-01", "inject": None, "content": qual()["block"]}
            )


def test_the_subject_must_be_read_by_the_recipes_read_operation():
    checks, failure = checks_on(SharedEngine(reads_nothing=True))
    assert failure == "environment_defect" and checks[-1]["name"] == "subject_read"
    assert checks[-1]["evidence"]["found"] == [] and checks[-1]["evidence"]["read_by"] == "case_id"


def test_a_write_that_changes_nothing_fails_write_state():
    checks, failure = checks_on(SharedEngine(write_noop=True))
    assert failure == "environment_defect" and checks[-1]["name"] == "write_state"


def test_a_second_reset_that_keeps_writes_fails_state_cleared():
    checks, failure = checks_on(SharedEngine(keeps_writes=True))
    assert failure == "environment_defect" and checks[-1]["name"] == "state_cleared"
    assert checks[-1]["likely_cause"] == openenv.CONTENT_LIKELY_CAUSE["state_cleared"]


def test_the_subject_argument_prefers_the_subject_id_field():
    class Ops:
        def __init__(self, schema):
            self.schema = schema

        def call(self, method, path, body=None):
            return {
                "status": 200,
                "body": {"operations": [{"operation_id": "x.read", "input_schema": self.schema}]},
            }

    def arg(schema, field):
        return openenv.subject_argument(bridge(Ops(schema)), "x.read", field)

    assert (
        arg({"properties": {"case_id": {}, "alert_id": {}}, "required": ["alert_id"]}, "case_id")
        == "case_id"
    )
    assert arg({"properties": {"alert_id": {}}, "required": ["alert_id"]}, "case_id") == "alert_id"
    assert arg({"properties": {"q": {}}}, "case_id") is None


# --- a run on the shared engine ----------------------------------------------------------------------------------


def test_a_content_episode_seals_with_its_own_content_and_a_baked_one_with_an_empty_reset():
    engine = SharedEngine()
    s = openenv.OpenEnvSession(
        None, openenv.recipe(ENV, content_at_reset=True), None, bridge=bridge(engine)
    )
    block = qual()["block"]
    assert s.request({"op": "reset", "case_id": "C-01", "inject": None, "content": block})["ok"]
    state = s.request({"op": "state"})
    assert engine.resets == [{"content": block}, {"content": block}]
    assert state["studio_sealed"] == {"generation": 1, "sealed_sha256": "e" * 64, "tool_events": 0}

    class Baked(SharedEngine):
        def call(self, method, path, body=None):
            if path == "/reset" and body is None:
                self.resets.append(None)
                self.gen += 1
                return {
                    "status": 200,
                    "body": {
                        "observation": {"ready": True, "reset_generation": self.gen},
                        "info": {"sealed_generation": self.gen - 1},
                    },
                }
            return super().call(method, path, body)

    baked = Baked()
    s = openenv.OpenEnvSession(
        None, openenv.recipe(ENV, content_at_reset=True), None, bridge=bridge(baked)
    )
    assert s.request({"op": "reset", "case_id": "kj-1", "inject": None})["ok"]
    s.request({"op": "state"})
    assert baked.resets == [None, None]


EPISODE = {
    "id": "e1",
    "run_id": "r",
    "kind": "case",
    "system_id": "m",
    "case_id": "C-01",
    "task_id": "T1",
    "task_revision": 1,
    "attempt": 1,
    "tries": 1,
    "ts_prompt_id": None,
}


def _manifest(**extra):
    return {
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
            "environment": {"version_id": ENV["id"]},
            "template": {
                "output_schema": {
                    "type": "object",
                    "required": ["decision"],
                    "properties": {"decision": {"enum": ["escalate", "close"]}},
                }
            },
            **extra,
        },
        "manifest_sha256": "y",
    }


def test_the_worker_starts_the_shared_engines_session_in_the_runs_frozen_mode(monkeypatch):
    engine = SharedEngine()
    the_bridge = bridge(engine)
    monkeypatch.setattr(
        openenv, "Bridge", lambda container, port, deadline, session=None: the_bridge
    )
    instance = {"container": "c", "local_image_id": DIGEST, "env": ENV}
    block, sent = qual()["block"], qual()["sent"]
    manifest = _manifest(content={"environment_spec": content.ref(SPEC)})
    assert content.content_at_reset(manifest["manifest"]) and not content.content_at_reset(
        _manifest()["manifest"]
    )
    bundle = worker.execute(
        EPISODE,
        {"episode_timeout_s": 20},
        manifest,
        instance,
        {"assignment": "Review the case."},
        None,
        episode_content=(block, sent),
    )
    assert bundle["content"] == {"sent": sent, "loaded": sent}
    calls = [t for t in bundle["transcript"] if "tool" in t]
    assert calls[0]["tool"] == "case.read" and calls[0]["args"] == {"case_id": "R-17"}
    # Reset with the content, then sealed with the same content.
    assert engine.resets == [{"content": block}, {"content": block}]
    # A run without content on the same version is read as a baked image, whose recipe is incomplete.
    with pytest.raises(GymError) as e:
        worker.execute(
            EPISODE, {"episode_timeout_s": 20}, _manifest(), instance, {"assignment": "x"}, None
        )
    assert (
        e.value.code == "VALIDATION_FAILED"
        and "qualification.fixtures" in e.value.details["missing"]
    )


def test_admission_refuses_a_shared_engine_run_with_a_task_that_brings_no_content(monkeypatch):
    from anvil.rlgym.runs import service

    monkeypatch.setattr(
        content, "fetch", lambda c, owner, content_type, ref, *a, **k: load(content_type, ref)
    )
    version = {
        "id": ENV["id"],
        "image_digest": DIGEST,
        "accepts_content": ACCEPTS,
        "accepts_library": {
            "format": "adi.utility.policy-library.v1.2",
            "fact_catalog_version": "f@1",
        },
    }
    v2 = {"task_id": "T-V2-0001", "revision": 1, "private_v2": {"pins": {}}}
    bare = {"task_id": "T-KYC-0001", "revision": 3}
    spec, problems = service.content_environment(None, version, [v2], [])
    assert spec["sha256"] == SPEC["sha256"] and problems == []
    _, problems = service.content_environment(None, version, [v2, bare], [])
    assert problems == [
        "test-env@1 loads every episode's content at reset, but T-KYC-00 r3 bring none (only tasks "
        "exported in the v2 form do)"
    ]
    # The other environment problems, as before the helper was extracted.
    _, problems = service.content_environment(None, {**version, "accepts_content": {}}, [v2], [])
    assert problems == [
        "test-env@1 doesn't load content at reset (no accepts_content): tasks that bring their own "
        "content can't run on it"
    ]
    _, problems = service.content_environment(
        None, {**version, "image_digest": "sha256:" + "9" * 64}, [v2], []
    )
    assert problems == [
        f"the spec runs on engine image {DIGEST}, but the version's image is sha256:{'9' * 64}: the "
        "engine would refuse every reset"
    ]
    _, problems = service.content_environment(
        None, {**version, "accepts_library": {"project_id": "prj_x"}}, [v2], [v2]
    )
    assert problems == [
        "the environment loads one project's library (its accepts_library names a project): tasks "
        "that pin their own revision need it without one"
    ]


def test_admission_checks_a_shared_engines_image_as_content_at_reset(monkeypatch):
    """The rehearsal's first UC2 run (run-0259, 1 Dec 2026) was refused on one item: admission's image check read the
    shared engine's recipe as a baked image ("The studio-openenv recipe is incomplete"), while the worker, the suite's
    image check and qualification already read it as content-at-reset. Admission now asks the same question: do the
    run's tasks bring their own content, and does the version's record name the spec it loads at reset?"""
    from anvil.rlgym.runs import service as runs

    asked = []
    monkeypatch.setattr(
        content,
        "accepts",
        lambda v: asked.append(v["id"]) or ({"environment_spec": {"id": "spec"}}, None),
    )
    env = {"version": {"id": ENV["id"]}}
    v2 = [{"task_id": "t", "private_v2": {"pins": {}}}]
    assert runs.image_at_reset(env, v2) is True and asked == [ENV["id"]]
    with pytest.raises(GymError, match="incomplete"):
        openenv.recipe(ENV)  # the baked rule admission applied before
    assert openenv.recipe(ENV, runs.image_at_reset(env, v2))["image_ref"] == "test-engine:1"
    # A KYC run (no task brings its own content) reads nothing more, and the baked rule stands.
    asked.clear()
    assert runs.image_at_reset(env, [{"task_id": "k"}]) is False and asked == []
    assert runs.image_at_reset(None, v2) is False and asked == []
    # A record that names no spec, or can't be read, is checked as a baked image (the content check names why).
    for answer in ((None, "Studio is not answering"), ({}, None)):
        monkeypatch.setattr(content, "accepts", lambda v, a=answer: a)
        assert runs.image_at_reset(env, v2) is False


def test_a_run_that_passed_admission_resolves_the_shared_engines_image_by_the_same_rule(
    monkeypatch,
):
    """run-0260 (1 Dec 2026) passed admission, then was refused at run start: "Environment image built locally: The
    studio-openenv recipe is incomplete". Resolving the image for the manifest read the recipe as a baked image. It now
    uses admission's rule; a KYC run (no task with its own content) and a non-Studio image are resolved as before."""
    from anvil.rlgym.runs import images
    from anvil.rlgym.runs import service as runs

    calls = []
    monkeypatch.setattr(
        openenv,
        "resolve",
        lambda c, vid, env, at_reset=False: calls.append((vid, at_reset)) or "img",
    )
    monkeypatch.setattr(images, "build", lambda c, vid: calls.append((vid, "built")) or "built")
    monkeypatch.setattr(content, "accepts", lambda v: ({"environment_spec": {"id": "spec"}}, None))
    r = {
        "env": {"version": {"id": ENV["id"]}},
        "env_row": ENV,
        "tasks": [{"task_id": "t", "private_v2": {"pins": {}}}],
    }
    assert runs.run_image(None, r) == "img" and calls == [(ENV["id"], True)]
    calls.clear()
    assert runs.run_image(None, {**r, "tasks": [{"task_id": "k"}]}) == "img" and calls == [
        (ENV["id"], False)
    ]
    calls.clear()
    assert (
        runs.run_image(None, {**r, "env_row": {"id": ENV["id"], "image_recipe": None}}) == "built"
    )
    assert calls == [(ENV["id"], "built")]


def test_req_e5_qualification_omits_profile_when_verified_spec_has_no_profile_map():
    accepted = {
        "environment_spec": ACCEPTS["environment_spec"],
        "qualification": {"case": ACCEPTS["qualification"]["case"]},
    }
    qualified = content.qualification(accepted, ENV, load)
    assert set(qualified["block"]) == {"environment_spec", "case"}
    assert set(qualified["sent"]) == {"environment_spec", "case"}
    assert set(qualified["refs"]) == {"environment_spec", "case"}


def test_req_e5_qualification_missing_profile_refuses_profile_mapped_spec():
    mapped = envelope(
        {**SPEC["body"], "profile_map": {"model": "fixture@1", "collections": {}}},
        "environment_spec",
        SPEC["id"],
        major=2,
    )
    accepted = {
        "environment_spec": content.ref(mapped),
        "qualification": {"case": ACCEPTS["qualification"]["case"]},
    }
    reads = []

    def read(kind, pin):
        reads.append(kind)
        return content.verify(mapped, kind, pin["sha256"])

    with pytest.raises(GymError, match="qualification.profile is missing"):
        content.qualification(accepted, ENV, read)
    assert reads == ["environment_spec"]


def test_req_e5_qualification_uses_pinned_clock_and_requires_emitted_digest_echo():
    clock = {"now": "2026-12-07T12:00:00", "time_zone": "UTC"}
    digest = content.content_sha256(clock)
    accepted = {
        "environment_spec": ACCEPTS["environment_spec"],
        "qualification": {
            "case": ACCEPTS["qualification"]["case"],
            "clock": {**clock, "sha256": digest},
        },
    }
    qualified = content.qualification(accepted, ENV, load)
    assert qualified["block"]["clock"] == clock
    assert qualified["sent"]["clock"] == digest
    assert qualified["refs"]["clock"] == {"sha256": digest}
    with pytest.raises(GymError, match="loaded different clock"):
        content.check_echo(
            qualified["sent"],
            {
                "content": {
                    f"{key}_sha256": val for key, val in qualified["sent"].items() if key != "clock"
                }
            },
        )
    accepted["qualification"]["clock"]["now"] = "2026-12-08T12:00:00"
    with pytest.raises(GymError, match="differs from its pinned digest"):
        content.qualification(accepted, ENV, load)
    accepted["qualification"]["clock"]["now"] = "2026-12-08"
    with pytest.raises(GymError, match="exact local ISO timestamp"):
        content.qualification(accepted, ENV, load)


def test_req_e5_qualification_normalizes_integer_envelope_versions_for_native_runtime():
    qualified = content.qualification(
        ACCEPTS,
        ENV,
        lambda kind, pin: {**load(kind, pin), "version": 1},
    )
    assert qualified["block"]["environment_spec"]["version"] == "1"
    assert qualified["block"]["case"]["version"] == "1"
    assert qualified["block"]["profiles"][0]["version"] == "1"
