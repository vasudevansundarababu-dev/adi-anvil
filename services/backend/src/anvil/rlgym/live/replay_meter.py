"""Offline estimation of the scripted reference conversation using the Studio replay clock."""

import hashlib
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from anvil.rlgym.common import require
from anvil.rlgym.enterprise_metrics import TELEMETRY
from anvil.rlgym.live import approvals, scripted_ledger
from anvil.rlgym.plugins.contract import jcs, jcs_sha256

TOKENIZER_NAME = "LiteLLM 1.105.7 bundled Anthropic-compatible BPE"
TOKENIZER_SHA256 = "c241737df24b4e7f7c9af4fdcee29a0ca903dcb288a8b753bc346a3092911767"
TOKENIZER_RUNTIME = "0.23.3"
FRAMING = "adi.scripted-reference-transcript.v1"
PRICE_CONTROL_PROMPT = {
    "role": "user",
    "content": "This accounting comparison changes the recorded prompt length only. "
    "Keep the same tool arguments, result, case decision, and replay clock.",
}
PRICE_CONTROL_SHA256 = jcs_sha256(PRICE_CONTROL_PROMPT)


def studio_plan():
    """Describe the exact approved meter implementation that Studio may pin."""
    return {
        "schema_version": "studio.scripted-ledger-plan.v1",
        "mode": "scripted_ledger",
        "clock": "sealed_replay_clock",
        "framing": FRAMING,
        "tokenizer": {
            "name": TOKENIZER_NAME,
            "sha256": TOKENIZER_SHA256,
            "runtime_version": TOKENIZER_RUNTIME,
            "approximate": True,
        },
        "price_cards": {
            version: card.sha256 for version, card in scripted_ledger.PILOT_PRICE_CARDS.items()
        },
    }


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def studio_plan_provenance(tables):
    ordinary = tables.get("ordinary_compile") or {}
    if not isinstance(ordinary, dict):
        return {"status": "unavailable"}
    descriptor = ordinary.get("scripted_ledger") or {}
    pins = tables.get("source_pins") or {}
    coverage = ordinary.get("metric_coverage") or {}
    if not all(isinstance(field, dict) for field in (descriptor, pins, coverage)):
        return {"status": "unavailable"}
    source = pins.get("dry_run")
    plan_sha = descriptor.get("plan_sha256")
    if (
        coverage.get("E13") == "measured"
        and descriptor.keys() == {"plan", "plan_sha256", "manifest_sha256"}
        and _sha(source)
        and source == descriptor["manifest_sha256"]
        and plan_sha == jcs_sha256(studio_plan()) == jcs_sha256(descriptor["plan"])
    ):
        return {"status": "verified", "plan_sha256": plan_sha, "manifest_sha256": source}
    return {"status": "unavailable"}


def verified_report_meter(provenance):
    if (
        isinstance(provenance, dict)
        and provenance.get("status") == "verified"
        and _sha(provenance.get("manifest_sha256"))
        and provenance.get("plan_sha256") == jcs_sha256(studio_plan())
    ):
        return TOKENIZER_NAME, TOKENIZER_SHA256, True
    return None


@lru_cache(maxsize=1)
def _tokenizer():
    try:
        from tokenizers import Tokenizer, __version__
    except ImportError:
        return None
    if __version__ != TOKENIZER_RUNTIME:
        return None
    try:
        data = (
            Path(__file__).parent / "third_party" / "litellm-tokenizer" / "tokenizer.json"
        ).read_bytes()
        if hashlib.sha256(data).hexdigest() == TOKENIZER_SHA256:
            return Tokenizer.from_str(data.decode("utf-8"))
    except (OSError, ValueError):
        return None
    return None


