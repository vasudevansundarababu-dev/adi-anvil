"""E-022 §5 / contracts-e022 §0 and §11: versioned content, verified by hash, sent to the engine at reset.

Draft 1 of the shared contract (Studio, 30 Nov) with the RL Gym's review (A1–A7). Every field name lives here, so an
agreed rename in draft 2 is one edit (as runs/library_pin.py does for the library revision).

- Hash: lower-case hex SHA-256 over the RFC 8785 (JCS) canonical JSON of an envelope's `body`, with the shared rule's
  restriction |number| <= 2^53-1 (an unsafe number is refused, never rounded) and its per-type exclusions (a template
  hashes without /workflow/layout). Verified against the shared vectors (contracts/canonical/vectors.json).
- Envelope: schema_version adi.content.v1, content_type, id, version, sha256, owner_app, approval, pins, body, and
  (RL Gym review R6) body_schema `urn:adi-labs:content:<type>:v<N>`: an unknown major is refused, never guessed.
- Reset: the RL Gym sends `content` (environment spec, the case, profiles, script, clock) beside `library_revision`;
  the engine echoes what it loaded as sha256s and the RL Gym checks every one. A missing or different echo blocks the
  episode as an environment error (never a model failure, never a pass). Keys are never sent.
"""

import hashlib
import json
import math

from anvil.rlgym.common import GymError

ENVELOPE_SCHEMA = "adi.content.v1"
BODY_SCHEMA = "urn:adi-labs:content:{type}:v{major}"
# The body schema majors the RL Gym reads, per content type.
SUPPORTED = {
    "environment_spec": {2},
    "dataset_case": {1},
    "profile": {1},
    "task": {1},
    "task_cases": {1},
    "rubric": {1},
    "template": {2},
    "library_revision": {2},
}
APPROVED_STATES = ("approved",)
# The shared hash rule's per-type exclusions (paths removed from the body before hashing).
EXCLUDED = {"template": (("workflow", "layout"),)}
MAX_SAFE = 2**53 - 1

# Reset (contracts-e022 draft 2 §11; Studio 392f911 echoes `content` on /reset): the RL Gym sends these parts and the
# engine echoes `<part>_sha256` for each one it loaded (profiles: a list), beside its own counts.
RESET_FIELD = "content"
ECHO_FIELD = "content"
RESET_PARTS = ("environment_spec", "case", "profiles", "script", "clock", "refuse")


# --- RFC 8785 JCS ------------------------------------------------------------------------------------------------


class CanonicalError(ValueError):
    pass


def _number(x):
    if isinstance(x, bool):  # pragma: no cover - bool is handled before
        raise CanonicalError("bool is not a number")
    if isinstance(x, int):
        if abs(x) > MAX_SAFE:
            raise CanonicalError(f"unsafe integer {x}: |n| must be <= 2^53-1")
        return str(x)
    if not math.isfinite(x):
        raise CanonicalError(f"{x} is not a finite number")
    if abs(x) > MAX_SAFE:
        raise CanonicalError(f"unsafe number {x!r}: |n| must be <= 2^53-1")
    if x == 0:
        return "0"  # -0 serializes as 0
    # ES6 Number.prototype.toString on the shortest round-trip digits (ECMA-262 7.1.12.1).
    sign = "-" if x < 0 else ""
    mantissa, _, exp = repr(abs(x)).partition("e")
    whole, _, frac = mantissa.partition(".")
    digits = (whole + frac).lstrip("0")
    point = len(whole) + (int(exp) if exp else 0)  # decimal point position relative to whole+frac
    lead = len(whole + frac) - len((whole + frac).lstrip("0"))
    n = point - lead  # value = 0.<digits> × 10^n
    digits = digits.rstrip("0") or "0"
    k = len(digits)
    if k <= n <= 21:
        out = digits + "0" * (n - k)
    elif 0 < n <= 21:
        out = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        out = digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return sign + out


