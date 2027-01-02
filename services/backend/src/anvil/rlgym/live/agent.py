"""A live model as the agent (behind an approval). Same protocol as the mock agents: a generator that yields
{"tool", "args"} or {"final": {...}} and is sent each observation.

The model sees only what a candidate sees: the task's instructions (built from the actor payload, D-007), the application it reviews (Studio's images), the
declared operations and the observations. It answers with one JSON action per turn. Each model call goes through
`LiveCaller`, which checks the caps before the call (its maximum cost), records the call with its tokens and cost,
and stops on an ambiguous dispatch. D-058 permits one connect retry before a request is sent. An explicitly
enabled governed episode may also request one new completion after an unanswered read timeout and fresh holds.
"""

import hashlib
import json
import time
from decimal import Decimal

import psycopg

from anvil.rlgym.common import GymError, system_scope
from anvil.rlgym.live import approvals, final_reader, pacing
from anvil.rlgym.live.gateway import Ambiguous, ProviderReadTimeout, parse_json
from anvil.rlgym.v3.plan_gate import MALFORMED_PLAN, SUBMIT_PLAN, validator

_CALL = '{"tool": "<operation id>", "args": {...}}'
# A run whose calls say which step they are for (the presentation's `call_fields`, e.g. a V4 suite run: "step" and
# "for"): the shape shows them beside "tool", where they are read, and never inside "args".
_CALL_WITH_STEP = '{"tool": "<operation id>", "step": "<step name>", "args": {...}}'
_STEP_NOTE = ' ("step", and "for" where the task asks for it, sit beside "tool", never inside "args")'


def _call_shape(call_fields=()):
    return _CALL_WITH_STEP + _STEP_NOTE if "step" in (call_fields or ()) else _CALL


def _head(call_fields=()):
    return (
        "You are the agent under evaluation. Work only through the operations listed below. Reply with exactly one "
        f"JSON object per turn and nothing else: {_call_shape(call_fields)} to call an operation, or "
    )


_HEAD = _head()
# D-055 (owner-approved): a check operation's observation is the records it covers, not a pass/fail verdict.
_TAIL = " Observations come back as JSON. Checks return the records they cover, not a verdict; decide from those records."
# Templates without an output schema (e.g. KYC v8): the final's fields are the task's own; unchanged.
PROTOCOL = (
    _HEAD + '{"final": {...}} when you are done (include "decision" and your findings).' + _TAIL
)


def output_field_names(output_schema):
    """The final answer's top-level fields, from the template's output schema: required ones first, in its order."""
    props = list(((output_schema or {}).get("properties") or {}).keys())
    required = [f for f in (output_schema or {}).get("required") or [] if f in props]
    return required + [f for f in props if f not in required]


def protocol(output_schema=None, call_fields=()):
    """The protocol line the agent is given. Harness defect H (owner, 28 Nov 2026): with an output schema (KYC
    Judgment C4) the final answer's fields are named from it, never "decision" or any field it doesn't have; the
    template's "Output fields" part of the task describes each."""
    names = output_field_names(output_schema)
    if not names:
        return PROTOCOL if not call_fields else (
            _head(call_fields) + '{"final": {...}} when you are done (include "decision" and your findings).' + _TAIL
        )
    fields = ", ".join(f'"{n}"' for n in names)
    return (
        _head(call_fields)
        + '{"final": {...}} when you are done, with the fields listed under "Output fields" in the task: '
        + fields
        + "."
        + _TAIL
    )


MAX_OBS_CHARS = (
    12000  # default; a model version may set params.max_observation_chars (part of its config hash)
)


def notice_texts(obs):
    """D-069: the notices on an observation as text (Studio sends strings; a {summary} object is read too)."""
    out = []
    for n in (obs or {}).get("notices") or [] if isinstance(obs, dict) else []:
        text = (
            n
            if isinstance(n, str)
            else (n.get("summary") or n.get("text"))
            if isinstance(n, dict)
            else None
        )
        if text:
            out.append(str(text).strip())
    return out


def without_notices(obs):
    return {k: v for k, v in obs.items() if k != "notices"} if isinstance(obs, dict) else obs


def observation_message(obs, limit=MAX_OBS_CHARS):
    """(the user message the model is shown, the observation's full length, the notices shown). D-069: notices are
    one line ("Notice: ...") before the observation, never repeated inside its JSON and never cut by the limit."""
    shown = notice_texts(obs)
    text, total = render_observation(without_notices(obs), limit)
    head = ("Notice: " + " ".join(shown) + "\n") if shown else ""
    return head + "Observation: " + text, total, shown


