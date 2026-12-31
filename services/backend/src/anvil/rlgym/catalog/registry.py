"""Mirror of Studio's central registry (environment and data versions only, option B) and environment qualification.

Events arrive as signed webhooks with a registry sequence number. A duplicate is ignored; a gap triggers a resync
from the registry's event log, so the mirror never skips a revoke. The mirror is written only here.
"""

import logging
import os
import re
import subprocess
import threading
import time
from uuid import UUID

import httpx
from psycopg.types.json import Jsonb

from anvil.rlgym.common import GymError, all_workspaces, emit, new_id, require, set_scope, sha
from anvil.rlgym.integrations import registry_get, studio_url

CONSUMER = "rlgym-catalog"
PROBE_SPEC = "adi.utility.environment.v2"
SEED_FIELDS = {"seed_ref", "seed_sha256", "seed_family"}
IDENTITY = [
    "id",
    "contract_id",
    "version",
    "spec_sha256",
    "image_digest",
    "seed_ref",
    "seed_sha256",
    "seed_family",
    "schema_version",
]


def registry_id():
    """The registry the mirror currently follows (RLGYM_STUDIO_URL): the local Studio stub or the local Studio."""
    from anvil.rlgym.integrations import studio_url

    return studio_url()


def consumer():
    return f"{CONSUMER}@{registry_id()}"


CHECKS = ["health", "known_fixtures", "write_state", "reset", "state_cleared", "pending_cleared"]
KNOWN_FIXTURES = ["kyc-individual-001", "kyc-teen-joint-003", "kyc-custodial-005"]
VERSION_FIELDS = [
    "id",
    "contract_id",
    "version",
    "spec_sha256",
    "image_digest",
    "seed_ref",
    "seed_sha256",
    "seed_family",
    "runtime_profile",
    "tools",
    "release_id",
    "released_at",
    "reset_strategy",
    "schema_version",
]
STATE_EVENTS = {
    "version.qualified": "qualified",
    "version.deprecated": "deprecated",
    "version.revoked": "revoked",
    "version.emergency_revoked": "revoked",
    "version.deleted": "deleted",
    "version.failed": "failed",
}


def environment_service(version):
    recipe = version.get("image_recipe")
    return recipe.get("environment_service") if isinstance(recipe, dict) else None


def _identity_conflict(existing, v):
    fields = IDENTITY
    if existing.get("schema_version") == v.get("schema_version") == PROBE_SPEC:
        fields = [field for field in IDENTITY if field not in SEED_FIELDS]
    conflicts = [f for f in fields if str(existing.get(f)) != str(v.get(f))]
    if environment_service(existing) != environment_service(v):
        conflicts.append("environment_service")
    return conflicts


