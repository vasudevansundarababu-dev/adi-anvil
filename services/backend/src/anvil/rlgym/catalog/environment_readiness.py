"""Admin-triggered V4 readiness using the Studio registry as image authority."""

import logging
import os
import subprocess
import threading
import time
from datetime import UTC, datetime
from uuid import UUID

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import environment_probe, registry, retirement
from anvil.rlgym.common import (
    GymError,
    all_workspaces,
    audit,
    emit,
    require,
    set_scope,
    system_scope,
)
from anvil.rlgym.integrations import dispatch_once, registry_get
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import openenv

log = logging.getLogger(__name__)
_started = False


def _admin(ctx):
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Admin only")


def _options(c, release_id, *, historical=False, mirrored_only=False):
    release_id = str(UUID(str(release_id)))
    fit = registry.mirrored_record(c, release_id, publication=False)
    publication = registry.mirrored_record(c, release_id, publication=True)
    if (
        fit is None
        or publication is None
        or fit["release_digest"] != publication["handoff"]["digest"]
    ):
        if mirrored_only:
            return [], []
        fit = registry_get(f"/v4/publications/{release_id}/fit-status")
    choices = {
        item["environment"]["id"]: item["environment"]
        for item in fit["fitted"]
        if item["covered"] and item["frozen"]
    }
    choices.update({item["id"]: item for item in fit["later_covered"]})
    requests = sorted(
        {request["tool"] for item in fit["fitted"] for request in item["tool_requests"]}
    )
    if not historical:
        retired = retirement.retired_subjects(c, retirement.ENVIRONMENT)
        choices = {identity: item for identity, item in choices.items() if identity not in retired}
    return list(choices.values()), requests


def _projects(ctx, project_id=None):
    return ctx.c.execute(
        """SELECT project_id, name, config->'v4_arrival'->'template'->>'release_id' release_id
           FROM projects.projects WHERE workspace_id=%s AND config ? 'v4_arrival'
            AND (%s::text IS NULL OR project_id=%s) ORDER BY name, project_id""",
        (ctx.ws, project_id, project_id),
    ).fetchall()


def _ready(c, choices):
    return c.execute(
        """SELECT e.id, r.issued_at FROM catalog.environment_versions e
           JOIN LATERAL (SELECT issued_at,result FROM catalog.qualification_receipts
             WHERE subject_kind='environment_version' AND subject_id=e.id ORDER BY issued_at DESC LIMIT 1) r
            ON r.result='qualified'
           WHERE e.id=ANY(%s) AND e.registry=%s AND e.state='qualified'""",
        ([item["id"] for item in choices], registry.registry_id()),
    ).fetchall()


def _makeable(choices, ready):
    """D-102: the fitted versions the RL Admin may make ready. With none ready, any fitted choice. With one ready, only a
    newer version of the newest ready environment: the old one stays ready and whatever is pinned to it is unchanged,
    while new datasets, eval readiness and suites take the newest ready version (`dataset_environment`). An older or
    the same version, or another environment, is refused."""
    if not ready:
        return [item["id"] for item in choices]
    ready_ids = {row["id"] for row in ready}
    newest = max(
        (item for item in choices if item["id"] in ready_ids),
        key=lambda item: item.get("version") or 0,
        default=None,
    )
    if newest is None:
        return []
    return [
        item["id"]
        for item in choices
        if item.get("key") == newest.get("key")
        and (item.get("version") or 0) > (newest.get("version") or 0)
    ]


def dataset_environment(ctx, release, *, allow_registered=False, mirrored_only=False):
    """The qualified fitted version used by Data Studio and the suite."""
    return fitted_environment(ctx.c, release, allow_registered=allow_registered, mirrored_only=mirrored_only)


def fitted_environment(c, release, *, allow_registered=False, mirrored_only=False):
    choices, missing = _options(c, release, mirrored_only=True) if mirrored_only else _options(c, release)
    ready = _ready(c, choices)
    ids = [row["id"] for row in ready]
    if not ids and allow_registered:
        row = c.execute(
            """SELECT * FROM catalog.environment_versions
               WHERE id=ANY(%s) AND registry=%s AND schema_version=%s AND state='registered'
                 AND channel IS DISTINCT FROM 'test' ORDER BY version DESC,id LIMIT 1""",
            ([item["id"] for item in choices], registry.registry_id(), registry.PROBE_SPEC),
        ).fetchone()
        return row, missing
    return c.execute(
        """SELECT * FROM catalog.environment_versions
           WHERE id=ANY(%s) ORDER BY version DESC,id LIMIT 1""",
        (ids,),
    ).fetchone(), missing


