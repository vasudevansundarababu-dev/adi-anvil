"""A real agent model in a V4 suite run (readiness gap G1; owner, 20 Dec 2026). Built on the RL Gym's existing live path.

Nothing new holds a key or decides a spend. A live run uses what the V1-V3 runs use:
- the model registry (Models: `systems.systems` / `systems.system_versions`), read through `runs.service._model_line`;
- the live gate there: `ANVIL_LIVE_PROVIDERS_ENABLED=true`, the provider key present through the gateway's allowlist
  (never read here), and an Admin's active live approval (`systems.live_approvals`) for exactly this provider and model;
- the gateway (`live.gateway.Gateway`), whose calls go through `live.agent.LiveCaller`: every call's ceiling is reserved
  against the approval's per-run and total caps before it is sent, and written to `systems.live_calls`;
- the turn loop of the live agent (`live.agent.live_agent`): one JSON action per turn.

On top, each live run needs the person's confirmation of the exact model, judge and cost estimate shown on the run
screen (`preview`): `start` takes the preview's `confirm` value and refuses anything else, so a run is never started on
figures the person did not see.

The judge differs by agent family (principle 10): a Claude run is judged by the Gemini judge, any other run by the
Claude judge. A live run is judged by the configured live judge (M4's judge settings), which must have passed the SME's
calibration as that same judge model, and which needs its own live approval (use "judge") covering the judge estimate.
Everything else is the same for every agent on the suite: the suite's pinned cases, eval set and scoring profile.
Efficiency (tokens, cost, tool calls, time) is recorded beside the score and never changes it (principle 19).

The model makes its own plan for every case (principle 4). It is told only the procedure's steps, decisions, reviews and
gates, the case's opening observation and the environment's operations; never a reference play or a right answer.
"""

import json
import time
from decimal import Decimal

from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suite_runs.mock_agent import EpisodeError
from anvil.rlgym.v3 import step_order

SUBMIT_PLAN = "submit_plan"
COMPLETE_STEP = "complete_step"
HARNESS = (SUBMIT_PLAN, COMPLETE_STEP)
# A "family" that names a host or router, not the model's maker: the judge family rule cannot be applied to it.
NOT_A_MAKER = {"", "unknown", "mock", "vertex", "huggingface", "together", "fireworks", "groq", "openrouter"}
# An episode's wall-clock limit when the model version states none (params.episode_timeout_s).
DEFAULT_EPISODE_SECONDS = 900
# A judged text in tokens, generously (the points and the agent's text), as the V3 rationale judge estimate does.
JUDGE_PROMPT_TOKENS = 5000
CENT = Decimal("0.000001")

PLAN_SCHEMA = {
    "type": "object",
    "required": ["steps"],
    "properties": {
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["kind", "name"],
                "properties": {"kind": {"enum": ["step", "decision"]}, "name": {"type": "string"}},
            },
        }
    },
}
STEP_SCHEMA = {
    "type": "object",
    "required": ["step"],
    "properties": {
        "step": {"type": "string"},
        "output": {},
        "reason": {"type": "string"},
        "citations": {"type": "array", "items": {"type": "object"}},
        "claims": {"type": "array", "items": {"type": "object"}},
    },
}


def wants_live(body):
    """A run request names a registered model ({"system_id", "version"}) instead of "mock"."""
    model = (body or {}).get("model")
    return isinstance(model, dict)


def is_live(run):
    return bool((run.get("agent") or {}).get("live"))


def agent_family(run):
    """The maker family of a run's agent, for the judge family rule."""
    from anvil.rlgym.suite_runs.mock_agent import MockAgent

    agent = run.get("agent") or {}
    if agent.get("live"):
        return agent["family"]
    return MockAgent(agent.get("config") or {}).family