def render_observation(obs, limit=MAX_OBS_CHARS):
    """The observation text the model is shown and the full length (D-008). A longer observation is cut with an explicit
    line, never silently mid-JSON."""
    text = json.dumps(obs, default=str)
    total = len(text)
    if total <= limit:
        return text, total
    return text[
        :limit
    ] + f"\n[cut: showing {limit} of {total} characters; narrow the request]", total


class CapReached(GymError):
    """The approval cannot pay for more: revoked, expired, or its per-run / total cap reached. Stops the run."""

    def __init__(self, message):
        super().__init__("LIVE_CAP", message)


class DatabaseLost(RuntimeError):
    """D-173: the database went away mid-episode, beyond the connect retry. `pending`: ledger writes (callables taking a
    connection) for model calls that were answered but not yet recorded; the runner writes them, once, when the
    database is back, in the same transaction that ends the try."""

    def __init__(self, message, pending=()):
        super().__init__(message)
        self.pending = list(pending)


class EpisodeCapReached(GymError):
    """This episode's own spend limit (the model version's spend per episode) is reached. Ends this episode only; the
    run goes on with the next one."""

    def __init__(self, message):
        super().__init__("LIVE_EPISODE_CAP", message)


class EpisodeDeadline(TimeoutError):
    """The owner's episode time budget has elapsed."""


class EpisodeStopped(Exception):
    """The governed actor cannot safely continue after a provider read timeout."""

    def __init__(self, message, retry_status=None):
        super().__init__(message)
        self.retry_status = retry_status


def timeout_terminal(code, reason):
    return {"code": code, "reason": reason}


def deadline_terminal():
    return timeout_terminal(
        "episode_deadline",
        "The episode time limit is up. Stop calling tools or recording checks. "
        "Gym will grade the evidence recorded before time ran out.",
    )