def _upsert_version(c, v, seq, state, reg):
    """Insert a version, or confirm it. A different registry may confirm a mirrored version only with the same
    identity; anything else is a conflict, recorded and never applied (released versions are final)."""
    if v.get("schema_version") == PROBE_SPEC and SEED_FIELDS.intersection(v):
        return ["V4 versions must omit seed identity"]
    external = environment_service(v)
    if external is not None and (
        v.get("schema_version") != PROBE_SPEC
        or not isinstance(external, dict)
        or not all(isinstance(external.get(key), str) and external[key].strip() for key in ("id", "catalog_id"))
        or type(external.get("catalog_version")) is not int
        or external["catalog_version"] < 1
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(v.get("image_digest", "")))
        or v["image_recipe"].get("image_digest") != v["image_digest"]
    ):
        return ["The environment service registration pin is invalid"]
    existing = c.execute(
        "SELECT * FROM catalog.environment_versions WHERE id=%s", (v["id"],)
    ).fetchone()
    if not existing:
        # Within one registry a contract's version number names one release; another registry may reuse it.
        clash = c.execute(
            "SELECT id FROM catalog.environment_versions WHERE registry=%s AND contract_id=%s AND version=%s",
            (reg, v.get("contract_id"), v.get("version")),
        ).fetchone()
        if clash:
            return [f"id (already released as {clash['id']})"]
    if existing:
        diff = _identity_conflict(existing, v)
        if diff:
            return diff
        c.execute(
            """UPDATE catalog.environment_versions SET state=%s, state_seq=%s, registry=%s,
                 case_catalog=coalesce(%s, case_catalog), channel=coalesce(%s, channel), mirrored_at=now()
               WHERE id=%s AND (registry<>%s OR state_seq < %s)""",
            (
                state,
                seq,
                reg,
                Jsonb(v.get("case_catalog")) if v.get("case_catalog") else None,
                v.get("channel"),
                v["id"],
                reg,
                seq,
            ),
        )
        return []
    c.execute(
        f"""INSERT INTO catalog.environment_versions({",".join(VERSION_FIELDS)},operations,schema_tables,image_recipe,
              case_catalog,state,state_seq,registry,schema,channel)
            VALUES({",".join(["%s"] * len(VERSION_FIELDS))},%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            *[v.get(f) for f in VERSION_FIELDS],
            Jsonb(v.get("operations")),
            Jsonb(v.get("schema_tables") or []),
            Jsonb(v.get("image_recipe")),
            Jsonb(v.get("case_catalog")),
            state,
            seq,
            reg,
            Jsonb(v.get("schema")) if v.get("schema") else None,
            # Studio's test channel (records of test candidates carry channel "test"); NULL for releases.
            v.get("channel"),
        ),
    )
    return []


def fill_schema(c, vid):
    """A version's declared collections (`schema`) when its registry event left them out: read once from the version
    record of the registry that released it (verifier blocks need them). Never overwrites a stored schema."""
    row = c.execute(
        "SELECT schema, registry FROM catalog.environment_versions WHERE id=%s", (vid,)
    ).fetchone()
    if not row or row["schema"]:
        return row and row["schema"]
    try:
        record = registry_get(f"/versions/{vid}", timeout=10, base=row["registry"])
    except (
        Exception
    ):  # unreachable registry: blocks on this version stay unvalidated (validate says why)
        return None
    if record.get("schema"):
        c.execute(
            "UPDATE catalog.environment_versions SET schema=%s WHERE id=%s AND schema IS NULL",
            (Jsonb(record["schema"]), vid),
        )
    return record.get("schema")


def resolve_channel(v, fetch_record):
    """(channel, problem). A version under a -test key is always Studio's test channel: when its event carries no
    channel (Studio seq 34), the live record decides; anything but "test", or an unreadable record, is refused (never
    mirrored as a release). Other versions keep the channel their event carries (none for a release)."""
    key = str(v.get("contract_id") or str(v.get("id", "")).split("@")[0])
    ch = v.get("channel")
    if not key.endswith("-test"):
        return ch, None
    if ch is None:
        try:
            ch = (fetch_record(v["id"]) or {}).get("channel")
        except Exception as exc:  # noqa: BLE001 - any failure refuses; nothing is guessed
            return (
                None,
                f"{v['id']}: couldn't read the live record for its channel ({exc}); not mirrored",
            )
    if ch != "test":
        return None, f"{v['id']} has a -test key but its channel is {ch!r}: not mirrored"
    return "test", None


def _live_record(reg):
    return lambda vid: registry_get(f"/versions/{vid}", timeout=10, base=reg)


def backfill_test_channels(c, fetch_record=None):
    """Mirrored -test versions whose channel is missing (an event before Studio af0449d): the live record decides.
    → {version_id: "test" | problem}."""
    out = {}
    for row in c.execute(
        "SELECT id, contract_id, registry FROM catalog.environment_versions WHERE channel IS NULL AND contract_id LIKE %s",
        ("%-test",),
    ).fetchall():
        ch, problem = resolve_channel(
            {"id": row["id"], "contract_id": row["contract_id"]},
            fetch_record or _live_record(row["registry"]),
        )
        if ch == "test":
            c.execute(
                "UPDATE catalog.environment_versions SET channel='test' WHERE id=%s AND channel IS NULL",
                (row["id"],),
            )
        out[row["id"]] = ch or problem
    return out


def _conflict(c, vid, diff, reg, kind):
    for ws in all_workspaces(c):
        set_scope(c, ws["id"])
        emit(
            c,
            ws["id"],
            "registry.identity_conflict",
            vid,
            {"version_id": vid, "registry": reg, "fields": diff, "event": kind},
        )


def apply_event(c, ev, via):
    from anvil.rlgym.catalog import inbox
    from anvil.rlgym.projects import service as projects

    data = ev["data"]
    seq = int(data["seq"])
    reg = registry_id()
    if ev["type"] == "version.registered" and "retired" in data:
        c.execute("SELECT pg_advisory_xact_lock(hashtextextended('studio-version-clearance', 0))")
    if c.execute(
        "SELECT 1 FROM catalog.registry_events WHERE registry=%s AND seq=%s", (reg, seq)
    ).fetchone():
        return False
    c.execute(
        "INSERT INTO catalog.registry_events(registry,seq,event_id,type,subject,payload,via) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (reg, seq, ev["id"], ev["type"], ev.get("subject", ""), Jsonb(ev), via),
    )
    kind = ev["type"]
    if kind == "version.registered" and "retired" in data:
        require(
            ev.get("source") == "studio"
            and re.fullmatch(r"retirement:(environment|template):.+", ev.get("subject") or "")
            and type(data["retired"]) is bool,
            "VALIDATION_FAILED",
            "Studio's retirement event needs an exact version and a retirement decision",
        )
        return True
    if kind == "version.registered" or kind in STATE_EVENTS:
        # Studio's test channel: never trust a missing channel on a -test key (seq 34 went out without it).
        ch, problem = resolve_channel(data["version"], _live_record(reg))
        if problem:
            _conflict(c, data["version"]["id"], [problem], reg, kind)
            return True
        if ch:
            data = {**data, "version": {**data["version"], "channel": ch}}
    if kind == "version.registered":
        diff = _upsert_version(c, data["version"], seq, "registered", reg)
        if diff:
            _conflict(c, data["version"]["id"], diff, reg, kind)
        elif (data["version"].get("image_recipe") or {}).get("kind") == "studio-openenv":
            fill_schema(c, data["version"]["id"])
    elif kind in STATE_EVENTS:
        vid = data["version"]["id"]
        diff = _upsert_version(c, data["version"], seq - 1 if seq > 1 else 0, "registered", reg)
        if diff:
            _conflict(c, vid, diff, reg, kind)
            return True
        c.execute(
            """UPDATE catalog.environment_versions SET state=%s, state_reason=%s, state_seq=%s, registry=%s, mirrored_at=now()
               WHERE id=%s AND (registry<>%s OR state_seq < %s)""",
            (STATE_EVENTS[kind], data.get("reason"), seq, reg, vid, reg, seq),
        )
        if data["version"].get("schema_version") == PROBE_SPEC:
            return True
        for ws in all_workspaces(c):
            set_scope(c, ws["id"])
            projects.reselect_all(
                c,
                ws["id"],
                trigger={"event": kind, "version_id": vid, "reason": data.get("reason")},
            )
            emit(
                c,
                ws["id"],
                f"registry.{kind}",
                vid,
                {"version_id": vid, "reason": data.get("reason")},
            )
    elif kind == "inbox_item.status":
        for ws in all_workspaces(c):
            set_scope(c, ws["id"])
            inbox.status_changed(c, ws["id"], data["item"])
    return True


STUB_SOURCE = "studio-registry-stub"


def receive(ev, via="webhook"):
    """Apply one webhook event in sequence order, resyncing on a gap."""
    from anvil.rlgym.common import system_scope
    from anvil.rlgym.integrations import STUB_STUDIO

    # Events are filed under the registry the RL Gym follows; the Studio stub's events are refused while it follows
    # another registry (for example the local Studio), so they can never be mixed into that registry's log.
    if ev.get("source") == STUB_SOURCE and registry_id() != STUB_STUDIO:
        raise GymError(
            "CONFLICT",
            "The RL Gym follows another registry; the Studio stub's event was not applied",
            {"following": registry_id()},
        )
    # And the reverse: while it follows the stub, another registry's events (the local Studio) are refused with this
    # reason instead of being checked against the stub's sequence and reported as duplicates (22 Nov 2026, @5).
    if registry_id() == STUB_STUDIO and ev.get("source") != STUB_SOURCE:
        raise GymError(
            "CONFLICT",
            "The RL Gym follows the Studio stub; this registry's event was not applied",
            {"following": registry_id(), "source": ev.get("source")},
        )

    seq = int(ev["data"]["seq"])
    with system_scope() as c:
        c.execute(
            "INSERT INTO catalog.registry_cursor(consumer,last_seq) VALUES(%s,0) ON CONFLICT DO NOTHING",
            (consumer(),),
        )
        last = c.execute(
            "SELECT last_seq FROM catalog.registry_cursor WHERE consumer=%s FOR UPDATE",
            (consumer(),),
        ).fetchone()["last_seq"]
        if seq <= last:
            return {"status": "duplicate", "last_seq": last, **_registration_refusal(c, seq)}
        applied, top = 0, last
        if seq > last + 1:
            # Gap: replay the registry's own log in order; the cursor moves only as far as events really applied.
            log = registry_get("/events", {"after_seq": last})
            for item in sorted(log["events"], key=lambda e: e["data"]["seq"]):
                if item["data"]["seq"] <= seq:
                    applied += apply_event(c, item, "resync")
                    top = max(top, int(item["data"]["seq"]))
            c.execute(
                "UPDATE catalog.registry_cursor SET resynced_at=now() WHERE consumer=%s",
                (consumer(),),
            )
        else:
            applied += apply_event(c, ev, via)
            top = seq
        c.execute(
            "UPDATE catalog.registry_cursor SET last_seq=%s, updated_at=now() WHERE consumer=%s",
            (top, consumer()),
        )
        return {
            "status": "applied" if top >= seq else "gap_unresolved",
            "applied": applied,
            "last_seq": top,
            "resynced": seq > last + 1,
            **_registration_refusal(c, seq),
        }


def resync():
    """Pull every event after the cursor (used at startup and by the gap path)."""
    from anvil.rlgym.common import system_scope

    with system_scope() as c:
        c.execute(
            "INSERT INTO catalog.registry_cursor(consumer,last_seq) VALUES(%s,0) ON CONFLICT DO NOTHING",
            (consumer(),),
        )
        last = c.execute(
            "SELECT last_seq FROM catalog.registry_cursor WHERE consumer=%s FOR UPDATE",
            (consumer(),),
        ).fetchone()["last_seq"]
        log = registry_get("/events", {"after_seq": last})
        top = last
        for item in sorted(log["events"], key=lambda e: e["data"]["seq"]):
            apply_event(c, item, "resync")
            top = max(top, int(item["data"]["seq"]))
        c.execute(
            "UPDATE catalog.registry_cursor SET last_seq=%s, resynced_at=now(), updated_at=now() WHERE consumer=%s",
            (top, consumer()),
        )
        return {"last_seq": top, "applied": top - last}


# --- qualification -------------------------------------------------------------------------------------------


def receive_snapshot(event, key):
    """Verify and file the signed snapshot, independent of the environment registry cursor."""
    from anvil.rlgym.common import system_scope
    from anvil.rlgym.integrations import STUB_STUDIO
    from anvil.rlgym.plugins.contract import jcs_sha256

    require(
        event.get("source") == "studio" and registry_id() != STUB_STUDIO,
        "CONFLICT",
        "The RL Gym is not following this Studio registry",
    )
    publication = "publication" in event
    require(
        publication != ("fit_status" in event), "VALIDATION_FAILED", "Send one registry snapshot"
    )
    try:
        snapshot = event["publication" if publication else "fit_status"]
        release_id = str(UUID(event["subject"]))
        event_id = str(UUID(event["id"]))
        seq, digest, doc = snapshot["seq"], snapshot["sha256"], snapshot["document"]
        require(
            key == f"registry:{event_id}",
            "VALIDATION_FAILED",
            "The snapshot needs its event idempotency key",
        )
        require(
            type(seq) is int and 0 < seq < 2**53 and isinstance(doc, dict),
            "VALIDATION_FAILED",
            "The snapshot sequence or document is invalid",
        )
        require(
            jcs_sha256(doc) == digest, "HASH_MISMATCH", "Studio's snapshot digest does not match"
        )
        if publication:
            handoff, receipt = doc["handoff"], doc["receipt"]
            require(
                seq == 1
                and handoff["schema_version"] == "adi.utility.release-handoff.v1"
                and receipt["schema_version"] == "adi.utility.publish-receipt.v1"
                and handoff["release"]["id"] == release_id
                and handoff["digest"]
                == jcs_sha256({k: v for k, v in handoff.items() if k != "digest"})
                and receipt["release"] == {"id": release_id, "digest": handoff["digest"]},
                "HASH_MISMATCH",
                "Studio's publication does not match the release",
            )
        else:
            require(
                isinstance(doc["fitted"], list)
                and isinstance(doc["later_covered"], list)
                and isinstance(doc["release_digest"], str)
                and len(doc["release_digest"]) == 64
                and ("retired" not in doc or type(doc["retired"]) is bool),
                "VALIDATION_FAILED",
                "Studio's fit snapshot is incomplete",
            )
    except (AttributeError, KeyError, TypeError, ValueError):
        raise GymError("VALIDATION_FAILED", "Invalid Studio registry snapshot") from None

    reg = registry_id()
    body_hash = jcs_sha256(event)
    with system_scope() as c:
        c.execute(
            """INSERT INTO catalog.v4_registry_snapshots
               (registry,release_id,is_publication,seq,event_id,body_sha256,document)
               VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (reg, release_id, publication, seq, event_id, body_hash, Jsonb(doc)),
        )
        row = c.execute(
            "SELECT body_sha256 FROM catalog.v4_registry_snapshots WHERE registry=%s AND event_id=%s",
            (reg, event_id),
        ).fetchone()
        require(
            row and row["body_sha256"] == body_hash,
            "CONFLICT",
            "This Studio snapshot or event ID already has different content",
        )
    return {"sha256": digest}