def authoring_status(ctx, authoring_id, release_id):
    """Read only a fitted environment and the matching project's public eval work list."""
    from anvil.rlgym.projects.arrivals import gym_project_id
    from anvil.rlgym.zen_grading import readiness
    from anvil.rlgym.zen_grading import service as zen

    choices, _ = _options(ctx.c, release_id, historical=True)
    ready_ids = {row["id"] for row in _ready(ctx.c, choices)}
    project = gym_project_id(authoring_id)
    job = ctx.c.execute(
        """SELECT recent.receipt, EXISTS (
               SELECT 1 FROM catalog.zen_plans z WHERE z.workspace_id=p.workspace_id AND z.project_id=p.project_id
           ) AS library_graded
           FROM projects.projects p
           LEFT JOIN LATERAL (
               SELECT r.receipt FROM catalog.eval_readiness_jobs j
               JOIN catalog.eval_readiness_receipts r ON r.job_id=j.id AND r.workspace_id=j.workspace_id
               WHERE j.workspace_id=p.workspace_id AND j.project_id=p.project_id
                 AND j.export_id=p.config->'v4_arrival'->>'export_sha256'
               ORDER BY j.created_at DESC, j.id DESC LIMIT 1
           ) recent ON TRUE
           WHERE p.workspace_id=%s AND p.project_id=%s AND p.config->'v4_arrival'->'template'->>'release_id'=%s
           """,
        (ctx.ws, project, str(release_id)),
    ).fetchone()
    if job and job.get("library_graded"):
        state = zen._state(ctx.c, ctx.ws, project)
        work = readiness.rule_blockers(ctx.c, ctx.ws, project, state)
        work = [{**item, "status": "Blocked"} for item in work]
    else:
        work = (job.get("receipt") or {}).get("work") if job else None
    return {
        "environments": [{"id": item["id"], "ready": item["id"] in ready_ids} for item in choices],
        "eval_work": [
            {key: item.get(key) for key in ("name", "step", "reference", "status", "gap")}
            for item in work
        ] if work is not None else None,
    }


def list_projects(ctx):
    _admin(ctx)
    entries = []
    fits = {}
    for project in _projects(ctx):
        release = project["release_id"]
        problem = None
        try:
            if release not in fits:
                retirement.require_release(ctx.c, release)
                fits[release] = _options(ctx.c, release)
            choices, requests = fits[release]
        except GymError as exc:
            choices, requests = [], []
            problem = exc.message
        registered = ctx.c.execute(
            """SELECT id FROM catalog.environment_versions WHERE id=ANY(%s) AND registry=%s
               AND schema_version=%s AND state IN ('registered','qualified') AND channel IS DISTINCT FROM 'test'""",
            ([item["id"] for item in choices], registry.registry_id(), registry.PROBE_SPEC),
        ).fetchall()
        mirrored = {row["id"] for row in registered}
        choices = [{**item, "registry_received": item["id"] in mirrored} for item in choices]
        ready = _ready(ctx.c, choices)
        job = ctx.c.execute(
            """SELECT id, version_id, actor_name, state, progress, created_at, updated_at
               FROM catalog.environment_readiness_jobs
               WHERE workspace_id=%s AND project_id=%s AND release_id=%s AND registry=%s
               ORDER BY created_at DESC LIMIT 1""",
            (ctx.ws, project["project_id"], release, registry.registry_id()),
        ).fetchone()
        entries.append(
            {
                **project,
                "choices": choices,
                "ready": ready,
                "makeable": _makeable(choices, ready),
                "job": job,
                "problem": problem,
                "blocked": None
                if choices or problem
                else (
                    f"Tool requested: {', '.join(requests)}"
                    if requests
                    else "No fully covered environment fit"
                ),
            }
        )
    return {"registry": "Local store · GCS off", "items": entries}


def enqueue(ctx, project_id, version_id):
    _admin(ctx)
    project = next(iter(_projects(ctx, project_id)), None)
    require(project, "NOT_FOUND", "No arrived project")
    retirement.require_release(ctx.c, project["release_id"])
    retirement.require_environment(ctx.c, version_id)
    choices, requests = _options(ctx.c, project["release_id"])
    require(
        version_id in {item["id"] for item in choices},
        "VALIDATION_FAILED",
        f"Tool requested: {', '.join(requests)}"
        if requests
        else "Choose a fully covered fitted environment",
    )
    ready = _ready(ctx.c, choices)
    require(
        version_id in _makeable(choices, ready),
        "CONFLICT",
        "Only a newer version of the ready environment can be made ready",
    )
    job = ctx.c.execute(
        """INSERT INTO catalog.environment_readiness_jobs
            (workspace_id,project_id,version_id,registry,release_id,actor_id,actor_name)
           VALUES (%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (registry,version_id) WHERE state IN ('queued','running') DO NOTHING
           RETURNING id""",
        (
            ctx.ws,
            project_id,
            version_id,
            registry.registry_id(),
            project["release_id"],
            ctx.actor.id,
            ctx.actor.name,
        ),
    ).fetchone()
    require(job, "CONFLICT", "This environment already has a readiness job")
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "environment.make_ready",
        version_id,
        details={"job_id": str(job["id"])},
    )
    return job


