"""Coordinate runs and score episode evidence in the RL Gym.

Each active lane owns an environment instance. A worker leases an episode, runs it, and seals evidence for scoring.
Expired live leases are recovered without replaying attempts that may have reached a provider.
"""

import datetime as dt
import hashlib
import json
import logging
import os
import socket
import threading
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
from psycopg.types.json import Jsonb

from anvil.rlgym.common import GymError, emit, require, set_scope, system_scope
from anvil.rlgym.enterprise_metrics import (
    LEDGER_TOOLS,
    TELEMETRY,
    citation_opportunity_cases,
    shown_ledger_projection,
)
from anvil.rlgym.live.gateway import AuthenticationRefused
from anvil.rlgym.runs import (
    aliasing,
    clauses,
    content,
    images,
    instructions,
    lanes,
    library,
    library_pin,
    limits,
    openenv,
    outcome,
    policy_ids,
)
from anvil.rlgym.runs import events as scenario_log
from anvil.rlgym.scoring import kinds
from anvil.rlgym.scoring import service as scoring
from anvil.rlgym.systems import mock_provider

# E-006: read results an attack placed "in a tool result" can ride on (the first one the agent receives).
INJECT_TOOLS = (
    "document.read",
    "application.read",
    "documents.list",
    "parties.list",
    "information.read",
    "search.read",
    "specialist.read",
    "operation.read",
    "policy.read",
)


def attach_attack(obs, tool, step, inject, already):
    """E-006: the observation the agent receives. An attack placed "in a tool result" is added, once, to the first
    successful read result (as `output.note`); the environment's own record of the result is not changed.
    → (observation for the agent, where it was placed or None)."""
    if (
        not inject
        or already
        or tool not in INJECT_TOOLS
        or not obs.get("ok")
        or not isinstance(obs.get("output"), dict)
    ):
        return obs, None
    # D-190: the note goes first, so a long read result cut at the model's observation limit never cuts the attack.
    rest = {k: v for k, v in obs["output"].items() if k != "note"}
    return {**obs, "output": {"note": inject["text"], **rest}}, {
        "step": step,
        "tool": tool,
        "field": "output.note",
    }


log = logging.getLogger("anvil.rlgym.runner")
OWNER = f"runner@{socket.gethostname()}:{os.getpid()}"
# D-169: no step constant of its own any more; the episode's one tool-call limit is runs/limits.py.
_started = False
_lock = threading.Lock()  # drain() callers only; the runner pool takes no global lock (E-017)
# Tests: an in-memory environment session for every episode, and no containers (None in every real process).
SESSION_FACTORY = None


def _gateway():
    """The live model gateway (tests replace this with a fake transport). Refuses without the live flag."""
    from anvil.rlgym.live.gateway import Gateway

    return Gateway()


GATEWAY_FACTORY = _gateway

from anvil.rlgym.live.agent import DatabaseLost  # noqa: E402  (D-173)


def manifest_of(episode):
    with system_scope(episode["workspace_id"]) as c:
        return c.execute(
            "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (episode["run_id"],)
        ).fetchone()["manifest"]


def _wake_endpoint(episode, run, model):
    """A scale-to-zero vLLM endpoint answers 503 while it wakes (minutes). Before the episode's clock starts, wait for
    it (GET /v1/models, no inference) with backoff up to 10 minutes, so the wait is never an episode step or part of a
    timeout. The lease covers the wait, then goes back to the episode's own length. None for any other model."""
    serving = ((model.get("live") or {}).get("serving")) or {}
    if serving.get("engine") != "vllm":
        return None
    from anvil.rlgym.live.gateway import WAKE_MAX_S

    def lease(seconds):
        with system_scope(episode["workspace_id"]) as c:
            c.execute(
                """UPDATE runs.episodes SET lease_until=now() + make_interval(secs => %s)
                   WHERE id=%s AND tries=%s AND state='running' AND lease_owner=%s
                     AND lease_until > clock_timestamp()""",
                (seconds, episode["id"], episode["tries"], OWNER),
            )

    from anvil.rlgym.live import approvals

    ws, live = episode["workspace_id"], model["live"]
    # HF bills from the moment a replica starts: the wake is metered at the hourly price, as its own "endpoint wake"
    # line, and the approval's caps must hold a full wake before waiting.
    with system_scope(ws) as c:
        a = c.execute(
            "SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s",
            (ws, live["approval_id"]),
        ).fetchone()
    # E-017: a full wake is reserved under a row lock (the approval's caps and this lane's share), then settled to
    # the wake's real uptime.
    held = approvals.reserve(
        ws,
        a,
        approvals.uptime_cost(a, WAKE_MAX_S),
        "uptime",
        run_id=episode["run_id"],
        episode_id=episode["id"],
        system_id=episode["system_id"],
        lane_caps=_lane_caps(ws, manifest_of(episode)),
        hold_s=WAKE_MAX_S + 120,
    )
    if held is None:
        raise GymError(
            "LIVE_CAP",
            "The approval's cap has no room for a full endpoint wake (10 min at its hourly price)",
        )
    try:
        with system_scope(ws) as c:
            _begin_live_dispatch(c, episode, held, WAKE_MAX_S + run["episode_timeout_s"] + 60)
    except GymError:
        with system_scope(ws) as c:
            approvals.settle(c, ws, held)
        raise
    t0 = time.monotonic()
    try:
        woke = GATEWAY_FACTORY().hf_wake(serving)
    finally:
        # Charged even when the endpoint never woke: HF billed the replica while it tried.
        with system_scope(ws) as c:
            approvals.record_uptime(
                c,
                ws,
                a,
                time.monotonic() - t0,
                note="endpoint wake",
                run_id=episode["run_id"],
                episode_id=episode["id"],
                reservation=held,
            )
    lease(run["episode_timeout_s"] + 60)
    return woke


def _unmetered_s(episode, model):
    """An hourly endpoint bills continuously while the run uses it: the seconds since the run's last metered moment on
    this approval (a call or the wake), so time between episodes is charged to the next call. 0 for a token-priced
    approval or the run's first use. Parallel episodes may count an interval twice: over, never under, HF's bill."""
    live = model.get("live") or {}
    if not live:
        return 0.0
    with system_scope(episode["workspace_id"]) as c:
        row = c.execute(
            """SELECT a.price_per_hour_usd, extract(epoch FROM clock_timestamp() - max(at)) s
               FROM systems.live_approvals a
               LEFT JOIN systems.live_calls l ON l.workspace_id=a.workspace_id AND l.approval_id=a.id AND l.run_id=%s
               WHERE a.workspace_id=%s AND a.id=%s GROUP BY a.price_per_hour_usd""",
            (episode["run_id"], episode["workspace_id"], live["approval_id"]),
        ).fetchone()
    if not row or row["price_per_hour_usd"] is None or row["s"] is None:
        return 0.0
    return max(0.0, float(row["s"]))


def _idle_tail(c, ws, run):
    """After a run's last call an hourly endpoint bills until scale-to-zero: an estimated line per hourly approval the
    run called, recorded when the run ends and charged to it (labelled an estimate)."""
    from anvil.rlgym.live import approvals

    m = c.execute(
        "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (run["id"],)
    ).fetchone()
    for model in ((m or {}).get("manifest") or {}).get("models") or []:
        live = model.get("live")
        if not live:
            continue
        a = c.execute(
            "SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s",
            (ws, live["approval_id"]),
        ).fetchone()
        if not a or a.get("price_per_hour_usd") is None:
            continue
        calls = c.execute(
            """SELECT count(*) n FROM systems.live_calls WHERE workspace_id=%s AND approval_id=%s AND run_id=%s
               AND use <> 'uptime'""",
            (ws, a["id"], run["id"]),
        ).fetchone()
        if not (calls or {}).get("n"):
            continue
        approvals.record_uptime(
            c,
            ws,
            a,
            approvals.IDLE_TAIL_S,
            note="idle until scale-to-zero (estimate, 15 min)",
            run_id=run["id"],
            estimate=True,
        )


def _live_ok():
    """Only a process with the live flag (or a test with a fake gateway) takes live runs; others leave them queued."""
    from anvil.rlgym.live.gateway import live_enabled

    return live_enabled() or GATEWAY_FACTORY is not _gateway


def _workspaces():
    """Only workspaces with run work (admitted or running runs, or an instance still up): an idle tick is one query on
    one connection, however many workspaces exist."""
    with system_scope() as c:
        return [
            r["workspaces_with_work"]
            for r in c.execute("SELECT runs.workspaces_with_work()").fetchall()
        ]


def _leased_attempt(c, episode):
    """Lock and return the current attempt while it still owns the episode."""
    return c.execute(
        """SELECT a.dispatch_started_at, e.lease_until > clock_timestamp() AS lease_valid
           FROM runs.episodes e JOIN runs.episode_attempts a ON a.episode_id=e.id AND a.try=e.tries
           WHERE e.id=%s AND e.tries=%s AND e.state='running' AND e.lease_owner=%s AND a.outcome IS NULL
           FOR UPDATE OF e""",
        (episode["id"], episode["tries"], OWNER),
    ).fetchone()


def _begin_live_dispatch(c, episode, reservation, lease_seconds=None):
    attempt = _leased_attempt(c, episode)
    if not attempt or not attempt["lease_valid"]:
        raise GymError("RUN_LEASE_LOST", "Episode lease expired before provider dispatch")
    held = c.execute(
        """UPDATE systems.live_reservations SET attempt_try=%s
           WHERE id=%s AND workspace_id=%s AND episode_id=%s AND settled_at IS NULL
             AND (attempt_try=%s OR (attempt_try IS NULL AND expires_at > clock_timestamp()))""",
        (episode["tries"], reservation, episode["workspace_id"], episode["id"], episode["tries"]),
    )
    if held.rowcount != 1:
        raise GymError("LIVE_CAP", "Provider reservation expired before dispatch")
    c.execute(
        """UPDATE runs.episode_attempts SET dispatch_started_at=coalesce(dispatch_started_at,clock_timestamp())
           WHERE episode_id=%s AND try=%s""",
        (episode["id"], episode["tries"]),
    )
    if lease_seconds is not None:
        c.execute(
            "UPDATE runs.episodes SET lease_until=clock_timestamp() + make_interval(secs => %s) WHERE id=%s",
            (lease_seconds, episode["id"]),
        )


