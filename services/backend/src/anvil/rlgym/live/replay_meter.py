"""Offline estimation of the scripted reference conversation using the Studio replay clock."""

import hashlib
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from anvil.rlgym.live import approvals, scripted_ledger
from anvil.rlgym.plugins.contract import jcs, jcs_sha256

TOKENIZER_NAME = "LiteLLM 1.105.7 bundled Anthropic-compatible BPE"
TOKENIZER_SHA256 = "c241737df24b4e7f7c9af4fdcee29a0ca903dcb288a8b753bc346a3092911767"
TOKENIZER_RUNTIME = "0.23.3"
FRAMING = "adi.scripted-reference-transcript.v1"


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


def count_turns(case_id, commands, sealed_calls, sealed_clock):
    """Meter submitted actor commands and observations, never protected answers or probe traffic."""
    tokenizer = _tokenizer()
    previous = _clock((sealed_clock or {}).get("opened"))
    if tokenizer is None or previous is None or not commands:
        return ()
    clock_by_sequence = {row["sequence"]: row.get("clock_now") for row in sealed_calls}
    history = [{"role": "user", "case_id": case_id}]
    turns = []
    for index, command in enumerate(commands, 1):
        sequence = command.get("sequence")
        current = _clock(clock_by_sequence.get(sequence)) if sequence is not None else previous
        if current is None or current < previous:
            return ()
        elapsed_ms = (current - previous) // datetime.resolution // 1000
        prompt = {"format": FRAMING, "messages": history}
        answer = {
            "role": "assistant",
            "tool": command["name"],
            "arguments": command["arguments"],
        }
        tokens_in = len(tokenizer.encode(jcs(prompt)).ids)
        tokens_out = len(tokenizer.encode(jcs(answer)).ids)
        transcript = jcs_sha256({"input": prompt, "output": answer})
        turns.extend(
            scripted_ledger.ScriptedTurn(
                number=index,
                turn_count=len(commands),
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
        history.extend((answer, {"role": "tool", "result": command["result"]}))
        previous = current
    return tuple(turns)


def persist(c, ws, run_id, episode_id, turns):
    for turn in turns:
        approvals.record(
            c, ws, None, "agent", "ok", run_id=run_id, episode_id=episode_id, scripted_turn=turn
        )
