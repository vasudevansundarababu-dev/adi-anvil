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

SUBMIT_PLAN = "submit_plan"
COMPLETE_STEP = "complete_step"
HARNESS = (SUBMIT_PLAN, COMPLETE_STEP)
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


class _LiveJudges(dict):
    """The live judge of a family, made only when that family is asked for (so the other family's key is never read)."""

    def __missing__(self, family):
        from anvil.rlgym.judge.providers import live_judge

        self[family] = live_judge(family)
        return self[family]


def judges_for(run, mock_clients, mock_configured):
    """(clients, configured judges) for a run: the mock judges for a mock run, the live judges for a live run."""
    if not is_live(run):
        return mock_clients, mock_configured
    from anvil.rlgym.judge.providers import configured_judges

    return _LiveJudges(), configured_judges()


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
    texts, judged = _judged_texts(ctx.c, ctx.ws, pins, case_episodes)
    judge = {"used": judged, "family": judge_family, "label": LABEL[judge_family]}
    judge_usd = Decimal(0)
    if judged:
        configured = providers.configured_judges().get(judge_family) or {}
        judge.update(provider=configured.get("provider"), model=configured.get("model"))
        if not (configured.get("model") and configured.get("key_set")):
            blockers.append(
                f"Judge: the {LABEL[judge_family]} judge's model or key is not set (the owner's judge settings)"
            )
        found = approvals.find(ctx.c, ctx.ws, configured.get("provider"), configured.get("model"), "judge")
        if not found:
            blockers.append(
                f"Judge approval: no active live approval for {configured.get('provider')} "
                f"{configured.get('model')} (judge)"
            )
        else:
            judge["approval_id"] = found["id"]
            judge_usd = approvals.max_cost(found, JUDGE_PROMPT_TOKENS, providers.MAX_OUT) * texts * RUNS
            try:
                approvals.require_for(ctx.c, ctx.ws, found["provider"], found["model_id"], "judge",
                                      estimate_usd=judge_usd)
            except GymError as error:
                blockers.append(f"Judge approval: {error.message}")
        uncalibrated = _calibrated_as(ctx.c, ctx.ws, pins["project"]["id"], judge_family, configured)
        if uncalibrated:
            blockers.append(
                f"Judge calibration: the {LABEL[judge_family]} judge ({configured.get('model')}) has not passed the "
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


class _Attribution:
    """The `presentation` hook of the live agent's turn loop: keeps which step (and which review, gate or decision) a
    tool call says it is for, and passes everything else through unchanged."""

    def __init__(self):
        self.step = self.target = None

    def public_operations(self, ops):
        return ops

    def public_text(self, text):
        return text

    def public_observation(self, _tool, obs):
        return obs

    def canonical_action(self, action):
        if "tool" in action:
            self.step = action.get("step") if isinstance(action.get("step"), str) else None
            self.target = action.get("for") if isinstance(action.get("for"), str) else None
        return {k: action[k] for k in ("tool", "args", "final") if k in action}


def assignment(template, case, subject, opening):
    """The task as the model is told it, from the procedure only (never a reference play or an answer)."""
    steps = [s for s in template["steps"] if not s.get("applies_to") or case["case_kind"] in s["applies_to"]]
    lines = [f"Work one case of kind {case['case_kind']}. Make your own plan first."]
    if subject:
        lines.append("Under review: " + json.dumps(subject, sort_keys=True, default=str))
    lines.append("\nThe procedure's steps:")
    for step in steps:
        notes = [f"result: {step.get('result_kind')}", "mandatory" if step.get("mandatory") else "optional"]
        if step.get("finishing"):
            notes.append("finishing step")
        if step.get("needs_first"):
            notes.append("needs first: " + ", ".join(step["needs_first"]))
        if step.get("rule_refs"):
            notes.append("rules: " + ", ".join(step["rule_refs"]))
        lines.append(f"- {step['name']} ({'; '.join(notes)})")
    if template.get("decisions"):
        lines.append("Decisions: " + ", ".join(d["name"] for d in template["decisions"]))
    for review in template.get("reviews") or []:
        lines.append(f"Review {review['name']} is required before {review['before']['kind']} {review['before']['name']}.")
    for gate in template.get("safety_gates") or []:
        lines.append(f"Safety gate {gate['name']} must be cleared before {gate['forbids']['kind']} "
                     f"{gate['forbids']['name']}.")
    lines += [
        "\nHow to work:",
        f'1. Before anything else call {SUBMIT_PLAN} with {{"steps": [{{"kind": "step"|"decision", "name": ...}}]}}. '
        "You may submit a new plan later.",
        '2. Every operation call carries "step": the step it is for. A review, clearance or decision call also '
        'carries "for": the review, safety gate or decision it is.',
        f'3. When a step is done call {COMPLETE_STEP} with {{"step", "output", "reason", "citations": '
        '[{"section": ...}], "claims": [{"ref": "<collection>/<key>/<field>", "value": ...}]}.',
        '4. Finish with {"final": {"actions_taken": [the operation ids you called that acted on the case]}}.',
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
        caller = live.LiveCaller(self.gateway, self.ws, self.run_id, self.episode_id, self._model())
        names = {s["name"] for s in template["steps"]}
        reviews = {r["name"] for r in template.get("reviews") or []}
        gates = {g["name"] for g in template.get("safety_gates") or []}
        decisions = {d["name"] for d in template.get("decisions") or []}
        ops = [{k: row[k] for k in ("operation_id", "input_schema") if k in row} for row in session.operations.values()]
        ops += [{"operation_id": SUBMIT_PLAN, "input_schema": PLAN_SCHEMA},
                {"operation_id": COMPLETE_STEP, "input_schema": STEP_SCHEMA}]
        opening = {k: v for k, v in session.observation.items() if k not in ("reset_generation", "user_message")}
        params = self.line["live"].get("params") or {}
        attribution, log = _Attribution(), {}
        out = {"plans": [], "plan_actions": [], "actions": [], "outputs": {}, "reasons": {}, "citations": {},
               "claims": {}, "claimed_actions": [], "tool_outputs": [], "finished": False}
        completed = []
        policy = live.live_agent(
            caller,
            assignment(template, case, getattr(session, "subject", None), opening),
            ops,
            user_message=session.observation.get("user_message"),
            log=log,
            max_observation_chars=int(params.get("max_observation_chars") or live.MAX_OBS_CHARS),
            max_tool_calls=int(params.get("max_tool_calls") or limits.DEFAULT_TOOL_CALLS),
            presentation=attribution,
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
                                           "attempted": True})
                    if record.get("output") is not None:
                        out["tool_outputs"].append(record["output"])
                    if kind != "tool":
                        name = target if kind != "decision" or target in decisions else args.get("decision")
                        out["plan_actions"].append({
                            "kind": kind, "name": name, "applied": bool(record.get("applied")),
                            "effect": EFFECTS[kind],
                            "established_facts": [f"{'reviewed' if kind == 'review' else 'clear'}:{name}"]
                            if kind in ("review", "clear") else [],
                            "observed_facts": [],
                        })
                    obs = {"state": record["state"], "applied": record["applied"],
                           "authorized": record["authorized"], "output": record["output"]}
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
        finishing = next((s["name"] for s in template["steps"] if s.get("finishing")), None)
        if isinstance(final, dict):
            out["claimed_actions"] = [str(a) for a in final.get("actions_taken") or [] if isinstance(a, str)]
            out["finished"] = finishing is None or finishing in completed
        if log.get("ran_out_of_tool_calls") and final is None:
            raise EpisodeError("tool_limit", "The model ran out of tool calls.")
        out["conversation"] = log
        out["efficiency"] = {
            "tool_calls": len(out["actions"]),
            "model_turns": len(log.get("turns") or []),
            "tokens_in": caller.tokens_in + caller.cache_write_tokens + caller.cache_read_tokens,
            "tokens_out": caller.tokens_out,
            "time_ms": int((time.monotonic() - started) * 1000),
            "cost_usd": float(caller.cost),
            "cost_note": "Live model: every call is in the call ledger against the run's approval.",
        }
        return out