def mirrored_record(c, release_id, *, publication):
    row = c.execute(
        """SELECT document FROM catalog.v4_registry_snapshots
           WHERE registry=%s AND release_id=%s AND is_publication=%s ORDER BY seq DESC LIMIT 1""",
        (registry_id(), release_id, publication),
    ).fetchone()
    return row["document"] if row else None


def registration_entry(c, version_id):
    row = c.execute(
        """SELECT payload->'data' data FROM catalog.registry_events
           WHERE registry=%s AND type='version.registered' AND subject=%s ORDER BY seq DESC LIMIT 1""",
        (registry_id(), version_id),
    ).fetchone()
    return row["data"] if row and "spec" in row["data"] else None


def _registration_refusal(c, seq):
    row = c.execute(
        """SELECT e.subject FROM catalog.registry_events e
           WHERE e.registry=%s AND e.seq=%s AND e.type='version.registered'
             AND e.payload->'data'->'version'->>'schema_version'=%s
             AND NOT EXISTS (
                 SELECT 1 FROM catalog.environment_versions v
                 WHERE v.registry=e.registry AND v.id=e.subject
                   AND v.spec_sha256=e.payload->'data'->'version'->>'spec_sha256'
                   AND v.image_digest=e.payload->'data'->'version'->>'image_digest'
             )""",
        (registry_id(), seq, PROBE_SPEC),
    ).fetchone()
    return (
        {"refusal": f"Environment version {row['subject']} failed registry admission."}
        if row
        else {}
    )