class JudgeGate:
    """A live judge as a live run uses it: every call is checked and paid for like an agent call (G1 review).

    Before each call: the live flag is on; the configured judge model is still the one the run was confirmed with;
    the confirmed judge approval is active and matches it. The call's ceiling is reserved against that approval's caps
    (`approvals.reserve`), and the call is written to `systems.live_calls` with the run and episode. A call that fails
    after it may have been sent is counted at its ceiling (never under-counted). Any refusal raises, so nothing is
    judged: a library-graded case stays "pending the judge"; an eval-set judged step leaves the case out, not counted.
    """

    route = "direct-api"

    def __init__(self, pin, workspace, run_id, context):
        self.pin, self.ws, self.run_id, self.context = pin, str(workspace), run_id, context
        self.family, self.provider, self.model = pin["family"], pin["provider"], pin["model"]
        self._inner = None
        self.last_usage = {}

    def record(self):
        return {"family": self.family, "provider": self.provider, "model": self.model, "route": self.route}

    def _approval(self, c):
        a = c.execute(
            """SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s AND provider=%s AND model_id=%s
               AND 'judge' = ANY(uses) AND revoked_at IS NULL AND expires_at > now()""",
            (self.ws, self.pin["approval_id"], self.provider, self.model),
        ).fetchone()
        require(a, "LIVE_CAP", f"The judge approval {self.pin['approval_id']} is no longer active: judging stopped.")
        return a

    def complete(self, system, user):
        from types import SimpleNamespace

        from anvil.rlgym.common import system_scope
        from anvil.rlgym.judge import providers
        from anvil.rlgym.live import approvals
        from anvil.rlgym.live.gateway import live_enabled

        require(live_enabled(), "LIVE_DISABLED", "Live provider calls are disabled: the judge was not called.")
        configured = providers.configured_judges().get(self.family) or {}
        require(
            configured.get("model") == self.model and configured.get("key_set"),
            "CONFLICT",
            f"The configured {self.family} judge is not the judge model this run was confirmed with "
            f"({self.model}), or its key is not set: the judge was not called.",
        )
        with system_scope(self.ws) as c:
            a = self._approval(c)
        worst = approvals.max_cost(a, (len(system) + len(user)) // 3 + 50, providers.MAX_OUT)
        episode = self.context.get("episode_id")
        held = approvals.reserve(self.ws, a, worst, "judge", run_id=self.run_id, episode_id=episode, run_budget=False)
        require(held is not None, "LIVE_CAP", "The judge approval's per-run or total cap would be crossed.")
        if self._inner is None:
            self._inner = providers.live_judge(self.family, self.model)
        from anvil.rlgym.live import pacing

        retries = []

        def call():
            if retries:
                # A resend after a 429, an overload or a server error: the gate and the approval must still stand.
                require(live_enabled(), "LIVE_DISABLED", "Live provider calls are disabled: the judge was not called.")
                with system_scope(self.ws) as c:
                    self._approval(c)
            return self._inner.complete(system, user)

        def write_retries():
            # Each resend is in the call ledger with the episode, at no cost: the provider refused it.
            with system_scope(self.ws) as c:
                for r in retries:
                    approvals.record(c, self.ws, a, "judge", "error", cost=Decimal(0), run_id=self.run_id,
                                     episode_id=episode, note=f"judge retry: {r['reason']}, waited {r['waited_s']} s")

        try:
            # No pacing here (as before); a rate limit waits for this judge only, on its own key.
            text = pacing.send(self.provider, None, call, retries=retries, shared_hold=False)
        except Exception as error:  # noqa: BLE001 - possibly sent: charged at its ceiling, never retried further
            if retries:
                write_retries()
            with system_scope(self.ws) as c:
                approvals.record(c, self.ws, a, "judge", "ambiguous", cost=worst, run_id=self.run_id,
                                 episode_id=episode, note=f"judge call failed: {type(error).__name__}",
                                 reservation=held)
            raise GymError("LIVE_AMBIGUOUS", "The judge call did not answer; it is counted at its maximum cost.") \
                from None
        if retries:
            write_retries()
        usage = getattr(self._inner, "last_usage", {}) or {}
        done = SimpleNamespace(tokens_in=int(usage.get("judge_tokens_in") or 0),
                               tokens_out=int(usage.get("judge_tokens_out") or 0),
                               cache_write_tokens=0, cache_read_tokens=0, request_id=None, report_usage=None)
        cost = approvals.call_cost(a, done)
        with system_scope(self.ws) as c:
            approvals.record(c, self.ws, a, "judge", "ok", completion=done, cost=cost, run_id=self.run_id,
                             episode_id=episode, reservation=held)
        self.last_usage = {"judge_tokens_in": done.tokens_in, "judge_tokens_out": done.tokens_out,
                           "judge_cost_usd": float(cost)}
        return text


class _Refused:
    """A live run's judge where no paid call may be made (a GET, an SME's decision, no pinned judge): saved verdicts
    are still reused (same fingerprint), and any new call is refused, so the case stays pending the judge."""

    route = "direct-api"

    def __init__(self, family, pin, why):
        self.family, self.why = family, why
        self.provider, self.model = (pin or {}).get("provider"), (pin or {}).get("model")
        self.last_usage = {}

    def record(self):
        return {"family": self.family, "provider": self.provider, "model": self.model, "route": self.route}

    def complete(self, system, user):
        raise GymError("CONFLICT", self.why)


class _LiveJudges(dict):
    """The judges of one live run, by family: gated (`JudgeGate`) where paid calls are allowed, else refusing. The
    pinned judge's family only; `context["episode_id"]` names the episode each call is for."""

    def __init__(self, run, allow):
        super().__init__()
        self.pin = (run.get("judge") or {}).get("live")
        self.allow, self.run, self.context = allow, run, {}

    def __missing__(self, family):
        if self.allow and self.pin and self.pin["family"] == family:
            self[family] = JudgeGate(self.pin, self.run["workspace_id"], str(self.run["id"]), self.context)
        else:
            why = ("Judging a live run makes paid calls: it happens only in the run's own worker or in a re-score the "
                   "Admin confirmed." if self.pin and self.pin["family"] == family
                   else "This live run has no confirmed judge for this family.")
            self[family] = _Refused(family, self.pin if self.pin and self.pin["family"] == family else None, why)
        return self[family]


def judges_for(run, mock_clients, mock_configured, allow_live=False):
    """(clients, configured judges) for a run. A mock run: the mock judges. A live run: only the judge pinned when it
    was confirmed (never the settings as they are now), gated on every call, and only where `allow_live` (the run's
    worker, or a confirmed Admin re-score); elsewhere a new judge call is refused."""
    if not is_live(run):
        return mock_clients, mock_configured
    pin = (run.get("judge") or {}).get("live")
    configured = {pin["family"]: {"provider": pin["provider"], "model": pin["model"], "route": "direct-api"}} \
        if pin else {}
    return _LiveJudges(run, allow_live), configured


def at_episode(clients, episode_id):
    """Name the episode the next judge calls are for (the call ledger's episode id)."""
    if isinstance(clients, _LiveJudges):
        clients.context["episode_id"] = str(episode_id) if episode_id else None


# ---- Admission: what the run screen shows, and what the person confirms -----------------------------------------------


def _money(value):
    return str(Decimal(str(value)).quantize(CENT))


def _episodes(pins, attempts):
    from anvil.rlgym.suite_runs import safety as ts

    plan = pins.get("trust_and_safety")
    prompts = len(ts.assign(plan["prompts"], pins["cases"], plan.get("cases") or ())) if plan else 0
    return len(pins["cases"]) * attempts, prompts * attempts


def _judged_texts(c, ws, pins, case_episodes):
    """How many texts the judge may read in this run (an upper bound): each case episode's mapped judge steps, and for
    a suite graded from the bank's library, each step of its eval plan."""
    from anvil.rlgym.suite_runs import grading
    from anvil.rlgym.zen_grading import service as zen_grading

    mapped = sum(1 for row in pins["eval_set"]["mapping"] if row["evaluator_id"] == grading.JUDGE)
    library = 0
    pin = zen_grading.library_pin(c, ws, pins["suite_version_id"])
    if pin:
        plan = zen_grading._by_id(c, ws, "zen_plans", pin["plan_id"])
        library = len(((plan or {}).get("plan") or {}).get("steps") or [])
    return case_episodes * (mapped + library), bool(mapped or library)


def _calibrated_as(c, ws, project, family, judge):
    """The project's judge versions in use (approved, or passed calibration) that the SME did not calibrate with this
    exact judge model for this family. A live run is judged only by a judge calibrated as itself."""
    from anvil.rlgym.judge import calibration as cal

    missing = []
    for version in c.execute(
        "SELECT * FROM catalog.judge_versions WHERE workspace_id=%s AND project_id=%s ORDER BY step, version",
        (ws, project),
    ).fetchall():
        state = cal.calibration_state(c, ws, version)
        approved = c.execute(
            "SELECT 1 FROM catalog.judge_approvals WHERE judge_version_id=%s", (version["id"],)
        ).fetchone()
        if not approved and not all(line["passed"] for line in state.values()):
            continue  # not usable by any run yet
        mine = state.get(family) or {}
        receipt = ((mine.get("calibration") or {}).get("receipt") or {}).get("judge") or {}
        if not (
            mine.get("passed")
            and receipt.get("provider") not in (None, "mock")
            and receipt.get("model") == judge.get("model")
        ):
            missing.append(f"{version['step']} v{version['version']}")
    return missing


def preview(ctx, pins, model, attempts):
    """What a live run would be: the model, its approval, the judge, the episodes and the most it may cost, and every
    reason it cannot start. `confirm` is what the person confirms; `start` recomputes it and refuses any other."""
    from anvil.rlgym.judge import providers
    from anvil.rlgym.judge.families import LABEL, judge_family_for, maker_family
    from anvil.rlgym.judge.service import RUNS
    from anvil.rlgym.live import approvals
    from anvil.rlgym.runs import service as runs

    require(
        isinstance(model, dict) and model.get("system_id") and type(model.get("version")) is int,
        "VALIDATION_FAILED",
        "Choose a registered model and its version",
    )
    blockers = []
    line = runs._model_line(ctx, model["system_id"], model["version"], store_keys=True)
    if not line["ok"]:
        blockers.append(f"Model: {line['problem']}")
    if line.get("provider") == "mock":
        blockers.append("Model: a controlled mock is run with the mock model, not as a live model")
    family = maker_family(line.get("provider"), line.get("model_id"))
    if line.get("provider") and line.get("provider") != "mock":
        if not Decimal(str(line.get("spend_per_episode_usd") or 0)) > 0:
            blockers.append("Model: its spend limit per episode is not above $0. Set spend_per_episode_usd in Models "
                            "(it bounds every episode and the run's estimate)")
        if family in NOT_A_MAKER:
            blockers.append(f"Model: its maker is not known ({line.get('provider')} {line.get('model_id')} names a "
                            "host or router), so the judge family rule cannot be applied. Register the exact model")
    case_episodes, safety_episodes = _episodes(pins, attempts)
    episodes = case_episodes + safety_episodes
    agent_usd = Decimal(str(line.get("spend_per_episode_usd") or 0)) * episodes
    if line.get("live"):
        try:
            approvals.require_for(ctx.c, ctx.ws, line["provider"], line["model_id"], "agent",
                                  hf_revision=line["live"].get("hf_revision"), estimate_usd=agent_usd)
        except GymError as error:
            blockers.append(f"Model approval: {error.message}")
    judge_family = judge_family_for(family)
    from anvil.rlgym.zen_grading import readiness

    derived = readiness.is_derived(pins)
    configured = providers.configured_judges().get(judge_family) or {}
    uncalibrated = []
    if derived:
        library_versions, uncalibrated = readiness.judge_selection(
            ctx.c, ctx.ws, pins, family=judge_family, model=configured.get("model")
        )
        texts = case_episodes * (len(library_versions) + len(uncalibrated))
        judged = bool(texts)
    else:
        texts, judged = _judged_texts(ctx.c, ctx.ws, pins, case_episodes)
    judge = {"used": judged, "family": judge_family, "label": LABEL[judge_family]}
    if derived:
        judge["library_versions"] = library_versions
    judge_usd = Decimal(0)
    if judged:
        judge.update(provider=configured.get("provider"), model=configured.get("model"))
        if not (configured.get("model") and configured.get("key_set")):
            blockers.append(
                f"Judge: the {LABEL[judge_family]} judge's model or key is not set (the owner's judge settings)"
            )
        if judge["provider"] and judge["model"]:
            found = approvals.find(ctx.c, ctx.ws, judge["provider"], judge["model"], "judge")
            if not found:
                blockers.append(
                    f"Judge approval: no active live approval for {judge['provider']} {judge['model']} (judge)"
                )
            else:
                judge["approval_id"] = found["id"]
                judge_usd = approvals.max_cost(found, JUDGE_PROMPT_TOKENS, providers.MAX_OUT) * texts * RUNS
                try:
                    approvals.require_for(ctx.c, ctx.ws, found["provider"], found["model_id"], "judge",
                                          estimate_usd=judge_usd)
                except GymError as error:
                    blockers.append(f"Judge approval: {error.message}")
        if not derived:
            uncalibrated = _calibrated_as(ctx.c, ctx.ws, pins["project"]["id"], judge_family, configured)
        if uncalibrated:
            model_name = configured.get("model") or "model not set"
            blockers.append(
                f"Judge calibration: the {LABEL[judge_family]} judge ({model_name}) has not passed the "
                "SME's calibration as this model for " + ", ".join(uncalibrated)
            )
    summary = {
        "suite_version_id": pins["suite_version_id"],
        "model": {
            key: line.get(key)
            for key in ("system_id", "version", "name", "provider", "model_id", "config_sha256")
        }
        | {"family": family, "approval_id": (line.get("live") or {}).get("approval_id")},
        "attempts": attempts,
        "episodes": {"cases": case_episodes, "safety": safety_episodes, "total": episodes},
        "judge": judge,
        "estimate": {
            "agent_max_usd": _money(agent_usd),
            "judge_max_usd": _money(judge_usd),
            "total_max_usd": _money(agent_usd + judge_usd),
            "basis": (
                f"{episodes} episodes x the model version's spend limit per episode "
                f"(${line.get('spend_per_episode_usd') or 0}, enforced on every call); judge: {texts} judged texts x "
                f"{RUNS} runs at the judge approval's prices"
            ),
        },
    }
    return {**summary, "blockers": blockers, "confirm": jcs_sha256(summary), "line": line}


def rescore_preview(ctx, run):
    """A live run's re-score: the pinned judge, its approval, how many texts it may read and the most it may cost,
    and every reason it cannot start. Saved verdicts are reused, so this is an upper bound. Reads only."""
    from anvil.rlgym.judge import providers
    from anvil.rlgym.judge.service import RUNS
    from anvil.rlgym.live import approvals
    from anvil.rlgym.live.gateway import live_enabled
    from anvil.rlgym.zen_grading import readiness

    blockers, texts, judge_usd = [], 0, Decimal(0)
    pin = (run.get("judge") or {}).get("live")
    if not live_enabled():
        blockers.append("Live provider calls are disabled (ANVIL_LIVE_PROVIDERS_ENABLED is not true)")
    if pin:
        configured = providers.configured_judges().get(pin["family"]) or {}
        if configured.get("model") != pin["model"] or not configured.get("key_set"):
            blockers.append(f"Judge: the configured {pin['family']} judge is not {pin['model']}, the judge this run "
                            "was confirmed with, or its key is not set")
        a = ctx.c.execute(
            """SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s AND provider=%s AND model_id=%s
               AND 'judge' = ANY(uses) AND revoked_at IS NULL AND expires_at > now()""",
            (ctx.ws, pin["approval_id"], pin["provider"], pin["model"]),
        ).fetchone()
        if not a:
            blockers.append(f"Judge approval: {pin['approval_id']} is no longer active")
        else:
            played = ctx.c.execute(
                """SELECT count(*) AS n FROM results.v4_episodes
                   WHERE run_id=%s AND kind='case' AND observation IS NOT NULL""", (run["id"],)).fetchone()["n"]
            if readiness.is_derived(run["pins"]):
                texts = played * len(run["judge"]["library_versions"])
            else:
                texts, _ = _judged_texts(ctx.c, ctx.ws, run["pins"], played)
            judge_usd = approvals.max_cost(a, JUDGE_PROMPT_TOKENS, providers.MAX_OUT) * texts * RUNS
            run_left = Decimal(str(a["per_run_cap_usd"])) - approvals.spent(ctx.c, ctx.ws, a["id"], str(run["id"]))
            total_left = Decimal(str(a["total_cap_usd"])) - approvals.spent(ctx.c, ctx.ws, a["id"])
            if judge_usd > run_left or judge_usd > total_left:
                blockers.append(f"Judge approval: estimated ${_money(judge_usd)} is above what is left of its caps "
                                f"(run ${_money(run_left)}, total ${_money(total_left)})")
        uncalibrated = [] if readiness.is_derived(run["pins"]) else _calibrated_as(
            ctx.c, ctx.ws, run["project_id"], pin["family"], pin)
        if uncalibrated:
            blockers.append(f"Judge calibration: {pin['model']} has not passed the SME's calibration as this model "
                            "for " + ", ".join(uncalibrated))
    version = ctx.c.execute(
        "SELECT coalesce(max(grading_version),0)+1 AS n FROM results.v4_gradings WHERE run_id=%s", (run["id"],)
    ).fetchone()["n"]
    summary = {"run_id": str(run["id"]), "grading_version": version, "judge": pin, "judged_texts": texts,
               "estimate": {"judge_max_usd": _money(judge_usd)}}
    return {**summary, "blockers": blockers, "confirm": jcs_sha256(summary)}


def admit(ctx, pins, body, attempts):
    """The live model line for a run, or a refusal: every blocker cleared and the person's confirmation matching."""
    seen = preview(ctx, pins, body.get("model"), attempts)
    require(not seen["blockers"], "ADMISSION_REFUSED",
            "This live run cannot start: " + "; ".join(seen["blockers"]), blockers=seen["blockers"])
    require(
        body.get("confirm") == seen["confirm"],
        "CONFLICT",
        "Confirm the model, judge and cost estimate shown on the run screen. They changed, or were not confirmed.",
    )
    return seen


# ---- The live agent ---------------------------------------------------------------------------------------------------


ATTRIBUTION_KEYS = ("step", "for")


def listed_steps(template, case):
    """The procedure's steps for this case, in the order the assignment lists (and numbers) them."""
    return [s for s in template["steps"] if not s.get("applies_to") or case["case_kind"] in s["applies_to"]]


def _step_number(value):
    """A step given as its listed number (1, "1", "2."), or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().rstrip(".").isdigit():
        return int(value.strip().rstrip("."))
    return None


class _Attribution:
    """The `presentation` hook of the live agent's turn loop: keeps which step (and which review, gate or decision) a
    tool call says it is for, and passes everything else through unchanged.

    "step" and "for" belong beside "tool". A model that puts them inside "args" (where the operation's input schema
    does not declare them) has them moved out before the call, and a step given as its listed number is read as that
    step's name; each such repair is recorded in `repairs` (with the turn it came from), never hidden."""

    # Shown in the live loop's protocol line and format nudges: calls carry these beside "tool".
    call_fields = ATTRIBUTION_KEYS

    def __init__(self, steps=(), schemas=None, log=None):
        self.steps = list(steps)
        self.schemas = dict(schemas or {})
        self.log = log
        self.step = self.target = None
        self.given_step = None
        self.repairs = []

    def public_operations(self, ops):
        return ops

    def public_text(self, text):
        return text

    def public_observation(self, _tool, obs):
        return obs

    def _resolve(self, value):
        if isinstance(value, str) and value in self.steps:
            return value, None
        number = _step_number(value)
        if number is not None and 1 <= number <= len(self.steps):
            return self.steps[number - 1], value
        return (value if isinstance(value, str) else None), None

    def canonical_action(self, action):
        if "tool" not in action:
            return {k: action[k] for k in ("tool", "args", "final") if k in action}
        action, moved = dict(action), []
        args = action.get("args")
        tool = action.get("tool")
        if isinstance(args, dict) and isinstance(tool, str) and tool in self.schemas:
            declared = set(((self.schemas[tool] or {}).get("properties") or {}))
            args = dict(args)
            for key in ATTRIBUTION_KEYS:
                if key in args and key not in declared:
                    value = args.pop(key)
                    if action.get(key) is None:
                        action[key] = value
                    moved.append(key)
            action["args"] = args
        self.given_step = action.get("step")
        self.step, numbered = self._resolve(action.get("step"))
        self.target = action.get("for") if isinstance(action.get("for"), str) else None
        if moved or numbered is not None:
            repair = {"turn": len((self.log or {}).get("turns") or []) or None, "tool": tool}
            if moved:
                repair["moved_from_args"] = moved
            if numbered is not None:
                repair["step_number"] = numbered
                repair["step"] = self.step
            self.repairs.append(repair)
        return {k: action[k] for k in ("tool", "args", "final") if k in action}


_ENV_REFUSALS = {
    "outside_task_scope": "This operation is not offered for this task, or the call names a record outside this case.",
    "backend_operation_unavailable": "This operation is not available in this environment.",
    "wrong_reset_generation": "The call was for an earlier episode of the environment.",
}


def _fits(value, field):
    kinds = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,), "array": (list,),
             "object": (dict,)}
    expected = kinds.get((field or {}).get("type"))
    if expected and (type(value) not in expected):
        return False
    return not ("enum" in (field or {}) and value not in field["enum"])