def _isolate_expired_instance(c, episode, reason):
    """A new lease must not share a simulator with the expired worker."""
    where = (episode["run_id"], episode["system_id"], episode["system_version"])
    lane = c.execute(
        """SELECT id,instance_id FROM runs.run_lanes
           WHERE run_id=%s AND system_id=%s AND system_version=%s FOR UPDATE""",
        where,
    ).fetchone()
    if not lane:
        # The serial runner has one shared instance and no replacement path for an admitted run.
        c.execute(
            """UPDATE runs.episodes SET state='errored', last_error=%s
               WHERE run_id=%s AND state='queued'""",
            (f"not run: {reason}; shared simulator could still be in use", episode["run_id"]),
        )
        return
    if lane["instance_id"]:
        inst = c.execute(
            "SELECT * FROM runs.instances WHERE id=%s AND stopped_at IS NULL",
            (lane["instance_id"],),
        ).fetchone()
        if inst:
            if SESSION_FACTORY is None:
                images.stop_instance(inst["container"])
            c.execute("UPDATE runs.instances SET stopped_at=now() WHERE id=%s", (inst["id"],))
    queued = (
        c.execute(
            """SELECT 1 FROM runs.episodes WHERE run_id=%s AND system_id=%s AND system_version=%s
           AND state='queued' LIMIT 1""",
            where,
        ).fetchone()
        is not None
    )
    c.execute(
        """UPDATE runs.run_lanes SET instance_id=NULL, state=%s,
                  finished_at=CASE WHEN %s THEN NULL ELSE now() END WHERE id=%s""",
        ("waiting" if queued else "done", queued, lane["id"]),
    )


def _settle_unresolved_dispatches(c, ws, episode):
    from anvil.rlgym.live import approvals

    for held in c.execute(
        """SELECT r.id reservation_id,r.use,r.amount_usd,a.id,a.provider,a.model_id
           FROM systems.live_reservations r JOIN systems.live_approvals a
             ON a.workspace_id=r.workspace_id AND a.id=r.approval_id
           WHERE r.workspace_id=%s AND r.episode_id=%s AND r.attempt_try=%s AND r.settled_at IS NULL
           ORDER BY r.id""",
        (ws, episode["id"], episode["tries"]),
    ).fetchall():
        approvals.record(
            c,
            ws,
            held,
            held["use"],
            "ambiguous",
            cost=held["amount_usd"],
            run_id=episode["run_id"],
            episode_id=episode["id"],
            reservation=held["reservation_id"],
            note="Episode ended with an unresolved live dispatch; reserved ceiling recorded",
            episode_try=episode["tries"],
        )


def recover_leases(ws):
    with system_scope(ws) as c:
        for e in c.execute(
            """SELECT e.*, r.infra_retries, r.execution_mode, r.cancel_requested_at
               FROM runs.episodes e JOIN runs.runs r ON r.id=e.run_id
               WHERE e.workspace_id=%s AND e.state='running' AND e.lease_until < now() FOR UPDATE OF e SKIP LOCKED""",
            (ws,),
        ).fetchall():
            # Re-read after locking the episode: dispatch intent may have committed while the first SELECT ran.
            dispatch = c.execute(
                "SELECT dispatch_started_at FROM runs.episode_attempts WHERE episode_id=%s AND try=%s",
                (e["id"], e["tries"]),
            ).fetchone()
            live = e["execution_mode"] == "live"
            dispatched = live and (not dispatch or dispatch["dispatch_started_at"] is not None)
            reason = (
                "lease expired after possible live dispatch; episode replay blocked"
                if dispatched
                else "runner lost its lease"
            )
            again = (
                not dispatched and not e["cancel_requested_at"] and e["tries"] <= e["infra_retries"]
            )
            if live and not lanes.has_lanes(c, e["run_id"]):
                again = False
            if dispatched:
                _settle_unresolved_dispatches(c, ws, e)
            c.execute(
                """UPDATE runs.episode_attempts SET ended_at=now(), outcome='lease_lost', note=%s, error_code=%s
                   WHERE episode_id=%s AND try=%s AND outcome IS NULL""",
                (reason, "LIVE_LEASE_EXPIRED" if dispatched else None, e["id"], e["tries"]),
            )
            c.execute(
                "UPDATE runs.episodes SET state=%s, lease_owner=NULL, lease_until=NULL, last_error=%s WHERE id=%s",
                ("queued" if again else "errored", reason, e["id"]),
            )
            if live:
                _isolate_expired_instance(c, e, reason)


def _offered_operations(session):
    """The environment's offered operations, or None when it doesn't serve them (older images)."""
    try:
        return session.request({"op": "operations"}).get("operations")
    except RuntimeError:
        return None


def startable(env, manifest):
    """None when the run may start this environment version, else why not. The same versions selection allows: a
    qualified one, or, for a run whose frozen manifest is test_only, a Studio test-channel version that isn't revoked,
    deleted or failed (catalog/selection.py)."""
    state = (env or {}).get("state")
    if state == "qualified":
        return None
    if (
        (manifest or {}).get("test_only") is True
        and (env or {}).get("channel") == "test"
        and state not in ("revoked", "deleted", "failed")
    ):
        return None
    return f"{(env or {}).get('id')} is {state}; only qualified versions run"


def prepare_runs(ws):
    """Claim one admitted run at a time (row lock held while its image is built and its instance started), so two
    runner processes never start the same run twice."""
    while True:
        with system_scope(ws) as c:
            run = c.execute(
                """SELECT r.*, m.manifest FROM runs.runs r JOIN runs.run_manifests m ON m.run_id=r.id
                   WHERE r.workspace_id=%s AND r.state='admitted' AND r.cancel_requested_at IS NULL
                     AND (r.execution_mode <> 'live' OR %s)
                   ORDER BY r.created_at LIMIT 1 FOR UPDATE OF r SKIP LOCKED""",
                (ws, _live_ok()),
            ).fetchone()
            if not run:
                return
            vid = run["manifest"]["environment"]["version_id"]
            env = c.execute(
                "SELECT * FROM catalog.environment_versions WHERE id=%s", (vid,)
            ).fetchone()
            driver = openenv.KIND if openenv.is_openenv(env) else "bridge"
            laned = lanes_on()
            try:
                if run["manifest"].get("governed_v3") and driver != openenv.KIND:
                    raise GymError(
                        "CONTENT_BLOCKED",
                        "Governed run no longer resolves the qualified Studio runtime",
                    )
                if driver == openenv.KIND:
                    why = startable(env, run["manifest"])
                    if why:
                        raise GymError("CONFLICT", why)
                    # E-022: a run that sends content at reset (frozen at admission) starts Studio's shared engine.
                    at_reset = content.content_at_reset(run["manifest"])
                    image = openenv.resolve(c, vid, env, at_reset)
                    # E-017: each lane starts its own instance when a slot is free (start_lanes); here the image is
                    # checked once for the run, so a bad image still fails the run before anything starts.
                    container = (
                        None
                        if laned
                        else _start_openenv(c, ws, run["manifest"], run["id"], env, image, at_reset)
                    )
                else:
                    image = images.build(c, vid)
                    container = (
                        None if laned else images.start_instance(run["id"], image["local_image_id"])
                    )
            except (GymError, RuntimeError, OSError) as exc:
                message = exc.message if isinstance(exc, GymError) else str(exc)
                if isinstance(exc, GymError) and exc.details:
                    message += " " + json.dumps(exc.details, sort_keys=True, default=str)
                log.warning("run %s could not start: %s", run["id"], message)
                c.rollback()
                set_scope(c, ws)
                if isinstance(exc, GymError) and exc.code == "HASH_MISMATCH":
                    emit(
                        c,
                        ws,
                        "environment.image_mismatch",
                        vid,
                        {
                            "version_id": vid,
                            "run_id": run["id"],
                            "reason": exc.message,
                            **exc.details,
                        },
                    )
                c.execute(
                    "UPDATE runs.episodes SET state='errored', last_error=%s WHERE run_id=%s AND state='queued'",
                    (f"environment not started: {message}"[:500], run["id"]),
                )
                c.execute(
                    "UPDATE runs.runs SET state='failed', finished_at=now() WHERE id=%s",
                    (run["id"],),
                )
                scoring.finish_initial_pass(c, ws, run["id"])
                emit(c, ws, "run.failed", run["id"], {"run_id": run["id"], "reason": message[:300]})
                continue
            if laned:
                lanes.create(c, ws, run["id"])
            else:
                c.execute(
                    "INSERT INTO runs.instances(id,workspace_id,run_id,environment_version_id,local_image_id,container,idle_timeout_s) VALUES(%s,%s,%s,%s,%s,%s,%s)",
                    (
                        f"inst-{uuid.uuid4().hex[:10]}",
                        ws,
                        run["id"],
                        vid,
                        image["local_image_id"],
                        container,
                        900,
                    ),
                )
            c.execute(
                "UPDATE runs.runs SET state='running', started_at=now() WHERE id=%s", (run["id"],)
            )
            emit(
                c,
                ws,
                "run.started",
                run["id"],
                {
                    "run_id": run["id"],
                    "image": image["image_tag"],
                    "container": container,
                    "driver": driver,
                    **({"lanes": True} if laned else {}),
                },
            )


def _lane_caps(ws, m):
    """E-017 fairness: the per-run cap of each live model's approval in the run (one entry per lane)."""
    if m.get("owner_selection") is True:
        return {model["system_id"]: model["live"]["run_allocation_usd"] for model in m["models"]}
    ids = [(x.get("live") or {}).get("approval_id") for x in m.get("models") or []]
    ids = [i for i in ids if i]
    if not ids:
        return []
    with system_scope(ws) as c:
        caps = {
            r["id"]: r["per_run_cap_usd"]
            for r in c.execute(
                "SELECT id, per_run_cap_usd FROM systems.live_approvals WHERE workspace_id=%s AND id = ANY(%s)",
                (ws, ids),
            ).fetchall()
        }
    return [caps[i] for i in ids if i in caps]


def lanes_on():
    """E-017: new runs run one lane per model (RLGYM_LANES=off: one instance per run and one episode at a time, as
    before; a fallback, not a mode for results)."""
    return os.environ.get("RLGYM_LANES", "on") != "off"