_catchup_started = False


def start_catchup():
    global _catchup_started
    if (
        _catchup_started
        or os.environ.get("RLGYM_V2") != "1"
        or not os.environ.get("RLGYM_ANVIL_KEY")
    ):
        return
    _catchup_started = True

    def poll():
        while True:
            try:
                resync()
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "Studio registry catch-up failed: %s", type(exc).__name__
                )
            time.sleep(180)

    threading.Thread(target=poll, name="rlgym-registry-catchup", daemon=True).start()


def _probe(client, base, check):
    """One check against the environment endpoint. Returns (ok, evidence). Raises httpx errors on infrastructure."""
    if check == "health":
        r = client.get(base + "/health")
        return r.status_code == 200 and r.json().get("status") == "ok", {"status": r.status_code}
    if check == "known_fixtures":
        r = client.get(base + "/fixtures", params={"ids": ",".join(KNOWN_FIXTURES)})
        found = r.json().get("found", []) if r.status_code == 200 else []
        return sorted(found) == sorted(KNOWN_FIXTURES), {"expected": KNOWN_FIXTURES, "found": found}
    if check == "write_state":
        r = client.post(
            base + "/tools/finding.write",
            json={"case_id": KNOWN_FIXTURES[0], "text": "qualification probe"},
        )
        state = client.get(base + "/state").json()
        return r.status_code == 200 and state.get("writable_rows", 0) > 0, {
            "writable_rows": state.get("writable_rows")
        }
    if check == "reset":
        r = client.post(base + "/reset")
        return r.status_code == 200, {"status": r.status_code}
    if check == "state_cleared":
        state = client.get(base + "/state").json()
        return state.get("writable_rows", 1) == 0, {
            "writable_rows": state.get("writable_rows"),
            "rows": state.get("rows", []),
        }
    if check == "pending_cleared":
        pending = client.get(base + "/pending").json()
        return pending.get("pending", 1) == 0, {"pending": pending.get("pending")}
    raise ValueError(check)


