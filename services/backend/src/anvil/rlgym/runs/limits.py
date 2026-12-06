"""D-169 (owner, 28 Nov 2026): one tool-call limit per episode, from the activated template.

Before D-169 a live episode stopped after 40 model turns (live_agent's own default) and the runner loop after 80 steps,
neither from the template, and the agent was never told. Run-0249's Haiku episodes were cut at 40 tool calls before a
final answer.

Now:
- The limit comes from the activated template's execution limits (`tool_calls`, and `wall_seconds` when present),
  stored on the activation (catalog.template_activations.execution_limits) and frozen with each run's manifest.
- A template activation that states none (every activation before 28 Nov: Studio's activation document did not carry
  execution.limits) gets DEFAULT_TOOL_CALLS, labelled as RL Gym's default, never as the template's.
- The live agent and the runner loop use the same number. The agent is told it in the system message, sees how many
  remain after every result, and is told at its last call to answer now.
- An episode that uses them all without a final answer is recorded "ran out of tool calls" (still a failed episode).
"""

from anvil.rlgym.common import GymError

# RL Gym's default when the activation states no limit. 100 is what ADI Forge's KYC Judgment template (v6) states in
# execution.limits.tool_calls; it is still RL Gym's default here, since the activation did not carry it.
DEFAULT_TOOL_CALLS = 100
MAX_TOOL_CALLS = 1000
RAN_OUT_CAUSE = "ran out of tool calls"
SOURCE_TEMPLATE = "template"
SOURCE_DEFAULT = "RL Gym default (the template activation states no tool-call limit)"


def from_doc(doc):
    """The execution limits a template activation document states ({"tool_calls", "wall_seconds"?}), or None.
    Read from `limits` or `execution.limits` (Studio's template keeps them under execution). Refused when malformed."""
    raw = doc.get("limits")
    if raw is None and isinstance(doc.get("execution"), dict):
        raw = doc["execution"].get("limits")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise GymError(
            "VALIDATION_FAILED",
            "limits must be an object {tool_calls, wall_seconds?}",
            {"field": "limits"},
        )
    out = {}
    for key, top in (("tool_calls", MAX_TOOL_CALLS), ("wall_seconds", 24 * 3600)):
        v = raw.get(key)
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= top:
            raise GymError(
                "VALIDATION_FAILED",
                f"limits.{key} must be a whole number from 1 to {top}",
                {"field": f"limits.{key}"},
            )
        out[key] = v
    return out or None


def for_activation(act):
    """{"tool_calls", "wall_seconds", "source"} for a run on this activation (frozen into the manifest's template)."""
    stated = (act or {}).get("execution_limits") or {}
    if stated.get("tool_calls"):
        return {
            "tool_calls": int(stated["tool_calls"]),
            "wall_seconds": stated.get("wall_seconds"),
            "source": SOURCE_TEMPLATE,
        }
    return {
        "tool_calls": DEFAULT_TOOL_CALLS,
        "wall_seconds": stated.get("wall_seconds"),
        "source": SOURCE_DEFAULT,
    }


def for_run(template_block):
    """The limits frozen in a manifest's template block; a manifest from before D-169 gets the default."""
    frozen = (template_block or {}).get("limits")
    if isinstance(frozen, dict) and frozen.get("tool_calls"):
        return frozen
    return {"tool_calls": DEFAULT_TOOL_CALLS, "wall_seconds": None, "source": SOURCE_DEFAULT}


def episode_seconds(run_timeout_s, lim):
    """The episode's wall-clock limit: the run's own timeout, shortened (never lengthened) by the template's."""
    wall = (lim or {}).get("wall_seconds")
    return min(run_timeout_s, wall) if wall else run_timeout_s


def label(lim):
    """One line for admission and the report."""
    src = "from the template" if lim["source"] == SOURCE_TEMPLATE else lim["source"]
    wall = f"; at most {lim['wall_seconds']} s per episode" if lim.get("wall_seconds") else ""
    return f"At most {lim['tool_calls']} tool calls per episode ({src}){wall}"


# --- what the agent is told ------------------------------------------------------------------------------------------


def budget_line(n):
    """Added to the system message."""
    return (
        f"Tool-call budget: you may make at most {n} tool calls in this episode. After each result you are told how "
        "many remain. When none remain, you cannot call another operation: give your final answer."
    )


def remaining_line(left, n):
    """Added to each observation the model is shown."""
    if left <= 0:
        return (
            f"[Tool calls left: 0 of {n}. That was your last tool call. Give your final answer now, as one JSON "
            'object {"final": {...}}.]'
        )
    return f"[Tool calls left: {left} of {n}.]"


def ran_out(n, made, source):
    """The record kept in the sealed evidence when the budget ran out without a final answer."""
    return {
        "limit": n,
        "tool_calls": made,
        "limit_source": source,
        "cause": RAN_OUT_CAUSE,
        "note": f"Used all {n} tool calls without giving a final answer: scored as a failed episode.",
    }
