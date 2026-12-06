"""D-174 (owner, 28 Nov 2026): the real reason an episode has no final answer, shown on its criteria and its page.

Before D-174 every such episode read "no final output (step limit)", also when the agent had 76 tool calls left and its
final answer was invalid JSON (run-0250 e0004), or replied without the "final" wrapper (e0010). The reason now comes
from the sealed evidence. It works on bundles sealed before D-174 too (from the recorded turns), so a re-score of an
older run shows it. Pure: no database.
"""

from anvil.rlgym.live.agent import reply_problem

KINDS = ("ran_out_of_tool_calls", "provider_refused", "unreadable_final", "no_final_answer")


def no_final(bundle):
    """{"kind", "label", "detail"?, "turns"?} for an episode that ended without a final answer; None when it has one."""
    if not isinstance(bundle, dict) or bundle.get("final_output") is not None:
        return None
    log = bundle.get("agent_log") if isinstance(bundle.get("agent_log"), dict) else {}
    ran_out = bundle.get("ran_out_of_tool_calls")
    if isinstance(ran_out, dict):
        return {
            "kind": "ran_out_of_tool_calls",
            "label": f"no final output: ran out of tool calls ({ran_out.get('tool_calls')} of {ran_out.get('limit')})",
            "detail": ran_out.get("note"),
        }
    refused = bundle.get("provider_refused") or log.get("provider_refused")
    if isinstance(refused, dict):
        return {
            "kind": "provider_refused",
            "label": f"no final output: the provider refused ({refused.get('refusals', 2)} replies with stop reason refusal)",
            "turns": refused.get("turns"),
        }
    unreadable = log.get("unreadable_final")
    if not isinstance(unreadable, dict):
        # Sealed before D-174: the last turns tell (two unreadable replies end an episode, D-054).
        turns = [t for t in log.get("turns") or [] if isinstance(t, dict)]
        tail = [t for t in turns[-2:] if t.get("parsed") == "unreadable"]
        if turns and len(tail) == 2:
            unreadable = {
                "turns": [t.get("turn") for t in tail],
                "error": reply_problem(tail[-1].get("raw")),
            }
    if isinstance(unreadable, dict):
        return {
            "kind": "unreadable_final",
            "label": f"no final output: the final answer was unreadable twice ({unreadable.get('error')})",
            "detail": unreadable.get("error"),
            "turns": unreadable.get("turns"),
        }
    return {
        "kind": "no_final_answer",
        "label": "no final output: the agent stopped without a final answer",
    }