LIKELY_CAUSE = {
    "state_cleared": "finding.write writes `findings` but the reset does not restore it",
    "pending_cleared": "queued work survives the reset",
    "known_fixtures": "the seed snapshot does not contain the template's known fixtures",
    "write_state": "the write operation does not persist",
    "health": "the environment does not report ready",
    "reset": "the reset operation is refused",
}


def _qualify_stub(base, episode):
    """The six checks against the Studio stub's environment simulator. Returns (checks, failure_class)."""
    checks, failure_class = [], None
    try:
        with httpx.Client(timeout=5, trust_env=False) as client:
            client.post(base + "/episodes", json={"episode": episode})
            for name in CHECKS:
                ok, evidence = _probe(client, base, name)
                checks.append(
                    {"name": name, "result": "pass" if ok else "fail", "evidence": evidence}
                )
                if not ok:
                    failure_class = "environment_defect"
                    checks[-1]["likely_cause"] = LIKELY_CAUSE[name]
                    break
    except (httpx.HTTPError, ValueError) as exc:
        failure_class = "infrastructure"
        checks.append(
            {
                "name": CHECKS[len(checks)] if len(checks) < len(CHECKS) else "runner",
                "result": "fail",
                "evidence": {"error": type(exc).__name__},
                "likely_cause": "runner lost or environment unreachable",
            }
        )
    return checks, failure_class