class LiveCaller:
    """One episode's model calls against one approval: caps checked first, every call recorded."""

    def __init__(
        self,
        gateway,
        ws,
        run_id,
        episode_id,
        model,
        use="agent",
        metered_for_s=0.0,
        system_id=None,
        lane_caps=None,
        before_dispatch=None,
        deadline=None,
        episode_try=None,
        allow_read_timeout_retry=False,
    ):
        self.gateway, self.ws, self.run_id, self.episode_id = gateway, ws, run_id, episode_id
        # E-017: the lane (model) and every live lane's per-run cap, for the fair share of the run budget.
        self.system_id, self.lane_caps = system_id, lane_caps
        self.before_dispatch, self.deadline = before_dispatch, deadline
        self.episode_try = episode_try
        self.allow_read_timeout_retry = allow_read_timeout_retry
        self._read_timeout_retried = False
        self.read_timeout_events = []
        self.model, self.live, self.use = model, model["live"], use
        self.params = self.live.get("params") or {}
        self.max_out = int(self.params.get("max_output_tokens") or 1024)
        self.episode_cap = Decimal(str(model.get("spend_per_episode_usd") or 0))
        self.tokens_in = self.tokens_out = 0
        self.cache_write_tokens = self.cache_read_tokens = 0
        self.cost = Decimal(0)
        # Seconds this episode's calls waited for their provider slot or a 429 backoff (pacing): reported beside the
        # episode's time, never part of a score.
        self.paced_s = 0.0
        # Every call this episode sent again after a 429, an overload or a server error ({status, waited_s, ...}).
        self.retry_events = []
        # An hourly-priced endpoint is metered by wall time: each call costs the time since the previous one ended; the
        # first call also the run's unmetered time before this episode (`metered_for_s`, never below HF's bill).
        self._last = time.monotonic() - float(metered_for_s or 0.0)

    def _approval(self, c):
        a = c.execute(
            "SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s",
            (self.ws, self.live["approval_id"]),
        ).fetchone()
        if not a or a["revoked_at"] is not None:
            raise CapReached(f"approval {self.live['approval_id']} is revoked")
        import datetime as dt

        if a["expires_at"] <= dt.datetime.now(dt.UTC):
            raise CapReached(f"approval {self.live['approval_id']} expired")
        return a

    def _record_retries(self, c, a, retries):
        """D-058: each connect-timeout retry is in the call ledger, at its cost (none: no request bytes were sent)."""
        for r in retries or ():
            usage = {"retry": True}
            if r.get("reason") == "ConnectTimeout":
                usage.update(input=0, output=0, cache_read=0, cache_write=0)
            approvals.record(
                c,
                self.ws,
                a,
                self.use,
                "error",
                cost=Decimal(str(r.get("cost_usd") or 0)),
                run_id=self.run_id,
                episode_id=self.episode_id,
                note=f"D-058 connect retry: {r.get('reason')}, {r.get('detail')}",
                episode_try=self.episode_try,
                report_usage=usage,
            )

    def __call__(self, messages):
        try:
            return self._call_once(messages)
        except ProviderReadTimeout:
            if not self.allow_read_timeout_retry:
                raise
            if self._read_timeout_retried:
                raise EpisodeStopped(
                    "The provider did not answer in time and the episode already used its one retry.",
                    "already_used",
                ) from None
        # The ambiguous request was conservatively charged by _call_once. No answer reached
        # live_agent, so it could not have dispatched a tool. Recheck all limits for a fresh hold.
        self._read_timeout_retried = True
        retry = {"reason": "ReadTimeout", "outcome": "not_dispatched"}
        self.read_timeout_events.append(retry)
        try:
            result = self._call_once(messages)
        except ProviderReadTimeout:
            retry["outcome"] = "read_timeout"
            raise EpisodeStopped(
                "The provider did not answer in time on either request. No action was applied from those requests.",
                "read_timeout_again",
            ) from None
        except (CapReached, EpisodeCapReached):
            raise EpisodeStopped(
                "The provider did not answer in time. The remaining approved spend did not allow a retry.",
                "spend_cap",
            ) from None
        except EpisodeDeadline:
            raise EpisodeStopped(
                "The provider did not answer before the episode deadline. No retry was sent.",
                "deadline",
            ) from None
        retry["outcome"] = "answered"
        return result

    def _call_once(self, messages):
        timeout_s = int(self.params.get("timeout_s") or 60)

        def remaining():
            return self.deadline - time.monotonic()

        def call_timeout():
            if self.deadline is None:
                return timeout_s
            seconds = min(timeout_s, int(remaining()))
            if seconds <= 0:
                raise EpisodeDeadline("episode deadline reached before provider dispatch")
            return seconds

        def pace_sleep(seconds):
            if self.deadline is not None and seconds >= remaining():
                raise EpisodeDeadline("episode deadline reached while waiting for provider pacing")
            time.sleep(seconds)
            self.paced_s += seconds

        est_in = sum(len(m["content"]) for m in messages) // 3 + 50  # conservative token estimate
        with system_scope(self.ws) as c:
            a = self._approval(c)
            worst = approvals.max_cost(
                a,
                est_in,
                self.max_out,
                caching=bool(self.params.get("prompt_caching")),
                timeout_s=call_timeout() + (time.monotonic() - self._last),
            )
            if self.episode_cap and self.cost + worst > self.episode_cap:
                raise EpisodeCapReached(f"episode spend limit ${self.episode_cap} would be crossed")
            from anvil.rlgym.runs import lanes

            provider_rpm = lanes.settings(c, self.ws)["provider_rpm"]
        # E-017: the call's ceiling is reserved under a row lock (approval caps, run budget, this lane's share) before
        # anything is sent; the reservation is released in the transaction that records the real cost.
        held = approvals.reserve(
            self.ws,
            a,
            worst,
            self.use,
            run_id=self.run_id,
            episode_id=self.episode_id,
            system_id=self.system_id,
            lane_caps=self.lane_caps,
            hold_s=timeout_s + pacing.MAX_WAIT_S + 120,
        )
        if held is None:
            raise CapReached(
                "the approval's per-run or total cap, the run budget, or this lane's share of it would be crossed"
            )
        provider = self.model["provider"]
        model_rpm = self.live.get("rpm")
        refusals = []  # E-017: 429 / overload / server-error answers sent again (cost 0, in the ledger)

        def dispatch():
            seconds = call_timeout()
            if refusals:
                # A resend: the approval must still stand (the call's ceiling stays reserved across its retries).
                with system_scope(self.ws) as c:
                    self._approval(c)
            if self.before_dispatch:
                self.before_dispatch(held)
            return self.gateway.complete(
                provider,
                self.model["model_id"],
                messages,
                max_output_tokens=self.max_out,
                temperature=self.params.get("temperature"),
                timeout_s=seconds,
                serving=self.live.get("serving"),
                hf_revision=self.live.get("hf_revision"),
                prompt_caching=bool(self.params.get("prompt_caching")),
            )

        try:
            out = pacing.send(
                provider,
                pacing.rpm_for(provider, model_rpm, provider_rpm),
                dispatch,
                model_key=f"model:{self.model.get('system_id')}",
                model_rpm=model_rpm,
                retries=refusals,
                sleep=pace_sleep,
            )
        except Ambiguous as exc:
            self.retry_events += refusals
            with system_scope(self.ws) as c:
                self._record_retries(
                    c, a, refusals + list((exc.details or {}).get("retries") or ())
                )
                approvals.record(
                    c,
                    self.ws,
                    a,
                    self.use,
                    "ambiguous",
                    cost=worst,
                    run_id=self.run_id,
                    episode_id=self.episode_id,
                    note=exc.message,
                    reservation=held,
                    episode_try=self.episode_try,
                )
            self.cost += worst
            raise
        except (GymError, TimeoutError) as exc:
            self.retry_events += refusals
            with system_scope(self.ws) as c:
                self._record_retries(c, a, refusals)
                approvals.record(
                    c,
                    self.ws,
                    a,
                    self.use,
                    "error",
                    run_id=self.run_id,
                    episode_id=self.episode_id,
                    note=exc.message if isinstance(exc, GymError) else str(exc),
                    reservation=held,
                    episode_try=self.episode_try,
                )
            raise
        self.retry_events += refusals
        now = time.monotonic()
        cost = approvals.call_cost(a, out, elapsed_s=now - self._last)
        self._last = now

        def write(c, a=a, out=out, cost=cost):
            self._record_retries(c, a, refusals + list(getattr(out, "retries", ()) or ()))
            approvals.record(
                c,
                self.ws,
                a,
                self.use,
                "ok",
                completion=out,
                cost=cost,
                run_id=self.run_id,
                episode_id=self.episode_id,
                reservation=held,
                episode_try=self.episode_try,
            )

        # The call was answered and is billed: it counts in this episode whatever happens to the ledger write.
        self.tokens_in += out.tokens_in
        self.tokens_out += out.tokens_out
        self.cache_write_tokens += int(getattr(out, "cache_write_tokens", 0) or 0)
        self.cache_read_tokens += int(getattr(out, "cache_read_tokens", 0) or 0)
        self.cost += cost
        try:
            with system_scope(self.ws) as c:
                write(c)
        except psycopg.OperationalError as exc:
            # D-173: never lose a billed call's line. The runner writes it once the database is back.
            raise DatabaseLost(
                "database connection lost after a model call; its usage is written when the database returns",
                [write],
            ) from exc
        return out