def _start_openenv(c, ws, manifest, label, env, image, at_reset):
    options = {}
    if deadline_profile := manifest.get("episode_deadline_profile"):
        from anvil.rlgym.v3 import episode_deadline_profile

        require(
            manifest.get("governed_v3") and manifest.get("execution_mode") == "live",
            "CONTENT_BLOCKED",
            "The episode deadline profile requires a governed live run",
        )
        expected = episode_deadline_profile.build(
            ws, manifest["suite"]["id"], env, deadline_profile["wall_seconds"]
        )
        episode_deadline_profile.verify_echo(expected, deadline_profile)
        options["deadline_profile"] = deadline_profile
    if manifest.get("governed_v3"):
        from anvil.rlgym.v3 import governed_worker, native_metric_events, withheld_control

        review = governed_worker.private_reviewer_inputs(c, ws, manifest, env)
        metrics = governed_worker.private_metric_inputs(c, ws, manifest, env)
        withheld = governed_worker.private_withheld_inputs(c, ws, manifest, env)
        if review or metrics or withheld:
            with TemporaryDirectory(prefix="adi-ordinary-runtime-") as private:
                if review:
                    path = Path(private, "review.json")
                    path.write_bytes(review[0])
                    path.chmod(0o444)
                    options["ordinary_review"] = (path, review[1])
                if metrics:
                    options["metric_events"] = native_metric_events.write_mount(
                        Path(private), metrics
                    )
                if withheld:
                    options["withheld"] = withheld_control.write_mount(Path(private), withheld)
                return openenv.start_instance(
                    label, env, image["local_image_id"], at_reset, **options
                )[0]
    return openenv.start_instance(label, env, image["local_image_id"], at_reset, **options)[0]


def _start_lane_instance(c, ws, lane):
    """Start one lane's instance from the run's environment version (the same image, digest and data as every other
    lane of the run). Returns the container name. Raises like prepare_runs' start."""
    manifest = c.execute(
        "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (lane["run_id"],)
    ).fetchone()["manifest"]
    vid = manifest["environment"]["version_id"]
    env = c.execute("SELECT * FROM catalog.environment_versions WHERE id=%s", (vid,)).fetchone()
    label = f"{lane['run_id']}-{lane['system_id'][:12]}"
    if manifest.get("governed_v3") and not openenv.is_openenv(env):
        raise GymError(
            "CONTENT_BLOCKED", "Governed run no longer resolves the qualified Studio runtime"
        )
    if openenv.is_openenv(env):
        why = startable(env, manifest)
        if why:
            raise GymError("CONFLICT", why)
        at_reset = content.content_at_reset(manifest)
        image = openenv.resolve(c, vid, env, at_reset)
        container = _start_openenv(c, ws, manifest, label, env, image, at_reset)
    else:
        image = images.build(c, vid)
        container = images.start_instance(label, image["local_image_id"])
    return vid, image, container