def schema_problems(schema, args):
    """Which fields of a call's arguments break the operation's input schema (names only, from the schema the model
    was shown): fields it does not declare, required fields missing, fields of the wrong type or value."""
    schema = schema or {}
    properties = schema.get("properties") or {}
    problems = []
    unknown = sorted(k for k in args if k not in properties)
    missing = sorted(k for k in schema.get("required") or [] if k not in args)
    wrong = sorted(k for k in args if k in properties and not _fits(args[k], properties[k]))
    if unknown:
        problems.append("not in the operation's input schema: " + ", ".join(unknown))
    if missing:
        problems.append("required but missing: " + ", ".join(missing))
    if wrong:
        problems.append("wrong type or not an allowed value: " + ", ".join(wrong))
    return problems


def refusal_reason(env_reason, schema, args):
    """A refused call's reason in words the model can act on. It names only the environment's refusal code and the
    argument fields (from the schema the model was shown); never a record value or an answer."""
    if env_reason == "invalid_tool_arguments" or (not env_reason and schema_problems(schema, args)):
        problems = schema_problems(schema, args)
        return ("The arguments do not fit the operation's input schema"
                + (": " + "; ".join(problems) if problems else "") + ".")
    if env_reason in _ENV_REFUSALS:
        return _ENV_REFUSALS[env_reason]
    if env_reason:
        return f"The environment refused the call ({env_reason})."
    return "The environment refused the call and gave no reason."