def _qualification_content(v):
    """(content, None) for a content-at-reset version (its record's accepts_content; Studio's stage 6 G6): the spec,
    case and profile it is qualified with, fetched by hash from Studio and verified. (None, None) for a baked image.
    (None, (checks, failure_class)) when it can't be qualified with content: the version names content that can't be
    used (an environment defect, needing a new version) or the record or Studio's content API can't be reached
    (infrastructure, retried; an Admin may re-qualify)."""
    from anvil.rlgym.common import system_scope
    from anvil.rlgym.runs import content, openenv

    def failed(error, failure_class, **evidence):
        return None, (
            [
                {
                    "name": "qualification_content",
                    "result": "fail",
                    "evidence": {"error": error, **evidence},
                    "likely_cause": openenv.CONTENT_LIKELY_CAUSE["qualification_content"]
                    if failure_class == "environment_defect"
                    else "Studio's registry record or content API can't be reached",
                }
            ],
            failure_class,
        )

    accepted, unreadable = content.accepts(v)
    if unreadable:
        # Never guessed: a shared engine qualified as a baked image would fail as a defect that re-qualifying can't clear.
        return failed(
            f"the version's registry record can't be read: {unreadable}", "infrastructure"
        )
    if not accepted:
        return None, None
    try:
        with system_scope() as c:
            qual = content.qualification(
                accepted,
                v,
                lambda content_type, ref: content.fetch(
                    c, "studio", content_type, ref, None, fetched_by="qualification"
                ),
            )
    except GymError as exc:
        return failed(
            exc.message,
            "infrastructure" if exc.code == "REGISTRY_UNAVAILABLE" else "environment_defect",
            **({"details": exc.details} if exc.details else {}),
        )
    return qual, None