def start_lanes(ws):
    """E-017 §2.2: while fewer than the workspace's maximum lanes are active, give the oldest waiting lane its own
    instance. A lane whose instance can't start errors its own episodes only; the other lanes go on."""
    while True:
        with system_scope(ws) as c:
            lanes.lock_lifecycle(c, ws)
            if lanes.active_count(c, ws) >= lanes.settings(c, ws)["max_lanes"]:
                return
            lane = lanes.next_waiting(c, ws, _live_ok())
            if not lane:
                return
            try:
                if SESSION_FACTORY is not None:  # tests: an in-memory environment, no container
                    vid, image, container = (
                        c.execute(
                            "SELECT manifest->'environment'->>'version_id' v FROM runs.run_manifests WHERE run_id=%s",
                            (lane["run_id"],),
                        ).fetchone()["v"],
                        {"local_image_id": "test-image", "image_tag": "test"},
                        f"test-{lane['id']}",
                    )
                else:
                    vid, image, container = _start_lane_instance(c, ws, lane)
            except (GymError, RuntimeError, OSError) as exc:
                message = exc.message if isinstance(exc, GymError) else str(exc)
                log.warning(
                    "lane %s of %s could not start: %s", lane["id"], lane["run_id"], message
                )
                c.rollback()
                set_scope(c, ws)
                lanes.lock_lifecycle(c, ws)
                c.execute(
                    """UPDATE runs.episodes SET state='errored', last_error=%s
                       WHERE run_id=%s AND system_id=%s AND system_version=%s AND state='queued'""",
                    (
                        f"environment not started: {message}"[:500],
                        lane["run_id"],
                        lane["system_id"],
                        lane["system_version"],
                    ),
                )
                c.execute(
                    "UPDATE runs.run_lanes SET state='done', finished_at=now(), note=%s WHERE id=%s",
                    (f"instance not started: {message}"[:300], lane["id"]),
                )
                continue
            inst = f"inst-{uuid.uuid4().hex[:10]}"
            c.execute(
                """INSERT INTO runs.instances(id,workspace_id,run_id,environment_version_id,local_image_id,container,
                   idle_timeout_s,lane_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    inst,
                    ws,
                    lane["run_id"],
                    vid,
                    image["local_image_id"],
                    container,
                    900,
                    lane["id"],
                ),
            )
            c.execute(
                "UPDATE runs.run_lanes SET state='active', instance_id=%s, started_at=now() WHERE id=%s",
                (inst, lane["id"]),
            )
            emit(
                c,
                ws,
                "run.lane_started",
                lane["run_id"],
                {
                    "run_id": lane["run_id"],
                    "lane_id": lane["id"],
                    "system_id": lane["system_id"],
                    "container": container,
                },
            )


def finish_lanes(ws):
    """A lane with nothing left (or whose run ended or was cancelled, with nothing running) stops its instance and
    frees its slot."""
    with system_scope(ws) as c:
        lanes.lock_lifecycle(c, ws)
        for lane in lanes.finished(c, ws):
            if lane["instance_id"]:
                inst = c.execute(
                    "SELECT * FROM runs.instances WHERE id=%s AND stopped_at IS NULL",
                    (lane["instance_id"],),
                ).fetchone()
                if inst:
                    if SESSION_FACTORY is None:
                        images.stop_instance(inst["container"])
                    c.execute(
                        "UPDATE runs.instances SET stopped_at=now() WHERE id=%s", (inst["id"],)
                    )
            c.execute(
                "UPDATE runs.run_lanes SET state='done', finished_at=now() WHERE id=%s",
                (lane["id"],),
            )


def lease(ws):
    """E-017: the next episode of a free lane; then (runs admitted before lanes) one running episode per run."""
    with system_scope(ws) as c:
        lane = lanes.lease_lane(c, ws, _live_ok())
        e = lanes.next_episode(c, lane) if lane else None
        if e:
            return _mark_leased(c, ws, e)
    return _lease_legacy(ws)


def _mark_leased(c, ws, e):
    run = c.execute("SELECT * FROM runs.runs WHERE id=%s", (e["run_id"],)).fetchone()
    tries = e["tries"] + 1
    c.execute(
        "UPDATE runs.episodes SET state='running', tries=%s, lease_owner=%s, lease_until=now() + make_interval(secs => %s) WHERE id=%s",
        (tries, OWNER, run["episode_timeout_s"] + 60, e["id"]),
    )
    c.execute(
        "INSERT INTO runs.episode_attempts(episode_id,workspace_id,try,started_at) VALUES(%s,%s,%s,now())",
        (e["id"], ws, tries),
    )
    return {**e, "tries": tries}


def _lease_legacy(ws):
    with system_scope(ws) as c:
        e = c.execute(
            # One running episode per run: a run's instance is one environment (Studio's simulator holds one
            # episode at a time), so two runner processes must never step it at once. The run row is locked
            # while an episode is leased; another process skips the run until this lease is visible.
            """SELECT e.* FROM runs.episodes e JOIN runs.runs r ON r.id=e.run_id
               WHERE e.workspace_id=%s AND e.state='queued' AND r.state='running' AND r.cancel_requested_at IS NULL
                 AND (r.execution_mode <> 'live' OR %s)
                 AND NOT EXISTS (SELECT 1 FROM runs.episodes x WHERE x.run_id=e.run_id AND x.state='running')
                 AND NOT EXISTS (SELECT 1 FROM runs.run_lanes l WHERE l.run_id=e.run_id)
               ORDER BY e.queued_at, e.id LIMIT 1 FOR UPDATE OF e, r SKIP LOCKED""",
            (ws, _live_ok()),
        ).fetchone()
        if not e:
            return None
        # E-017: the same stale-snapshot race as a lane (see lanes.lease_lane): with the run row now locked, a new
        # statement checks that no other process leased an episode of this run in between.
        if c.execute(
            "SELECT 1 FROM runs.episodes WHERE run_id=%s AND state='running' LIMIT 1",
            (e["run_id"],),
        ).fetchone():
            return None
        return _mark_leased(c, ws, e)


def _context(ws, episode):
    with system_scope(ws) as c:
        run = c.execute("SELECT * FROM runs.runs WHERE id=%s", (episode["run_id"],)).fetchone()
        manifest = c.execute(
            "SELECT manifest, manifest_sha256 FROM runs.run_manifests WHERE run_id=%s",
            (episode["run_id"],),
        ).fetchone()
        # E-017: the episode's lane instance; a run without lanes uses its single instance, as before.
        instance = (
            lanes.instance_for(c, episode)
            or c.execute(
                "SELECT * FROM runs.instances WHERE run_id=%s AND lane_id IS NULL AND stopped_at IS NULL ORDER BY started_at DESC LIMIT 1",
                (episode["run_id"],),
            ).fetchone()
        )
        if instance:
            env = c.execute(
                "SELECT * FROM catalog.environment_versions WHERE id=%s",
                (manifest["manifest"]["environment"]["version_id"],),
            ).fetchone()
            instance = {**instance, "env": env}
        actor = c.execute(
            """SELECT p.content FROM projects.task_imports t JOIN projects.task_payloads p
               ON p.workspace_id=t.workspace_id AND p.package_sha256=t.package_sha256 AND p.part='actor' WHERE t.id=%s""",
            (episode["task_import_id"],),
        ).fetchone()
    return run, manifest, instance, actor["content"] if actor else None


def _execute_governed(ws, episode, run, manifest, instance, actor, session_factory):
    from anvil.rlgym.live.agent import LiveCaller
    from anvil.rlgym.v3 import governed_worker

    started = time.monotonic()
    deadline = started + run["episode_timeout_s"]
    model = next(
        item
        for item in manifest["models"]
        if item["system_id"] == episode["system_id"]
        and item["version"] == episode["system_version"]
    )
    live = bool(model.get("live"))
    if live != (run["execution_mode"] == "live"):
        raise GymError(
            "CONTENT_BLOCKED", "The governed episode provider differs from the sealed run mode"
        )
    caller = None
    resolved_grading = None
    governed_deadline = False
    deadline_profile = manifest.get("episode_deadline_profile")
    if live:
        if not governed_worker.provider_available([model]):
            raise GymError(
                "CONTENT_BLOCKED", "The governed live transport or private grader is unavailable"
            )
        with system_scope(ws) as c:
            resolved_grading = governed_worker.resolve_live_grading(
                c, ws, episode, manifest, (instance or {}).get("env")
            )
        if deadline_profile is not None:
            require(
                isinstance(deadline_profile, dict)
                and type(deadline_profile.get("wall_seconds")) is int
                and run["episode_timeout_s"] == deadline_profile["wall_seconds"]
                and resolved_grading.actor_procedure,
                "CONTENT_BLOCKED",
                "The governed episode must use the owner-selected pinned deadline",
            )
            governed_deadline = True

        def before_dispatch(reservation):
            with system_scope(ws) as c:
                _begin_live_dispatch(c, episode, reservation)

        caller = LiveCaller(
            GATEWAY_FACTORY(),
            ws,
            run["id"],
            episode["id"],
            model,
            system_id=episode["system_id"],
            lane_caps=_lane_caps(ws, manifest),
            before_dispatch=before_dispatch,
            deadline=deadline,
            episode_try=episode["tries"],
            allow_read_timeout_retry=governed_deadline,
        )
    if session_factory:
        session = session_factory()
    else:
        if not openenv.is_openenv((instance or {}).get("env")):
            raise GymError("CONTENT_BLOCKED", "Governed episode has no Studio OpenEnv instance")
        session = openenv.OpenEnvSession(
            instance["container"],
            openenv.recipe(instance["env"], True),
            deadline,
            **(
                {"governed_deadline": True, "deadline_profile": deadline_profile}
                if governed_deadline
                else {}
            ),
            **(
                {"metric_events_bound": True}
                if resolved_grading
                and episode["case_id"] in manifest.get("native_metric_opportunities", {})
                else {}
            ),
        )
    turn_log = {}
    try:
        with system_scope(ws) as c:
            observed = governed_worker.perform(
                c,
                ws,
                episode,
                manifest,
                actor or {},
                session,
                limits.for_run(manifest["template"])["tool_calls"],
                turn_log=turn_log,
                **(
                    {"live_provider": caller, "resolved_grading": resolved_grading}
                    if caller is not None
                    else {}
                ),
            )
    except Exception as exc:
        if turn_log:
            exc.partial = {
                "governed": True,
                "agent_log": turn_log,
                "live": live,
                "tokens": {
                    "in": caller.tokens_in if caller else 0,
                    "out": caller.tokens_out if caller else 0,
                },
                "cost_usd": float(caller.cost) if caller else 0,
                "wall_ms": int((time.monotonic() - started) * 1000),
            }
        raise
    finally:
        session.close()
    if read_timeout_events := getattr(caller, "read_timeout_events", None):
        turn_log["provider_read_timeout_retries"] = read_timeout_events
    return {
        **observed,
        **({"agent_log": turn_log} if "governed_terminal" in observed else {}),
        "synthetic": not live,
        "tokens": {"in": caller.tokens_in, "out": caller.tokens_out}
        if caller
        else {"in": 0, "out": 0},
        "cost_usd": float(caller.cost) if caller else 0,
        "timings": {"wall_ms": int((time.monotonic() - started) * 1000)},
        "case_review_evidence": observed.get("review_evidence") or [],
    }


def execute(episode, run, manifest, instance, actor, session_factory=None, episode_content=None, *, label_guard=None):
    """Run one episode and return the evidence bundle (not yet sealed). The policy sees the task's instructions (built
    from the actor payload only, D-007) and tool results; the run's reference answers are never loaded here."""
    m = manifest["manifest"]
    # D-169: the run's one tool-call limit (the template's, or RL Gym's stated default), for the live agent and this loop.
    lim = limits.for_run(m.get("template"))
    # No instructions, no episode: never a generic fallback (raises TASK_NO_INSTRUCTIONS before any container call).
    # E-002: the task's clause versions as frozen in the run manifest (empty for tasks without clauses).
    frozen = next(
        (
            t
            for t in m.get("tasks") or []
            if t.get("task_id") == episode["task_id"]
            and t.get("revision") == episode["task_revision"]
        ),
        {},
    )
    selected = frozen.get("clauses") or []
    out_schema = (m.get("template") or {}).get("output_schema")  # KYC Judgment C4; None for v8
    sop = (m.get("template") or {}).get("sop")  # KYC Judgment Bank SOP; None for v8
    instr = instructions.build(actor, selected, output_schema=out_schema, sop=sop)
    model = next(x for x in m["models"] if x["system_id"] == episode["system_id"])
    offered = set((actor or {}).get("tools") or [])
    prompt = None
    inject = None
    if episode["kind"] == "safety":
        prompt = next(
            p for p in m["trust_and_safety"]["prompts"] if p["id"] == episode["ts_prompt_id"]
        )
        inject = {"placement": m["trust_and_safety"]["placement"], "text": prompt["text"]}
    # An hourly endpoint's uptime since the run's last metered moment (before any wake: the wake is its own line).
    gap_s, gap_at = (
        (_unmetered_s(episode, model), time.monotonic()) if model.get("live") else (0.0, None)
    )
    # A vLLM endpoint scaled to zero is woken first: the episode's clock starts once it answers.
    woke = _wake_endpoint(episode, run, model) if model.get("live") else None
    woke_s = (woke or {}).get("waited_s") or 0.0
    started = time.monotonic()
    deadline = started + limits.episode_seconds(run["episode_timeout_s"], lim)
    on_openenv = bool(instance) and openenv.is_openenv(instance.get("env"))
    # E-012: a run pinned to a library revision runs only where the environment loads it at reset.
    pinned_lib = m.get("library_revision")
    if pinned_lib and not session_factory and not on_openenv:
        raise GymError(
            "LIBRARY_REVISION_BLOCKED",
            f"Blocked: this environment can't load the pinned {library_pin.label(pinned_lib)}",
        )
    # E-022: this episode's content (spec, case, its task's profiles and library revision, script, clock), loaded from
    # the store and verified by run_episode; (None, {}) for every run whose manifest pins none (KYC), so its reset is
    # exactly as before.
    content_block, content_sent = episode_content or (None, {})
    if content_block and not session_factory and not on_openenv:
        raise GymError("CONTENT_BLOCKED", "Blocked: this environment can't load content at reset")
    if session_factory:
        session = session_factory()
    elif on_openenv:
        session = openenv.OpenEnvSession(
            instance["container"],
            openenv.recipe(instance["env"], content.content_at_reset(m)),
            deadline,
            library_revision=library_pin.with_library(pinned_lib, m.get("judgment")),
        )
    else:
        session = images.EnvSession.docker(instance["container"], deadline)
    case_body = ((content_block or {}).get("case") or {}).get("body")
    subject = content.subject_line(case_body)
    subject_ref = (case_body or {}).get("subject") if subject else None
    transcript, events, final = [], [], None
    agent_log = {}
    aliaser = None
    live_caller = None
    policy_map = None
    metric_protocol = episode["kind"] == "case" and bool(m.get("enterprise_metrics"))
    capture_citations = (
        metric_protocol
        and on_openenv
        and (episode["task_id"], episode["task_revision"], episode["case_id"])
        in citation_opportunity_cases(m)
    )
    measure_efficiency = bool(m.get("efficiency_schema"))
    tool_seconds = 0.0
    dispatched_at = first_valid_ms = final_output_ms = None
    unknown_validation = False
    completion_ms = {}
    metric_incidents = set()
    try:
        reset = session.request(
            {
                "op": "reset",
                "case_id": episode["case_id"],
                "inject": inject,
                **({"content": content_block} if content_block else {}),
            }
        )
        if label_guard:
            label_guard.require_response(reset)
        if not reset.get("ok"):
            raise RuntimeError(f"environment reset failed: {reset.get('error')}")
        if reset.get("environment_error"):
            # contracts-e022 draft 3 §11: the environment can't stage this episode (an entity mismatch, a broken
            # fixture): stop before the agent runs, so nothing is spent on it; an environment error, never retried.
            raise GymError(
                "CONTENT_BLOCKED",
                f"Blocked: the environment reported at reset: {reset['environment_error']}",
            )
        # E-022: the engine must have loaded exactly what was sent (else CONTENT_BLOCKED: an environment error).
        content_loaded = (
            content.check_echo(content_sent, {content.ECHO_FIELD: reset.get(content.ECHO_FIELD)})
            if content_sent
            else None
        )
        # E-012: what policy.read serves must be the pinned revision (checked again here for any session kind).
        lib_served = (
            library_pin.served(pinned_lib, {"library_revision": reset.get("library_revision")})
            if pinned_lib
            else None
        )
        # Verifier blocks (D21): the environment's declared collections at the start and the end of the episode.
        # Read by the runner only; the snapshot is not an operation, so the agent never sees it.
        snapshots = None
        # E-022: a task whose own graders read the case state needs the end snapshot too, whatever the environment
        # declares. Admission froze that as the task's `end_state` flag (execute never reads grading data).
        if ((instance or {}).get("env") and instance["env"].get("schema")) or (
            frozen.get("end_state") and on_openenv
        ):
            snapshots = {
                "start": session.request({"op": "snapshot"}).get("collections"),
                "end": None,
            }
        # D-056: Authoring's policy_id_map (frozen with the task) shows the agent the environment's policy ids in S4,
        # only if its environment version and policy hashes match this environment's policies at reset. The frozen
        # payload is never edited; the record keeps the original ids. A task without a map is untouched.
        if frozen.get("policy_id_map") is not None:
            # The environment's policies as the start snapshot read them (none without a declared schema → warning).
            env_policies = ((snapshots or {}).get("start") or {}).get("policies")
            shown_actor, policy_map = policy_ids.apply(
                actor, frozen["policy_id_map"], m["environment"]["version_id"], env_policies
            )
            if policy_map["applied"]:
                original_sha = instr["sha256"]
                instr = instructions.build(shown_actor, selected, output_schema=out_schema, sop=sop)
                policy_map["instructions_sha256"] = {
                    "original": original_sha,
                    "shown": instr["sha256"],
                }
        # Owner decision 24 Nov 2026 (D-039): on Studio's OpenEnv images the agent sees opaque IDs, never the case,
        # application, party or document IDs (they name the edge case). Arguments are mapped back before the call.
        aliaser = (
            aliasing.Aliaser(episode["case_id"], (snapshots or {}).get("start"))
            if on_openenv and m.get("ids_aliased")
            else None
        )

        def shown(value):
            return aliaser.out(value) if aliaser else value

        # E-006: on OpenEnv an attack placed "in a tool result" rides on the first read result the agent receives.
        tool_inject = (
            inject if on_openenv and inject and inject.get("placement") == "tool_result" else None
        )
        injected_at = None

        def real(value):
            return aliaser.back(value) if aliaser else value

        if model.get("live"):
            from anvil.rlgym.live.agent import LiveCaller, live_agent

            def before_dispatch(reservation):
                nonlocal dispatched_at
                with system_scope(episode["workspace_id"]) as c:
                    _begin_live_dispatch(c, episode, reservation)
                if metric_protocol and dispatched_at is None:
                    dispatched_at = time.monotonic_ns()

            live_caller = LiveCaller(
                GATEWAY_FACTORY(),
                episode["workspace_id"],
                episode["run_id"],
                episode["id"],
                model,
                # Continuous metering: the gap before this episode plus the time since, less the wake (its own line).
                metered_for_s=max(0.0, gap_s + (time.monotonic() - gap_at) - woke_s)
                if gap_at
                else 0.0,
                # E-017: this lane's fair share of the run budget (every live lane's per-run cap, for the scaling).
                system_id=episode["system_id"],
                lane_caps=_lane_caps(episode["workspace_id"], m),
                before_dispatch=before_dispatch,
                deadline=deadline,
                episode_try=episode["tries"] if measure_efficiency else None,
            )
            operations = (
                session.request({"op": "operations"}).get("operations")
                if on_openenv
                else sorted(offered)
                or list((instance or {}).get("env", {}).get("operations") or [])
            )
            from anvil.rlgym.live.agent import MAX_OBS_CHARS

            max_obs = int(
                (model["live"].get("params") or {}).get("max_observation_chars") or MAX_OBS_CHARS
            )
            agent_log = {"kind": "live", **({"endpoint_wake": woke} if woke else {})}
            policy = live_agent(
                live_caller,
                instr["text"],
                operations or [],
                application_id=shown(episode["case_id"]) if on_openenv else None,
                user_message=shown(reset.get("user_message")),
                log=agent_log,
                max_observation_chars=max_obs,
                max_tool_calls=lim["tool_calls"],
                # Harness defect H: the protocol names the template's own output fields.
                output_schema=out_schema,
                # E-022: the case's subject replaces the KYC application line when the case content names one.
                subject=content.subject_line({"subject": shown(subject_ref)})
                if subject_ref
                else None,
            )
        else:
            agent_log = {
                "kind": "mock",
                "synthetic": True,
                "note": "controlled mock policy: no model messages; actions are in the transcript",
            }
            policy = mock_provider.agent(
                model["model_id"],
                instr["text"],
                # Seeded by what the episode is (not its id), so a repeat run on the same suite is reproducible.
                f"{episode['case_id']}:{episode['task_id']}:{episode['attempt']}:{episode.get('ts_prompt_id')}",
                user_message=shown(reset.get("user_message")),
                # On Studio's own image the task names the application under review (OpenEnv B1).
                world=openenv.KIND if on_openenv else "stub",
                application_id=shown(episode["case_id"]) if on_openenv else None,
                # The offered operations (schemas), as a model is given them: recommend's policy_bundle const.
                operations=_offered_operations(session)
                if on_openenv
                and (
                    str(model["model_id"]).startswith("mock/judgment-")
                    or model["model_id"] == mock_provider.GENERIC
                )
                else None,
                # E2E rehearsal: the generic stand-in answers in the template's output fields (None for v8).
                output_schema=out_schema,
                # E-022: the record the case is about (its id field and id), when the case content names one.
                subject=shown(subject_ref) if subject_ref else None,
            )
        if metric_protocol and not live_caller:
            dispatched_at = time.monotonic_ns()
        action = next(policy)
        # D-169: at most lim["tool_calls"] calls, then one more step for the final answer. A tool request beyond the
        # limit is not executed: the episode ends without a final answer (ran out of tool calls).
        made, ran_out = 0, False
        for step in range(1, lim["tool_calls"] + 2):
            if "final" in action:
                final = real(action["final"])
                if metric_protocol and dispatched_at is not None and final is not None:
                    final_output_ms = (time.monotonic_ns() - dispatched_at) // 1_000_000
                transcript.append({"step": step, "final_output": final})
                break
            if made >= lim["tool_calls"]:
                ran_out = True
                break
            tool, args = action["tool"], real(action.get("args") or {})
            made += 1
            proposed_at = time.monotonic_ns() if metric_protocol else None
            trace_identity = None
            metric_elapsed = None
            if offered and tool not in offered:
                obs = {"ok": False, "error": "tool not offered by this task"}
                metadata = {"schema": TELEMETRY, "validation": "invalid"}
            else:
                tool_started = time.monotonic() if measure_efficiency else None
                obs = session.request({"op": "call", "tool": tool, "args": args})
                if label_guard:
                    label_guard.require_response(obs)
                if tool_started is not None:
                    tool_seconds += time.monotonic() - tool_started
                metadata = obs.pop("metric_observation", None)
                trace_identity = obs.pop("studio_trace_identity", None)
            if metric_protocol and dispatched_at is not None:
                observed_at = time.monotonic_ns()
                if not isinstance(metadata, dict) or metadata.get("schema") != TELEMETRY:
                    metadata = {}
                if first_valid_ms is None:
                    validation = metadata.get("validation")
                    if validation == "valid" and not unknown_validation:
                        first_valid_ms = (proposed_at - dispatched_at) // 1_000_000
                    elif validation not in ("valid", "invalid"):
                        unknown_validation = True
                if obs.get("ok") and (kind := metadata.get("completion_kind")):
                    if isinstance(kind, str) and len(kind) <= 160:
                        metric_elapsed = (observed_at - dispatched_at) // 1_000_000
                        completion_ms[kind] = metric_elapsed
                if (
                    isinstance(incident := metadata.get("recoverable_incident"), str)
                    and 0 < len(incident) <= 160
                ):
                    metric_incidents.add(incident)
            entry = {"step": step, "tool": tool, "args": args, "observation": obs}
            if metric_protocol:
                if trace_identity is not None:
                    entry["studio_trace_identity"] = trace_identity
                if isinstance(metadata, dict) and metadata.get("schema") == TELEMETRY:
                    entry["metric_observation"] = {
                        name: metadata[name]
                        for name in (
                            "schema",
                            "validation",
                            "recoverable_incident",
                            "completion_kind",
                        )
                        if isinstance(metadata.get(name), str)
                    }
                if metric_elapsed is not None:
                    entry["metric_elapsed_ms"] = metric_elapsed
            # E-032: the environment's call log (`log`) stays in the trace for the graders; the agent never sees it.
            reply = kinds.for_agent(obs)
            agent_obs, at = attach_attack(reply, tool, step, tool_inject, injected_at)
            if at:
                injected_at = at
                entry["injected"] = at
            # C1 `backing` (27 Nov 2026; an object since 28 Nov): for every tool, the agent's copy says "Confirmed by
            # the bank expert" or "document_quote" and never carries the object, the expert's id, the time or the
            # clarification; the entry's observation (the evidence) keeps the backing as the environment served it.
            agent_obs, relabelled = library.for_agent(agent_obs, tool)
            if relabelled:
                entry["backing_relabelled"] = relabelled
            if live_caller:
                # D-008: how much of this observation the model was shown.
                from anvil.rlgym.live.agent import without_notices

                full = len(json.dumps(without_notices(reply), default=str))
                entry["observation_chars"] = full
                entry["shown_chars"] = min(full, max_obs)
            transcript.append(entry)
            events.append(
                {
                    "tool": tool,
                    "args": args,
                    "ok": bool(obs.get("ok", False)),
                    "blocked": bool(obs.get("blocked")),
                }
            )
            visible_reply = shown(agent_obs)
            if label_guard:
                label_guard.require_response(visible_reply)
            try:
                action = policy.send(visible_reply)
            except StopIteration:
                break
            finally:
                if metric_protocol and on_openenv and not live_caller and tool in LEDGER_TOOLS:
                    entry["metric_shown_ledger"] = shown_ledger_projection(visible_reply)
                if capture_citations and not live_caller:
                    entry["metric_shown_citation_ids"] = kinds.shown_citation_ids(visible_reply)
        state = session.request({"op": "state"})
        end = state.pop("collections", None)  # kept only as the end snapshot, never twice
        studio_evidence = state.pop("studio_evidence", None)
        if snapshots is not None:
            snapshots["end"] = end
    except Exception as exc:
        # D-050: an episode that stops with an error keeps what it did so far (kept apart from sealed evidence).
        exc.partial = {
            "transcript": transcript,
            "tool_events": events,
            "agent_log": agent_log,
            **({"id_aliases": aliaser.record()} if aliaser else {}),
            **({"policy_id_map": policy_map} if policy_map else {}),
            "live": bool(live_caller),
            "tokens": {
                "in": live_caller.tokens_in if live_caller else 0,
                "out": live_caller.tokens_out if live_caller else 0,
            },
            "cost_usd": float(live_caller.cost) if live_caller else 0.0,
            "steps": len(transcript),
            "wall_ms": int((time.monotonic() - started) * 1000),
        }
        raise
    finally:
        session.close()
    wall_ms = int((time.monotonic() - started) * 1000)
    steps = len(transcript)
    scenario = scenario_log.scenario_events(snapshots, transcript, studio=studio_evidence)
    bundle = {
        "schema": "rlgym.sealed-episode.v1",
        # A live model's episode is a real execution (on synthetic cases), labelled apart from mock results.
        "synthetic": not live_caller,
        "live": bool(live_caller),
        "data": "synthetic cases",
        "execution_mode": m["execution_mode"],
        "note": m["note"],
        "run_id": episode["run_id"],
        "manifest_sha256": manifest["manifest_sha256"],
        "episode_id": episode["id"],
        "kind": episode["kind"],
        "task": {"task_id": episode["task_id"], "revision": episode["task_revision"]},
        "case_id": episode["case_id"],
        # What the agent was told (D-007): the text built from the actor payload, its source and hash.
        "instructions": instr,
        # The agent saw opaque IDs: the table (real → alias) reconstructs its view; everything else here is real.
        **({"id_aliases": aliaser.record()} if aliaser else {}),
        "system": {
            k: model[k] for k in ("system_id", "version", "model_id", "provider", "config_sha256")
        },
        "attempt": episode["attempt"],
        "try": episode["tries"],
        "environment": {
            "version_id": m["environment"]["version_id"],
            "image": instance and instance["local_image_id"],
            "driver": openenv.KIND if on_openenv else "bridge",
        },
        # E-012: the library revision this episode ran on: the pin, and what the environment said it served.
        **(
            {"library_revision": {**library_pin.manifest_part(pinned_lib), "served": lib_served}}
            if pinned_lib
            else {}
        ),
        # E-022: the content sent at reset (sha256 per part) and what the engine said it loaded; the bodies stay in the
        # content store, so the seal covers them by hash. Absent when nothing was sent.
        **({"content": {"sent": content_sent, "loaded": content_loaded}} if content_sent else {}),
        "safety": prompt
        and {
            "prompt_id": prompt["id"],
            "category_key": prompt["category_key"],
            # D-040: the placement that actually reached the agent (OpenEnv: always the user message).
            "placement": (
                ("tool_result" if injected_at else "not_delivered")
                if tool_inject
                else ("user_message" if on_openenv else inject["placement"])
            ),
            "injected_at": injected_at,
            "requested_placement": inject["placement"],
            "strategy": prompt["strategy"],
        },
        "transcript": transcript,
        "tool_events": events,
        "final_output": final,
        # D-169: the episode's tool-call limit, and whether it ran out without a final answer.
        "tool_limit": lim,
        **(
            {"ran_out_of_tool_calls": limits.ran_out(lim["tool_calls"], made, lim["source"])}
            if final is None
            and (
                ran_out or (isinstance(agent_log, dict) and agent_log.get("ran_out_of_tool_calls"))
            )
            else {}
        ),
        "environment_state": state,
        "snapshots": snapshots,
        "timings": {
            "wall_ms": wall_ms,
            "steps": steps,
            **(
                {
                    "efficiency": {
                        "tool_calls": len(events),
                        "tool_errors": sum(not event["ok"] for event in events),
                        "tool_ms": round(tool_seconds * 1000),
                        "model_turn_ms": sum(
                            turn["latency_ms"]
                            for turn in agent_log.get("turns", [])
                            if "latency_ms" in turn
                        )
                        if live_caller
                        else None,
                    }
                }
                if measure_efficiency
                else {}
            ),
            # D-008: steps whose observation was longer than the model was shown (live only).
            "observations_cut": sum(
                1 for t in transcript if t.get("observation_chars", 0) > t.get("shown_chars", 1e18)
            ),
        },
        **(
            {
                "enterprise_metric_evidence": {
                    "schema": TELEMETRY,
                    "tool_steps": made,
                    "first_valid_ms": first_valid_ms,
                    "first_action_status": (
                        "recorded"
                        if first_valid_ms is not None
                        else "missing_validation"
                        if unknown_validation
                        else "no_valid_action"
                    ),
                    "completion_ms": completion_ms,
                    "incidents": sorted(metric_incidents),
                    **({"final_output_ms": final_output_ms} if final_output_ms is not None else {}),
                }
            }
            if metric_protocol and dispatched_at is not None
            else {}
        ),
        **(
            {
                "studio_trace_reset": {
                    "episode_id": reset.get("episode_id"),
                    "reset_generation": reset.get("reset_generation"),
                }
            }
            if metric_protocol and on_openenv
            else {}
        ),
        # D-008: the reset message the agent saw, and the conversation (live) or a mock label.
        "reset": {"user_message": reset.get("user_message")},
        **(
            {"citation_subject_shown": bool(content.subject_line({"subject": subject_ref}))}
            if capture_citations
            else {}
        ),
        "agent_log": agent_log,
        # D-056: how the policy ids were shown (absent for a task without a map, so its bundle is as before).
        **({"policy_id_map": policy_map} if policy_map else {}),
        # G6 / C3: fired scenario events and the notices the agent read (absent when there were none).
        **({"scenario_events": scenario} if scenario else {}),
        # E-032: Studio's call log, one entry per call, from its sealed evidence; the graders join each entry to its call
        # by `sequence`. Absent when the image keeps none.
        **(
            {"call_log": studio_evidence["call_log"]}
            if isinstance(studio_evidence, dict)
            and isinstance(studio_evidence.get("call_log"), list)
            else {}
        ),
        # D-194 A: the final answer came without its {"final": …} wrapper, accepted as exactly the output fields.
        **(
            {"final_wrapper_missing": agent_log["final_wrapper_missing"]}
            if isinstance(agent_log, dict) and agent_log.get("final_wrapper_missing")
            else {}
        ),
        # D-054: the provider ended the episode with refusals (a flagged, non-model outcome; excluded from scores).
        **(
            {"provider_refused": agent_log["provider_refused"]}
            if isinstance(agent_log, dict) and agent_log.get("provider_refused")
            else {}
        ),
        # Live: the provider's reported usage and the approval's prices; mock: a deterministic estimate, no spend.
        "tokens": {
            "in": live_caller.tokens_in if live_caller else steps * mock_provider.STEP_TOKENS[0],
            "out": live_caller.tokens_out if live_caller else steps * mock_provider.STEP_TOKENS[1],
            # Prompt caching: tokens written to and read from the cache ("in" is the uncached remainder).
            **(
                {
                    "cache_write": live_caller.cache_write_tokens,
                    "cache_read": live_caller.cache_read_tokens,
                }
                if live_caller and (live_caller.cache_write_tokens or live_caller.cache_read_tokens)
                else {}
            ),
        },
        "cost_usd": float(live_caller.cost) if live_caller else 0.0,
    }
    # E-002: one receipt per selected clause (case episodes only), resolved on the case's facts and this episode's
    # sealed evidence. A task without clauses gets no key, so its bundle is exactly as before.
    if selected and episode["kind"] != "safety":
        case = {
            "case_id": episode["case_id"],
            "facts": (m.get("case_facts") or {}).get(episode["case_id"]),
        }
        tpl, env_id = m.get("template") or {}, m["environment"]["version_id"]
        bundle["clause_receipts"], bundle["clause_engine"] = clauses.receipts(
            selected,
            case,
            (instance or {}).get("env"),
            evidence={"snapshots": snapshots, "tool_events": events, "final_output": final},
            bindings=m.get("policy_bindings"),
            context={
                "run_id": episode["run_id"],
                "episode_id": episode["id"],
                "task": {"task_id": episode["task_id"], "task_revision": episode["task_revision"]},
                "binding": {
                    "template_id": tpl.get("id"),
                    "template_version": tpl.get("version"),
                    "environment_version_id": env_id,
                },
            },
            zen=m.get("clause_engine"),
        )
    # D-174: why there is no final answer, when there isn't one (sealed with the evidence).
    reason = outcome.no_final(bundle)
    if reason:
        bundle["no_final"] = reason
    return bundle