def _clock(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo is not None else None


def final_frames(case_id, final):
    """The terminal control sees only the case and its completed native routes."""
    return (
        {
            "format": FRAMING,
            "messages": [
                {"role": "user", "case_id": case_id},
                {"role": "tool", "result": {"completed_routes": final["routes"]}},
            ],
        },
        {"role": "assistant", "final": final},
    )


def repeat_frames(case_id, operation, arguments):
    """Name the already-observed read selected for the terminal step diagnostic."""
    return {
        "format": FRAMING,
        "messages": [
            {
                "role": "user",
                "case_id": case_id,
                "repeat_read": {"operation": operation, "arguments": arguments},
            }
        ],
    }


def count_turns(case_id, commands, sealed_calls, sealed_clock, *, price_control=False, final=None):
    """Meter submitted actor commands and observations, never protected answers or probe traffic."""
    tokenizer = _tokenizer()
    previous = _clock((sealed_clock or {}).get("opened"))
    if tokenizer is None or previous is None or not commands:
        return ()
    clock_by_sequence = {row["sequence"]: row.get("clock_now") for row in sealed_calls}
    history = [{"role": "user", "case_id": case_id}]
    turns = []
    count = len(commands) + (final is not None)
    for index, command in enumerate([*commands, None] if final is not None else commands, 1):
        sequence = command.get("sequence") if command is not None else None
        current = _clock(clock_by_sequence.get(sequence)) if sequence is not None else previous
        if current is None or current < previous:
            return ()
        elapsed_ms = _elapsed_ms(previous, current)
        messages = history
        if price_control and index == len(commands):
            messages = [*history, PRICE_CONTROL_PROMPT]
        prompt = {"format": FRAMING, "messages": messages}
        answer = {"role": "assistant"}
        if command is None:
            prompt, answer = final_frames(case_id, final)
        else:
            answer.update(tool=command["name"], arguments=command["arguments"])
            if command.get("observed_repeat"):
                prompt = repeat_frames(case_id, command["name"], command["arguments"])
            if command.get("diagnostic_value"):
                from anvil.rlgym.v3 import native_value_fault

                prompt, answer = native_value_fault.frames(case_id, command["arguments"])
        tokens_in = len(tokenizer.encode(jcs(prompt)).ids)
        tokens_out = len(tokenizer.encode(jcs(answer)).ids)
        transcript = jcs_sha256({"input": prompt, "output": answer})
        turns.extend(
            scripted_ledger.ScriptedTurn(
                number=index,
                turn_count=count,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                latency_ms=elapsed_ms,
                transcript_sha256=transcript,
                tokenizer_sha256=TOKENIZER_SHA256,
                price=price,
                tokenizer_name=TOKENIZER_NAME,
                approximate_tokenizer=True,
            )
            for price in scripted_ledger.PILOT_PRICE_CARDS.values()
        )
        if command is not None:
            history.extend((answer, {"role": "tool", "result": command["result"]}))
        previous = current
    return tuple(turns)


def _elapsed_ms(start, end):
    return (end - start) // datetime.resolution // 1000


def native_completion_rule_absent(prepared, spec_sha256, seal_sha256, verified_seal):
    """Label absent metadata only for the exact qualified reset and verified native seal."""
    reset, sent = prepared
    part = (reset or {}).get("environment_spec") or {}
    body = part.get("body") or {}
    runtime = body.get("runtime")
    return bool(
        _sha(spec_sha256)
        and _sha(seal_sha256)
        and seal_sha256 == verified_seal
        and part.get("sha256") == sent.get("environment_spec") == spec_sha256 == jcs_sha256(body)
        and isinstance(runtime, dict)
        and "metric_events" not in runtime
    )


def timing_evidence(commands, sealed_calls, sealed_clock):
    """Bind latency to sealed tool validation and the approved replay clock."""
    start = _clock((sealed_clock or {}).get("opened"))
    if start is None:
        return {}
    actor_sequences = {command["sequence"] for command in commands if "sequence" in command}
    previous = start
    first = None
    unknown = False
    completions = {}
    for event in sealed_calls:
        current = _clock(event.get("clock_now"))
        if current is None or previous > current:
            return {}
        if event["sequence"] in actor_sequences:
            metadata = event.get("metric_observation") or {}
            validation = metadata.get("validation") if metadata.get("schema") == TELEMETRY else None
            if first is None:
                if validation == "valid" and not unknown:
                    first = _elapsed_ms(start, previous)
                elif validation not in {"valid", "invalid"}:
                    unknown = True
            if validation == "valid" and isinstance(kind := metadata.get("completion_kind"), str):
                completions[kind] = _elapsed_ms(start, current)
        previous = current
    return {
        "first_valid_ms": first,
        "first_action_status": "recorded"
        if first is not None
        else "missing_validation"
        if unknown
        else "no_valid_action",
        "completion_ms": completions,
    }


def evidence_pin(turns, timing):
    """Freeze present ledger rows and clock evidence together without extra telemetry fields."""
    require(
        isinstance(turns, (tuple, list))
        and all(isinstance(turn, scripted_ledger.ScriptedTurn) for turn in turns),
        "HASH_MISMATCH",
        "The scripted meter needs typed turn records",
    )
    require(
        isinstance(timing, dict) and (not timing or bool(turns)),
        "HASH_MISMATCH",
        "The scripted meter clock needs the same attempt's turn records",
    )
    if timing:
        require(
            timing.keys() == {"first_valid_ms", "first_action_status", "completion_ms"}
            and (
                type(timing["first_valid_ms"]) is int
                and timing["first_valid_ms"] >= 0
                and timing["first_action_status"] == "recorded"
                or timing["first_valid_ms"] is None
                and timing["first_action_status"] in ("no_valid_action", "missing_validation")
            )
            and isinstance(timing["completion_ms"], dict)
            and all(
                isinstance(kind, str) and kind and type(value) is int and value >= 0
                for kind, value in timing["completion_ms"].items()
            ),
            "HASH_MISMATCH",
            "The scripted meter clock contains unsupported timing evidence",
        )
    if not turns:
        return None
    return {"turns_sha256": scripted_ledger.pin(turns), "timing_sha256": jcs_sha256(timing)}


def persist(c, ws, run_id, episode_id, turns):
    for turn in turns:
        approvals.record(
            c, ws, None, "agent", "ok", run_id=run_id, episode_id=episode_id, scripted_turn=turn
        )
