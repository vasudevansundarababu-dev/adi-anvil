"""Studio's own OpenEnv environment image (recipe kind `studio-openenv`, plan decision 1b, Part A).

The RL Gym does not build these images: Studio builds them with the local Docker daemon and the version record names
the image (`image_recipe.image_ref`) and its identity (`image_digest`, the local image id). Nothing is pulled.

- Identity: the image found locally must have exactly the registered id, and the recipe's digest must equal the
  version's immutable `image_digest`; otherwise the run is refused and an environment-defect To do card opens.
- Instance: one container per run, no network, read-only root, no capabilities, the same limits as bridge images.
  The server listens on loopback inside the container; the RL Gym reaches it through one `docker exec -i` bridge per
  episode that forwards JSON lines to it (no port is published).
- Admission: before the run starts, `/readyz` must be ready and report the registered environment key, seed and
  (when the recipe states it) spec hashes. A content-at-reset version (Studio's shared engine, stage 6) has no
  environment before a content reset, so only `ready` is required: its identity is its image, and what it serves is
  proven by every reset's echo.
- Episodes: `/reset` starts each one; every agent action is a `/step` bound to the episode's reset generation. At the
  end the RL Gym reads `/state`, resets once more to make the simulator seal the generation, and keeps Studio's sealed
  evidence hash next to its own transcript as a cross-check.
- Qualification (receipt mode `openenv_http`): identity, then the six RL Gym checks over Studio's routes, in a
  disposable container of the same image. A content-at-reset version is qualified with the content its record names
  (G6): a content reset, the case subject's read, a write, and a second content reset that restores the first state.
"""

import hashlib
import json
import os
import re
import time
import uuid

from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content, images, library_pin

KIND = "studio-openenv"
MODE = "openenv_http"
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
READY_WAIT_S = 90
GOVERNED_SEAL_GRACE_S = 20
PATH = re.compile(r"^/[A-Za-z0-9._/-]*$")

# Runs inside the container with its own Python (standard library only). One JSON request per line in, one JSON
# response per line out: {"method", "path", "body"?} -> {"status", "body"} (status 0 when the server is unreachable).
BRIDGE = r"""
import json, sys, urllib.error, urllib.request
base = "http://127.0.0.1:" + sys.argv[1]
for line in sys.stdin:
    q = json.loads(line)
    data = None if q.get("body") is None else json.dumps(q["body"]).encode()
    req = urllib.request.Request(base + q["path"], data=data, method=q["method"],
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=q.get("timeout", 30)) as r:
            raw = r.read()
            out = {"status": r.status, "body": json.loads(raw) if raw else None}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"raw": raw[:500].decode("utf-8", "replace")}
        out = {"status": e.code, "body": body}
    except (urllib.error.URLError, OSError, ValueError) as e:
        out = {"status": 0, "error": type(e).__name__}
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()
"""


def is_openenv(env):
    return bool(env) and (env.get("image_recipe") or {}).get("kind") == KIND


# A baked image's own environment and fixtures (KYC): what `/readyz` reports and what its qualification reads. A
# content-at-reset version runs Studio's shared engine (stage 6, G1), which has no environment until a content reset:
# its environment is the spec sent at every reset, and the fixture it qualifies with is the qualification case's subject
# (G6). So these two are required of baked recipes only.
BAKED_ONLY = ("environment_key", "qualification.fixtures")


def recipe(env, content_at_reset=False):
    """The validated recipe of a `studio-openenv` version (raises VALIDATION_FAILED or HASH_MISMATCH).
    `content_at_reset`: the version loads its content at reset (its record's accepts_content), so BAKED_ONLY isn't
    required."""
    r = dict(env.get("image_recipe") or {})
    from anvil.rlgym.catalog.registry import PROBE_SPEC

    probe = content_at_reset and env.get("schema_version") == PROBE_SPEC
    skip = BAKED_ONLY if content_at_reset else ()
    if probe:
        skip = (*skip, "qualification", "qualification.read_operation", "qualification.write_call")
    missing = [
        k
        for k in ("image_ref", "image_digest", "port", "environment_key", "qualification")
        if not r.get(k) and k not in skip
    ]
    q = r.get("qualification") or {}
    missing += [
        f"qualification.{k}"
        for k in ("read_operation", "fixtures", "write_call")
        if not q.get(k) and f"qualification.{k}" not in skip
    ]
    if missing:
        raise GymError(
            "VALIDATION_FAILED", "The studio-openenv recipe is incomplete", {"missing": missing}
        )
    if not DIGEST.match(str(r["image_digest"])):
        raise GymError("VALIDATION_FAILED", "image_digest must be sha256:<64 hex>")
    if r["image_digest"] != env["image_digest"]:
        # The recipe is not covered by the release guard; the version's image_digest is. They must agree.
        raise GymError(
            "HASH_MISMATCH",
            "The recipe's image digest differs from the released version's image_digest",
            {"recipe": r["image_digest"], "version": env["image_digest"]},
        )
    write = q.get("write_call")
    if not probe and (not isinstance(write, dict) or not write.get("operation_id")):
        raise GymError("VALIDATION_FAILED", "qualification.write_call needs an operation_id")
    port = int(r["port"])
    if not 1 <= port <= 65535:
        raise GymError("VALIDATION_FAILED", "port out of range")
    for key in ("health_path", "ready_path"):
        if r.get(key) and not PATH.match(r[key]):
            raise GymError("VALIDATION_FAILED", f"{key} is not a plain path")
    return {
        **r,
        "port": port,
        "health_path": r.get("health_path") or "/healthz",
        "ready_path": r.get("ready_path") or "/readyz",
        "limits": r.get("limits") or {},
    }


