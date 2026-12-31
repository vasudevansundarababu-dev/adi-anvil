"""Receive and reconcile immutable V4 exports for the Projects page."""

import hashlib
import json
import logging
import os
import threading
import time
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from pydantic import ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.common import (
    Actor,
    Ctx,
    GymError,
    all_workspaces,
    audit,
    require,
    system_scope,
)
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.projects import export_v3, export_v4
from anvil.rlgym.v3.archive import require_writable_project

log = logging.getLogger(__name__)
POLL_SECONDS = 180


def require_authoring_link():
    require(
        os.environ.get("RLGYM_FORGE_URL")
        and (os.environ.get("RLGYM_AUTHORING_ANVIL_KEY") or os.environ.get("RLGYM_ANVIL_KEY")),
        "KEY_MISSING",
        "The Authoring link needs RLGYM_FORGE_URL and RLGYM_AUTHORING_ANVIL_KEY (or RLGYM_ANVIL_KEY).",
    )


def require_push_link(workspace):
    require(
        os.environ.get("RLGYM_FORGE_CLIENT_KEY"),
        "KEY_MISSING",
        "The export intake needs RLGYM_FORGE_CLIENT_KEY.",
    )
    allowed = os.environ.get("RLGYM_WORKSPACE")
    require(
        not allowed or workspace == allowed,
        "TENANT_SCOPE_VIOLATION",
        "The Authoring link is assigned to a different RL Gym workspace.",
    )


def link_error(workspace):
    try:
        require_push_link(workspace)
        require_authoring_link()
        require_studio_link()
    except GymError as exc:
        return exc.message
    return None


def require_studio_link():
    require(
        os.environ.get("RLGYM_STUDIO_URL") and os.environ.get("RLGYM_ANVIL_KEY"),
        "KEY_MISSING",
        "The Studio publication link needs RLGYM_STUDIO_URL and RLGYM_ANVIL_KEY, and Studio needs UTILITY_RLGYM_INBOUND_KEY_REF.",
    )


def verify_bytes(raw, digest, header):
    require(
        header == digest and hashlib.sha256(raw).hexdigest() == digest,
        "HASH_MISMATCH",
        "The Authoring export did not match its SHA-256.",
    )
    try:
        document = json.loads(raw.decode("utf-8"))
        canonical = jcs(document).encode("utf-8") == raw
    except (ValueError, TypeError, RecursionError, OverflowError):
        canonical = False
    require(canonical, "HASH_MISMATCH", "The Authoring export was not canonical JSON.")
    require(
        isinstance(document, dict) and document.get("schema_version") == export_v4.SCHEMA,
        "VALIDATION_FAILED",
        "The export is not an Authoring V4 project export.",
    )
    return document


def gym_project_id(project):
    return f"prj_{project.hex}"


def lock(ctx, project):
    # Use the same lock as the existing manual import, even before the first project row.
    ctx.c.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
        (f"v3-export:{ctx.ws}:{gym_project_id(project)}",),
    )


def queue(ctx, project, digest, raw=None, name=None):
    lock(ctx, project)
    pid = gym_project_id(project)
    require_writable_project(ctx.c, ctx.ws, pid)
    deleted = ctx.c.execute(
        """SELECT 1 FROM admin.audit_events
           WHERE workspace_id=%s AND subject=%s AND action='project.deleted'""",
        (ctx.ws, pid),
    ).fetchone()
    require(not deleted, "ARCHIVED_SCHEMA", "This project was permanently deleted")
    prior = export_v3.receipt(ctx.c, ctx.ws, pid, digest)
    row = ctx.c.execute(
        """INSERT INTO projects.v4_export_arrivals(workspace_id,authoring_project_id,export_sha256,export_bytes,project_name)
           VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING export_sha256""",
        (ctx.ws, project, digest, None if prior else raw, name),
    ).fetchone()
    if row:
        audit(
            ctx.c,
            ctx.ws,
            ctx.actor,
            "project.v4_export_arriving",
            gym_project_id(project),
            details={"export_sha256": digest},
        )
    if prior:
        # Older imports may have queued a reference before receipt pushes were enabled.
        if (
            row
            and not ctx.c.execute(
                "SELECT 1 FROM infra.outbox WHERE workspace_id=%s AND topic=%s AND key=%s",
                (ctx.ws, "forge.v4_export_receipt", prior["receipt"]["receipt_id"]),
            ).fetchone()
        ):
            export_v3.queue_v4_receipt(ctx, prior["receipt"])
        return {"state": "received", **prior}
    if raw is not None and not row:
        ctx.c.execute(
            """UPDATE projects.v4_export_arrivals SET export_bytes=%s, project_name=%s, retry_after=now()
               WHERE workspace_id=%s AND authoring_project_id=%s AND export_sha256=%s
                 AND export_bytes IS NULL AND refusal IS NULL""",
            (raw, name, ctx.ws, project, digest),
        )
    saved = ctx.c.execute(
        """SELECT refusal FROM projects.v4_export_arrivals
           WHERE workspace_id=%s AND authoring_project_id=%s AND export_sha256=%s""",
        (ctx.ws, project, digest),
    ).fetchone()
    return saved["refusal"] or {"state": "receiving"}


