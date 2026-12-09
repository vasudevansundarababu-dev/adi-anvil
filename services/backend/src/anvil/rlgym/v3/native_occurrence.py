"""Observe a released classification route independently from rubric correctness."""

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.route_actions import gap_terminal


def _qualified(action_id, domain, bindings):
    action = domain["actions"].get(action_id) or {}
    binding = bindings.get(action_id) or {}
    target = action.get("target")
    if (
        action.get("target_type") == "route"
        and (
            action_id == f"route:{target}"
            or gap_terminal(action_id, target, domain["actions"], bindings)
        )
        and action.get("effect_class") == binding.get("effect_class") == "CASE_ACTION"
        and binding.get("action_kind") != "deny_only"
        and binding.get("result_paths", {}).get("case.route") == "/record/route"
        and binding.get("operation_id")
    ):
        return target, binding["operation_id"]
    return None


def observe(configured, domain, bindings, steps, sealed_calls, completed_routes):
    """Return occurrence or confirmed absence only for a complete sealed native route."""
    if not configured or len(completed_routes) != 1:
        return {}
    sealed = {row["sequence"]: row for row in sealed_calls}
    if len(sealed) != len(sealed_calls):
        return {}
    final_route = completed_routes[0]
    witnesses = []
    for step in steps:
        qualified = _qualified(step["action"], domain, bindings)
        if not qualified or qualified[0] != final_route or step.get("successful") is not True:
            continue
        call = sealed.get(step["sequence"]) or {}
        output = step["output"]
        if (
            step["effect"] == "CASE_ACTION"
            and step["operation_id"] == call.get("operation_id") == qualified[1]
            and output.get("status") not in ("denied", "error")
            and (step["action"] == f"route:{final_route}" or output.get("status") == "completed")
            and (output.get("record") or {}).get("route") == qualified[0]
            and call.get("arguments_sha256") == jcs_sha256(step["arguments"])
            and call.get("output_sha256") == jcs_sha256(output)
        ):
            witnesses.append(step)
    if len(witnesses) != 1:
        return {}
    return {
        metric: {"action_id": action_id, "occurred": candidate[0] == final_route}
        for metric, action_id in configured.items()
        if (candidate := _qualified(action_id, domain, bindings))
    }