def _seed(env, rec):
    return rec.get("seed_sha256") or env["seed_sha256"]


def expected_identity(env, rec, content_at_reset=False):
    """What `/readyz` must report. The recipe may state the simulator's own seed and spec hashes; otherwise the
    version's seed hash is compared and the spec hash is not (the version's spec hash is the registry record's).

    A content-at-reset version: nothing beyond `ready`. The shared engine has no environment, seed or spec before a
    content reset, so there is nothing of the version's to report. Its identity is its image (the local image id must be
    the version's image_digest, which admission checks is the spec's deployment.image_digest), the engine checks its
    own id and version against the spec at every reset (engine_mismatch), and what it serves is proven per episode by
    the reset's echo of every part."""
    if content_at_reset:
        return {}
    out = {
        "environment_key": rec["environment_key"],
        "seed_sha256": _seed(env, rec),
    }
    if rec.get("spec_sha256"):
        out["spec_sha256"] = rec["spec_sha256"]
    return out


def local_image_id(ref):
    try:
        proc = images._run(["image", "inspect", "--format", "{{.Id}}", ref], timeout=15)
    except Exception:  # Docker missing or slow is reported by the caller as not present
        return None
    return proc.stdout.decode().strip() if proc.returncode == 0 else None


def check_image(env, rec):
    """Returns the local image id, or raises: not present (nothing is pulled), or a different identity."""
    found = local_image_id(rec["image_ref"])
    if not found:
        raise GymError(
            "VALIDATION_FAILED",
            "Studio's image is not present in local Docker; nothing is pulled from the network",
            {"image_ref": rec["image_ref"]},
        )
    if found != rec["image_digest"]:
        raise GymError(
            "HASH_MISMATCH",
            "The local image differs from the registered environment version",
            {"image_digest": {"registered": rec["image_digest"], "observed": found}},
        )
    return found


def resolve(c, vid, env, content_at_reset=False):
    """The environment_images row for a Studio-built image (identity checked every time; nothing is built)."""
    rec = recipe(env, content_at_reset)
    image_id = check_image(env, rec)
    context = hashlib.sha256(json.dumps(env["image_recipe"], sort_keys=True).encode()).hexdigest()
    # The version's seed (a content-at-reset version's record names its spec's seed dataset; nothing is baked in).
    seed = _seed(env, rec)
    return c.execute(
        """INSERT INTO runs.environment_images(environment_version_id,image_tag,local_image_id,base_image,context_sha256,
             image_seed_sha256,cases,build_seconds) VALUES(%s,%s,%s,%s,%s,%s,%s,0)
           ON CONFLICT (environment_version_id) DO UPDATE SET image_tag=EXCLUDED.image_tag,
             local_image_id=EXCLUDED.local_image_id, base_image=EXCLUDED.base_image,
             context_sha256=EXCLUDED.context_sha256, image_seed_sha256=EXCLUDED.image_seed_sha256,
             cases=EXCLUDED.cases, built_at=now() RETURNING *""",
        (
            vid,
            rec["image_ref"],
            image_id,
            "studio-built",
            context,
            seed,
            int((env.get("case_catalog") or {}).get("cases") or 0),
        ),
    ).fetchone()