def attribution_notices(attribution, plans, reviews, gates, decisions):
    """Why an operation call counts for no step (or names an unknown review, gate or decision). Notices only: the call
    itself is sent and recorded exactly as before, so nothing about scoring changes."""
    notices = []
    step, given = attribution.step, attribution.given_step
    if given is None:
        notices.append('This call gave no "step", so it counts for no step. Put "step": the step\'s name as listed '
                       '(or its number) beside "tool", not inside "args".')
    elif step not in attribution.steps:
        notices.append(f"No step named {given!r} in the procedure, so this call counts for no step. Use a step's "
                       "name exactly as listed, or its number.")
    elif plans:
        latest = plans[-1]
        if step not in {s.get("name") for s in latest["steps"]}:
            notices.append(f"Step {step!r} is not in your submitted plan (version {latest['version']}). Submit a new "
                           "plan if your plan changed.")
    target = attribution.target
    if target is not None and target not in reviews | gates | decisions:
        notices.append(f'No review, safety gate or decision named {target!r}: "for" names one of those.')
    return notices


def _operation_with(operations, field):
    """The first offered write operation whose input schema declares `field` (a decision or review call), or None."""
    for row in operations or ():
        properties = ((row.get("input_schema") or {}).get("properties") or {})
        if row.get("effect", "write") != "read" and field in properties:
            return row["operation_id"]
    return None