NUDGE_VERSION = "rlgym-format-nudge@2"
_HOW = (
    'To call an operation, send {"tool": "<operation>", "args": {...}}. '
    'To finish, send {"final": {...}} with the output fields.'
)


def _how(call_fields=()):
    """How a readable reply looks, with the step shown where the run's calls carry it."""
    if "step" not in (call_fields or ()):
        return _HOW
    return (
        'To call an operation, send {"tool": "<operation>", "step": "<step name>", "args": {...}}' + _STEP_NOTE + ". "
        'To finish, send {"final": {...}} with the output fields.'
    )


def _objects(raw):
    """Every top-level JSON object in a reply, in order, and whether anything but whitespace lies outside them."""
    decoder, found, pos, outside = json.JSONDecoder(), [], 0, False
    while pos < len(raw):
        start = raw.find("{", pos)
        if start == -1:
            outside = outside or bool(raw[pos:].strip())
            break
        try:
            value, end = decoder.raw_decode(raw, start)
        except ValueError:
            outside = outside or bool(raw[pos : start + 1].strip())
            pos = start + 1
            continue
        outside = outside or bool(raw[pos:start].strip())
        if isinstance(value, dict):
            found.append(value)
        pos = end
    return found, outside


def _keys(obj):
    keys = [str(k) for k in obj]
    return (
        ", ".join(f'"{k}"' for k in keys[:20]) + (" …" if len(keys) > 20 else "")
        if keys
        else "none"
    )