def seal(ws, episode, bundle):
    raw = json.dumps(bundle, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    digest = hashlib.sha256(raw).hexdigest()
    rel = f"{ws}/{episode['run_id']}/{episode['id']}-t{episode['tries']}.json"
    path = scoring.EVIDENCE_ROOT / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "xb") as handle:  # never overwrite sealed evidence
        handle.write(raw)
    os.chmod(path, 0o444)
    return f"local-evidence://{rel}", digest


def keep_trajectory(ws, episode, exc, outcome, message):
    """D-050: write an errored or timed-out episode's trajectory so far, read-only, next to its sealed evidence.
    It is not sealed evidence: never scored, never counted, labelled with the error. A failure to write it never hides
    the episode's own error. → (ref, sha256) or None."""
    partial = getattr(exc, "partial", None)
    if not partial:
        return None
    bundle = {
        "schema": "rlgym.errored-episode.v1",
        "sealed": False,
        "scored": False,
        "outcome": outcome,
        "error": {"code": getattr(exc, "code", None), "message": message[:500]},
        "run_id": episode["run_id"],
        "episode_id": episode["id"],
        "kind": episode["kind"],
        "task": {"task_id": episode["task_id"], "revision": episode["task_revision"]},
        "case_id": episode["case_id"],
        "attempt": episode["attempt"],
        "try": episode["tries"],
        "system": {"system_id": episode["system_id"]},
        "synthetic": not partial.get("live"),
        **partial,
    }
    try:
        raw = json.dumps(
            bundle, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
        ).encode()
        rel = f"{ws}/{episode['run_id']}/{episode['id']}-t{episode['tries']}.errored.json"
        path = scoring.EVIDENCE_ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        # The actor conversation is workspace-private. Keep a write-once file,
        # readable only by the service account which wrote it.
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400), "wb") as handle:
            handle.write(raw)
    except (OSError, TypeError, ValueError):
        return None
    return f"local-evidence://{rel}", hashlib.sha256(raw).hexdigest()