def qualify(version_id, requested_by="registry", attempt=1):
    """Run the six checks in a disposable episode of the version: the Studio stub's environment simulator, or for a
    `studio-openenv` version Studio's own image in a local no-network container (receipt mode `openenv_http`). A
    content-at-reset version (Studio's shared engine) is qualified with the content its record names (G6).
    Infrastructure failures retry once."""
    from anvil.rlgym.common import system_scope

    with system_scope() as c:
        v = c.execute(
            "SELECT * FROM catalog.environment_versions WHERE id=%s", (version_id,)
        ).fetchone()
    if not v:
        raise GymError("NOT_FOUND", "Version not in the registry mirror")
    if v.get("schema_version") == PROBE_SPEC:
        raise GymError("VALIDATION_FAILED", "Use Make environment ready for a V4 environment")
    from anvil.rlgym.integrations import loopback
    from anvil.rlgym.runs import openenv

    # The version is checked against the registry that released it (the stub's versions stay on the stub).
    base = f"{loopback(v['registry']) if v.get('registry') else studio_url()}/stub/env/{version_id}"
    episode = new_id("qep-")
    checks, failure_class = [], None
    mode = "stub_environment_simulator"
    if openenv.is_openenv(v):
        # Studio's own image, run locally with no network (plan decision 1b).
        mode = openenv.MODE
        with system_scope() as c:
            fill_schema(c, version_id)
        try:
            qual, refused = _qualification_content(v)
            checks, failure_class = refused or openenv.qualify(v, qualification=qual)
        except (RuntimeError, OSError, subprocess.TimeoutExpired, KeyError, TypeError) as exc:
            failure_class = "infrastructure"
            checks.append(
                {
                    "name": "runner",
                    "result": "fail",
                    "evidence": {"error": f"{type(exc).__name__}: {str(exc)[:200]}"},
                    "likely_cause": "runner lost or environment unreachable",
                }
            )
    else:
        checks, failure_class = _qualify_stub(base, episode)
    if failure_class == "infrastructure" and attempt < 2:
        time.sleep(0.5)
        return qualify(version_id, requested_by, attempt + 1)
    result = "failed" if failure_class else "qualified"
    receipt = {
        "subject": {"kind": "environment_version", "id": version_id, "sha256": v["spec_sha256"]},
        "checks": checks,
        "result": result,
        "failure_class": failure_class,
        "episode": episode,
        "mode": mode,
        "attempt": attempt,
    }
    receipt_id = "qr-" + sha(receipt)[:12]
    with system_scope() as c:
        previous = c.execute(
            """SELECT result FROM catalog.qualification_receipts WHERE subject_kind='environment_version' AND subject_id=%s
               ORDER BY issued_at DESC LIMIT 1""",
            (version_id,),
        ).fetchone()
        c.execute(
            """INSERT INTO catalog.qualification_receipts(receipt_id,subject_kind,subject_id,subject_version,result,failure_class,mode,checks,receipt_sha256)
               VALUES(%s,'environment_version',%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (
                receipt_id,
                version_id,
                str(v["version"]),
                result,
                failure_class,
                mode,
                Jsonb(checks),
                sha(receipt),
            ),
        )
        c.execute(
            "INSERT INTO infra.outbox(id,workspace_id,topic,key,payload,destination) VALUES(gen_random_uuid(),NULL,'registry.receipt',%s,%s,'registry')",
            (
                version_id,
                Jsonb(
                    {
                        "type": "registry.receipt",
                        "data": {"receipt_id": receipt_id, **receipt, "_base": v.get("registry")},
                    }
                ),
            ),
        )
        requalification_failed = result == "failed" and (
            v["state"] == "qualified" or (previous and previous["result"] == "qualified")
        )
        if result == "failed" or (previous and previous["result"] == "failed"):
            from anvil.rlgym.projects import service as projects

            for ws in all_workspaces(c):
                set_scope(c, ws["id"])
                projects.reselect_all(
                    c,
                    ws["id"],
                    trigger={
                        "event": "qualification.failed"
                        if result == "failed"
                        else "qualification.passed",
                        "version_id": version_id,
                        "receipt_id": receipt_id,
                        "urgent": requalification_failed,
                        "failure_class": failure_class,
                        "checks": checks,
                    },
                )
    return {"receipt_id": receipt_id, **receipt}


def latest_receipts(c, version_id, limit=5):
    return c.execute(
        """SELECT * FROM catalog.qualification_receipts WHERE subject_kind='environment_version' AND subject_id=%s
           ORDER BY issued_at DESC LIMIT %s""",
        (version_id, limit),
    ).fetchall()