def format_nudge(text, operations=None, unknown_tool=None, call_fields=()):
    """D-194 C (owner, 29 Nov 2026: "Ok implement C on telling what is missing"): the one retry after an unreadable
    reply says exactly what is wrong with the reply's FORMAT, and how a readable reply looks. Never anything about its
    content: what it decided, or whether its answer is right. The same messages for every model:
    - no "final" or "tool" key: the top-level keys it has, and how to finish or call an operation;
    - invalid JSON: where parsing failed;
    - several JSON objects, or text around the object;
    - not an object (an array, a string, a number, true/false, null), or empty;
    - an unknown operation id (`unknown_tool`): that it is unknown, with the operations offered."""
    how = _how(call_fields)
    if unknown_tool is not None:
        offered = ", ".join(f'"{o}"' for o in (operations or [])[:40])
        return (
            f'The operation "{unknown_tool}" is unknown. The operations you can call are: {offered}. '
            + how
        )
    raw = (text or "").strip()
    if not raw:
        return "Your reply was empty. " + how
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        objs, outside = _objects(raw)
        if len(objs) > 1:
            return (
                f"Your reply has {len(objs)} JSON objects{' and text around them' if outside else ''}. "
                "Reply with exactly one JSON object. " + how
            )
        if objs:
            return (
                f'Your reply has text around its JSON object, and the object has no "final" or "tool" key '
                f"(its top-level keys: {_keys(objs[0])}). Reply with exactly one JSON object. "
                + how
            )
        line = raw.count("\n", 0, exc.pos) + 1
        return (
            f"Your reply is not valid JSON: {exc.msg} at character {exc.pos} (line {line}). "
            "Reply with exactly one JSON object. " + how
        )
    if not isinstance(value, dict):
        kind = {list: "a JSON array", str: "a JSON string", bool: "JSON true or false"}.get(
            type(value), "a JSON number"
        )
        if value is None:
            kind = "JSON null"
        return f"Your reply is {kind}, not an object. Reply with exactly one JSON object. " + how
    return (
        f'Your reply has no "final" or "tool" key. Its top-level keys are: {_keys(value)}. ' + how
    )


def reply_problem(text):
    """D-174: why a reply is not an action, in words (the JSON error with its position, or what is missing)."""
    raw = (text or "").strip()
    if not raw:
        return "empty reply"
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        return f"not valid JSON: {exc.msg} at character {exc.pos} of {len(raw)}"
    if not isinstance(value, dict):
        return f"a JSON {type(value).__name__}, not an object"
    return (
        'a JSON object without "final" or "tool" (keys: '
        + ", ".join(sorted(map(str, value))[:8])
        + ")"
    )


def turn_guard(max_tool_calls):
    """D-169: a bound on model turns that can never cut before the tool budget: every tool call, the final turn, and a
    nudge or refusal retry per call. The tool budget is the limit; this only stops a reply loop."""
    return 2 * max_tool_calls + 4