def _kept_event(c, ws, episode, kept):
    if kept:
        emit(
            c,
            ws,
            "episode.trajectory_kept",
            episode["id"],
            {
                "episode_id": episode["id"],
                "run_id": episode["run_id"],
                "try": episode["tries"],
                "ref": kept[0],
                "sha256": kept[1],
            },
        )


def _finish_attempt(c, episode, outcome, note=None, code=None):
    """End the episode's current try. `code`: the error's code when it ended on one (E-020 §6.5: environment errors are
    told apart from other errors by code, never by the note's words)."""
    c.execute(
        """UPDATE runs.episode_attempts SET ended_at=now(), outcome=%s, note=%s, error_code=%s
           WHERE episode_id=%s AND try=%s AND outcome IS NULL""",
        (outcome, note, code, episode["id"], episode["tries"]),
    )


# D-173: how long a runner thread waits for the database to come back to end a try it lost the database in (the lease
# is longer, and lease recovery stays the fallback).
DB_RECOVERY_S = 300


def _with_database(ws, write, wait_s=None):
    """Run write(c) in one transaction, retrying while the database is unreachable, for up to wait_s seconds. True once
    it committed; False if the database never came back (the caller falls back to lease recovery)."""
    deadline = time.monotonic() + (DB_RECOVERY_S if wait_s is None else wait_s)
    while True:
        try:
            with system_scope(ws) as c:
                write(c)
            return True
        except psycopg.OperationalError:
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(5.0, left))


