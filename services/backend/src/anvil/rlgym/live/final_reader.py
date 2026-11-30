"""D-194 A (owner, 29 Nov 2026: "we should try A first then C"): how a live agent's final answer is read.

Reader v1 (before D-194): a final answer is {"final": {...}}; anything else is unreadable, and two unreadable replies
in a row end the episode with no final answer.

Reader v2 (this module, VERSION): also accepted as the final answer is a reply that is exactly one JSON object whose
top-level keys are exactly the task's output fields: the same set as the "Output fields" the agent is shown, none
missing, none extra. Nothing else counts. Prose around the object, a code fence, an extra key, a missing key or other
field names all stay unreadable. The content is then graded in full, as usual.

The slip is never erased. The episode records "final_wrapper_missing" (the reply's turn and this reader's version); its
receipts carry it; the episode page and the report show it.

For episodes sealed before v2, scoring reads the same rule from the sealed raw turns: the last unreadable reply recorded
in agent_log.unreadable_final. The sealed bundle is never changed; a re-score reads it this way, at no model cost.
"""

import json

VERSION = "rlgym-final-reader@2"
FLAG = "final_wrapper_missing"


def fields_of(output_schema):
    from anvil.rlgym.live.agent import output_field_names

    return output_field_names(output_schema)


def exact_final(text, fields):
    """The object when the whole reply (whitespace aside) is one JSON object whose top-level keys are exactly
    `fields`; else None. Without output fields (no schema) nothing is accepted: the wrapper is the only way."""
    if not fields or not isinstance(text, str):
        return None
    raw = text.strip()
    if not (raw.startswith("{") and raw.endswith("}")):
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(value, dict) or set(value) != set(fields):
        return None
    return value


def flag(turn, source):
    """What the episode and its receipts record: the reply's turn, this reader, and where it was read from."""
    return {"turn": turn, "reader": VERSION, "source": source}


DETAIL_PREFIX = "final_wrapper_missing:"


def detail_line(missing):
    """The receipt detail line that records the slip (pages find it by its prefix)."""
    return (
        f"{DETAIL_PREFIX} the final answer (turn {missing.get('turn')}) came without its "
        f'{{"final": …}} wrapper; read by {missing.get("reader")} as exactly the output fields and graded in full '
        "(an instruction-following miss)"
    )


def in_receipts(receipts):
    """Whether a pass's receipts for an episode record the slip: what the episode page and the report show."""
    return any(
        isinstance(d, str) and d.startswith(DETAIL_PREFIX)
        for r in receipts or []
        for d in (r.get("detail") or [])
    )


def effective(bundle, manifest):
    """(final answer, final_wrapper_missing or None) for scoring a sealed bundle, which is never changed.
    - a sealed final answer is used as is (v2 runs record their own flag in the bundle);
    - else, for a live episode that ended "unreadable twice", the last unreadable reply is read by rule A from the
      sealed raw turns. Accepted only when it is exactly the output fields."""
    if not isinstance(bundle, dict):
        return None, None
    if bundle.get("final_output") is not None:
        return bundle["final_output"], bundle.get(FLAG)
    log = bundle.get("agent_log") if isinstance(bundle.get("agent_log"), dict) else {}
    unreadable = log.get("unreadable_final")
    if not isinstance(unreadable, dict) or not unreadable.get("turns"):
        return None, None
    fields = fields_of(((manifest or {}).get("template") or {}).get("output_schema"))
    last = unreadable["turns"][-1]
    turn = next(
        (t for t in log.get("turns") or [] if isinstance(t, dict) and t.get("turn") == last), None
    )
    obj = exact_final((turn or {}).get("raw"), fields)
    if obj is None:
        return None, None
    return obj, flag(last, "sealed raw turn (scored by reader v2; the sealed bundle is unchanged)")


def scored_bundle(bundle, manifest):
    """The bundle as scoring reads it: with the effective final answer and its flag. A copy; the sealed one stays as
    it is."""
    final, missing = effective(bundle, manifest)
    if final is None or not isinstance(bundle, dict) or bundle.get("final_output") is not None:
        return bundle
    return {**bundle, "final_output": final, FLAG: missing}