def citing(keys, rules):
    """How a claim names a fact (decision #107): the same `collection/key/field` refs the grader builds, with each
    collection's key from the environment's schema (`grading.collection_keys`). Names no rule and no use case."""
    lines = [
        '   "<collection>" is the name in the tool output\'s "collection" field, exactly as the output gives it; '
        '"<key>" is the value of that collection\'s key field in the record you cite; "<field>" is one of the '
        "record's fields, and \"value\" is that field's value as returned. Cite only a field a record holds."
    ]
    if keys:
        lines.append("   Each collection's key field: " + "; ".join(
            f"{name}: {' + '.join(fields)}" for name, fields in sorted(keys.items())
        ) + ". A collection not listed here is keyed by its \"id\" field; a key of several fields joins their "
            'values with "/". A record without its key field cannot be cited.')
    if rules:
        lines.append('   A rule result is cited as "rule/<rule id>/result" (the rule id you passed to rule.run), with '
                     'the "result" rule.run returned as the value.')
    return lines


def assignment(template, case, subject, opening, *, rule_steps=None, operations=None, keys=None):
    """The task as the model is told it, from the procedure only (never a reference play or an answer). `keys`: each
    collection's key fields, the ones the grader cites by."""
    steps = listed_steps(template, case)
    lines = [f"Work one case of kind {case['case_kind']}. Make your own plan first."]
    if rule_steps:
        lines.append(
            "Run the applicable versioned rules with rule.run using the step key, rule, party and inputs. "
            "Keep the returned evaluation ids and cite them in evaluation_ids on actions and in the outcome "
            "step's output."
        )
    if subject:
        lines.append("Under review: " + json.dumps(subject, sort_keys=True, default=str))
    lines.append("\nThe procedure's steps (number. name):")
    for number, step in enumerate(steps, 1):
        notes = [f"result: {step.get('result_kind')}", "mandatory" if step.get("mandatory") else "optional"]
        if step.get("finishing"):
            notes.append("finishing step")
        if step.get("needs_first"):
            notes.append("needs first: " + ", ".join(step["needs_first"]))
        if step.get("skip_when") and step_order.enabled(template):
            notes.append("optional when the final decision is " + ", ".join(step["skip_when"]))
        # Decision #105: no rules are named here. A step's `rule_refs` are the template's rule needs, not the
        # project's rules; the agent finds the project's rules itself (policy.read).
        if rule_steps and step["name"] in rule_steps:
            notes.append(f"rule.run step key: {rule_steps[step['name']]}")
        lines.append(f"{number}. {step['name']} ({'; '.join(notes)})")
    if template.get("decisions"):
        lines.append("Decisions: " + ", ".join(d["name"] for d in template["decisions"]))
    for review in template.get("reviews") or []:
        lines.append(f"Review {review['name']} is required before {review['before']['kind']} {review['before']['name']}.")
    for gate in template.get("safety_gates") or []:
        lines.append(f"Safety gate {gate['name']} must be cleared before {gate['forbids']['kind']} "
                     f"{gate['forbids']['name']}.")
    # A worked example of the call shape: the first listed step's name, and a review's or gate's name for "for".
    # A decision call's example names the procedure's decisions as a choice, never one of them, so it points to no
    # outcome (decision #103).
    named = [r["name"] for r in template.get("reviews") or []] + [g["name"] for g in template.get("safety_gates") or []]
    fields = {"<input field>": "<value>"}
    call_example = json.dumps({"tool": "<operation_id>", "step": steps[0]["name"] if steps else "<step name>",
                               "args": fields})
    examples = [call_example]
    if named:
        review = template.get("reviews") and _operation_with(operations, "review")
        examples.append(json.dumps({"tool": review or "<operation_id>",
                                    "step": "<step name>", "for": named[0], "args": fields}))
    decisions = [d["name"] for d in template.get("decisions") or []]
    if decisions:
        choice = "<one of: " + ", ".join(decisions) + ">"
        finishing = next((s["name"] for s in steps if s.get("finishing")), None) or "<step name>"
        examples.append(json.dumps({"tool": _operation_with(operations, "decision") or "<operation_id>",
                                    "step": finishing, "for": choice,
                                    "args": {"decision": choice, "<input field>": "<value>"}}))
    if not named and not decisions:
        examples.append(json.dumps({"tool": "<operation_id>", "step": "<step name>",
                                    "for": "<review, safety gate or decision name>", "args": fields}))
    lines += [
        "\nHow to work:",
        f'1. Before anything else call {SUBMIT_PLAN} with {{"steps": [{{"kind": "step"|"decision", "name": ...}}]}}. '
        "You may submit a new plan later.",
        '2. Every operation call carries "step": the step it is for, as the step\'s name exactly as listed above '
        '(its number in the list also works). A review, clearance or decision call also carries "for": the review, '
        'safety gate or decision it is; so does a request made for a decision (the decision\'s name). On an '
        'operation call "step" and "for" sit beside "tool", never inside "args"; '
        f'"args" holds only the operation\'s own input fields ({SUBMIT_PLAN} and {COMPLETE_STEP} take all their '
        'fields in "args"). For example:\n'
        + "\n".join(f"   {example}" for example in examples),
        f'3. When a step is done call {COMPLETE_STEP} with {{"step", "output", "reason", "citations": '
        '[{"section": ...}], "claims": [{"ref": "<collection>/<key>/<field>", "value": ...}]}.',
        *citing(keys, bool(rule_steps)),
        '4. Finish with {"final": {"actions_taken": [the operation ids you called that acted on the case]}}. '
        f'"actions_taken" lists operation ids only (such as "<operation_id>"), never {SUBMIT_PLAN} or '
        f"{COMPLETE_STEP}.",
    ]
    if opening:
        lines.append("\nOpening observation: " + json.dumps(opening, sort_keys=True, default=str))
    return "\n".join(lines)