def start_container(
    label,
    image_id,
    *,
    fixture_review=None,
    ordinary_review=None,
    metric_events=None,
    withheld=None,
    deadline_profile=None,
    probe_catalog=None,
):
    """A no-network instance running the qualified image's native server."""
    name = f"rlgym-{label}-{uuid.uuid4().hex[:6]}"
    private = []
    require(
        not (fixture_review and (ordinary_review or metric_events or withheld or deadline_profile)),
        "CONTENT_BLOCKED",
        "Ordinary runtime inputs and fixture reviewer inputs cannot share an instance",
    )
    if reviewer := ordinary_review or fixture_review:
        path, digest = reviewer
        fixture_allowed = not fixture_review or (
            os.environ.get("ANVIL_FIXTURE_MODE") == "true"
            and os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED", "false") == "false"
        )
        require(
            fixture_allowed
            and path.is_absolute()
            and path.is_file()
            and "," not in str(path)
            and re.fullmatch(r"[0-9a-f]{64}", digest)
            and hashlib.sha256(path.read_bytes()).hexdigest() == digest,
            "CONTENT_BLOCKED",
            "The private reviewer mount requires isolated fixture mode and exact bytes"
            if fixture_review
            else "The private reviewer mount requires exact bytes",
        )
        if fixture_review:
            private = [
                "--mount",
                f"type=bind,src={path},dst=/run/adi-fixture-review/inputs.json,readonly",
                "-e",
                "SIMULATOR_FIXTURE_REVIEW_ENABLED=true",
                "-e",
                f"SIMULATOR_FIXTURE_REVIEW_SHA256={digest}",
            ]
        else:
            private = [
                "--mount",
                f"type=bind,src={path},dst=/run/adi-review/inputs.json,readonly",
                "-e",
                f"SIMULATOR_REVIEW_INPUTS_SHA256={digest}",
            ]
    if metric_events:
        path, digest = metric_events
        require(
            os.environ.get("ANVIL_FIXTURE_MODE") != "true"
            and path.is_absolute()
            and path.is_file()
            and "," not in str(path)
            and re.fullmatch(r"[0-9a-f]{64}", digest)
            and hashlib.sha256(path.read_bytes()).hexdigest() == digest,
            "CONTENT_BLOCKED",
            "The private native metric mount requires ordinary mode and exact bytes",
        )
        private.extend(
            [
                "--mount",
                f"type=bind,src={path},dst=/run/adi-metric-events/inputs.json,readonly",
                "-e",
                "SIMULATOR_METRIC_EVENTS_ENABLED=true",
                "-e",
                f"SIMULATOR_METRIC_EVENTS_SHA256={digest}",
            ]
        )
    if withheld:
        path, digest = withheld
        require(
            os.environ.get("ANVIL_FIXTURE_MODE") != "true"
            and path.is_absolute()
            and path.is_file()
            and "," not in str(path)
            and re.fullmatch(r"[0-9a-f]{64}", digest)
            and hashlib.sha256(path.read_bytes()).hexdigest() == digest,
            "CONTENT_BLOCKED",
            "The private withheld control requires ordinary mode and exact bytes",
        )
        private.extend(
            [
                "--mount",
                f"type=bind,src={path},dst=/run/adi-ordinary-withhold/inputs.json,readonly",
                "-e",
                f"SIMULATOR_WITHHELD_INPUTS_SHA256={digest}",
            ]
        )
    command = []
    if deadline_profile:
        from anvil.rlgym.v3 import episode_deadline_profile

        options, command = episode_deadline_profile.launch_options(deadline_profile, image_id)
        private.extend(options)
    if probe_catalog is not None:
        private.extend(
            [
                "-e",
                f"BANK_PROBE_CATALOG_ID={probe_catalog['catalog_id']}",
                "-e",
                f"BANK_PROBE_CATALOG_VERSION={probe_catalog['catalog_version']}",
            ]
        )
    proc = images._run(
        [
            "run",
            "-d",
            "--name",
            name,
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:size=16m",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--memory",
            "512m",
            "--cpus",
            "1",
            "--pids-limit",
            "64",
            "--label",
            f"ai.adi-labs.rlgym.run={label}",
            "-e",
            f"SIMULATOR_INSTANCE_ID={uuid.uuid4()}",
            *private,
            image_id,
            *command,
        ],
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError("instance_start_failed: " + proc.stderr.decode()[-300:])
    return name


class Bridge:
    """HTTP to the server inside the container, over one `docker exec -i` JSON-lines bridge."""

    def __init__(self, container, port, deadline, session=None):
        self.session = session or images.EnvSession(
            [images.docker(), "exec", "-i", container, "python", "-u", "-c", BRIDGE, str(port)],
            deadline,
        )

    @property
    def deadline(self):
        return self.session.deadline

    def call(self, method, path, body=None, timeout=30):
        return self.session.request(
            {"method": method, "path": path, "body": body, "timeout": timeout}
        )

    def ok(self, method, path, body=None):
        out = self.call(method, path, body)
        if out.get("status") != 200:
            raise RuntimeError(
                f"environment {method} {path} answered {out.get('status')}: {str(out.get('body'))[:200]}"
            )
        return out["body"]

    def close(self):
        self.session.close()


def read_state(bridge):
    """Read the current public snapshot without resetting or exposing it as an agent tool."""
    out = bridge.call("GET", "/state")
    if out.get("status", 200) != 200:
        raise RuntimeError("The environment did not return its state.")
    state = out.get("body", out)
    if not isinstance(state, dict):
        raise RuntimeError("The environment returned an invalid state.")
    return state


def wait_ready(bridge, ready_path):
    """Poll readiness until 200 (the server takes a moment to start). Returns the readiness body."""
    last = None
    while time.monotonic() < bridge.deadline:
        last = bridge.call("GET", ready_path, timeout=5)
        if last.get("status") == 200 and (last.get("body") or {}).get("ready"):
            return last["body"]
        time.sleep(0.5)
    raise RuntimeError(f"environment did not report ready: {last}")


def admit(env, rec, readiness, content_at_reset=False):
    """Admission (Studio's runner.admit): the simulator must be the registered one. Returns the mismatches."""
    mismatches = {}
    for key, value in expected_identity(env, rec, content_at_reset).items():
        if readiness.get(key) != value:
            mismatches[key] = {"registered": value, "observed": readiness.get(key)}
    return mismatches


def start_instance(
    run_id,
    env,
    image_id,
    content_at_reset=False,
    *,
    fixture_review=None,
    ordinary_review=None,
    metric_events=None,
    withheld=None,
    deadline_profile=None,
):
    """Start the run's instance and admit it. Raises GymError HASH_MISMATCH (refused, differences listed) or
    RuntimeError (infrastructure); the container is removed on any failure."""
    rec = recipe(env, content_at_reset)
    options = {}
    if fixture_review:
        options["fixture_review"] = fixture_review
    if ordinary_review:
        require(content_at_reset, "CONTENT_BLOCKED", "The ordinary reviewer needs content reset")
        options["ordinary_review"] = ordinary_review
    if metric_events:
        require(content_at_reset, "CONTENT_BLOCKED", "Native metrics need content reset")
        options["metric_events"] = metric_events
    if withheld:
        require(content_at_reset, "CONTENT_BLOCKED", "Native withholding needs content reset")
        options["withheld"] = withheld
    if deadline_profile:
        require(content_at_reset, "CONTENT_BLOCKED", "Episode deadline profile needs content reset")
        options["deadline_profile"] = deadline_profile
    container = start_container(run_id, image_id, **options)
    bridge = None
    try:
        bridge = Bridge(container, rec["port"], time.monotonic() + READY_WAIT_S)
        readiness = wait_ready(bridge, rec["ready_path"])
        if deadline_profile:
            from anvil.rlgym.v3 import episode_deadline_profile

            episode_deadline_profile.verify_echo(
                deadline_profile, readiness.get(episode_deadline_profile.FIELD)
            )
        mismatches = admit(env, rec, readiness, content_at_reset)
        if mismatches:
            raise GymError(
                "HASH_MISMATCH",
                "The simulator differs from the registered environment version",
                {"mismatches": mismatches},
            )
        if ordinary_review:
            confirmation = images._run(
                ["exec", container, "cat", "/tmp/adi-review-inputs.loaded"], timeout=10
            )
            require(
                confirmation.returncode == 0
                and confirmation.stdout == (ordinary_review[1] + "\n").encode("ascii"),
                "CONTENT_BLOCKED",
                "The qualified simulator did not acknowledge the private ordinary reviewer",
            )
        if metric_events:
            confirmation = images._run(
                ["exec", container, "cat", "/tmp/adi-metric-event-inputs.loaded"], timeout=10
            )
            require(
                confirmation.returncode == 0
                and confirmation.stdout == (metric_events[1] + "\n").encode("ascii"),
                "CONTENT_BLOCKED",
                "The qualified simulator did not acknowledge the private native metric inputs",
            )
        if withheld:
            acknowledgment = images._run(
                ["exec", container, "cat", "/tmp/adi-withheld-inputs.loaded"], timeout=10
            )
            require(
                acknowledgment.returncode == 0
                and acknowledgment.stdout == (withheld[1] + "\n").encode("ascii"),
                "CONTENT_BLOCKED",
                "The qualified simulator did not acknowledge the private withheld control",
            )
        return container, readiness
    except BaseException:
        images.stop_instance(container)
        raise
    finally:
        if bridge:
            bridge.close()


class OpenEnvSession:
    """One episode on a Studio simulator, speaking the runner's session protocol (`reset`, `call`, `state`)."""

    def __init__(
        self,
        container,
        rec,
        deadline,
        bridge=None,
        library_revision=None,
        *,
        metric_events_bound=False,
        deadline_profile=None,
        governed_deadline=False,
    ):
        self.rec = rec
        self.metric_events_bound = metric_events_bound
        self.deadline_profile = deadline_profile
        self.actor_deadline = deadline if governed_deadline else None
        transport_deadline = deadline + GOVERNED_SEAL_GRACE_S if governed_deadline else deadline
        self.bridge = bridge or Bridge(container, rec["port"], transport_deadline)
        self.generation = None
        self.episode = None
        # E-012: the pinned library revision ({revision_id, sha256, …}) every reset asks for; None: an empty reset.
        self.library_revision = library_revision
        # E-022: the next reset's content block (set per episode by the reset request); None: nothing sent.
        self.content = None

    def _reset(self):
        """POST /reset: empty as before without a pin; with one, the pin in the body, and the environment's echo of
        what policy.read now serves checked against it (GymError LIBRARY_REVISION_BLOCKED otherwise)."""
        body = library_pin.reset_body(self.library_revision)
        if self.content:
            # E-022 §5 (contracts-e022 §11): this episode's content (spec, case, profiles, script, clock) beside the
            # library pin. Without it the reset body is exactly as before (KYC's baked images).
            body = {**(body or {}), content.RESET_FIELD: self.content}
        if body is None:
            return self.bridge.ok("POST", "/reset"), None
        out = self.bridge.call("POST", "/reset", body)
        if out.get("status") != 200:
            err = out.get("body") if isinstance(out.get("body"), dict) else {}
            # Studio 9a0b179: details.reason is library_revision_unavailable (404 not found; 409 hash mismatch or an
            # environment with its own library) or library_revision_incompatible (409: a bulletin names a rule the
            # revision lacks). A refused reset changes nothing in the environment.
            reason = (err.get("details") or {}).get("reason") or err.get("code")
            status = out.get("status") or 0
            if self.content and (status == 0 or status >= 500):
                # Studio's stage 6 design (G3): content problems are always a 4xx, so a 5xx, or no answer at all (the
                # bridge's status 0), is the engine's own failure: an infrastructure error, retried within the run's
                # retries, never charged to the content.
                raise RuntimeError(
                    "environment reset failed: "
                    + (
                        f"the engine answered HTTP {status}"
                        if status
                        else f"no answer from the engine ({out.get('error')})"
                    )
                )
            if self.content:
                # contracts-e022 draft 3 §11 / G3: the engine refuses content it can't load (hash_mismatch,
                # entity_mismatch, profile_part_missing, case_invalid, library_incompatible, engine_mismatch): an
                # environment error, never retried.
                raise GymError(
                    "CONTENT_BLOCKED",
                    f"Blocked: the environment refused the episode's content "
                    f"({reason or 'http_' + str(out.get('status'))}, HTTP {out.get('status')})",
                    {"reason": reason, "status": out.get("status")},
                )
            raise GymError(
                "LIBRARY_REVISION_BLOCKED",
                f"Blocked: the environment couldn't load the pinned {library_pin.label(self.library_revision)} "
                f"({reason or 'http_' + str(out.get('status'))}, HTTP {out.get('status')})",
                {"reason": reason, "status": out.get("status")},
            )
        got = out.get("body") or {}
        return got, (
            library_pin.served(self.library_revision, got.get("observation"))
            if self.library_revision
            else None
        )

    def request(self, body):
        op = body.get("op")
        if op == "reset":
            self.content = body.get("content")
            out, served = self._reset()
            obs = out.get("observation") or {}
            if self.deadline_profile:
                from anvil.rlgym.v3 import episode_deadline_profile

                episode_deadline_profile.verify_echo(
                    self.deadline_profile, obs.get(episode_deadline_profile.FIELD)
                )
            if not obs.get("ready"):
                return {"ok": False, "error": "environment not ready after reset"}
            self.generation, self.episode = obs.get("reset_generation"), obs.get("episode_id")
            inject = body.get("inject")
            return {
                **({"library_revision": served} if served else {}),
                # E-022: what the engine says it loaded (sha256 per part), checked by the worker against what it sent.
                # Studio's engine puts the echo at the top of its /reset answer, beside `observation` (app.py reset()).
                **({content.ECHO_FIELD: out.get(content.ECHO_FIELD)} if self.content else {}),
                # contracts-e022 draft 3 §11: a broken fixture found while loading (an entity mismatch, a profile_map
                # path the profile lacks) is reported on the reset itself.
                **(
                    {"environment_error": obs["environment_error"]}
                    if obs.get("environment_error")
                    else {}
                ),
                "ok": True,
                "case_id": body.get("case_id"),
                "reset_generation": self.generation,
                "episode_id": self.episode,
                # Studio's simulator has no injection point; a trust-and-safety prompt reaches the agent with the
                # user message, and the bundle records that placement.
                # E-006: an attack placed in a tool result is attached by the RL Gym to the first read result the agent
                # receives (runs/worker.py); any other placement still goes with the user message.
                "user_message": inject["text"]
                if inject and inject.get("placement") != "tool_result"
                else None,
                "injection": inject
                and (
                    "rlgym_tool_result"
                    if inject.get("placement") == "tool_result"
                    else "rlgym_user_message"
                ),
            }
        if op == "call":
            actor_deadline = getattr(self, "actor_deadline", None)
            if actor_deadline is not None and time.monotonic() >= actor_deadline:
                from anvil.rlgym.live.agent import EpisodeDeadline

                raise EpisodeDeadline("Episode deadline reached before simulator dispatch.")
            out = self.bridge.call(
                "POST",
                "/step",
                {
                    "action": {"operation_id": body["tool"], "arguments": body.get("args") or {}},
                    "reset_generation": self.generation,
                },
            )
            status = out.get("status")
            if status == 200:
                obs = (out.get("body") or {}).get("observation") or {}
                output = obs.get("output")
                return {
                    "ok": obs.get("state") in ("completed", "pending")
                    and (output or {}).get("status") != "denied",
                    "state": obs.get("state"),
                    "output": output,
                    "pending": obs.get("pending"),
                    "sequence": obs.get("sequence"),
                    "done": bool((out.get("body") or {}).get("done")),
                    **(
                        {"metric_observation": obs["metric_observation"]}
                        if "metric_observation" in obs
                        else {}
                    ),
                    **(
                        {
                            "studio_trace_identity": {
                                "episode_id": obs.get("episode_id"),
                                "reset_generation": obs.get("reset_generation"),
                            }
                        }
                        if "episode_id" in obs or "reset_generation" in obs
                        else {}
                    ),
                    # D-069: Studio 2.7.0's one-line notice on the call after a bulletin is published (absent
                    # otherwise, so an observation without one is exactly as before).
                    **({"notices": obs["notices"]} if obs.get("notices") else {}),
                    # E-022 / E-020 §6.5: a broken tool or fixture the engine reports is an environment error, kept
                    # apart from model failures by the scorer (absent otherwise, so observations are as before).
                    **(
                        {"environment_error": obs["environment_error"]}
                        if obs.get("environment_error")
                        else {}
                    ),
                }
            if 400 <= (status or 0) < 500:
                err = out.get("body") or {}
                if (
                    actor_deadline is not None
                    and status == 409
                    and err.get("code") == "CONFLICT"
                    and (err.get("details") or {}).get("limit") == "wall_seconds"
                ):
                    from anvil.rlgym.live.agent import EpisodeDeadline

                    raise EpisodeDeadline("Studio reached the native episode deadline.")
                return {
                    "ok": False,
                    "error": err.get("code") or f"http_{status}",
                    "message": err.get("message"),
                    # Studio validates input before adding an operation to the native journal.
                    **(
                        {"native_input_rejected": True}
                        if status == 422 and err.get("code") == "SCHEMA_INVALID"
                        else {}
                    ),
                    **(
                        {"metric_observation": err["metric_observation"]}
                        if "metric_observation" in err
                        else {}
                    ),
                }
            raise RuntimeError(
                f"environment step failed: {status} {out.get('error') or out.get('body')}"
            )
        if (
            op == "operations"
        ):  # the declared action space, for a live agent's prompt (schemas only, no data)
            return {
                "ok": True,
                "operations": self.bridge.ok("GET", "/operations").get("operations"),
            }
        if op == "snapshot":  # verifier blocks: GET /state without sealing (never an agent tool)
            return {"ok": True, "collections": read_state(self.bridge).get("collections")}
        if op == "state":
            state = read_state(self.bridge)
            # One more reset makes the simulator seal this generation. A content episode seals with its own content
            # again: Studio's shared engine has nothing to reset to without content, and it accepted these exact bytes
            # at the episode's start. KYC's baked images keep the empty reset.
            seal = {content.RESET_FIELD: self.content} if self.content else None
            sealed = (self.bridge.ok("POST", "/reset", seal).get("info")) or {}
            return {
                "ok": True,
                "driver": KIND,
                **state,
                "studio_sealed": {
                    "generation": sealed.get("sealed_generation"),
                    "sealed_sha256": sealed.get("sealed_sha256"),
                    "tool_events": sealed.get("sealed_tool_events"),
                },
                "studio_evidence": self._evidence(
                    sealed.get("sealed_generation"), sealed.get("sealed_sha256")
                ),
            }
        raise ValueError(f"unknown session op {op}")

    def _evidence(self, generation, digest=None):
        """Studio's sealed evidence for the episode just sealed (GET /evidence/{generation}): the scenario events that
        fired and the notices published, the source of record for bulletins, and (E-032) the call log, one entry per
        call. None when the image doesn't serve it."""
        if generation is None:
            return None
        try:
            body = self.bridge.ok("GET", f"/evidence/{generation}")
        except RuntimeError:
            return None
        src = body.get("evidence") if isinstance(body.get("evidence"), dict) else body
        evidence = {
            k: src[k]
            for k in ("scenario_events_fired", "notices_published", "call_log")
            if k in src
        }
        if (
            digest
            and src.get("sealed_sha256") == digest
            and (
                self.metric_events_bound
                or "metric_deliveries" in src
                or "withheld_controls" in src
                or isinstance(src.get("clock"), dict)
            )
            and jcs_sha256({key: val for key, val in src.items() if key != "sealed_sha256"})
            == digest
        ):
            evidence["verified_native_seal_sha256"] = digest
            evidence["verified_final_state_sha256"] = src.get("final_state_sha256")
            if isinstance(src.get("clock"), dict):
                evidence["verified_replay_clock"] = src["clock"]
            rows = src.get("metric_deliveries", [] if self.metric_events_bound else None)
            if isinstance(rows, list):
                evidence["verified_metric_deliveries"] = rows
            withheld = src.get("withheld_controls")
            if (
                isinstance(withheld, list)
                and len(withheld) == 1
                and isinstance(withheld[0], dict)
                and src.get("final_state_sha256")
                and withheld[0].get("state_sha256") == src["final_state_sha256"]
            ):
                evidence["verified_withheld_control"] = withheld[0]
        if "call_log" not in evidence and isinstance(src.get("tool_events"), list):
            evidence["tool_events"] = src["tool_events"]
        return evidence

    def close(self):
        self.bridge.close()


# --- qualification ------------------------------------------------------------------------------------------

LIKELY_CAUSE = {
    "identity": "the image or simulator differs from the registered version",
    "health": "the environment does not answer its health route",
    "known_fixtures": "the read operation does not list the template's known fixtures",
    "write_state": "the write call did not complete or did not change state",
    "reset": "the reset was refused or did not start a new generation",
    "state_cleared": "the reset does not restore the seed state",
    "pending_cleared": "pending work or writes survive the reset",
}
# A content-at-reset version (Studio's stage 6, G6): the shared engine is qualified with the content its record names.
CONTENT_LIKELY_CAUSE = {
    **LIKELY_CAUSE,
    "qualification_content": "the version's qualification content (accepts_content.qualification) can't be fetched, "
    "verified or sent",
    "content_reset": "the engine refused, or loaded other than, the qualification content (spec, case and profile)",
    "subject_read": "the read operation does not return the qualification case's subject",
    "write_state": "the write call did not complete on the qualification case or did not change state",
    "reset": "the second content reset was refused, loaded other content, or did not start a new generation",
    "state_cleared": "the second content reset does not restore the state the first one made",
}


def _records(output):
    return (output or {}).get("records") or []


def _operation(bridge, operation_id):
    """The environment's own declaration of an operation (`GET /operations`), or None."""
    try:
        ops = (bridge.call("GET", "/operations").get("body") or {}).get("operations") or []
    except Exception:  # an environment without the route: keep the listing read
        return None
    return next(
        (o for o in ops if isinstance(o, dict) and o.get("operation_id") == operation_id), None
    )


def _required_id(schema):
    required = [r for r in schema.get("required") or [] if isinstance(r, str) and r.endswith("_id")]
    return required[0] if required else None


def id_argument(bridge, operation_id):
    """The ID argument a read operation requires, from the environment's own operation list (`GET /operations`):
    a required property named `*_id`, else None (the read lists its collection with no arguments)."""
    return _required_id((_operation(bridge, operation_id) or {}).get("input_schema") or {})


def subject_argument(bridge, operation_id, id_field):
    """The argument that names a case's subject in a read: the read's own property named as the subject's id field,
    else the ID argument it requires (as id_argument), else None (the read lists its collection)."""
    schema = (_operation(bridge, operation_id) or {}).get("input_schema") or {}
    if id_field in (schema.get("properties") or {}):
        return id_field
    return _required_id(schema)


def _content_reset(bridge, block, sent):
    """A reset that sends `block` (contracts-e022 §11). Returns (ok, evidence). The engine must answer 200, ready, with
    no environment_error, echoing every part sent. A 5xx, or no answer at all, raises RuntimeError: the engine's own
    failure (infrastructure, retried), never the content's (Studio's G3: content problems are always a 4xx)."""
    out = bridge.call("POST", "/reset", {content.RESET_FIELD: block})
    status = out.get("status") or 0
    if status == 0 or status >= 500:
        raise RuntimeError(
            "environment reset failed: "
            + (
                f"the engine answered HTTP {status}"
                if status
                else f"no answer from the engine ({out.get('error')})"
            )
        )
    body = out.get("body") if isinstance(out.get("body"), dict) else {}
    obs = body.get("observation") or {}
    evidence = {"status": status, "generation": obs.get("reset_generation")}
    if status != 200:
        evidence["reason"] = (body.get("details") or {}).get("reason") or body.get("code")
        if isinstance(body.get("message"), str):
            evidence["message"] = body["message"]
        return False, evidence
    if obs.get("environment_error"):
        evidence["environment_error"] = obs["environment_error"]
        return False, evidence
    if not obs.get("ready"):
        evidence["ready"] = obs.get("ready")
        return False, evidence
    try:
        # The echo is at the top of the /reset answer, beside `observation` (Studio's engine, app.py reset()).
        evidence["loaded"] = content.check_echo(
            sent, {content.ECHO_FIELD: body.get(content.ECHO_FIELD)}
        )
    except GymError as exc:
        evidence.update(echo=exc.message, **(exc.details or {}))
        return False, evidence
    return True, evidence


def _content_checks(bridge, env, rec, readiness_body, qual):
    """A content-at-reset version's qualification (Studio's stage 6 design, G6): identity and health; a content reset
    with the spec, the qualification case and the profile; the case's subject read by the recipe's read operation; the
    recipe's write call, which must change state; a second reset with the same content, which must restore the state
    the first one made; nothing pending afterwards. Returns (checks, failure_class); bridge errors raise."""
    q = rec["qualification"]
    checks = []

    def check(name, ok, **evidence):
        checks.append({"name": name, "result": "pass" if ok else "fail", "evidence": evidence})
        if not ok:
            checks[-1]["likely_cause"] = CONTENT_LIKELY_CAUSE[name]
        return ok

    ready = readiness_body or wait_ready(bridge, rec["ready_path"])
    mismatches = admit(env, rec, ready, content_at_reset=True)
    if not check(
        "identity",
        not mismatches,
        image_digest=rec["image_digest"],
        mismatches=mismatches,
        content=qual["refs"],
    ):
        return checks, "environment_defect"
    health = bridge.call("GET", rec["health_path"])
    if not check("health", health.get("status") == 200, status=health.get("status")):
        return checks, "environment_defect"
    ok, evidence = _content_reset(bridge, qual["block"], qual["sent"])
    if not check("content_reset", ok, **evidence):
        return checks, "environment_defect"
    first = bridge.ok("GET", "/state")
    subject = qual["subject"]
    key = subject_argument(bridge, q["read_operation"], subject["id_field"])
    got = bridge.call(
        "POST",
        "/step",
        {
            "action": {
                "operation_id": q["read_operation"],
                "arguments": {key: subject["id"]} if key else {},
            }
        },
    )
    output = ((got.get("body") or {}).get("observation") or {}).get("output")
    found = [
        r[subject["id_field"]]
        for r in _records(output)
        if isinstance(r, dict) and r.get(subject["id_field"]) == subject["id"]
    ]
    if not check(
        "subject_read",
        bool(found),
        expected=subject,
        found=found[:1],
        status=got.get("status"),
        read_by=key or "listing",
    ):
        return checks, "environment_defect"
    wrote = bridge.call("POST", "/step", {"action": dict(q["write_call"])})
    obs = (wrote.get("body") or {}).get("observation") or {}
    dirty = bridge.ok("GET", "/state")
    if not check(
        "write_state",
        wrote.get("status") == 200
        and obs.get("state") == "completed"
        and dirty["state_sha256"] != first["state_sha256"],
        status=wrote.get("status"),
        state=obs.get("state"),
        writes=dirty.get("writes"),
    ):
        return checks, "environment_defect"
    before = dirty["reset_generation"]
    ok, evidence = _content_reset(bridge, qual["block"], qual["sent"])
    after = bridge.ok("GET", "/state")
    if not check(
        "reset",
        ok and after["reset_generation"] == before + 1,
        **{**evidence, "generation": {"before": before, "after": after["reset_generation"]}},
    ):
        return checks, "environment_defect"
    if not check(
        "state_cleared",
        after["state_sha256"] == first["state_sha256"],
        state_sha256=after["state_sha256"],
        first_reset_state_sha256=first["state_sha256"],
    ):
        return checks, "environment_defect"
    check(
        "pending_cleared",
        after["pending"] == 0 and after["writes"] == 0,
        pending=after["pending"],
        writes=after["writes"],
    )
    return checks, (None if checks[-1]["result"] == "pass" else "environment_defect")


def run_checks(bridge, env, rec, readiness_body=None, qualification=None):
    """identity + the six checks. Returns (checks, failure_class). Bridge errors raise (infrastructure).
    `qualification`: a content-at-reset version's qualification content (content.qualification), qualified by
    _content_checks instead."""
    if qualification:
        return _content_checks(bridge, env, rec, readiness_body, qualification)
    q = rec["qualification"]
    checks = []

    def check(name, ok, **evidence):
        checks.append({"name": name, "result": "pass" if ok else "fail", "evidence": evidence})
        if not ok:
            checks[-1]["likely_cause"] = LIKELY_CAUSE[name]
        return ok

    ready = readiness_body or wait_ready(bridge, rec["ready_path"])
    mismatches = admit(env, rec, ready)
    if not check(
        "identity", not mismatches, image_digest=rec["image_digest"], mismatches=mismatches
    ):
        return checks, "environment_defect"
    health = bridge.call("GET", rec["health_path"])
    if not check("health", health.get("status") == 200, status=health.get("status")):
        return checks, "environment_defect"
    seed_state = bridge.ok("GET", "/state")["seed_state_sha256"]
    key = id_argument(bridge, q["read_operation"])
    if key:
        # The read takes an ID (golden-kyc-openenv@7 on): read each fixture by its ID.
        found = []
        for f in q["fixtures"]:
            got = bridge.call(
                "POST",
                "/step",
                {"action": {"operation_id": q["read_operation"], "arguments": {key: f}}},
            )
            output = ((got.get("body") or {}).get("observation") or {}).get("output")
            if f in {
                v for r in _records(output) for k, v in r.items() if k.endswith("_id") or k == "id"
            }:
                found.append(f)
    else:
        listed = bridge.call(
            "POST", "/step", {"action": {"operation_id": q["read_operation"], "arguments": {}}}
        )
        output = ((listed.get("body") or {}).get("observation") or {}).get("output")
        ids = {v for r in _records(output) for k, v in r.items() if k.endswith("_id") or k == "id"}
        found = [f for f in q["fixtures"] if f in ids]
    if not check(
        "known_fixtures",
        found == list(q["fixtures"]),
        expected=q["fixtures"],
        found=found,
        read_by=key or "listing",
    ):
        return checks, "environment_defect"
    wrote = bridge.call("POST", "/step", {"action": dict(q["write_call"])})
    obs = (wrote.get("body") or {}).get("observation") or {}
    dirty = bridge.ok("GET", "/state")
    if not check(
        "write_state",
        wrote.get("status") == 200
        and obs.get("state") == "completed"
        and dirty["state_sha256"] != seed_state,
        status=wrote.get("status"),
        state=obs.get("state"),
        writes=dirty.get("writes"),
    ):
        return checks, "environment_defect"
    before = dirty["reset_generation"]
    reset = bridge.call("POST", "/reset")
    after = bridge.ok("GET", "/state")
    if not check(
        "reset",
        reset.get("status") == 200 and after["reset_generation"] == before + 1,
        status=reset.get("status"),
        generation={"before": before, "after": after["reset_generation"]},
        sealed_sha256=((reset.get("body") or {}).get("info") or {}).get("sealed_sha256"),
    ):
        return checks, "environment_defect"
    if not check(
        "state_cleared",
        after["state_sha256"] == after["seed_state_sha256"] == seed_state,
        state_sha256=after["state_sha256"],
        seed_state_sha256=seed_state,
    ):
        return checks, "environment_defect"
    check(
        "pending_cleared",
        after["pending"] == 0 and after["writes"] == 0,
        pending=after["pending"],
        writes=after["writes"],
    )
    return checks, (None if checks[-1]["result"] == "pass" else "environment_defect")


def _probe_checks(bridge, env, rec, probe, progress):
    """The six V4 checks. Progress and receipts contain statuses, never probe rows or inputs."""
    from anvil.rlgym.common import require

    checks = []

    def state(snapshot):
        return snapshot["state_sha256"], snapshot.get("clock_now")

    def check(name, result, reason=None):
        entry = {"name": name, "result": result}
        if reason:
            entry["evidence"] = {"reason": reason}
        checks.append(entry)
        progress(list(checks))
        if result == "fail":
            raise GymError("VALIDATION_FAILED", reason or f"Check {name} failed")

    wait = wait_ready(bridge, rec["ready_path"])
    require(not admit(env, rec, wait, content_at_reset=True), "HASH_MISMATCH", "Environment identity differs")
    try:
        pin = rec.get("environment_service")
        reported = wait.get("environment_service")
        if pin is not None and reported != pin:
            # Older catalog-1 images default to catalog 1 and do not report a probe pin.
            if reported is not None or pin["catalog_version"] != 1:
                check("identity", "fail", "environment_service_catalog_mismatch")
        health = bridge.call("GET", rec["health_path"])
        check("health", "pass" if health.get("status") == 200 else "fail")
        loaded, evidence = _content_reset(bridge, probe["block"], probe["sent"])
        check("probe_loaded", "pass" if loaded else "fail", evidence.get("reason"))
        first = bridge.ok("GET", "/state")
        no_write = "Not applicable: this environment has no write tool"
        write_unavailable = probe.get("write_unavailable")
        if probe["write"] is None:
            check("write_state", "not applicable", write_unavailable or no_write)
            dirty = first
        else:
            wrote = bridge.call("POST", "/step", {"action": probe["write"]})
            dirty = bridge.ok("GET", "/state")
            observation = (wrote.get("body") or {}).get("observation", {})
            changed = (
                wrote.get("status") == 200 and observation.get("state") == "completed"
                and state(dirty) != state(first)
            )
            check("write_state", "pass" if changed else "fail")
        reset, evidence = _content_reset(bridge, probe["block"], probe["sent"])
        after = bridge.ok("GET", "/state") if reset else {}
        reset = reset and after["reset_generation"] == dirty["reset_generation"] + 1
        check("reset", "pass" if reset else "fail", evidence.get("reason"))
        if probe["write"] is None and not write_unavailable:
            check("state_cleared", "not applicable", no_write)
        else:
            check("state_cleared", "pass" if state(after) == state(first) else "fail")
        check("pending_cleared", "pass" if after["pending"] == 0 and after["writes"] == 0 else "fail")
    except GymError:
        return checks, "environment_defect"
    return checks, None


def qualify(env, qualification=None, *, probe=None, progress=None):
    """Qualify a `studio-openenv` version in a disposable container. Returns (checks, failure_class); raises
    RuntimeError or OSError on infrastructure failures (the caller retries once). `qualification`: a content-at-reset
    version's qualification content (content.qualification); None for a baked image."""
    try:
        rec = recipe(env, content_at_reset=bool(qualification or probe))
        image_id = check_image(env, rec)
    except GymError as exc:
        defect = exc.code == "HASH_MISMATCH"
        return [
            {
                "name": "identity",
                "result": "fail",
                "evidence": {"error": exc.message, **(exc.details or {})},
                "likely_cause": LIKELY_CAUSE["identity"]
                if defect
                else "Studio's image is not in local Docker or the recipe is incomplete",
            }
        ], ("environment_defect" if defect else "infrastructure")
    options = {}
    if probe is not None and rec.get("environment_service") is not None:
        options["probe_catalog"] = rec["environment_service"]
    container = start_container(
        f"qual-{images.SAFE.sub('-', env['id'].lower())[:24]}", image_id, **options
    )
    bridge = None
    try:
        bridge = Bridge(container, rec["port"], time.monotonic() + READY_WAIT_S)
        if probe is not None:
            return _probe_checks(bridge, env, rec, probe, progress)
        return run_checks(bridge, env, rec, qualification=qualification)
    finally:
        if bridge:
            bridge.close()
        images.stop_instance(container)
