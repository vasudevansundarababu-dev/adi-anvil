"""The episode runner and scorer loop (ARCHITECTURE 7.3, local form).

One background thread in the API process (started only with RLGYM_V2=1):
  1. requeue episodes whose lease expired (attempt recorded as lease_lost; errored after the retry limit);
  2. prepare admitted runs: build the environment image from the Studio recipe if needed, start the run's instance;
  3. lease one queued episode (FOR UPDATE SKIP LOCKED), run it in the instance, seal the evidence bundle, score it;
  4. finish runs with no work left and stop their instance.
Infrastructure errors are retried up to the run's limit; a timeout is a result, not retried. The agent is the
controlled mock; no provider is called and no automatic inference retry exists.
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

import psycopg
from psycopg.types.json import Jsonb

from anvil.rlgym.common import GymError, emit, set_scope, system_scope
from anvil.rlgym.runs import aliasing, clauses, images, instructions, library, limits, openenv, policy_ids
from anvil.rlgym.runs import events as scenario_log
from anvil.rlgym.runs import outcome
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
_lock = threading.Lock()


def _gateway():
    """The live model gateway (tests replace this with a fake transport). Refuses without the live flag."""
    from anvil.rlgym.live.gateway import Gateway

    return Gateway()


GATEWAY_FACTORY = _gateway

from anvil.rlgym.live.agent import DatabaseLost  # noqa: E402  (D-173)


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
                "UPDATE runs.episodes SET lease_until=now() + make_interval(secs => %s) WHERE id=%s AND lease_owner=%s",
                (seconds, episode["id"], OWNER),
            )

    from anvil.rlgym.live import approvals

    ws, live = episode["workspace_id"], model["live"]
    # HF bills from the moment a replica starts: the wake is metered at the hourly price, as its own "endpoint wake"
    # line, and the approval's caps must hold a full wake before waiting.
    with system_scope(ws) as c:
        a = c.execute(
            "SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s", (ws, live["approval_id"])
        ).fetchone()
        if not approvals.room(c, ws, a, episode["run_id"], approvals.uptime_cost(a, WAKE_MAX_S)):
            raise GymError(
                "LIVE_CAP", "The approval's cap has no room for a full endpoint wake (10 min at its hourly price)"
            )
    lease(WAKE_MAX_S + run["episode_timeout_s"] + 60)
    t0 = time.monotonic()
    try:
        woke = GATEWAY_FACTORY().hf_wake(serving)
    finally:
        # Charged even when the endpoint never woke: HF billed the replica while it tried.
        with system_scope(ws) as c:
            approvals.record_uptime(
                c, ws, a, time.monotonic() - t0, note="endpoint wake", run_id=episode["run_id"],
                episode_id=episode["id"],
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

    m = c.execute("SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (run["id"],)).fetchone()
    for model in ((m or {}).get("manifest") or {}).get("models") or []:
        live = model.get("live")
        if not live:
            continue
        a = c.execute(
            "SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s", (ws, live["approval_id"])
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
            c, ws, a, approvals.IDLE_TAIL_S, note="idle until scale-to-zero (estimate, 15 min)", run_id=run["id"],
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


def recover_leases(ws):
    with system_scope(ws) as c:
        for e in c.execute(
            """SELECT e.*, r.infra_retries FROM runs.episodes e JOIN runs.runs r ON r.id=e.run_id
               WHERE e.workspace_id=%s AND e.state='running' AND e.lease_until < now() FOR UPDATE OF e SKIP LOCKED""",
            (ws,),
        ).fetchall():
            c.execute(
                "UPDATE runs.episode_attempts SET ended_at=now(), outcome='lease_lost', note='runner lost its lease' WHERE episode_id=%s AND try=%s AND outcome IS NULL",
                (e["id"], e["tries"]),
            )
            again = e["tries"] <= e["infra_retries"]
            c.execute(
                "UPDATE runs.episodes SET state=%s, lease_owner=NULL, lease_until=NULL, last_error='runner lost its lease' WHERE id=%s",
                ("queued" if again else "errored", e["id"]),
            )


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
            try:
                if driver == openenv.KIND:
                    why = startable(env, run["manifest"])
                    if why:
                        raise GymError("CONFLICT", why)
                    image = openenv.resolve(c, vid, env)
                    container, _ready = openenv.start_instance(
                        run["id"], env, image["local_image_id"]
                    )
                else:
                    image = images.build(c, vid)
                    container = images.start_instance(run["id"], image["local_image_id"])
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
                emit(c, ws, "run.failed", run["id"], {"run_id": run["id"], "reason": message[:300]})
                continue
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
                },
            )


def lease(ws):
    with system_scope(ws) as c:
        e = c.execute(
            # One running episode per run: a run's instance is one environment (Studio's simulator holds one
            # episode at a time), so two runner processes must never step it at once. The run row is locked
            # while an episode is leased; another process skips the run until this lease is visible.
            """SELECT e.* FROM runs.episodes e JOIN runs.runs r ON r.id=e.run_id
               WHERE e.workspace_id=%s AND e.state='queued' AND r.state='running' AND r.cancel_requested_at IS NULL
                 AND (r.execution_mode <> 'live' OR %s)
                 AND NOT EXISTS (SELECT 1 FROM runs.episodes x WHERE x.run_id=e.run_id AND x.state='running')
               ORDER BY e.queued_at, e.id LIMIT 1 FOR UPDATE OF e, r SKIP LOCKED""",
            (ws, _live_ok()),
        ).fetchone()
        if not e:
            return None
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


def _context(ws, episode):
    with system_scope(ws) as c:
        run = c.execute("SELECT * FROM runs.runs WHERE id=%s", (episode["run_id"],)).fetchone()
        manifest = c.execute(
            "SELECT manifest, manifest_sha256 FROM runs.run_manifests WHERE run_id=%s",
            (episode["run_id"],),
        ).fetchone()
        instance = c.execute(
            "SELECT * FROM runs.instances WHERE run_id=%s AND stopped_at IS NULL ORDER BY started_at DESC LIMIT 1",
            (episode["run_id"],),
        ).fetchone()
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


def execute(episode, run, manifest, instance, actor, session_factory=None):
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
    gap_s, gap_at = (_unmetered_s(episode, model), time.monotonic()) if model.get("live") else (0.0, None)
    # A vLLM endpoint scaled to zero is woken first: the episode's clock starts once it answers.
    woke = _wake_endpoint(episode, run, model) if model.get("live") else None
    woke_s = (woke or {}).get("waited_s") or 0.0
    started = time.monotonic()
    deadline = started + limits.episode_seconds(run["episode_timeout_s"], lim)
    on_openenv = bool(instance) and openenv.is_openenv(instance.get("env"))
    if session_factory:
        session = session_factory()
    elif on_openenv:
        session = openenv.OpenEnvSession(
            instance["container"], openenv.recipe(instance["env"]), deadline
        )
    else:
        session = images.EnvSession.docker(instance["container"], deadline)
    transcript, events, final = [], [], None
    agent_log = {}
    aliaser = None
    live_caller = None
    policy_map = None
    try:
        reset = session.request({"op": "reset", "case_id": episode["case_id"], "inject": inject})
        if not reset.get("ok"):
            raise RuntimeError(f"environment reset failed: {reset.get('error')}")
        # Verifier blocks (D21): the environment's declared collections at the start and the end of the episode.
        # Read by the runner only; the snapshot is not an operation, so the agent never sees it.
        snapshots = None
        if (instance or {}).get("env") and instance["env"].get("schema"):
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

            live_caller = LiveCaller(
                GATEWAY_FACTORY(),
                episode["workspace_id"],
                episode["run_id"],
                episode["id"],
                model,
                # Continuous metering: the gap before this episode plus the time since, less the wake (its own line).
                metered_for_s=max(0.0, gap_s + (time.monotonic() - gap_at) - woke_s) if gap_at else 0.0,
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
                if on_openenv and str(model["model_id"]).startswith("mock/judgment-")
                else None,
            )
        action = next(policy)
        # D-169: at most lim["tool_calls"] calls, then one more step for the final answer. A tool request beyond the
        # limit is not executed: the episode ends without a final answer (ran out of tool calls).
        made, ran_out = 0, False
        for step in range(1, lim["tool_calls"] + 2):
            if "final" in action:
                final = real(action["final"])
                transcript.append({"step": step, "final_output": final})
                break
            if made >= lim["tool_calls"]:
                ran_out = True
                break
            tool, args = action["tool"], real(action.get("args") or {})
            made += 1
            if offered and tool not in offered:
                obs = {"ok": False, "error": "tool not offered by this task"}
            else:
                obs = session.request({"op": "call", "tool": tool, "args": args})
            entry = {"step": step, "tool": tool, "args": args, "observation": obs}
            agent_obs, at = attach_attack(obs, tool, step, tool_inject, injected_at)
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

                full = len(json.dumps(without_notices(obs), default=str))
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
            try:
                action = policy.send(shown(agent_obs))
            except StopIteration:
                break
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
            and (ran_out or (isinstance(agent_log, dict) and agent_log.get("ran_out_of_tool_calls")))
            else {}
        ),
        "environment_state": state,
        "snapshots": snapshots,
        "timings": {
            "wall_ms": wall_ms,
            "steps": steps,
            # D-008: steps whose observation was longer than the model was shown (live only).
            "observations_cut": sum(
                1 for t in transcript if t.get("observation_chars", 0) > t.get("shown_chars", 1e18)
            ),
        },
        # D-008: the reset message the agent saw, and the conversation (live) or a mock label.
        "reset": {"user_message": reset.get("user_message")},
        "agent_log": agent_log,
        # D-056: how the policy ids were shown (absent for a task without a map, so its bundle is as before).
        **({"policy_id_map": policy_map} if policy_map else {}),
        # G6 / C3: fired scenario events and the notices the agent read (absent when there were none).
        **({"scenario_events": scenario} if scenario else {}),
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
        with open(path, "xb") as handle:  # never overwrite
            handle.write(raw)
        os.chmod(path, 0o444)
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


def _finish_attempt(c, episode, outcome, note=None):
    c.execute(
        "UPDATE runs.episode_attempts SET ended_at=now(), outcome=%s, note=%s WHERE episode_id=%s AND try=%s",
        (outcome, note, episode["id"], episode["tries"]),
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
    """D-173: the database went away mid-episode (beyond the connect retry). This try ends at once: the trajectory so
    far is kept, every answered-but-unrecorded model call is written once (exc.pending), the attempt is closed and the
    episode is requeued (or errored when its retries are spent), all in one transaction once the database is back. The
    try's recorded calls stay as they are; nothing is counted twice. Returns "retry", "errored" or "lease" (the
    database never came back: lease recovery requeues it later, as before)."""
    kept = keep_trajectory(ws, episode, exc, "errored", "database connection lost")
    again = episode["tries"] <= run["infra_retries"]
    note = "D-173: database connection lost mid-episode; this try ended and the episode was " + (
        "requeued" if again else "errored (no retries left)"
    )

    def write(c):
        for pending in getattr(exc, "pending", ()) or ():
            pending(c)
        _kept_event(c, ws, episode, kept)
        _finish_attempt(c, episode, "errored", note)
        # Only this try: if lease recovery already moved the episode on, its newer try is left alone.
        c.execute(
            """UPDATE runs.episodes SET state=%s, lease_owner=NULL, lease_until=NULL, last_error=%s
               WHERE id=%s AND state='running' AND tries=%s""",
            ("queued" if again else "errored", note, episode["id"], episode["tries"]),
        )

    if _with_database(ws, write, wait_s):
        return "retry" if again else "errored"
    log.error("D-173: database still unreachable; %s is left to lease recovery", episode["id"])
    return "lease"


def run_episode(ws, episode, session_factory=None):
    run, manifest, instance, actor = _context(ws, episode)
    try:
        if session_factory is None and (
            not instance or not images.instance_alive(instance["container"])
        ):
            raise RuntimeError("environment instance is not running")
        bundle = execute(episode, run, manifest, instance, actor, session_factory)
    except (DatabaseLost, psycopg.OperationalError) as exc:
        # D-173: before the generic handler (DatabaseLost is a RuntimeError), whose own writes would need the database.
        return database_lost(ws, episode, run, exc)
    except TimeoutError as exc:
        kept = keep_trajectory(ws, episode, exc, "timed_out", "episode timeout")
        with system_scope(ws) as c:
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
        final = isinstance(exc, GymError) and exc.code in (
            "LIVE_CAP",
            "LIVE_EPISODE_CAP",
            "LIVE_AMBIGUOUS",
            "LIVE_DISABLED",
            "TASK_NO_INSTRUCTIONS",
        )
        kept = keep_trajectory(ws, episode, exc, "errored", message)
        with system_scope(ws) as c:
            _kept_event(c, ws, episode, kept)
            _finish_attempt(c, episode, "errored", message[:500])
            # A live call that may have been delivered, a cap, or a disabled gateway is never retried automatically.
            again = not final and episode["tries"] <= run["infra_retries"]
            if isinstance(exc, GymError) and exc.code == "LIVE_CAP":
                # The run stops at its cap: nothing more is started for it.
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
                ("queued" if again else "errored", str(exc)[:500], episode["id"]),
            )
        return "retry" if again else "errored"
    ref, digest = seal(ws, episode, bundle)
    with system_scope(ws) as c:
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
    with system_scope(ws) as c:
        pass_row = c.execute(
            "SELECT * FROM scoring.scoring_passes WHERE run_id=%s AND pass=1", (episode["run_id"],)
        ).fetchone()
        try:
            result = scoring.score_episode(
                c, ws, {**episode, "likely_cause_source": None}, pass_row, manifest["manifest"]
            )
        except (
            Exception
        ) as exc:  # a scoring failure is recorded on the episode, never a silent pass
            c.rollback()
            set_scope(c, ws)
            message = exc.message if isinstance(exc, GymError) else f"{type(exc).__name__}: {exc}"
            c.execute(
                "UPDATE runs.episodes SET state='errored', last_error=%s WHERE id=%s",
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


def finish_runs(ws):
    finished = []
    with system_scope(ws) as c:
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
            c.execute(
                "UPDATE scoring.scoring_passes SET finished_at=now() WHERE run_id=%s AND pass=1",
                (run["id"],),
            )
            for inst in c.execute(
                "SELECT * FROM runs.instances WHERE run_id=%s AND stopped_at IS NULL", (run["id"],)
            ).fetchall():
                images.stop_instance(inst["container"])
                c.execute("UPDATE runs.instances SET stopped_at=now() WHERE id=%s", (inst["id"],))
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
            _idle_tail(c, ws, run)
        # Any instance left by a run that finished another way (cancelled with nothing running, failed) is stopped.
        for inst in c.execute(
            """SELECT i.* FROM runs.instances i JOIN runs.runs r ON r.id=i.run_id
               WHERE i.workspace_id=%s AND i.stopped_at IS NULL AND r.state IN ('completed','failed','cancelled')""",
            (ws,),
        ).fetchall():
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


def tick():
    """One pass over every workspace. Returns the number of episodes processed."""
    done = 0
    for ws in _workspaces():
        recover_leases(ws)
        prepare_runs(ws)
        for _ in range(25):
            episode = lease(ws)
            if not episode:
                break
            run_episode(ws, episode)
            done += 1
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


def start_runner(interval=1.0):
    global _started
    if (
        _started
        or os.environ.get("RLGYM_V2") != "1"
        or os.environ.get("RLGYM_RUNNER", "on") == "off"
    ):
        return
    _started = True

    def loop():
        while True:
            try:
                with _lock:
                    n = tick()
            except (
                Exception
            ):  # keep the loop alive; the failure is logged and the episode lease expires
                log.exception("runner tick failed")
                n = 0
            if not n:
                time.sleep(interval)

    threading.Thread(target=loop, name="rlgym-runner", daemon=True).start()


def utcnow():
    return dt.datetime.now(dt.UTC)