def _update(job, progress, state="running"):
    with system_scope(job["workspace_id"]) as c:
        c.execute(
            """UPDATE catalog.environment_readiness_jobs
               SET state=%s, progress=%s, updated_at=now() WHERE id=%s""",
            (state, Jsonb(progress), job["id"]),
        )
        if state == "succeeded":
            emit(c, job["workspace_id"], "environment.v4_qualified", job["version_id"],
                 {"project_id": job["project_id"]})


def _receipt(job, progress, spec_hash, probe_hash, checks, failure, diagnosis=None):
    result = "failed" if failure else "qualified"
    version_id = job["version_id"]
    receipt = {
        "subject": {"kind": "environment_version", "id": version_id, "sha256": spec_hash},
        "checks": checks,
        "result": result,
        "failure_class": failure,
        "mode": openenv.MODE,
        "probe_sha256": probe_hash,
        "requested_by": job["actor_id"],
        **({"failure_reason": diagnosis} if diagnosis else {}),
    }
    digest = jcs_sha256(receipt)
    receipt_id = "qr-" + digest[:12]
    with system_scope(job["workspace_id"]) as c:
        c.execute(
            """INSERT INTO catalog.qualification_receipts
                 (receipt_id,subject_kind,subject_id,subject_version,result,failure_class,mode,checks,
                  receipt_sha256,probe_sha256,requested_by)
               VALUES (%s,'environment_version',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                receipt_id,
                version_id,
                str(progress["version"]),
                result,
                failure,
                openenv.MODE,
                Jsonb(checks),
                digest,
                probe_hash,
                job["actor_id"],
            ),
        )
        delivery = c.execute(
            """INSERT INTO infra.outbox(id,workspace_id,topic,key,payload,destination)
               VALUES(gen_random_uuid(),NULL,'registry.receipt',%s,%s,'registry') RETURNING id""",
            (
                version_id,
                Jsonb(
                    {
                        "type": "registry.receipt",
                        "data": {**receipt, "receipt_id": receipt_id, "_base": job["registry"]},
                    }
                ),
            ),
        ).fetchone()
        progress["receipt_id"] = receipt_id
        progress["delivery_id"] = str(delivery["id"])
        reason = next(
            (
                (check.get("evidence") or {}).get("reason")
                or f"{check['name'].replace('_', ' ')} failed"
                for check in checks
                if check["result"] == "fail"
            ),
            None,
        )
        if failure:
            progress["error"] = reason or diagnosis or "The environment could not be qualified"
        c.execute(
            """UPDATE catalog.environment_readiness_jobs SET state=%s, progress=%s, updated_at=now() WHERE id=%s""",
            ("failed" if failure else "running", Jsonb(progress), job["id"]),
        )


def _advance(job):
    version_id = job["version_id"]
    done = dict(job["progress"])
    try:
        require(
            job["registry"] == registry.registry_id(),
            "CONFLICT",
            "The configured registry changed during this job",
        )
        if done.get("receipt_id"):
            with system_scope() as c:
                row = c.execute(
                    "SELECT state FROM catalog.environment_versions WHERE id=%s AND registry=%s",
                    (version_id, job["registry"]),
                ).fetchone()
                delivery = c.execute(
                    "SELECT refused, attempts, last_error FROM infra.outbox WHERE id=%s",
                    (done["delivery_id"],),
                ).fetchone()
            if row and row["state"] == "qualified":
                _update(
                    job,
                    {**done, "stage": "Registered", "registered_at": datetime.now(UTC).isoformat()},
                    "succeeded",
                )
            elif row and row["state"] != "registered":
                _update(
                    job, {**done, "error": f"Studio registry state is {row['state']}"}, "failed"
                )
            elif delivery and (delivery["refused"] or delivery["attempts"] >= 20):
                _update(
                    job,
                    {
                        **done,
                        "error": delivery["last_error"]
                        or "Studio did not accept the qualification receipt",
                    },
                    "failed",
                )
            return
        with system_scope() as c:
            choices, requests = _options(c, job["release_id"])
            published = registry.registration_entry(c, version_id)
        require(
            version_id in {item["id"] for item in choices},
            "VALIDATION_FAILED",
            f"Tool requested: {', '.join(requests)}"
            if requests
            else "The environment no longer has a fully covered fit",
        )
        if published is None:
            response = registry_get(
                f"/v4/environment-versions/{UUID(version_id)}/compile-request", base=job["registry"]
            )
            compile = response["compile"]
            done = {"compile": compile, "stage": compile["stage"], "checks": []}
            if compile["state"] == "failed":
                _update(job, {**done, "error": compile["error"]}, "failed")
                return
            if compile["state"] != "succeeded":
                _update(job, done)
                return
            published = response.get("published")
            registry.resync()
        with system_scope() as c:
            version = c.execute(
                "SELECT * FROM catalog.environment_versions WHERE id=%s AND registry=%s",
                (version_id, job["registry"]),
            ).fetchone()
        require(
            version
            and version["state"] in ("registered", "qualified")
            and version["schema_version"] == registry.PROBE_SPEC
            and version.get("channel") != "test",
            "VALIDATION_FAILED",
            "Studio's V4 image is unavailable in the registry mirror",
        )
        require(
            published and published["version"]["id"] == version_id,
            "HASH_MISMATCH",
            "Studio's compiled version differs from the requested version",
        )
        probe = environment_probe.make(published["spec"], version)
        done.update(
            stage="Qualifying",
            version=version["version"],
            checks=[],
            qualification_started_at=datetime.now(UTC).isoformat(),
        )
        _update(job, done)

        def report(checks):
            done["checks"] = checks
            _update(job, done)

        diagnosis = None
        for _ in range(2):
            try:
                checks, failure = openenv.qualify(version, probe=probe, progress=report)
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                checks, failure = done["checks"], "infrastructure"
                diagnosis = "The qualification runner lost the environment or timed out"
            else:
                diagnosis = None
            if failure != "infrastructure":
                break
        if checks and checks[0]["name"] == "identity":
            diagnosis = checks[0]["evidence"].get("error")
            checks = []
        done.update(checks=checks, stage="Registering" if not failure else "Qualifying")
        _receipt(job, done, version["spec_sha256"], probe["sha256"], checks, failure, diagnosis)
    except GymError as exc:
        _update(job, {**done, "error": exc.message}, "failed")
    except (OSError, RuntimeError, KeyError, ValueError, TypeError) as exc:
        _update(
            job,
            {**done, "error": f"{done.get('stage', 'Studio read')} failed ({type(exc).__name__})"},
            "failed",
        )


def tick():
    with system_scope() as c:
        for workspace in all_workspaces(c):
            set_scope(c, workspace["id"])
            jobs = c.execute(
                """SELECT j.* FROM catalog.environment_readiness_jobs j
                   JOIN projects.projects p USING (workspace_id, project_id)
                   WHERE j.workspace_id=%s AND j.state IN ('queued','running') AND p.state<>'archived'
                   ORDER BY j.updated_at LIMIT 5""",
                (workspace["id"],),
            ).fetchall()
            for job in jobs:
                locked = c.execute(
                    "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS locked",
                    (f"environment-readiness:{job['id']}",),
                ).fetchone()["locked"]
                if locked:
                    refreshed = c.execute(
                        """SELECT j.* FROM catalog.environment_readiness_jobs j
                           JOIN projects.projects p USING (workspace_id, project_id)
                           WHERE j.id=%s AND p.state<>'archived' FOR SHARE OF p""",
                        (job["id"],),
                    ).fetchone()
                    if refreshed and refreshed["state"] in ("queued", "running"):
                        _advance(refreshed)
                    return


def start():
    global _started
    scoped_dispatch = os.environ.get("RLGYM_DISPATCHER") == "off"
    c4 = os.environ.get("RLGYM_C4_OIDC_ENABLED") == "true"
    if _started or os.environ.get("RLGYM_V2", "0") != "1" or (scoped_dispatch and not c4):
        return
    _started = True

    def poll():
        from anvil.rlgym.admin import todo
        from anvil.rlgym.catalog import dataset_requests

        while True:
            try:
                with system_scope() as c:
                    lock = c.execute(
                        "SELECT pg_try_advisory_xact_lock(hashtextextended('v4-tasks-backfill',0)) AS ok",
                    ).fetchone()
                    if lock["ok"]:
                        for workspace in all_workspaces(c):
                            set_scope(c, workspace["id"])
                            todo.backfill_arrived(c, workspace["id"])
                tick()
                if scoped_dispatch:
                    dispatch_once(topic="registry.receipt")
            except Exception as exc:
                log.warning("Environment readiness worker failed: %s", type(exc).__name__)
            try:
                dataset_requests.tick()
            except Exception as exc:
                log.warning("Data Studio worker failed: %s", type(exc).__name__)
            try:
                from anvil.rlgym.suite_runs import service as suite_runs

                suite_runs.tick()
            except Exception as exc:
                log.warning("Suite run worker failed: %s", type(exc).__name__)
            time.sleep(2)

    threading.Thread(target=poll, name="rlgym-environment-readiness", daemon=True).start()