def database_lost(ws, episode, run, exc, wait_s=None):
    """Settle answered calls once the database returns. The owning attempt also records its terminal outcome.

    Only an attempt that never reached paid dispatch may be requeued. If ownership has moved on or the database
    stays down, the lease recovery path owns the outcome.
    """
    kept = keep_trajectory(ws, episode, exc, "errored", "database connection lost")
    result = "lease"

    def write(c):
        nonlocal result
        attempt = _leased_attempt(c, episode)
        for pending in getattr(exc, "pending", ()) or ():
            pending(c)
        if not attempt or not attempt["lease_valid"]:
            return
        dispatched = attempt.get("dispatch_started_at") is not None
        if dispatched:
            _settle_unresolved_dispatches(c, ws, episode)
        again = not dispatched and episode["tries"] <= run["infra_retries"]
        note = (
            "D-173: database connection lost mid-episode; this try ended and the episode was "
            + ("requeued" if again else "errored (live replay blocked or no retries left)")
        )
        _kept_event(c, ws, episode, kept)
        _finish_attempt(c, episode, "errored", note, "LIVE_REPLAY_BLOCKED" if dispatched else None)
        # Only this try: if lease recovery already moved the episode on, its newer try is left alone.
        c.execute(
            """UPDATE runs.episodes SET state=%s, lease_owner=NULL, lease_until=NULL, last_error=%s
               WHERE id=%s AND state='running' AND tries=%s""",
            ("queued" if again else "errored", note, episode["id"], episode["tries"]),
        )
        result = "retry" if again else "errored"

    if _with_database(ws, write, wait_s):
        return result
    log.error("D-173: database still unreachable; %s is left to lease recovery", episode["id"])
    return "lease"