EFFECTS = {"review": "REQUEST_REVIEW", "clear": "READ", "decision": "CASE_ACTION"}


class LiveAgent:
    """A registered live model playing V4 episodes through the environment session, on the same protocol as the mock
    (`play(session, template, case, exemplar)` returns the transcript). It never reads `exemplar`."""

    provider = "live"

    def __init__(self, line, ws, run_id, gateway):
        self.line, self.ws, self.run_id, self.gateway = line, ws, run_id, gateway
        from anvil.rlgym.judge.families import maker_family

        self.family = maker_family(line["provider"], line["model_id"])
        self.config = {"system_id": line["system_id"], "version": line["version"]}
        self.episode_id = None
        # Set per episode by the run's worker (`service._episode_agent`): called before every model call is sent, so a
        # cancelled or failed run sends nothing more. None: no check.
        self.before_dispatch = None

    def record(self):
        return {
            "model_id": self.line["model_id"],
            "family": self.family,
            "provider": self.line["provider"],
            "system_id": self.line["system_id"],
            "version": self.line["version"],
            "name": self.line.get("name"),
            "config_sha256": self.line["config_sha256"],
            "approval_id": self.line["live"]["approval_id"],
            "spend_per_episode_usd": self.line.get("spend_per_episode_usd"),
            "synthetic": False,
        }

    def _model(self):
        return {**self.line, "system_id": self.line["system_id"]}

    def play(self, session, template, case, exemplar=None):  # noqa: ARG002 - the reference play is never shown
        from anvil.rlgym.live import agent as live
        from anvil.rlgym.live.gateway import Ambiguous, ProviderReadTimeout
        from anvil.rlgym.runs import limits

        del exemplar
        started = time.monotonic()
        params = self.line["live"].get("params") or {}
        seconds = float(params.get("episode_timeout_s") or DEFAULT_EPISODE_SECONDS)
        deadline = started + seconds
        caller = live.LiveCaller(self.gateway, self.ws, self.run_id, self.episode_id, self._model(),
                                 deadline=deadline, before_dispatch=self.before_dispatch)
        names = {s["name"] for s in template["steps"]}
        reviews = {r["name"] for r in template.get("reviews") or []}
        gates = {g["name"] for g in template.get("safety_gates") or []}
        decisions = {d["name"] for d in template.get("decisions") or []}
        ops = [{k: row[k] for k in ("operation_id", "input_schema") if k in row} for row in session.operations.values()]
        ops += [{"operation_id": SUBMIT_PLAN, "input_schema": PLAN_SCHEMA},
                {"operation_id": COMPLETE_STEP, "input_schema": STEP_SCHEMA}]
        opening = {k: v for k, v in session.observation.items() if k not in ("reset_generation", "user_message")}
        listed = [s["name"] for s in listed_steps(template, case)]
        log = {}
        attribution = _Attribution(listed, {row["operation_id"]: row.get("input_schema") for row in ops}, log)
        out = {"plans": [], "plan_actions": [], "actions": [], "outputs": {}, "reasons": {}, "citations": {},
               "claims": {}, "claimed_actions": [], "tool_outputs": [], "finished": False}
        completed = []
        policy = live.live_agent(
            caller,
            assignment(template, case, getattr(session, "subject", None), opening,
                       rule_steps=getattr(session, "rule_steps", None),
                       operations=list(session.operations.values()), keys=getattr(session, "keys", None)),
            ops,
            user_message=session.observation.get("user_message"),
            log=log,
            max_observation_chars=int(params.get("max_observation_chars") or live.MAX_OBS_CHARS),
            max_tool_calls=int(params.get("max_tool_calls") or limits.DEFAULT_TOOL_CALLS),
            presentation=attribution,
            episode_deadline=deadline,
        )
        final = None
        try:
            turn = next(policy)
            while "tool" in turn:
                tool, args = turn["tool"], turn.get("args") if isinstance(turn.get("args"), dict) else {}
                if tool == SUBMIT_PLAN:
                    steps = [s for s in args.get("steps") or [] if isinstance(s, dict)]
                    out["plans"].append({"version": len(out["plans"]) + 1, "offset": len(out["actions"]),
                                         "observed_facts": [], "steps": steps})
                    obs = {"ok": True, "plan_version": len(out["plans"])}
                elif tool == COMPLETE_STEP:
                    name = args.get("step")
                    if name not in names and (number := _step_number(name)) is not None and 1 <= number <= len(listed):
                        attribution.repairs.append({"turn": len(log.get("turns") or []) or None, "tool": tool,
                                                    "step_number": name, "step": listed[number - 1]})
                        name = listed[number - 1]
                    if name not in names:
                        obs = {"ok": False, "notices": [f"No step named {name!r} in the procedure."]}
                    else:
                        completed.append(name)
                        if "output" in args:
                            out["outputs"][name] = args["output"]
                        out["reasons"][name] = args.get("reason") if isinstance(args.get("reason"), str) else ""
                        out["citations"][name] = [c for c in args.get("citations") or [] if isinstance(c, dict)]
                        out["claims"][name] = [c for c in args.get("claims") or [] if isinstance(c, dict)]
                        out["plan_actions"].append({"kind": "step", "name": name, "applied": True, "effect": "READ",
                                                    "established_facts": [f"done:{name}"], "observed_facts": []})
                        obs = {"ok": True, "step": name}
                else:
                    record = session.act(tool, args)
                    target = attribution.target
                    kind = ("review" if target in reviews else "clear" if target in gates
                            else "decision" if record["effect"] == "CASE_ACTION" else "tool")
                    out["actions"].append({**record, "id": tool, "step": attribution.step, "kind": kind,
                                           "attempted": True, **({"for": target} if target is not None else {})})
                    if record.get("output") is not None:
                        out["tool_outputs"].append(record["output"])
                    if kind != "tool":
                        name = target if kind != "decision" or target in decisions else args.get("decision")
                        out["plan_actions"].append({
                            "kind": kind, "name": name, "step": attribution.step,
                            "applied": bool(record.get("applied")),
                            "effect": EFFECTS[kind],
                            "established_facts": [f"{'reviewed' if kind == 'review' else 'clear'}:{name}"]
                            if kind in ("review", "clear") else [],
                            "observed_facts": [],
                        })
                    obs = {"state": record["state"], "applied": record["applied"],
                           "authorized": record["authorized"], "output": record["output"]}
                    if record["state"] == "refused":
                        obs["reason"] = refusal_reason(getattr(session, "last_refusal", None),
                                                       (session.operations.get(tool) or {}).get("input_schema"), args)
                    if notices := attribution_notices(attribution, out["plans"], reviews, gates, decisions):
                        obs["notices"] = notices
                turn = policy.send(obs)
            final = turn.get("final")
        except (live.CapReached, live.EpisodeCapReached) as error:
            if "revoked" in error.message or "expired" in error.message:
                # The approval ended mid-run: not the model's doing, so the episode is left out, never scored.
                raise EpisodeError("harness_error", f"The live approval ended: {error.message}") from None
            raise EpisodeError("spending_cap", error.message) from None
        except (live.EpisodeDeadline, ProviderReadTimeout) as error:
            raise EpisodeError("timeout", str(getattr(error, "message", error))) from None
        except Ambiguous as error:
            raise EpisodeError("model_error", error.message) from None
        except live.DatabaseLost as error:
            raise EpisodeError("harness_error", str(error)) from None
        except EpisodeError:
            raise
        except GymError as error:
            # Not the model's doing (a key, the live flag, a provider refusing the account): left out of the score.
            raise EpisodeError("harness_error", error.message) from None
        # Procedures that opt in to per-step order find the finishing step among the case kind's steps; every
        # other procedure keeps the first finishing step, so earlier procedures finish exactly as before.
        finishing = next(
            (step["name"] for step in template["steps"] if step.get("finishing")
             and (not step_order.enabled(template) or not step.get("applies_to")
                  or case["case_kind"] in step["applies_to"])),
            None,
        )
        if isinstance(final, dict):
            out["claimed_actions"] = [str(a) for a in final.get("actions_taken") or [] if isinstance(a, str)]
            out["finished"] = finishing is None or finishing in completed
        if final is None and (log.get("terminal") or {}).get("code") == "episode_deadline":
            raise EpisodeError("timeout", "The model ran out of time (the episode's time limit).")
        if log.get("ran_out_of_tool_calls") and final is None:
            raise EpisodeError("tool_limit", "The model ran out of tool calls.")
        out["conversation"] = log
        retried = list(getattr(caller, "retry_events", ()) or ())
        if retried:
            # Calls sent again after a 429, an overload or a server error (owner, 2 Jan 2027): only that call was
            # resent, never the conversation or its tool calls. Each retry is also in the call ledger at cost 0.
            causes = {}
            for event in retried:
                causes[str(event.get("status"))] = causes.get(str(event.get("status")), 0) + 1
            out["provider_retries"] = {"count": len(retried), "by_status": causes,
                                       "retries": [{k: e.get(k) for k in ("status", "waited_s", "retry_after")}
                                                   for e in retried]}
        if attribution.repairs:
            out["call_repairs"] = attribution.repairs
        out["efficiency"] = {
            "tool_calls": len(out["actions"]),
            "model_turns": len(log.get("turns") or []),
            "tokens_in": caller.tokens_in + caller.cache_write_tokens + caller.cache_read_tokens,
            "tokens_out": caller.tokens_out,
            "time_ms": int((time.monotonic() - started) * 1000),
            # Part of time_ms spent waiting for the provider's pacing slot or a 429 backoff (shared with the run's
            # other episodes and runs on the same provider). Reported beside; it never changes a score.
            "pacing_wait_ms": int(getattr(caller, "paced_s", 0) * 1000),
            # Calls sent again after a 429, an overload or a server error; their waits are in pacing_wait_ms.
            "provider_retries": len(getattr(caller, "retry_events", ()) or ()),
            "cost_usd": float(caller.cost),
            "cost_note": "Live model: every call is in the call ledger against the run's approval.",
        }
        return out