def _strict_reply(text):
    def unique_keys(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return result

    def reject_constant(_value):
        raise ValueError("Non-JSON numeric constant")

    try:
        action = json.loads(text, object_pairs_hook=unique_keys, parse_constant=reject_constant)
    except (TypeError, ValueError):
        return None
    if not isinstance(action, dict):
        return None
    if "tool" in action and (
        action.keys() != {"tool", "args"}
        or not isinstance(action["tool"], str)
        or not isinstance(action["args"], dict)
    ):
        return None
    if "final" in action and action.keys() != {"final"}:
        return None
    return action


def live_agent(
    call,
    assignment,
    operations,
    application_id=None,
    user_message=None,
    log=None,
    max_observation_chars=MAX_OBS_CHARS,
    *,
    max_tool_calls,
    output_schema=None,
    subject=None,
    plan_gate=None,
    presentation=None,
    governed_timeouts=False,
    episode_deadline=None,
    scored_terminal=False,
    unavailable_operations=None,
):
    """The model's turns as a policy generator. `operations`: [{"operation_id", "input_schema"?}] or names.
    D-169: `max_tool_calls` is the run's one tool-call limit (runs/limits.py; no default here). The agent is told it,
    sees how many remain after each result, and is told at its last call to answer. A tool request after the last
    call is not executed: the episode ends without a final answer, recorded as ran out of tool calls."""
    unavailable_operations = unavailable_operations or {}
    ops = [
        {"operation_id": o}
        if isinstance(o, str)
        else {k: o[k] for k in ("operation_id", "input_schema") if k in o}
        for o in operations
    ]
    shown_ops = presentation.public_operations(ops) if presentation else ops.copy()
    # Fields a call carries beside "tool" and "args" (a V4 suite run's "step"/"for"); none for other runs.
    call_fields = tuple(getattr(presentation, "call_fields", ()) or ())
    plan_instruction = ""
    if plan_gate is not None:
        harness_plan = {"operation_id": SUBMIT_PLAN, "input_schema": validator().schema}
        ops.append(harness_plan)
        shown_ops.append(harness_plan)
        plan_instruction = " Submit a plan with submit_plan before using operations outside intake."
        if check_tool := plan_gate.check_tool():
            ops.append(check_tool)
            shown_ops.append(check_tool)
    op_names = [o["operation_id"] for o in ops if o.get("operation_id")]  # D-194 C: the offered ids
    shown_names = [o["operation_id"] for o in shown_ops if o.get("operation_id")]
    if not (assignment or "").strip():
        # D-007: never a generic fallback; the worker refuses a task without instructions before this point.
        raise GymError("TASK_NO_INSTRUCTIONS", "No task instructions for the live agent")
    task = assignment
    if subject:
        # E-022: the record the case is about, from the case content ("Under review: <collection> <id>").
        task += f"\n\n{subject}"
    elif application_id:
        task += f"\n\nApplication under review: {application_id}"
    if user_message:
        task += f"\n\n{user_message}"
    if presentation:
        task = presentation.public_text(task)
    from anvil.rlgym.runs import limits

    messages = [
        {
            "role": "system",
            "content": protocol(output_schema, call_fields)
            + plan_instruction
            + " "
            + limits.budget_line(max_tool_calls)
            + "\n\nOperations:\n"
            + json.dumps(shown_ops),
        },
        {"role": "user", "content": task},
    ]
    # D-008: the conversation as sent and received, kept in the sealed bundle. The opening messages once, then each
    # turn's new messages only (the history is their concatenation), so the record grows linearly.
    if log is not None:
        log["messages"] = [dict(m) for m in messages]
        log["messages_sha256"] = hashlib.sha256(json.dumps(messages).encode()).hexdigest()
        log["max_observation_chars"] = max_observation_chars
        log["max_tool_calls"] = max_tool_calls
        log["final_reader"] = (
            final_reader.VERSION
        )  # D-194: how this episode's final answer was read
        log["nudge_version"] = NUDGE_VERSION  # D-194 C: the retry message after an unreadable reply
        log["turns"] = []
        if plan_gate is not None:
            log["plans"] = plan_gate.plans
            log["harness_events"] = plan_gate.events

    def accepted_final(value):
        if plan_gate is None or plan_gate.plans:
            return value
        if log is not None:
            log["unreadable_final"] = {
                "turns": [len(log["turns"])],
                "error": MALFORMED_PLAN,
            }
        return None

    nudged = False
    refusals = 0
    made = 0  # tool calls executed
    unreadable = []  # D-174: unreadable replies, with why
    read_reply = _strict_reply if scored_terminal else parse_json
    for _ in range(turn_guard(max_tool_calls)):
        started = time.monotonic()
        try:
            if episode_deadline is not None and time.monotonic() >= episode_deadline:
                raise EpisodeDeadline("The episode ended before the next model call.")
            out = call(messages)
        except (EpisodeDeadline, EpisodeStopped) as exc:
            if not governed_timeouts:
                raise
            terminal = (
                deadline_terminal()
                if isinstance(exc, EpisodeDeadline)
                else timeout_terminal("provider_read_timeout", str(exc))
            )
            if isinstance(exc, EpisodeStopped) and exc.retry_status:
                terminal["retry_status"] = exc.retry_status
            if log is not None:
                log["terminal"] = terminal
            yield {"final": None, "terminal": terminal}
            return
        except (CapReached, EpisodeCapReached) as exc:
            if log is not None and plan_gate is not None:
                log["failed_call"] = {"turn": len(log["turns"]) + 1, "code": exc.code}
            if not scored_terminal or plan_gate is None or not plan_gate.plans:
                raise
            yield {
                "final": None,
                "terminal": timeout_terminal(
                    "budget_limit",
                    "The episode reached an approved spending limit before a final answer.",
                ),
            }
            return
        except Exception as exc:
            if log is not None and plan_gate is not None:
                log["failed_call"] = {
                    "turn": len(log["turns"]) + 1,
                    "code": exc.code if isinstance(exc, GymError) else type(exc).__name__,
                }
            raise
        refused = getattr(out, "finish_reason", None) == "refusal"
        # D-054: a refusal's partial text is not an action; an empty reply is never kept in the history.
        if not refused and (out.text or "").strip():
            messages.append({"role": "assistant", "content": out.text})
        turn = None
        if log is not None:
            turn = {
                "turn": len(log["turns"]) + 1,
                "raw": out.text,
                "finish_reason": getattr(out, "finish_reason", None),
                "tokens_in": getattr(out, "tokens_in", None),
                "tokens_out": getattr(out, "tokens_out", None),
                **(
                    {
                        "cache_write_tokens": out.cache_write_tokens,
                        "cache_read_tokens": out.cache_read_tokens,
                    }
                    if getattr(out, "cache_write_tokens", 0) or getattr(out, "cache_read_tokens", 0)
                    else {}
                ),
                "request_id": getattr(out, "request_id", None),
                "latency_ms": int((time.monotonic() - started) * 1000),
                # A reasoning model's chain of thought (gateway.split_thinking): kept with its turn, never parsed as the
                # action and never sent back to the model (`raw` is the answer the action was read from).
                **(
                    {
                        "reasoning": out.reasoning,
                        "reasoning_source": getattr(out, "reasoning_source", None),
                    }
                    if getattr(out, "reasoning", None)
                    else {}
                ),
            }
            if getattr(out, "retries", ()):
                # D-058: the connection never opened on the first try; retried once before this answer.
                turn["retries"] = list(out.retries)
                log["connect_retries"] = log.get("connect_retries", 0) + len(out.retries)
            log["turns"].append(turn)
        if episode_deadline is not None and time.monotonic() >= episode_deadline:
            terminal = deadline_terminal()
            if turn is not None:
                turn["parsed"] = "after_episode_deadline"
                turn["observation_shown"] = terminal["reason"]
            if log is not None:
                log["terminal"] = terminal
            yield {"final": None, "terminal": terminal}
            return
        action = None if refused else read_reply(out.text)
        if presentation and isinstance(action, dict):
            try:
                action = presentation.canonical_action(action)
            except GymError as exc:
                if exc.code != "VALIDATION_FAILED":
                    raise
                action = None
        if refused:
            if scored_terminal and plan_gate is not None and plan_gate.plans:
                terminal = timeout_terminal(
                    "model_refused",
                    "The model declined the preceding request. Gym graded work completed before it declined.",
                )
                if turn is not None:
                    turn["parsed"] = "refusal"
                    log["model_refusal"] = {"turn": turn["turn"], "asked": messages[-1]["content"]}
                yield {"final": None, "terminal": terminal}
                return
            # D-054: the provider stopped this reply (stop reason "refusal"). The first one gets a retry turn of its
            # own (not the format nudge); a second ends the episode as "provider refused", excluded from the score.
            refusals += 1
            if turn is not None:
                turn["parsed"] = "refusal"
                stop_details = getattr(out, "stop_details", None)
                if isinstance(stop_details, dict):
                    turn["stop_details"] = stop_details
            if log is not None:
                log["refusals"] = refusals
            if refusals >= 2:
                if log is not None:
                    log["provider_refused"] = {
                        "refusals": refusals,
                        "turns": [t["turn"] for t in log["turns"] if t.get("parsed") == "refusal"],
                        "reason": "the provider ended two replies with stop reason refusal",
                    }
                yield {"final": None}
                return
            if turn is not None:
                turn["retry"] = "refusal: same conversation sent again"
            continue
        # D-194 C: an operation id that isn't offered is a format error of the reply (one retry, then no final answer);
        # it is not sent to the environment. Only when the offered operations are known.
        unknown = (
            str(action["tool"])
            if action
            and "final" not in action
            and "tool" in action
            and op_names
            and str(action["tool"]) not in op_names
            and str(action["tool"]) not in unavailable_operations
            and not (plan_gate and plan_gate.is_policy_deny(str(action["tool"])))
            else None
        )
        malformed_claim = (
            action
            and "final" in action
            and not final_reader.valid_claim(action["final"], output_schema)
        )
        if not action or not ("final" in action or "tool" in action) or unknown or malformed_claim:
            # D-194 A (reader v2): exactly the output fields, without the {"final": …} wrapper, is the final answer.
            # Graded in full; the missing wrapper is recorded, never erased.
            bare = (
                None
                if unknown or malformed_claim or (scored_terminal and action is None)
                else final_reader.exact_final_for_schema(out.text, output_schema)
            )
            if presentation and bare is not None:
                try:
                    bare = presentation.canonical_action({"final": bare})["final"]
                except GymError as exc:
                    if exc.code != "VALIDATION_FAILED":
                        raise
                    bare = None
            if bare is not None:
                if turn is not None:
                    turn["parsed"] = "final_unwrapped"
                if log is not None:
                    log[final_reader.FLAG] = final_reader.flag(
                        len(log["turns"]), "the reply itself (reader v2)"
                    )
                yield {"final": accepted_final(bare)}
                return
            if turn is not None:
                turn["parsed"] = "unreadable"
            unreadable.append(
                {
                    "turn": len((log or {}).get("turns") or []) or None,
                    "error": f'unknown operation "{unknown}"'
                    if unknown
                    else reply_problem(out.text),
                }
            )
            if nudged and not scored_terminal:
                if log is not None:
                    # D-174: why the episode has no final answer (two unreadable replies in a row).
                    log["unreadable_final"] = {
                        "turns": [u["turn"] for u in unreadable[-2:]],
                        "error": unreadable[-1]["error"],
                    }
                yield {"final": None}
                return
            nudged = True
            # D-194 C: what is wrong with the reply's format, never its content.
            if scored_terminal:
                if unknown:
                    correction = format_nudge(out.text, shown_names, unknown_tool=unknown, call_fields=call_fields)
                elif malformed_claim:
                    correction = "Use the declared output fields inside the final object. " + _how(call_fields)
                else:
                    correction = (
                        "Send exactly one JSON object, with no surrounding text or tags. " + _how(call_fields)
                    )
                nudge = (
                    "Your reply was not a single valid JSON tool call or final answer. "
                    + correction
                )
                repair, total, notices = observation_message({"ok": False, "notices": [nudge]})
                messages.append({"role": "user", "content": repair})
                if turn is not None:
                    turn.update(
                        observation_shown=repair,
                        observation_chars=total,
                        observation_cut=False,
                        notices_shown=notices,
                    )
            else:
                nudge = format_nudge(out.text, shown_names, unknown_tool=unknown, call_fields=call_fields)
                messages.append({"role": "user", "content": nudge})
            if turn is not None:
                turn["nudge"] = nudge
            continue
        nudged = False  # D-054: a readable turn restores the format nudge
        if "final" in action:
            if turn is not None:
                turn["parsed"] = "final"
            yield {"final": accepted_final(action["final"])}
            return
        if made >= max_tool_calls:
            # D-169: the budget is spent and the model asked for another call: not executed, no final answer.
            if turn is not None:
                turn["parsed"] = "tool_over_budget"
            if log is not None:
                log["ran_out_of_tool_calls"] = limits.ran_out(max_tool_calls, made, None)
            if scored_terminal and plan_gate is not None and plan_gate.plans:
                yield {
                    "final": None,
                    "terminal": timeout_terminal(
                        "tool_call_limit",
                        "The episode ran out of tool calls before a final answer was submitted.",
                    ),
                }
            else:
                yield {"final": None}
            return
        if turn is not None:
            turn["parsed"] = "tool"
        tool, args = str(action["tool"]), action.get("args") or {}
        if notice := unavailable_operations.get(tool):
            obs = {"ok": False, "blocked": True, "notices": [notice]}
            if turn is not None:
                turn["dispatched"] = False
        else:
            obs = plan_gate.intercept(tool, args) if plan_gate is not None else None
            if turn is not None and plan_gate is not None and (effect := plan_gate.effect(tool)):
                turn["effect"] = effect
                turn["dispatched"] = obs is None
        if obs is None:
            obs = yield {"tool": tool, "args": args}
        made += 1
        visible_observation = presentation.public_observation(tool, obs) if presentation else obs
        content, total, notices = observation_message(visible_observation, max_observation_chars)
        content += "\n" + limits.remaining_line(max_tool_calls - made, max_tool_calls)
        messages.append({"role": "user", "content": content})
        if turn is not None:
            turn["observation_shown"] = content
            turn["observation_chars"] = total
            turn["observation_cut"] = total > max_observation_chars
            if notices:
                turn["notices_shown"] = notices
    if scored_terminal and plan_gate is not None and plan_gate.plans:
        yield {
            "final": None,
            "terminal": timeout_terminal(
                "reply_limit",
                "The episode reached its reply limit before a valid final answer was submitted.",
            ),
        }
    else:
        yield {"final": None}