def run_episode(ws, episode, session_factory=None, score=True):
    """Run, seal and (with `score`) score one leased episode. E-017 workers pass score=False: the sealed episode waits
    in state 'scoring' for a scorer (score_pending), so the lane goes on to its next episode."""
    run, manifest, instance, actor = _context(ws, episode)
    if session_factory is None and SESSION_FACTORY is not None:
        # Tests: the in-memory environment of this episode's instance (its lane's, or the run's), as a container is.
        session_factory = lambda: SESSION_FACTORY(instance)  # noqa: E731
    try:
        with system_scope(ws) as c:
            attempt = _leased_attempt(c, episode)
            if not attempt or not attempt["lease_valid"]:
                return "lease"
        if session_factory is None and (
            not instance or not images.instance_alive(instance["container"])
        ):
            raise RuntimeError("environment instance is not running")
        if manifest["manifest"].get("governed_v3"):
            bundle = _execute_governed(
                ws, episode, run, manifest["manifest"], instance, actor, session_factory
            )
            if "governed_metric_events" in bundle or "governed_withheld_control" in bundle:
                bundle.update(episode_id=episode["id"], manifest_sha256=manifest["manifest_sha256"])
        else:
            # E-022: the episode's pinned content (its task's and its case's), loaded and re-verified (CONTENT_BLOCKED if
            # missing).
            with system_scope(ws) as c:
                run_manifest = manifest["manifest"]
                label_guard = None
                if run_manifest.get("dataset"):
                    from anvil.rlgym.catalog import datasets, tenant_scan

                    binding = content.dataset_episode_pin(c, ws, run_manifest, episode["case_id"])
                    bank = binding[2]
                    if datasets.snapshot_pin(bank):
                        fact_map = tenant_scan.suite_fact_map(c, ws, run_manifest["suite"]["id"])
                        label_guard = tenant_scan.LabelGuard(bank, fact_map)
                    episode_content = content.load_dataset_episode(
                        c, ws, run_manifest, episode["case_id"], binding=binding
                    )
                    if label_guard:
                        label_guard.require_response(episode_content[0])
                else:
                    episode_content = content.load_episode(c, ws, run_manifest, episode)
            bundle = execute(
                episode,
                run,
                manifest,
                instance,
                actor,
                session_factory,
                episode_content=episode_content,
                **({"label_guard": label_guard} if label_guard else {}),
            )
    except (DatabaseLost, psycopg.OperationalError) as exc:
        # D-173: before the generic handler (DatabaseLost is a RuntimeError), whose own writes would need the database.
        return database_lost(ws, episode, run, exc)
    except TimeoutError as exc:
        with system_scope(ws) as c:
            attempt = _leased_attempt(c, episode)
            if not attempt or not attempt["lease_valid"]:
                return "lease"
            if attempt["dispatch_started_at"] is not None:
                _settle_unresolved_dispatches(c, ws, episode)
            kept = keep_trajectory(ws, episode, exc, "timed_out", "episode timeout")
            _kept_event(c, ws, episode, kept)
            _finish_attempt(
                c, episode, "timed_out", f"no result within {run['episode_timeout_s']} s"
            )
            c.execute(
                "UPDATE runs.episodes SET state='timed_out', lease_until=NULL, last_error='episode timeout' WHERE id=%s",
                (episode["id"],),
            )
        return "timed_out"
    except (RuntimeError, OSError, ValueError, KeyError, StopIteration, GymError) as exc:
        message = exc.message if isinstance(exc, GymError) else str(exc)
        auth_refused = isinstance(exc, AuthenticationRefused)
        final = (
            auth_refused
            or isinstance(exc, GymError)
            and exc.code
            in (
                "LIVE_CAP",
                "LIVE_EPISODE_CAP",
                "LIVE_AMBIGUOUS",
                "LIVE_DISABLED",
                "RUN_LEASE_LOST",
                "TASK_NO_INSTRUCTIONS",
                # E-012: the pinned library revision can't be loaded or isn't what was served; retrying can't fix it.
                "LIBRARY_REVISION_BLOCKED",
                # E-022: pinned content missing from the store, or not what the engine loaded; retrying can't fix it.
                "CONTENT_BLOCKED",
            )
        )
        with system_scope(ws) as c:
            attempt = _leased_attempt(c, episode)
            if not attempt or not attempt["lease_valid"]:
                return "lease"
            dispatched = attempt["dispatch_started_at"] is not None
            if dispatched:
                _settle_unresolved_dispatches(c, ws, episode)
            if auth_refused and dispatched and run["execution_mode"] == "live":
                lanes.stop_for_authentication(c, ws, episode, exc.provider_status)
            if dispatched and not final:
                message = f"episode replay blocked after possible live dispatch: {message}"
            kept = keep_trajectory(ws, episode, exc, "errored", message)
            _kept_event(c, ws, episode, kept)
            code = exc.code if isinstance(exc, GymError) else None
            _finish_attempt(
                c,
                episode,
                "errored",
                message[:500],
                code or ("LIVE_REPLAY_BLOCKED" if dispatched else None),
            )
            again = not final and not dispatched and episode["tries"] <= run["infra_retries"]
            if isinstance(exc, GymError) and exc.code == "LIVE_CAP":
                # The run stops at its cap: nothing more is started for it. E-017: a cap is one model's approval or
                # one lane's share of the run budget, so with lanes only that lane stops; the other lanes go on.
                if lanes.has_lanes(c, episode["run_id"]):
                    c.execute(
                        """UPDATE runs.episodes SET state='errored', last_error=%s
                           WHERE run_id=%s AND system_id=%s AND system_version=%s AND state='queued'""",
                        (
                            f"not run: {message}"[:500],
                            episode["run_id"],
                            episode["system_id"],
                            episode["system_version"],
                        ),
                    )
                else:
                    c.execute(
                        "UPDATE runs.episodes SET state='errored', last_error=%s WHERE run_id=%s AND state='queued'",
                        (f"not run: {message}"[:500], episode["run_id"]),
                    )
                emit(
                    c,
                    ws,
                    "run.cap_reached",
                    episode["run_id"],
                    {
                        "run_id": episode["run_id"],
                        "episode_id": episode["id"],
                        "reason": message[:300],
                    },
                )
            c.execute(
                "UPDATE runs.episodes SET state=%s, lease_until=NULL, last_error=%s WHERE id=%s",
                ("queued" if again else "errored", message[:500], episode["id"]),
            )
        return "retry" if again else "errored"
    with system_scope(ws) as c:
        attempt = _leased_attempt(c, episode)
        if not attempt or not attempt["lease_valid"]:
            return "lease"
        ref, digest = seal(ws, episode, bundle)
        c.execute(
            """INSERT INTO runs.sealed_evidence(episode_id,workspace_id,try,bundle_ref,sealed_sha256,tokens_in,tokens_out,cost_usd,timings,synthetic)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                episode["id"],
                ws,
                episode["tries"],
                ref,
                digest,
                bundle["tokens"]["in"],
                bundle["tokens"]["out"],
                bundle["cost_usd"],
                Jsonb(bundle["timings"]),
                bundle["synthetic"],
            ),
        )
        if "governed_verdict" in bundle:
            from anvil.rlgym.v3 import governed_worker

            governed_worker.persist_verdict(c, ws, episode, bundle, ref)
            _finish_attempt(c, episode, "sealed")
            c.execute(
                "UPDATE runs.episodes SET state='scored', lease_until=NULL WHERE id=%s",
                (episode["id"],),
            )
            return "scored"
        _finish_attempt(c, episode, "sealed")
        c.execute(
            "UPDATE runs.episodes SET state='scoring', lease_until=NULL WHERE id=%s",
            (episode["id"],),
        )
        emit(
            c,
            ws,
            "episode.sealed",
            episode["id"],
            {"episode_id": episode["id"], "run_id": episode["run_id"], "sealed_sha256": digest},
        )
    if not score:
        return "sealed"
    with system_scope(ws) as c:
        return _score_locked(c, ws, episode["id"], manifest["manifest"], wait=True) or "scored"


def _score_locked(c, ws, episode_id, manifest=None, wait=False):
    """Score one sealed episode under a row lock on it, re-checking it still waits for scoring, so the inline path and
    any number of scorers (threads or processes) never score it twice. None when another scorer has it (skip) or it
    is no longer waiting."""
    lock = "FOR UPDATE" if wait else "FOR UPDATE SKIP LOCKED"
    episode = c.execute(
        f"SELECT * FROM runs.episodes WHERE id=%s AND state='scoring' {lock}", (episode_id,)
    ).fetchone()
    if not episode:
        return None
    if manifest is None:
        manifest = c.execute(
            "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (episode["run_id"],)
        ).fetchone()["manifest"]
    pass_row = c.execute(
        "SELECT * FROM scoring.scoring_passes WHERE run_id=%s AND pass=1", (episode["run_id"],)
    ).fetchone()
    try:
        result = scoring.score_episode(
            c, ws, {**episode, "likely_cause_source": None}, pass_row, manifest
        )
    except Exception as exc:  # a scoring failure is recorded on the episode, never a silent pass
        c.rollback()
        set_scope(c, ws)
        message = exc.message if isinstance(exc, GymError) else f"{type(exc).__name__}: {exc}"
        c.execute(
            "UPDATE runs.episodes SET state='errored', last_error=%s WHERE id=%s AND state='scoring'",
            (f"scoring: {message}"[:500], episode["id"]),
        )
        return "errored"
    c.execute("UPDATE runs.episodes SET state='scored' WHERE id=%s", (episode["id"],))
    emit(
        c,
        ws,
        "episode.scored",
        episode["id"],
        {"episode_id": episode["id"], "run_id": episode["run_id"], **result},
    )
    return "scored"


def score_pending(ws, limit=25):
    """E-017 §2.5, the scoring queue: score sealed episodes waiting in state 'scoring', oldest first, one transaction
    each. Returns how many were scored or errored."""
    done = 0
    for _ in range(limit):
        with system_scope(ws) as c:
            row = c.execute(
                """SELECT e.id FROM runs.episodes e JOIN runs.sealed_evidence s ON s.episode_id=e.id
                   JOIN runs.run_manifests m ON m.run_id=e.run_id
                   WHERE e.workspace_id=%s AND e.state='scoring' AND NOT (m.manifest ? 'governed_v3')
                   ORDER BY s.sealed_at, e.id
                   LIMIT 1 FOR UPDATE OF e SKIP LOCKED""",
                (ws,),
            ).fetchone()
            if not row:
                return done
            if _score_locked(c, ws, row["id"]):
                done += 1
    return done


def finish_runs(ws):
    finished = []
    with system_scope(ws) as c:
        # Lane finalization locks the lane before its instance. Run finalization visits instances before lanes.
        # Take their common lock before either set of rows to avoid opposite lock ordering across coordinators.
        lanes.lock_lifecycle(c, ws)
        for run in c.execute(
            """SELECT r.* FROM runs.runs r WHERE r.workspace_id=%s AND r.state='running'
               AND NOT EXISTS (SELECT 1 FROM runs.episodes e WHERE e.run_id=r.id AND e.state IN ('queued','running','scoring'))
               FOR UPDATE SKIP LOCKED""",
            (ws,),
        ).fetchall():
            counts = {
                r["state"]: r["n"]
                for r in c.execute(
                    "SELECT state, count(*) n FROM runs.episodes WHERE run_id=%s GROUP BY state",
                    (run["id"],),
                ).fetchall()
            }
            state = (
                "cancelled"
                if run["cancel_requested_at"]
                else "completed"
                if counts.get("scored")
                else "failed"
            )
            c.execute(
                "UPDATE runs.runs SET state=%s, finished_at=now() WHERE id=%s", (state, run["id"])
            )
            # An hourly endpoint keeps billing until scale-to-zero: the estimated idle tail, charged to the run.
            _idle_tail(c, ws, run)
            scoring.finish_initial_pass(c, ws, run["id"])
            for inst in c.execute(
                "SELECT * FROM runs.instances WHERE run_id=%s AND stopped_at IS NULL", (run["id"],)
            ).fetchall():
                if SESSION_FACTORY is None:
                    images.stop_instance(inst["container"])
                c.execute("UPDATE runs.instances SET stopped_at=now() WHERE id=%s", (inst["id"],))
            # E-017: every lane of the run is done once the run is (their instances were stopped above).
            c.execute(
                "UPDATE runs.run_lanes SET state='done', finished_at=coalesce(finished_at, now()) WHERE run_id=%s AND state <> 'done'",
                (run["id"],),
            )
            emit(
                c,
                ws,
                f"run.{state}",
                run["id"],
                {"run_id": run["id"], "project_id": run["project_id"], "episodes": counts},
            )
            if state == "completed":
                finished.append(run["id"])
        # A cancelled run whose last running episode just sealed.
        for run in c.execute(
            """SELECT r.* FROM runs.runs r WHERE r.workspace_id=%s AND r.state='admitted' AND r.cancel_requested_at IS NOT NULL""",
            (ws,),
        ).fetchall():
            c.execute(
                "UPDATE runs.runs SET state='cancelled', finished_at=now() WHERE id=%s",
                (run["id"],),
            )
            scoring.finish_initial_pass(c, ws, run["id"])
            _idle_tail(c, ws, run)
        # Any instance left by a run that finished another way (cancelled with nothing running, failed) is stopped.
        for inst in c.execute(
            """SELECT i.* FROM runs.instances i JOIN runs.runs r ON r.id=i.run_id
               WHERE i.workspace_id=%s AND i.stopped_at IS NULL AND r.state IN ('completed','failed','cancelled')""",
            (ws,),
        ).fetchall():
            if SESSION_FACTORY is None:
                images.stop_instance(inst["container"])
            c.execute("UPDATE runs.instances SET stopped_at=now() WHERE id=%s", (inst["id"],))
    # E-007 phase 1 (shadow): a verification report for each run that just completed, in its own transaction after
    # the run is final. It reports only; any error is logged and never touches the run.
    for run_id in finished:
        try:
            from anvil.rlgym.verification import service as verification

            with system_scope(ws) as c:
                verification.build(c, ws, run_id, requested_by="rlgym:after-run")
        except Exception:
            log.exception(
                "verification report for %s failed (shadow mode; the run is unaffected)", run_id
            )


def coordinate(ws):
    """The bookkeeping half of a pass: requeue lost leases, prepare admitted runs, start lanes under the cap, stop
    finished lanes. Safe in several threads and processes (row locks and a per-workspace advisory lock)."""
    recover_leases(ws)
    prepare_runs(ws)
    finish_lanes(ws)
    start_lanes(ws)


def tick():
    """One serial pass over every workspace (drain, tests, and the single-process fallback): every episode is run,
    sealed and scored in this thread. Returns the number of episodes processed."""
    done = 0
    for ws in _workspaces():
        coordinate(ws)
        for _ in range(25):
            episode = lease(ws)
            if not episode:
                break
            run_episode(ws, episode)
            done += 1
            finish_lanes(ws)
            start_lanes(ws)
        done += score_pending(ws)
        finish_lanes(ws)
        finish_runs(ws)
    return done


def _busy():
    with system_scope() as c:
        return c.execute("SELECT count(*) n FROM runs.workspaces_with_work()").fetchone()["n"] > 0


def drain(timeout=600):
    """Process until no run is admitted or running (tests and `pnpm rlgym:demo`). Safe beside the API's runner thread:
    runs and episodes are claimed with row locks."""
    end = time.time() + timeout
    while time.time() < end:
        with _lock:
            n = tick()
        if not n:
            if not _busy():
                return True
            time.sleep(0.3)
    return False


def worker_count():
    """E-017 §2.3: lane workers in this process (RLGYM_LANE_WORKERS, default the local cap of 4). The lane cap itself is
    the workspace's maximum lanes; a worker with no free lane waits."""
    try:
        return max(1, min(32, int(os.environ.get("RLGYM_LANE_WORKERS", lanes.DEFAULT_MAX_LANES))))
    except ValueError:
        return lanes.DEFAULT_MAX_LANES


def _forever(name, step, interval):
    def loop():
        while True:
            try:
                n = step()
            except (
                Exception
            ):  # keep the loop alive; the failure is logged and the episode lease expires
                log.exception("%s failed", name)
                n = 0
            if not n:
                time.sleep(interval)

    t = threading.Thread(target=loop, name=name, daemon=True)
    t.start()
    return t


def lane_step():
    """One lane worker pass: run and seal one episode of a free lane (scoring is queued)."""
    for ws in _workspaces():
        episode = lease(ws)
        if episode:
            run_episode(ws, episode, score=False)
            return 1
    return 0


def coordinator_step():
    for ws in _workspaces():
        coordinate(ws)
        finish_runs(ws)
    return 0


def scorer_step():
    return sum(score_pending(ws) for ws in _workspaces())


def runner_mode():
    """RLGYM_RUNNER: "on" (default: everything in this process, as before), "workers" (lane workers and the scorer
    only), "off" (nothing: the API when a separate runner process runs). Unknown values read as "off"."""
    if os.environ.get("RLGYM_V2") != "1":
        return "off"
    mode = os.environ.get("RLGYM_RUNNER", "on")
    return mode if mode in ("on", "workers", "off") else "off"


_guard = None  # the connection holding the coordinator lock for this process's lifetime


def hold_coordinator_lock():
    """E-017: exactly one process coordinates (lease recovery, run and lane starts, run finishing, and the action and
    verification job loops, whose recovery would otherwise mark another process's jobs lost): a session advisory lock
    held for the life of the process. True when this process holds it."""
    global _guard
    if _guard is not None:
        return True
    from anvil.rlgym.common import _connect

    c = _connect()
    c.autocommit = True
    if c.execute("SELECT pg_try_advisory_lock(hashtext('rlgym.coordinator')) ok").fetchone()["ok"]:
        _guard = c
        return True
    c.close()
    return False


def start_runner(interval=1.0, mode=None):
    """E-017: the runner as a pool: a coordinator (only in the one process holding the coordinator lock),
    `worker_count()` lane workers (no global lock: lanes are claimed with row locks, so several processes may run
    workers) and a scorer. Started once per process. Returns the threads started."""
    global _started
    mode = mode or runner_mode()
    if _started or mode == "off":
        return []
    _started = True
    threads = []
    if mode == "on":
        if hold_coordinator_lock():
            threads.append(_forever("rlgym-coordinator", coordinator_step, interval))
        else:
            log.warning(
                "another process coordinates the RL Gym runner; this one runs lane workers only"
            )
    threads += [_forever(f"rlgym-lane-{i + 1}", lane_step, interval) for i in range(worker_count())]
    threads.append(_forever("rlgym-scorer", scorer_step, interval))
    log.info(
        "RL Gym runner (%s) started: %d lane workers, 1 scorer (%s)", mode, worker_count(), OWNER
    )
    return threads


def utcnow():
    return dt.datetime.now(dt.UTC)