def receive(ctx, project, digest, header, key, raw):
    require(key, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key must be the export SHA-256.")
    require(key == digest, "IDEMPOTENCY_CONFLICT", "Idempotency-Key must be the export SHA-256.")
    document = verify_bytes(raw, digest, header)
    require(
        document.get("project_id") == str(project)
        and document.get("workspace") == ctx.workspace["slug"],
        "HASH_MISMATCH",
        "The V4 export belongs to a different project or workspace",
    )
    name = document.get("project_name")
    return queue(ctx, project, digest, raw, name if isinstance(name, str) else None)


def list_arriving(ctx):
    rows = _arriving(ctx)
    gone = replaced_arrivals(ctx.c, ctx.ws)
    for row in rows:
        if row["state"] != "received" and (row["authoring_project_id"], row["export_sha256"]) in gone:
            row["state"], row["message"] = "replaced", None
    return rows


def failed_arrivals(ctx, q=None):
    rows = _arriving(ctx, failed_only=True)
    if not rows:
        return []
    replaced = replaced_arrivals(ctx.c, ctx.ws)
    needle = (q or "").casefold()
    return [
        row for row in rows
        if (row["authoring_project_id"], row["export_sha256"]) not in replaced
        and (needle in row["label"].casefold() or needle in str(row["authoring_project_id"]))
    ]


def _arriving(ctx, *, failed_only=False):
    return ctx.c.execute(
        """SELECT a.authoring_project_id, a.export_sha256, p.project_id,
                  COALESCE(a.project_name, p.name, a.authoring_project_id::text) AS label,
                  CASE WHEN e.receipt IS NOT NULL THEN 'received'
                       WHEN a.refusal IS NOT NULL THEN 'refused' ELSE 'receiving' END AS state,
                  CASE WHEN e.receipt IS NULL THEN a.refusal->>'message' END AS message
           FROM projects.v4_export_arrivals a
           LEFT JOIN projects.projects p ON p.workspace_id=a.workspace_id
             AND p.project_id='prj_' || replace(a.authoring_project_id::text,'-','')
           LEFT JOIN projects.project_exports e ON e.workspace_id=p.workspace_id
             AND e.project_id=p.project_id AND e.export_id=a.export_sha256
           WHERE a.workspace_id=%s AND (NOT %s OR (a.refusal IS NOT NULL AND e.receipt IS NULL))
           ORDER BY (e.receipt IS NULL) DESC, a.updated_at DESC, a.export_sha256 LIMIT %s""",
        (ctx.ws, failed_only, None if failed_only else 100),
    ).fetchall()


def refused_receipt(ctx, pid, digest):
    row = ctx.c.execute(
        """SELECT refusal FROM projects.v4_export_arrivals
           WHERE workspace_id=%s AND export_sha256=%s AND refusal IS NOT NULL
             AND 'prj_' || replace(authoring_project_id::text,'-','')=%s""",
        (ctx.ws, digest, pid),
    ).fetchone()
    if row:
        doc = row["refusal"]
        return {"receipt": doc, "receipt_sha256": jcs_sha256(doc)}
    return None


def _order(document, discovered_at):
    """Which of two exports of a project is newer: by what the export itself says (its Setup revision, then when it
    was made), and only where an export doesn't say, by when the RL Gym found it."""
    if isinstance(document, dict):
        setup = document.get("setup") or {}
        brief = document.get("setup_brief")
        if isinstance(setup, dict) and not setup.get("confirmed") and isinstance(brief, dict):
            setup = brief
        revision = setup.get("revision") if isinstance(setup, dict) else None
        made = document.get("exported_at")
        if isinstance(revision, int):
            return (0, revision, str(made or ""), discovered_at)
    return (1, 0, "", discovered_at)


def replaced_arrivals(c, ws):
    """{(authoring project id, export sha256)} of arrivals not received whose project has received a newer export
    (owner, 20 Dec 2026): shown as "Replaced by a newer export", never retried and never taken."""
    import json

    rows = c.execute(
        """SELECT a.authoring_project_id, a.export_sha256, a.discovered_at, a.export_bytes, s.document,
                  (r.export_id IS NOT NULL) AS received
           FROM projects.v4_export_arrivals a
           LEFT JOIN projects.project_exports r ON r.workspace_id=a.workspace_id
             AND r.project_id='prj_' || replace(a.authoring_project_id::text,'-','') AND r.export_id=a.export_sha256
           LEFT JOIN projects.v4_export_snapshots s ON s.workspace_id=a.workspace_id
             AND s.project_id='prj_' || replace(a.authoring_project_id::text,'-','') AND s.export_id=a.export_sha256
           WHERE a.workspace_id=%s""",
        (ws,),
    ).fetchall()
    by_project = {}
    for row in rows:
        document = row["document"]
        if document is None and row["export_bytes"] is not None:
            try:
                document = json.loads(bytes(row["export_bytes"]))
            except ValueError:
                document = None
        both = document is not None
        by_project.setdefault(row["authoring_project_id"], []).append(
            (row["export_sha256"], row["received"], _order(document, row["discovered_at"]), both))
    out = set()
    for project, items in by_project.items():
        for digest, received, order, has in items:
            if received:
                continue
            for other, other_received, other_order, other_has in items:
                if other == digest or not other_received:
                    continue
                newer = other_order[1:] > order[1:] if has and other_has else other_order[3] > order[3]
                if newer:
                    out.add((project, digest))
    return out


def replaced(c, ws, project, digest):
    return (UUID(str(project)), digest) in replaced_arrivals(c, ws)


def retry(ctx, project, digest):
    pid = gym_project_id(project)
    lock(ctx, project)
    require_writable_project(ctx.c, ctx.ws, pid)
    require(
        not export_v3.receipt(ctx.c, ctx.ws, pid, digest),
        "CONFLICT",
        "This export was already received.",
    )
    require(not replaced(ctx.c, ctx.ws, project, digest), "CONFLICT",
            "A newer export of this project was received; this one is replaced and is not retried.")
    changed = ctx.c.execute(
        """UPDATE projects.v4_export_arrivals SET refusal=NULL, retry_after=now(), updated_at=now()
           WHERE workspace_id=%s AND authoring_project_id=%s AND export_sha256=%s AND refusal IS NOT NULL
           RETURNING export_sha256""",
        (ctx.ws, project, digest),
    ).fetchone()
    require(changed, "CONFLICT", "Only a refused export can be retried.")
    audit(
        ctx.c, ctx.ws, ctx.actor, "project.v4_export_retry", pid, details={"export_sha256": digest}
    )
    return {"state": "receiving"}


def admit(ctx, project, digest):
    lock(ctx, project)
    pid = gym_project_id(project)
    if export_v3.receipt(ctx.c, ctx.ws, pid, digest):
        return
    params = (ctx.ws, project, digest)
    row = ctx.c.execute(
        """SELECT export_bytes FROM projects.v4_export_arrivals
           WHERE workspace_id=%s AND authoring_project_id=%s AND export_sha256=%s
             AND refusal IS NULL AND retry_after <= now()""",
        params,
    ).fetchone()
    if row is None:
        return
    try:
        # The inner transaction is a savepoint. A refusal cannot leave a partial project or receipt.
        with ctx.c.transaction():
            require_writable_project(ctx.c, ctx.ws, pid)
            require_authoring_link()
            require_studio_link()
            raw = row["export_bytes"]
            document = (
                verify_bytes(raw, digest, digest)
                if raw is not None
                else integrations.authoring_project_export(project, digest)
            )
            require(
                isinstance(document, dict) and document.get("schema_version") == export_v4.SCHEMA,
                "VALIDATION_FAILED",
                "The export is not an Authoring V4 project export.",
            )
            command = export_v3.PullRequest(authoring_project_id=project, export_sha256=digest)
            export_v4.pull(ctx, pid, command, document, delivery=True)
            from anvil.rlgym.zen_grading import service as zen

            zen.on_arrival(ctx.c, ctx.workspace, pid, document, digest)
    except GymError as exc:
        if exc.status >= 500:
            ctx.c.execute(
                """UPDATE projects.v4_export_arrivals SET retry_after=now() + interval '30 seconds'
                   WHERE workspace_id=%s AND authoring_project_id=%s AND export_sha256=%s""",
                params,
            )
            return
        refusal = {
            "state": "refused",
            "code": exc.code,
            "message": exc.message,
            "receipt_id": str(uuid4()),
            "export_sha256": digest,
        }
        ctx.c.execute(
            """UPDATE projects.v4_export_arrivals SET refusal=%s, updated_at=now()
               WHERE workspace_id=%s AND authoring_project_id=%s AND export_sha256=%s""",
            (Jsonb(refusal), *params),
        )
        export_v3.queue_v4_receipt(ctx, refusal)
        audit(ctx.c, ctx.ws, ctx.actor, "project.v4_export_refused", pid, details=refusal)
    else:
        ctx.c.execute(
            """UPDATE projects.v4_export_arrivals SET export_bytes=NULL, updated_at=now()
               WHERE workspace_id=%s AND authoring_project_id=%s AND export_sha256=%s""",
            params,
        )
PEER = Actor("adi-forge", "service", "ADI Forge")


def discover(workspace):
    require_authoring_link()
    cursor = None
    while True:
        page = integrations.authoring_v4_exports(workspace["slug"], cursor)
        try:
            exports = [
                export_v3.PullRequest(
                    authoring_project_id=item["project_id"], export_sha256=item["export_sha256"]
                )
                for item in page["items"]
            ]
            next_cursor = page["next"]
            if next_cursor:
                UUID(next_cursor)
        except (KeyError, TypeError, ValueError, ValidationError):
            raise GymError(
                "FORGE_UNAVAILABLE", "Authoring returned an invalid V4 export list."
            ) from None
        with system_scope(workspace["id"]) as c:
            ctx = Ctx(c, workspace, PEER)
            for command in exports:
                try:
                    queue(ctx, command.authoring_project_id, command.export_sha256)
                except GymError as exc:
                    if exc.code != "ARCHIVED_SCHEMA":
                        raise
        if not next_cursor:
            return
        require(
            next_cursor != cursor, "FORGE_UNAVAILABLE", "Authoring repeated the V4 export cursor."
        )
        cursor = next_cursor


def process(workspace):
    with system_scope(workspace["id"]) as c:
        work = c.execute(
            """SELECT authoring_project_id, export_sha256 FROM projects.v4_export_arrivals a
               WHERE workspace_id=%s AND refusal IS NULL AND retry_after <= now()
                 AND NOT EXISTS (SELECT 1 FROM projects.projects p WHERE p.workspace_id=a.workspace_id
                    AND p.project_id='prj_' || replace(a.authoring_project_id::text,'-','')
                    AND p.state='archived')
                 AND NOT EXISTS (SELECT 1 FROM projects.project_exports e WHERE e.workspace_id=a.workspace_id
                    AND e.project_id='prj_' || replace(a.authoring_project_id::text,'-','')
                    AND e.export_id=a.export_sha256)
               ORDER BY discovered_at, export_sha256 LIMIT 50""",
            (workspace["id"],),
        ).fetchall()
        gone = replaced_arrivals(c, workspace["id"])
    for item in work:
        if (item["authoring_project_id"], item["export_sha256"]) in gone:
            continue  # replaced by a newer export: never taken
        with system_scope(workspace["id"]) as c:
            admit(Ctx(c, workspace, PEER), item["authoring_project_id"], item["export_sha256"])


_started = False


def start():
    global _started
    if _started or os.environ.get("RLGYM_V2", "0") != "1":
        return
    _started = True

    def loop():
        next_poll = 0.0
        while True:
            poll = time.monotonic() >= next_poll
            if poll:
                next_poll = time.monotonic() + POLL_SECONDS
            try:
                with system_scope() as c:
                    workspaces = all_workspaces(c)
                for workspace in workspaces:
                    if os.environ.get("RLGYM_WORKSPACE", workspace["slug"]) != workspace["slug"]:
                        continue
                    if poll:
                        try:
                            require_push_link(workspace["slug"])
                            discover(workspace)
                        except GymError as exc:
                            log.warning("V4 export discovery: %s", exc.message)
                    process(workspace)
                integrations.dispatch_once(topic="forge.v4_export_receipt")
            except Exception as exc:
                log.warning("V4 export delivery pass failed: %s", type(exc).__name__)
            time.sleep(1.5)

    threading.Thread(target=loop, name="v4-export-arrivals", daemon=True).start()
