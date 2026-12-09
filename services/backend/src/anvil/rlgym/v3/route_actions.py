"""Bind the alternate terminal to its exact canonical native route."""


def gap_terminal(action_id, route, actions, bindings):
    if not isinstance(route, str) or not route or action_id != f"route-with-gap:{route}":
        return False
    regular_id = f"route:{route}"
    regular, alternate = actions.get(regular_id, {}), actions.get(action_id, {})
    regular_binding, alternate_binding = bindings.get(regular_id), bindings.get(action_id)
    terminal = f"route-{route}"
    return (
        regular_binding is not None
        and regular_binding == alternate_binding
        and regular_binding.get("effect_class") == "CASE_ACTION"
        and regular_binding.get("action_kind") != "deny_only"
        and regular_binding.get("result_paths", {}).get("case.route") == "/record/route"
        and regular_binding.get("operation_id")
        and regular.get("target") == route
        and regular.get("effect_class") == "CASE_ACTION"
        and regular.get("target_type") == "route"
        and regular.get("adds") == [terminal]
        and {key: value for key, value in regular.items() if key != "requires"}
        == {key: value for key, value in alternate.items() if key != "requires"}
        and f"not {terminal}" in regular.get("requires", ())
        and {
            f"eligible-gap-route-{route}",
            "gap-present",
            "gap-escalated",
            f"not {terminal}",
            *(guard for guard in regular["requires"] if not guard.startswith("checked-")),
        }
        <= set(alternate.get("requires", ()))
    )