def canonical(value):
    """RFC 8785 canonical JSON text of a JSON value (object keys sorted by UTF-16 code units, no whitespace)."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return _number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(canonical(v) for v in value) + "]"
    if isinstance(value, dict):
        for k in value:
            if not isinstance(k, str):
                raise CanonicalError("object keys must be strings")
        keys = sorted(value, key=lambda k: k.encode("utf-16-be"))
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + canonical(value[k]) for k in keys) + "}"
    raise CanonicalError(f"{type(value).__name__} is not a JSON value")


def _without(body, paths):
    if not paths or not isinstance(body, dict):
        return body
    out = json.loads(json.dumps(body))
    for path in paths:
        node = out
        for part in path[:-1]:
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node.pop(path[-1], None)
    return out


def content_sha256(body, content_type=None):
    """The shared content hash of a body (with its type's exclusions)."""
    text = canonical(_without(body, EXCLUDED.get(content_type)))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- envelopes ---------------------------------------------------------------------------------------------------


def _major(env):
    schema = str(env.get("body_schema") or "")
    prefix = f"urn:adi-labs:content:{env.get('content_type')}:v"
    if not schema.startswith(prefix):
        return None
    try:
        return int(schema[len(prefix):])
    except ValueError:
        return None


def verify(env, content_type, sha256=None, require_approved=True):
    """Check an envelope the RL Gym received: its type, its body schema major, its approval and its hash (re-computed;
    a mismatch with the envelope or the pin is HASH_MISMATCH). Returns the envelope."""
    if not isinstance(env, dict) or env.get("schema_version") != ENVELOPE_SCHEMA:
        raise GymError("CONTRACT_VERSION_UNSUPPORTED", f"not an {ENVELOPE_SCHEMA} envelope")
    if env.get("content_type") != content_type:
        raise GymError("VALIDATION_FAILED", f"expected {content_type}, got {env.get('content_type')}")
    major = _major(env)
    if major not in SUPPORTED.get(content_type, set()):
        raise GymError(
            "CONTRACT_VERSION_UNSUPPORTED",
            f"{content_type} body schema {env.get('body_schema')!r} is not one the RL Gym reads "
            f"({', '.join(BODY_SCHEMA.format(type=content_type, major=m) for m in sorted(SUPPORTED.get(content_type, ())))})",
        )
    if require_approved and ((env.get("approval") or {}).get("state") not in APPROVED_STATES):
        raise GymError("CONFLICT", f"{content_type} {env.get('id')} v{env.get('version')} is not approved; it can't be pinned")
    try:
        got = content_sha256(env.get("body"), content_type)
    except CanonicalError as exc:
        raise GymError("VALIDATION_FAILED", f"{content_type} {env.get('id')}: {exc}") from exc
    if got != env.get("sha256") or (sha256 is not None and got != sha256):
        raise GymError(
            "HASH_MISMATCH",
            f"{content_type} {env.get('id')} v{env.get('version')} does not match its sha256",
            {"computed": got, "envelope": env.get("sha256"), "pinned": sha256},
        )
    return env


def ref(env):
    """The pin of an envelope: what manifests and sealed evidence record."""
    return {k: env.get(k) for k in ("content_type", "id", "version", "sha256")}


# --- the reset ---------------------------------------------------------------------------------------------------


def reset_content(environment_spec=None, case=None, profiles=None, script=None, clock=None, refuse=None):
    """The reset's `content` block from verified envelopes (spec, case, profiles), the case's script and clock, and the
    template's authority refusals (`refuse`, sent for every case).
    Returns (content, sent) where `sent` holds the sha256 the engine must echo for each part; (None, {}) when there is
    nothing to send (KYC's baked images: the reset body is exactly as before)."""
    content, sent = {}, {}
    for name, env in (("environment_spec", environment_spec), ("case", case)):
        if env:
            content[name] = {k: env[k] for k in ("id", "version", "sha256", "body")}
            sent[name] = env["sha256"]
    if profiles:
        content["profiles"] = [{k: p[k] for k in ("id", "version", "sha256", "body")} for p in profiles]
        sent["profiles"] = [p["sha256"] for p in profiles]
    for name, value in (("script", script), ("clock", clock), ("refuse", refuse)):
        if value is not None:
            content[name] = value
            sent[name] = content_sha256(value)
    if not content:
        return None, {}
    _no_keys(content)
    return content, sent


KEY_FIELDS = ("expected", "key", "critical_controls")


def _no_keys(content):
    """The engine never receives a key: a case body or script that carries `expected`/`key` is refused here (a defect
    upstream), not stripped."""
    case_body = ((content.get("case") or {}).get("body")) or {}
    for f in KEY_FIELDS:
        if isinstance(case_body, dict) and f in case_body:
            raise GymError("VALIDATION_FAILED", f"the case sent at reset carries {f!r}; keys never go to the engine")
    for step in content.get("script") or []:
        if isinstance(step, dict) and any(f in step for f in KEY_FIELDS):
            raise GymError("VALIDATION_FAILED", "the case script carries a key field; keys never go to the engine")


def check_echo(sent, observation):
    """The engine's echo of what it loaded (`content.<part>_sha256`), checked part by part. Returns {part: sha256}.
    Raises GymError CONTENT_BLOCKED (an environment error: the episode is not graded) when a part's echo is missing or
    differs."""
    if not sent:
        return None
    echo = (observation or {}).get(ECHO_FIELD)
    if not isinstance(echo, dict):
        raise GymError("CONTENT_BLOCKED", "Blocked: the environment didn't say which content it loaded")
    loaded = {name: echo.get(f"{name}_sha256") for name in sent}
    wrong = [name for name, sha in sent.items() if loaded[name] != sha]
    if wrong:
        raise GymError(
            "CONTENT_BLOCKED",
            "Blocked: the environment loaded different " + ", ".join(wrong) + " than the RL Gym sent",
            {"sent": {k: sent[k] for k in wrong}, "loaded": {k: loaded[k] for k in wrong}},
        )
    return loaded


def subject_line(case_body):
    """The record the agent works on, from the case (RL Gym review A2): "Under review: <collection> <id>". None when the
    case names no subject (KYC's baked cases keep today's line)."""
    s = (case_body or {}).get("subject") if isinstance(case_body, dict) else None
    if not isinstance(s, dict) or not s.get("id"):
        return None
    return f"Under review: {s.get('collection') or 'record'} {s['id']}"


# --- the store (catalog.content_items, migration 084) ----------------------------------------------------------


def put(c, env, workspace_id=None, fetched_by="rlgym"):
    """Store a verified envelope (idempotent: the same hash in the same scope is stored once). `workspace_id` None:
    shared content (Studio's). Returns its pin."""
    from psycopg.types.json import Jsonb

    c.execute(
        """INSERT INTO catalog.content_items(sha256,workspace_id,content_type,content_id,version,owner_app,body_schema,
             envelope,fetched_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (env["sha256"], workspace_id, env["content_type"], str(env["id"]), str(env["version"]), env["owner_app"],
         env["body_schema"], Jsonb(env), fetched_by),
    )
    return ref(env)


def get(c, content_type, sha256, workspace_id=None):
    """A stored envelope by hash (shared, or the workspace's own), re-verified before use; None when not stored."""
    row = c.execute(
        """SELECT envelope FROM catalog.content_items WHERE sha256=%s AND content_type=%s
             AND (workspace_id IS NULL OR workspace_id=%s) ORDER BY workspace_id NULLS LAST LIMIT 1""",
        (sha256, content_type, workspace_id),
    ).fetchone()
    if not row:
        return None
    # Re-hashed on every read: the store is append-only, and a body is used only if it still matches its pin.
    return verify(row["envelope"], content_type, sha256, require_approved=False)


# --- per episode (the run manifest pins; the worker loads and sends) --------------------------------------------
# The manifest freezes, at admission: `content` = {"environment_spec": pin, "profiles": [pins], "refuse": [...]} for
# the run (refuse: the template's authority constraints), and
# `case_content` = {case_id: {"case": pin, "script": [...], "clock": {...}}} per selected case. A manifest without them
# (every KYC run) sends nothing: the reset is exactly as before.


def load_episode(c, ws, manifest, case_id):
    """(block, sent) for one episode's reset, every envelope loaded from the store and re-verified against its pin.
    A pinned piece that isn't stored is CONTENT_BLOCKED (an environment error, not retried, never a model failure)."""
    run_part = manifest.get("content") or {}
    case_part = (manifest.get("case_content") or {}).get(case_id) or {}
    if not run_part and not case_part:
        return None, {}

    def load(pin):
        env = get(c, pin["content_type"], pin["sha256"], ws)
        if env is None:
            raise GymError(
                "CONTENT_BLOCKED",
                f"Blocked: pinned {pin['content_type']} {pin.get('id')} v{pin.get('version')} is not in the content store",
            )
        return env

    spec = load(run_part["environment_spec"]) if run_part.get("environment_spec") else None
    case = load(case_part["case"]) if case_part.get("case") else None
    profiles = [load(p) for p in run_part.get("profiles") or []]
    return reset_content(spec, case, profiles or None, case_part.get("script"), case_part.get("clock"),
                         run_part.get("refuse"))
