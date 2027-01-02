"""E-022 §5 / contracts-e022 §0 and §11: versioned content, verified by hash, sent to the engine at reset.

Draft 1 of the shared contract (Studio, 30 Nov) with the RL Gym's review (A1–A7). Every field name lives here, so an
agreed rename in draft 2 is one edit (as runs/library_pin.py does for the library revision).

- Hash: lower-case hex SHA-256 over the RFC 8785 (JCS) canonical JSON of an envelope's `body`, with the shared rule's
  restriction |number| <= 2^53-1 (an unsafe number is refused, never rounded) and its per-type exclusions (a template
  hashes without /workflow/layout). Verified against the shared vectors (contracts/canonical/vectors.json).
- Envelope: schema_version adi.content.v1, content_type, id, version, sha256, owner_app, approval, pins, body, and
  (RL Gym review R6) body_schema `urn:adi-labs:content:<type>:v<N>`: an unknown major is refused, never guessed.
- Reset: the RL Gym sends `content` (environment spec, the case, the task's profiles and library revision, script,
  clock, refusals); the engine echoes what it loaded as sha256s and the RL Gym checks every one. A missing or different
  echo blocks the episode as an environment error (never a model failure, never a pass). Keys are never sent.
- Per task, never per run: two tasks of one run (or two projects of one template) may pin different profiles and
  library revisions, and two tasks may each bring a case with the same id. The manifest keys task content by task and
  revision, and case content by the task's own case id within it.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from anvil.rlgym.common import GymError
from anvil.rlgym.content_hash import CanonicalError, canonical, content_sha256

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

# Reset (contracts-e022 draft 2 §11; Studio 392f911 echoes `content` on /reset): the RL Gym sends these parts and the
# engine echoes `<part>_sha256` for each one it loaded (profiles: a list), beside its own counts. `library_revision` as a
# part is the RL Gym's proposal to Studio (30 Nov): the task's own revision, for content-at-reset engines.
RESET_FIELD = "content"
ECHO_FIELD = "content"
RESET_PARTS = (
    "environment_spec",
    "case",
    "profiles",
    "library_revision",
    "script",
    "clock",
    "refuse",
    "procedure",
    "read_scope",
)
# D-103 (engine 1.5.0): the case's procedure names, per list. An acting tool's `choices` names the list an argument takes
# (case.decide's decision takes `decisions`), and the engine refuses a name outside the list sent for that case. Only
# names travel, never the template or a right answer, and only for a spec that has such a tool.
PROCEDURE_LISTS = ("decisions", "reviews", "safety_gates")
ENVELOPE_PARTS = ("environment_spec", "case", "library_revision")
LIBRARY_TOOLS = {"policy.read": "env.library_policies", "sop.read": "env.library_sops"}
POLICY_FIELDS = ("rule_id", "title", "issuer", "kind", "jurisdiction")
POLICY_VERSION_FIELDS = ("version", "text", "text_sha256", "supersedes")
# Decision #106 (catalog v6): a version row may also carry whether rule.run has it pinned, and for a pinned version the
# steps the project's Setup bound it to and its input fields. Served only where the pinned spec declares them.
POLICY_BINDING_FIELDS = ("pinned", "steps", "inputs")
SOP_FIELDS = ("sop_id", "version", "title", "text", "text_sha256", "effective_from", "jurisdiction")
# Match the simulated bank clock's maximum elapsed wait.
MAX_CLOCK_WAIT = timedelta(days=7)


# --- RFC 8785 JCS ------------------------------------------------------------------------------------------------




# --- envelopes ---------------------------------------------------------------------------------------------------


def _major(env):
    schema = str(env.get("body_schema") or "")
    prefix = f"urn:adi-labs:content:{env.get('content_type')}:v"
    if not schema.startswith(prefix):
        return None
    try:
        return int(schema[len(prefix) :])
    except ValueError:
        return None


def verify(env, content_type, sha256=None, require_approved=True):
    """Check an envelope the RL Gym received: its type, its body schema major, its approval and its hash (re-computed;
    a mismatch with the envelope or the pin is HASH_MISMATCH). Returns the envelope."""
    if not isinstance(env, dict) or env.get("schema_version") != ENVELOPE_SCHEMA:
        raise GymError("CONTRACT_VERSION_UNSUPPORTED", f"not an {ENVELOPE_SCHEMA} envelope")
    if env.get("content_type") != content_type:
        raise GymError(
            "VALIDATION_FAILED", f"expected {content_type}, got {env.get('content_type')}"
        )
    major = _major(env)
    if major not in SUPPORTED.get(content_type, set()):
        raise GymError(
            "CONTRACT_VERSION_UNSUPPORTED",
            f"{content_type} body schema {env.get('body_schema')!r} is not one the RL Gym reads "
            f"({', '.join(BODY_SCHEMA.format(type=content_type, major=m) for m in sorted(SUPPORTED.get(content_type, ())))})",
        )
    if require_approved and ((env.get("approval") or {}).get("state") not in APPROVED_STATES):
        raise GymError(
            "CONFLICT",
            f"{content_type} {env.get('id')} v{env.get('version')} is not approved; it can't be pinned",
        )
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


def reset_content(
    environment_spec=None,
    case=None,
    profiles=None,
    script=None,
    clock=None,
    refuse=None,
    library_revision=None,
    procedure=None,
    read_scope=None,
):
    """The reset's `content` block from verified envelopes (spec, case, profiles, library revision), the case's script
    and clock, the template's authority refusals (`refuse`, sent for every case) and (D-103) its procedure names.
    Returns (content, sent) where `sent` holds the sha256 the engine must echo for each part; (None, {}) when there is
    nothing to send (KYC's baked images: the reset body is exactly as before)."""
    content, sent = {}, {}
    given = {
        "environment_spec": environment_spec,
        "case": case,
        "library_revision": library_revision,
    }
    for name in ENVELOPE_PARTS:
        env = given[name]
        if env:
            content[name] = {
                **{k: env[k] for k in ("id", "sha256", "body")},
                "version": str(env["version"]),
            }
            sent[name] = env["sha256"]
    if profiles:
        content["profiles"] = [
            {**{k: p[k] for k in ("id", "sha256", "body")}, "version": str(p["version"])}
            for p in profiles
        ]
        sent["profiles"] = [p["sha256"] for p in profiles]
    for name, value in (
        ("script", script), ("clock", clock), ("refuse", refuse), ("procedure", procedure), ("read_scope", read_scope)
    ):
        if value is not None:
            content[name] = value
            sent[name] = content_sha256(value)
    if not content:
        return None, {}
    _no_keys(content)
    return content, sent


KEY_FIELDS = ("expected", "key", "critical_controls", "diagnostic_references")
# Studio v6 §2: a v2 script is an object of objects; none of its members anywhere is named like a key part.
SCRIPT_KEY_MEMBERS = frozenset({*KEY_FIELDS, "keys", "answer"})


def script_operations(script):
    """The operations a case's script scripts: v1 [{operation_id, call_n, returns}], or v2 (Studio v6 §2)
    {script_version: 2, scripts: [{operation, …}]}."""
    if isinstance(script, dict):
        steps, name = script.get("scripts"), "operation"
    else:
        steps, name = script, "operation_id"
    return [s.get(name) for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []


def key_member(value):
    """The first member named like a key part anywhere in a value (a v2 script), else None."""
    todo = [value]
    while todo:
        v = todo.pop()
        if isinstance(v, dict):
            hit = sorted(SCRIPT_KEY_MEMBERS & set(v))
            if hit:
                return hit[0]
            todo.extend(v.values())
        elif isinstance(v, list):
            todo.extend(v)
    return None


def _no_keys(content):
    """The engine never receives a key: a case body or script that carries `expected`/`key` is refused here (a defect
    upstream), not stripped. A v2 script is read through, member by member."""
    case_body = ((content.get("case") or {}).get("body")) or {}
    for f in KEY_FIELDS:
        if isinstance(case_body, dict) and f in case_body:
            raise GymError(
                "VALIDATION_FAILED",
                f"the case sent at reset carries {f!r}; keys never go to the engine",
            )
    script = content.get("script")
    if isinstance(script, dict):
        if key_member(script):
            raise GymError(
                "VALIDATION_FAILED",
                "the case script carries a key field; keys never go to the engine",
            )
        return
    for step in script or []:
        if isinstance(step, dict) and any(f in step for f in KEY_FIELDS):
            raise GymError(
                "VALIDATION_FAILED",
                "the case script carries a key field; keys never go to the engine",
            )


def check_echo(sent, observation):
    """The engine's echo of what it loaded (`content.<part>_sha256`), checked part by part. Returns {part: sha256}.
    Raises GymError CONTENT_BLOCKED (an environment error: the episode is not graded) when a part's echo is missing or
    differs."""
    if not sent:
        return None
    echo = (observation or {}).get(ECHO_FIELD)
    if not isinstance(echo, dict):
        raise GymError(
            "CONTENT_BLOCKED", "Blocked: the environment didn't say which content it loaded"
        )
    loaded = {name: echo.get(f"{name}_sha256") for name in sent}
    wrong = [name for name, sha in sent.items() if loaded[name] != sha]
    if wrong:
        raise GymError(
            "CONTENT_BLOCKED",
            "Blocked: the environment loaded different "
            + ", ".join(wrong)
            + " than the RL Gym sent",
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


def _identity(env):
    return env["content_type"], str(env["id"]), str(env["version"])


def put(c, env, workspace_id=None, fetched_by="rlgym"):
    """Store a verified envelope (idempotent). `workspace_id` None: shared content (Studio's). The first envelope of a
    body (its hash) in a scope is stored in content_items. One body may be published under several identities (Studio:
    "an environment released again unchanged", two datasets with the same case), so another identity of a stored body
    is stored beside it, in content_identities (migration 088), never instead of it. Returns its pin."""
    from psycopg.types.json import Jsonb

    row = (
        env["sha256"],
        workspace_id,
        env["content_type"],
        str(env["id"]),
        str(env["version"]),
        env["owner_app"],
        env["body_schema"],
        Jsonb(env),
        fetched_by,
    )
    first = c.execute(
        """INSERT INTO catalog.content_items(sha256,workspace_id,content_type,content_id,version,owner_app,body_schema,
             envelope,fetched_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING sha256""",
        row,
    ).fetchone()
    if first is None:
        held = c.execute(
            """SELECT content_type, content_id, version FROM catalog.content_items
               WHERE sha256=%s AND workspace_id IS NOT DISTINCT FROM %s""",
            (env["sha256"], workspace_id),
        ).fetchone()
        if held and (held["content_type"], held["content_id"], held["version"]) != _identity(env):
            c.execute(
                """INSERT INTO catalog.content_identities(sha256,workspace_id,content_type,content_id,version,owner_app,
                     body_schema,envelope,fetched_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                row,
            )
    return ref(env)


def get(c, content_type, sha256, workspace_id=None, content_id=None, version=None):
    """A stored envelope by hash (shared, or the workspace's own), re-verified before use; None when not stored. With
    `content_id` and `version` (a pin's identity): only the envelope stored under exactly that identity, the first of
    its body or another one (content_identities), so a pin is always loaded, and sent at reset, as pinned."""
    if content_id is None:
        row = c.execute(
            """SELECT envelope FROM catalog.content_items WHERE sha256=%s AND content_type=%s
                 AND (workspace_id IS NULL OR workspace_id=%s) ORDER BY workspace_id NULLS LAST LIMIT 1""",
            (sha256, content_type, workspace_id),
        ).fetchone()
    else:
        where = """sha256=%s AND content_type=%s AND content_id=%s AND version=%s
                   AND (workspace_id IS NULL OR workspace_id=%s)"""
        args = (sha256, content_type, str(content_id), str(version), workspace_id)
        row = c.execute(
            f"""SELECT envelope FROM (
                  SELECT envelope, workspace_id, 0 AS n FROM catalog.content_items WHERE {where}
                  UNION ALL
                  SELECT envelope, workspace_id, 1 AS n FROM catalog.content_identities WHERE {where}) s
                ORDER BY workspace_id NULLS LAST, n LIMIT 1""",
            args + args,
        ).fetchone()
    if not row:
        return None
    # Re-hashed on every read: the store is append-only, and a body is used only if it still matches its pin.
    return verify(row["envelope"], content_type, sha256, require_approved=False)


def _owned(env, owner, content_type, p):
    if env.get("owner_app") != owner:
        raise GymError(
            "VALIDATION_FAILED",
            f"{content_type} {p['id']} is {env.get('owner_app')}'s, not {owner}'s",
        )


def fetch(
    c,
    owner,
    content_type,
    ref,
    workspace_id=None,
    fetched_by="rlgym",
    fetcher=None,
    identity_fetcher=None,
):
    """A pinned envelope: from the store when it is there under the pinned identity, else fetched from its owner,
    verified (type, body schema, approval, JCS hash, owner) and checked against the pin's id and version, then stored.
    The owner is read by hash (`fetcher`, default its content API). One body may be published under several identities
    and by hash the owner serves one of them, so when that one isn't the pinned identity the owner is read by id and
    version (`identity_fetcher`, contracts-e022 §0.3), and that envelope must carry the pinned hash. `ref` is an exported
    pin ({id, version, sha256}) or a case_ref. Studio's content is stored shared (`workspace_id` None), Authoring's in
    its workspace. Raises GymError; nothing unverified is ever used.
    Approval and owner are checked on the pinned identity only (UC1 v4, 3 Dec 2026): by hash the owner may serve an
    earlier identity of the same body, such as another project's profile that a later version replaced. That envelope
    is only a pointer (its type, schema and hash are checked); it is never stored or used, and it can't refuse the pin."""
    p = pin(content_type, ref)
    env = get(c, content_type, p["sha256"], workspace_id, p["id"], p["version"])
    if env is not None:
        return env
    from anvil.rlgym import integrations

    got = (fetcher or integrations.content_by_hash)(owner, p["sha256"])
    env = verify(got, content_type, p["sha256"], require_approved=False)
    if (str(env.get("id")), str(env.get("version"))) == (p["id"], p["version"]):
        env = verify(env, content_type, p["sha256"])
        _owned(env, owner, content_type, p)
    else:
        by_hash = f"{env.get('id')} v{env.get('version')}"
        got = (identity_fetcher or integrations.content_by_identity)(
            owner, content_type, p["id"], p["version"]
        )
        try:
            env = verify(got, content_type, p["sha256"])
        except GymError as exc:
            if exc.code != "HASH_MISMATCH":
                raise
            raise GymError(
                "HASH_MISMATCH",
                f"{content_type} pinned as {p['id']} v{p['version']} with sha256 {p['sha256'][:12]}: by hash the owner "
                f"serves {by_hash}, and its {p['id']} v{p['version']} has another hash",
                exc.details,
            ) from None
        _owned(env, owner, content_type, p)
        if (str(env.get("id")), str(env.get("version"))) != (p["id"], p["version"]):
            raise GymError(
                "HASH_MISMATCH",
                f"{content_type} pinned as {p['id']} v{p['version']}: the owner's read by id and version answered "
                f"{env.get('id')} v{env.get('version')}",
            )
    put(c, env, workspace_id=workspace_id, fetched_by=fetched_by)
    return env


# --- per episode (the run manifest pins; the worker loads and sends) --------------------------------------------
# The manifest freezes, at admission, `content`:
#   {"environment_spec": pin?, "refuse": [...]?,                       the run's (the environment's, the template's)
#    "tasks": {"<task_id>@r<revision>": {                               each task's own pins (Authoring's export)
#        "profiles": [pins], "library_revision": pin?,
#        "cases": {"<task case id>": {"case": pin, "script": [...]?, "clock": {...}?}}}}}
# A manifest without it (every KYC run) sends nothing: the reset is exactly as before.


def task_key(task_id, revision):
    return f"{task_id}@r{int(revision)}"


def pin(content_type, ref):
    """A content pin from an exported reference ({id, version, sha256}) or a case_ref (dataset_case: id
    `<dataset alias>.<case id>`, version the dataset version). A dataset case named by a plain reference (a version
    record's qualification case, Studio's G6) is pinned as given."""
    if content_type == "dataset_case" and "dataset_alias" in ref:
        return {
            "content_type": "dataset_case",
            "id": f"{ref['dataset_alias']}.{ref['case_id']}",
            "version": str(ref["dataset_version"]),
            "sha256": ref["sha256"],
        }
    return {
        "content_type": content_type,
        "id": str(ref["id"]),
        "version": str(ref["version"]),
        "sha256": ref["sha256"],
    }


# contracts-e022 draft 3 §14: a content-at-reset environment's registry version record names its spec. A record without
# it is a baked image (KYC), read as before.
ACCEPTS = "accepts_content"


def accepts(version):
    """(the version record's accepts_content or None, why it couldn't be read or None): the mirror's when it keeps it,
    else the live registry record."""
    if version.get(ACCEPTS) is not None:
        return version[ACCEPTS] or None, None
    from anvil.rlgym import integrations

    try:
        rec = integrations.registry_get(
            f"/versions/{version['id']}", timeout=10, base=version.get("registry")
        )
    except GymError as exc:
        return None, exc.message
    return rec.get(ACCEPTS) or None, None


def content_at_reset(manifest):
    """Whether a run sends its content at reset: its manifest froze the version's spec at admission (accepts_content),
    so it runs Studio's shared engine. False for every run without content (KYC's baked images)."""
    return bool(((manifest or {}).get("content") or {}).get("environment_spec") or (manifest or {}).get("dataset"))


# Studio's stage 6 design (G6, agreed 30 Nov): a content-at-reset version's record names the content the RL Gym
# qualifies it with: `accepts_content.qualification {case {id, version, sha256}, profile? {id, version, sha256}}`. The
# published dataset case and any TEST profile are Studio records served by hash. Specs with a profile map require the
# TEST profile. Studio's qualification and Try it use the same declared inputs.
QUALIFICATION = "qualification"
_SHA = re.compile(r"^[0-9a-f]{64}$")


def _ref_problem(name, ref):
    if not isinstance(ref, dict):
        return f"{name} is missing"
    missing = [k for k in ("id", "version") if ref.get(k) in (None, "")]
    if missing or not _SHA.match(str(ref.get("sha256") or "")):
        return f"{name} needs an id, a version and a sha256 (64 lower-case hex)"
    return None


def _qualification_clock(pin, clock_field, subject, profile):
    if not isinstance(pin, dict) or set(pin) != {"now", "time_zone", "sha256"}:
        raise GymError("VALIDATION_FAILED", "Qualification clock needs now, time_zone and sha256")
    clock = {key: pin[key] for key in ("now", "time_zone")}
    try:
        if not isinstance(clock["now"], str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?", clock["now"]
        ):
            raise ValueError
        datetime.fromisoformat(clock["now"])
        ZoneInfo(clock["time_zone"])
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        raise GymError(
            "VALIDATION_FAILED",
            "Qualification clock needs an exact local ISO timestamp and IANA time zone",
        ) from None
    if content_sha256(clock) != pin["sha256"]:
        raise GymError("HASH_MISMATCH", "Qualification clock differs from its pinned digest")
    collection, _, field = (clock_field or "").partition(".")
    if collection != subject.get("collection") or not field:
        raise GymError(
            "VALIDATION_FAILED", "Qualification clock needs the spec's subject clock field"
        )
    if profile and profile["body"].get("time_zone") != clock["time_zone"]:
        raise GymError(
            "VALIDATION_FAILED", "Qualification clock does not use its profile time zone"
        )
    return clock


def qualification(accepted, version, load):
    """Resolve the spec, qualification case and optional profile or clock by verified hash.
    Without a declared qualification clock, the case's own clock stays in effect.
    Returns {"block", "sent", "subject", "refs"}. Raises GymError: content the version names that can't be used, or
    the owner's unavailability (REGISTRY_UNAVAILABLE)."""
    accepted = accepted or {}
    q = accepted.get(QUALIFICATION)
    problems = [
        p
        for p in (
            _ref_problem("accepts_content.environment_spec", accepted.get("environment_spec")),
            _ref_problem(
                "accepts_content.qualification.case",
                (q or {}).get("case") if isinstance(q, dict) else None,
            ),
        )
        if p
    ]
    if problems:
        raise GymError(
            "VALIDATION_FAILED",
            "The version can't be qualified with content: " + "; ".join(problems),
        )
    spec = load("environment_spec", accepted["environment_spec"])
    profile_pin = q.get("profile")
    if "profile" in q or (spec.get("body") or {}).get("profile_map") is not None:
        problem = _ref_problem("accepts_content.qualification.profile", profile_pin)
        if problem:
            raise GymError(
                "VALIDATION_FAILED", "The version can't be qualified with content: " + problem
            )
    case = load("dataset_case", q["case"])
    profile = load("profile", profile_pin) if profile_pin else None
    # G1: the spec names the engine image it runs on, which must be the version's (else the engine refuses every
    # reset as engine_mismatch).
    want = ((spec.get("body") or {}).get("deployment") or {}).get("image_digest")
    if want != version.get("image_digest"):
        raise GymError(
            "VALIDATION_FAILED",
            f"The spec runs on engine image {want}, but the version's image is {version.get('image_digest')}",
        )
    # contracts-e022 §4: the case's data must be on the spec's canonical model version.
    model = canonical_model(spec)
    if model is None or canonical_model(case) != model:
        have = canonical_model(case)
        raise GymError(
            "VALIDATION_FAILED",
            f"The qualification case is on {'@'.join(have) if have else 'no canonical model'}, the spec on "
            f"{'@'.join(model) if model else 'none'}",
        )
    body = case.get("body") if isinstance(case.get("body"), dict) else {}
    subject = body.get("subject") if isinstance(body.get("subject"), dict) else {}
    if subject_line(body) is None or not subject.get("id_field"):
        raise GymError(
            "VALIDATION_FAILED",
            "The qualification case names no subject {collection, id_field, id} to read",
        )
    clock = (
        _qualification_clock(
            q["clock"],
            ((spec.get("body") or {}).get("input") or {}).get("clock_field"),
            subject,
            profile,
        )
        if "clock" in q
        else None
    )
    block, sent = reset_content(spec, case, [profile] if profile else None, clock=clock)
    return {
        "block": block,
        "sent": sent,
        "subject": {k: subject.get(k) for k in ("collection", "id_field", "id")},
        "refs": {
            "environment_spec": ref(spec),
            "case": ref(case),
            **({"profile": ref(profile)} if profile else {}),
            **({"clock": {"sha256": q["clock"]["sha256"]}} if clock else {}),
        },
    }


def _format(text):
    """("adi.utility.policy-library", 1, 2) from "adi.utility.policy-library.v1.2", else None. A format without a minor
    ("…policy-library.v1") is minor 0 (Studio's stage 6 G5, confirmed 30 Nov)."""
    m = re.match(r"^(.*)\.v(\d+)(?:\.(\d+))?$", str(text or ""))
    return (m.group(1), int(m.group(2)), int(m.group(3) or 0)) if m else None


def library_problem(body, rule):
    """Why the engine would refuse a library revision (Studio's stage 6 design, G5), or None: its format must be the
    spec's `input.library.format` or an earlier minor of the same major (v1.1 under v1.2), and its fact catalog the
    spec's `fact_catalog_version`. `rule` None: the spec names no library, so the engine serves none."""
    if not isinstance(rule, dict) or not rule.get("format"):
        return "the environment spec names no input.library, so the engine serves no library"
    want, have = _format(rule["format"]), _format((body or {}).get("schema_version"))
    if not want or not have or have[:2] != want[:2] or have[2] > want[2]:
        return f"its format {(body or {}).get('schema_version')!r} isn't {rule['format']!r} or an earlier minor of it"
    if (
        rule.get("fact_catalog_version")
        and (body or {}).get("fact_catalog") != rule["fact_catalog_version"]
    ):
        return f"its fact catalog {(body or {}).get('fact_catalog')!r} isn't {rule['fact_catalog_version']!r}"
    return None


def canonical_model(env):
    """(id, version) of the canonical model an envelope pins, or None."""
    return next(
        (
            (str(p.get("id")), str(p.get("version")))
            for p in env.get("pins") or []
            if isinstance(p, dict) and p.get("content_type") == "canonical_model"
        ),
        None,
    )


def freeze(
    c, ws, tasks, selected, refuse=None, operations=None, fetcher=None, environment_spec=None
):
    """The manifest's `content` for a run whose tasks bring their own content (Authoring's v2 export), or (None, [])
    when none does (every KYC run). Per task: its profiles and library revision (stored at import; each must still be
    in the store). Per (task, case) pair selected: its dataset case (Studio's, fetched by hash now when not stored,
    verified, and naming the record the agent works on), its script and clock. For the run: the template's refusals.
    `tasks` are admission's task rows with `private_v2` (the v2 private part); `operations` the environment's operation
    ids (None: not known), checked against every scripted and refused operation. Returns (part, problems)."""
    from anvil.rlgym.runs.sampling import OWN

    own = {
        (t["task_id"], t["revision"]): t["private_v2"] for t in tasks or [] if t.get("private_v2")
    }
    if not own:
        return None, []
    problems, part = [], {"tasks": {}}
    spec_model = None
    if environment_spec:
        # contracts-e022 draft 3 §4: every case's dataset must be on the spec's canonical model version.
        part["environment_spec"] = ref(environment_spec)
        spec_model = canonical_model(environment_spec)
        if spec_model is None:
            problems.append(
                f"the environment spec {environment_spec.get('id')} v{environment_spec.get('version')} pins "
                "no canonical model, so its cases' data can't be checked against it"
            )
    # contracts-e022 §3: the spec's profile_map makes the episode's bank from the profile sent at reset.
    makes_bank = bool(((environment_spec or {}).get("body") or {}).get("profile_map"))
    engine = {}
    for (tid, rev), private in sorted(own.items()):
        pins = private.get("pins") or {}
        entry = {"profiles": [], "cases": {}}
        # contracts-e022 draft 3 §11: the reset carries the task's bound profile (the bank the engine makes), only it.
        bound = private.get("bound_profile")
        if isinstance(bound, dict) and bound.get("sha256"):
            entry["profiles"].append(
                {k: bound.get(k) for k in ("content_type", "id", "version", "sha256")}
            )
        elif pins.get("profiles"):
            problems.append(
                f"task {tid}: it binds none of its pinned profiles, so no bank can be sent at reset"
            )
        elif makes_bank:
            # Studio's G2 (confirmed 30 Nov): with a profile_map the engine needs exactly one profile and refuses a reset
            # without one (profile_part_missing), so every episode of this task would be blocked.
            problems.append(
                f"task {tid}: the environment makes its bank from a profile (its spec has a profile_map), "
                "but the task binds none"
            )
        if pins.get("library_revision"):
            entry["library_revision"] = pin("library_revision", pins["library_revision"])
        for p in [
            *entry["profiles"],
            *([entry["library_revision"]] if entry.get("library_revision") else []),
        ]:
            stored = get(c, p["content_type"], p["sha256"], ws, p["id"], p["version"])
            if stored is None:
                problems.append(
                    f"task {tid}: its {p['content_type']} {p['id']} v{p['version']} is not in the content store"
                )
            elif p["content_type"] == "library_revision" and environment_spec:
                why = library_problem(
                    stored.get("body"),
                    ((environment_spec.get("body") or {}).get("input") or {}).get("library"),
                )
                if why:
                    problems.append(f"task {tid}: library {p['id']} v{p['version']}: {why}")
        part["tasks"][task_key(tid, rev)] = entry
        engine[(tid, rev)] = {
            cs["case_id"]: cs for cs in private.get("cases") or [] if isinstance(cs, dict)
        }
    for case in selected or []:
        mine = case.get(OWN)
        key = (mine["task_id"], mine["revision"]) if mine else None
        if key not in own:
            continue
        tid, cid = key[0], case["case_id"]
        cs = engine[key].get(cid)
        if cs is None or not isinstance(cs.get("case_ref"), dict):
            problems.append(f"task {tid} case {cid}: no case_ref was imported for it")
            continue
        try:
            env = fetch(
                c,
                "studio",
                "dataset_case",
                cs["case_ref"],
                None,
                fetched_by="admission",
                fetcher=fetcher,
            )
        except GymError as exc:
            problems.append(f"task {tid} case {cid}: {exc.message}")
            continue
        body = env.get("body") if isinstance(env.get("body"), dict) else {}
        leaked = [f for f in KEY_FIELDS if f in body]
        if leaked:
            problems.append(
                f"task {tid} case {cid}: the dataset case carries {', '.join(leaked)}; keys never go to the engine"
            )
        if subject_line(body) is None:
            problems.append(
                f"task {tid} case {cid}: the dataset case names no subject {{collection, id}} for the agent"
            )
        if spec_model and canonical_model(env) != spec_model:
            have = canonical_model(env)
            problems.append(
                f"task {tid} case {cid}: the dataset case is on "
                f"{'@'.join(have) if have else 'no canonical model'}, the environment on {'@'.join(spec_model)}"
            )
        for op in script_operations(cs.get("script")):
            if operations is not None and op not in operations:
                problems.append(
                    f"task {tid} case {cid}: scripted operation {op} is not one the environment offers"
                )
        part["tasks"][task_key(*key)]["cases"][cid] = {
            "case": ref(env),
            **{k: cs[k] for k in ("script", "clock") if cs.get(k)},
        }
    if refuse:
        part["refuse"] = refuse
        for r in refuse:
            if operations is not None and r.get("operation_id") not in operations:
                problems.append(
                    f"the template refuses operation {r.get('operation_id')}, which the environment doesn't offer"
                )
    return part, problems


def case_subject(c, ws, manifest, episode):
    """The subject {collection, id_field?, id} of the case an episode ran, as its reset sent it (contracts-e022 §4; A1
    draft 5 §2.6): read from the run's pinned case envelope, re-verified by hash. None when the run pins no content for
    the episode's task (KYC) or the case names no subject. Raises GymError (CONTENT_BLOCKED) when a pinned case can't be
    read."""
    part = manifest.get("content") or {}
    task = (
        (part.get("tasks") or {}).get(task_key(episode["task_id"], episode["task_revision"]))
        if part
        else None
    )
    if task is None:
        return None
    p = ((task.get("cases") or {}).get(episode["case_id"]) or {}).get("case")
    if not p:
        raise GymError("CONTENT_BLOCKED", f"no content is pinned for case {episode['case_id']}")
    env = get(c, p["content_type"], p["sha256"], ws, p.get("id"), p.get("version"))
    if env is None:
        raise GymError(
            "CONTENT_BLOCKED",
            f"pinned case {p.get('id')} v{p.get('version')} is not in the content store",
        )
    s = (env.get("body") or {}).get("subject") if isinstance(env.get("body"), dict) else None
    return s if isinstance(s, dict) and s.get("id") not in (None, "") else None


def load_episode(c, ws, manifest, episode):
    """(block, sent) for one episode's reset, every envelope loaded from the store and re-verified against its pin.
    The task's part is found by the episode's task and revision, the case's by the episode's case id within it.
    A pinned piece that isn't stored, or a task with content but none for this case, is CONTENT_BLOCKED (an
    environment error, not retried, never a model failure)."""
    if manifest.get("dataset"):
        return load_dataset_episode(c, ws, manifest, episode["case_id"])
    part = manifest.get("content") or {}
    if not part:
        return None, {}
    tasks = part.get("tasks") or {}
    task = tasks.get(task_key(episode["task_id"], episode["task_revision"]))
    case = None
    if task is not None:
        case = (task.get("cases") or {}).get(episode["case_id"])
        if case is None:
            raise GymError(
                "CONTENT_BLOCKED",
                f"Blocked: no content is pinned for case {episode['case_id']} of task {episode['task_id']}",
            )
    task, case = task or {}, case or {}

    def load(p):
        env = get(c, p["content_type"], p["sha256"], ws, p.get("id"), p.get("version"))
        if env is None:
            raise GymError(
                "CONTENT_BLOCKED",
                f"Blocked: pinned {p['content_type']} {p.get('id')} v{p.get('version')} is not in the content store",
            )
        return env

    spec = load(part["environment_spec"]) if part.get("environment_spec") else None
    case_env = load(case["case"]) if case.get("case") else None
    profiles = [load(p) for p in task.get("profiles") or []]
    library = load(task["library_revision"]) if task.get("library_revision") else None
    return reset_content(
        spec,
        case_env,
        profiles or None,
        case.get("script"),
        case.get("clock"),
        part.get("refuse"),
        library_revision=library,
    )


def dataset_episode_pin(c, workspace, manifest, case_id, *, safety_case=None):
    """Resolve the bank revision and case from the run's saved suite."""
    from anvil.rlgym.catalog import bank_snapshot
    from anvil.rlgym.common import require
    from anvil.rlgym.suites.dataset_suite import dataset_pin

    pin = dataset_pin(c, workspace, manifest["suite"]["id"])
    require(
        pin and str(pin["id"]) == manifest["dataset"]["id"] and pin["sha256"] == manifest["dataset"]["sha256"],
        "CONTENT_BLOCKED", "The run has no matching suite dataset",
    )
    collection = pin["document"]
    bank = collection["bank"]
    case = safety_case or next((row for row in collection["cases"] if row["case_id"] == case_id), None)
    if safety_case or case is None:
        # D-97: a Trust & Safety case pinned with the suite's prompts, read at the bank revision that added it.
        from anvil.rlgym.suites.dataset_safety import PART

        safety = (pin["suite"].get(PART) or {}).get("cases") or []
        case = safety_case = next((row for row in safety if row["case_id"] == case_id), None)
    require(case, "CONTENT_BLOCKED", f"Case {case_id} is outside the suite's dataset")
    return pin, case, bank_snapshot.episode_bank(bank, safety_case)


def load_dataset_episode(c, workspace, manifest, case_id, template=None, *, binding=None, safety_case=None):
    """Read a case at the suite's immutable bank revision immediately before resetting. `template`: the suite's own
    procedure, whose names go with the reset (D-103)."""
    from anvil.rlgym.catalog import bank_snapshot, case_scope, datasets, registry
    from anvil.rlgym.common import require
    from anvil.rlgym.plugins.contract import jcs_sha256

    pin, case, bank = binding or dataset_episode_pin(c, workspace, manifest, case_id, safety_case=safety_case)
    bank_snapshot.verify(bank)
    revision = bank["revision"]
    env = pin["suite"]["environment"]
    require(
        env["id"] == manifest["environment"]["version_id"]
        and env["image_digest"] == manifest["environment"]["registry_image_digest"],
        "HASH_MISMATCH", "The run's environment differs from the suite pin",
    )
    registered = registry.registration_entry(c, env["id"])
    spec = (registered or {}).get("spec")
    require(spec and jcs_sha256(spec) == env["spec_sha256"], "CONTENT_BLOCKED",
            "The registered environment spec failed verification")
    scope = None
    if datasets.snapshot_pin(bank):
        scope = case_scope.for_case(c, workspace, pin["suite"], case, template or {})
    else:
        case_scope.requires_scoped_service(c, workspace, pin["suite"], case)
    service = registry.environment_service(registered.get("version") or {})
    # Earlier Synthetic Bank catalogs offered these names with the legacy dataset reset.
    legacy = service and service["catalog_id"] == "synthetic-bank@1" and service["catalog_version"] < 5
    operations = {op["tool_id"]: op for op in spec["operations"] if "tool_id" in op} if service and not legacy else {}
    fields = library_read_fields(operations)
    library = None
    if fields:
        project = pin["suite"]["project"]
        approved = case_scope.approved_export(c, workspace, project["id"], project["export_sha256"])
        rule_bindings = None
        if set(POLICY_BINDING_FIELDS) & fields.get(LIBRARY_TOOLS["policy.read"], set()):
            from anvil.rlgym.suite_runs import rules

            rule_bindings = rules.policy_bindings(c, workspace, project["id"], manifest["suite"]["id"],
                                                  manifest["dataset"]["id"])
        library = dataset_library(approved, fields, rule_bindings)
    payload = datasets.records(bank["release_id"], case["case_kind"], case_id, revision)
    return dataset_reset(
        env, spec, payload, case_id, pin["version"], revision, template, read_scope=scope,
        library_revision=library, library_fields=fields, clock_wait="clock.wait" in operations,
    )


def library_read_fields(operations):
    """Read only library fields declared by the selected tools in the pinned spec."""
    fields = {}
    for tool, table in LIBRARY_TOOLS.items():
        schema = (operations.get(tool) or {}).get("output_schema") or {}
        properties = schema.get("properties", {}).get("items", {}).get("items", {}).get("properties", {})
        for name, field in properties.items():
            source = field.get("x-source", f"{table}.{name}")
            if isinstance(source, str) and source.startswith(f"{table}."):
                column = source.removeprefix(f"{table}.")
                if re.fullmatch(r"[a-zA-Z0-9_]+", column):
                    fields.setdefault(table, set()).add(column)
    return fields


def _library_values(row, fields, allowed):
    return {key: row[key] for key in fields if key in allowed and type(row.get(key)) in (str, int)}


def _binding_values(rule_id, version, allowed, rule_bindings):
    """Decision #106: whether rule.run has this version pinned and, when it has, the version's Setup steps and input
    fields (rules.bindings). Only the fields the spec declares, and nothing without bindings."""
    if rule_bindings is None:
        return {}
    binding = rule_bindings.get(f"{rule_id}@{version}")
    values = {"pinned": binding is not None}
    if binding is not None:
        values["steps"] = [dict(step) for step in binding["steps"]]
        values["inputs"] = [dict(item) for item in binding["inputs"]]
    return {key: value for key, value in values.items() if key in allowed}


def dataset_library(approved, fields, rule_bindings=None):
    """Verify the source library, then hash the projection the environment is allowed to serve."""
    from anvil.rlgym.common import require

    part = approved.get("rule_library") or {}
    source = part.get("library")
    require(isinstance(source, dict), "CONTENT_BLOCKED", "The approved export has no task library")
    require(
        part.get("source_project_id") == approved.get("project_id")
        and content_sha256(source) == part.get("sha256"),
        "HASH_MISMATCH", "The approved task library failed verification",
    )
    require(part.get("export_id") and type(part.get("revision")) is int,
            "CONTENT_BLOCKED", "The approved task library has no revision identity")
    body = {}
    if allowed := fields.get(LIBRARY_TOOLS["policy.read"]):
        body["rules"] = []
        # Decision #108: regulations are listed like any other rule (kind, versions, pinned/steps/inputs where the
        # spec declares them); only restricted rules and versions stay out.
        for rule in source.get("rules", []):
            if rule.get("access_scope") == "restricted":
                continue
            versions = []
            for version in rule["versions"]:
                if version.get("access_scope") == "restricted":
                    continue
                row = _library_values(version, POLICY_VERSION_FIELDS, allowed)
                row.update(_binding_values(rule.get("rule_id"), version.get("version"), allowed, rule_bindings))
                effective = _library_values(
                    version.get("effective") or {}, ("from", "mode"),
                    {key.removeprefix("effective_") for key in allowed if key.startswith("effective_")},
                )
                versions.append({**row, "effective": effective})
            body["rules"].append({**_library_values(rule, POLICY_FIELDS, allowed), "versions": versions})
    if allowed := fields.get(LIBRARY_TOOLS["sop.read"]):
        body["sops"] = [_library_values(sop, SOP_FIELDS, allowed) for sop in source.get("sops", [])
                        if sop.get("access_scope") != "restricted"]
    return {"id": part["export_id"], "version": part["revision"], "sha256": content_sha256(body), "body": body}


def dataset_case_body(spec, payload, case_id):
    """Project a bank case to the subject and collections exposed by the environment."""
    from anvil.rlgym.common import require

    definitions = {row["name"]: row for row in spec["schema"]["collections"]}
    root = spec["input"]["record_type"]
    (key,) = definitions[root]["primary_key"]
    rows = {
        name: [{field["name"]: row[field["name"]] for field in definition["fields"] if field["name"] in row}
               for row in payload["records"][name]]
        for name, definition in definitions.items() if name in payload["records"]
    }
    require(any(row.get(key) == case_id for row in rows.get(root, [])),
            "CONTENT_BLOCKED", "The bank case has no subject in the environment schema")
    return {"subject": {"collection": root, "id_field": key, "id": case_id}, "collections": rows}


def procedure_names(spec, template):
    """D-103: the names the case's own procedure allows, per list, for a spec whose acting tools take them (`choices`);
    None when no tool takes a choice or there is no template. A list the procedure leaves out is sent empty."""
    if not template or not any(op.get("choices") for op in spec.get("operations") or []):
        return None
    return {
        name: [str(item["name"]) for item in template.get(name) or [] if isinstance(item, dict) and item.get("name")]
        for name in PROCEDURE_LISTS
    }


def dataset_reset(
    env, spec, payload, case_id, version, bank_revision, template=None, *, read_scope=None,
    library_revision=None, library_fields=None, clock_wait=False,
):
    """Build the same reset for a dataset episode and its independent scripted check. With the case's `template`, its
    procedure names go with the reset (D-103), so the environment version itself names no template's."""
    from anvil.rlgym.common import require
    from anvil.rlgym.plugins.contract import jcs_sha256

    case_body = dataset_case_body(spec, payload, case_id)
    profile = payload["profile"] if spec.get("profile_map") else None
    require(not spec.get("profile_map") or profile, "CONTENT_BLOCKED", "The case has no operating profile")
    clock = None
    clock_field = spec["input"].get("clock_field")
    if clock_field or clock_wait:
        root, key = case_body["subject"]["collection"], case_body["subject"]["id_field"]
        subject = next(row for row in case_body["collections"][root] if row.get(key) == case_id)
        timestamp = subject.get(clock_field.partition(".")[2] if clock_field else "clock_now")
        zone = (profile or {}).get("time_zone")
        if clock_wait:
            try:
                zone = ZoneInfo(zone or "UTC")
                now = datetime.fromisoformat(timestamp)
                instant = (now if now.tzinfo else now.replace(tzinfo=zone)).astimezone(timezone.utc)
                horizon = instant + MAX_CLOCK_WAIT
            except (ValueError, TypeError, OverflowError, ZoneInfoNotFoundError):
                raise GymError("CONTENT_BLOCKED", "The pinned case has no valid simulated clock start") from None
            clock = {"now": instant.isoformat(), "time_zone": zone.key, "horizon": horizon.isoformat()}
        elif timestamp and zone:
            local = datetime.fromisoformat(timestamp).astimezone(ZoneInfo(zone)).replace(tzinfo=None)
            clock = {"now": local.isoformat(timespec="seconds"), "time_zone": zone}
    if library_fields:
        for table in LIBRARY_TOOLS.values():
            case_body["collections"].pop(table.split(".")[1], None)
    if read_scope is not None:
        allowed = {}
        for path in read_scope:
            schema, name, column = path.split(".")
            if schema == "env":
                allowed.setdefault(name, set()).add(column)
        case_body["collections"] = {
            name: [{key: value for key, value in row.items() if key in allowed[name]} for row in rows]
            for name, rows in case_body["collections"].items() if name in allowed
        }
        if library_fields:
            read_scope = sorted(set(read_scope) | {
                f"{table}.{column}" for table, columns in library_fields.items() for column in columns
            })
    return reset_content(
        {"id": env["id"], "version": env["version"], "sha256": env["spec_sha256"], "body": spec},
        {"id": case_id, "version": version, "sha256": jcs_sha256(case_body), "body": case_body},
        [{"id": profile["entity"], "version": bank_revision + 1, "sha256": jcs_sha256(profile), "body": profile}]
        if profile else None,
        clock=clock,
        library_revision=library_revision,
        procedure=procedure_names(spec, template),
        read_scope=read_scope,
    )
