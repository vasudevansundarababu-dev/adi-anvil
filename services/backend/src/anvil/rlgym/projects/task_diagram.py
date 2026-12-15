"""D-94: the procedure of an arrived V4 task, laid out for its diagram.

Read-only. Everything comes from the released template v4 that arrived with the project's verified
export; nothing is invented. Steps are ordered into layers by `needs_first`: a step sits one layer
after the last step it needs. Steps in the same layer have no order between them.
"""

from anvil.rlgym.common import GymError

STEP_KEYS = (
    "name",
    "establishes",
    "needs_first",
    "mandatory",
    "finishing",
    "result_kind",
    "reads",
    "rule_refs",
    "applies_to",
    "parts",
)


def layers(steps):
    """Group step names into layers by `needs_first`, keeping template order inside a layer.

    A step whose prerequisites are unknown or form a cycle cannot be placed; it is returned in
    `unplaced` so the screen can say so rather than guess an order.
    """
    names = [step["name"] for step in steps]
    known = set(names)
    depth = {}
    needs = {step["name"]: [n for n in step.get("needs_first") or []] for step in steps}
    unplaced = {name for name in names if any(n not in known for n in needs[name])}
    changed = True
    while changed:
        changed = False
        for name in names:
            if name in depth or name in unplaced:
                continue
            if all(n in depth for n in needs[name]):
                depth[name] = 1 + max((depth[n] for n in needs[name]), default=-1)
                changed = True
    unplaced |= known - set(depth)
    rows = []
    for name in names:
        if name in depth:
            while len(rows) <= depth[name]:
                rows.append([])
            rows[depth[name]].append(name)
    return rows, [name for name in names if name in unplaced]


def procedure_view(template):
    """The parts of a compiled template v4 the task diagram draws."""
    steps = [{key: step[key] for key in STEP_KEYS if key in step} for step in template.get("steps") or []]
    ordered, unplaced = layers(steps)
    return {
        "template": template.get("template") or {},
        "steps": steps,
        "layers": ordered,
        "unplaced": unplaced,
        "decisions": [{"name": d["name"]} for d in template.get("decisions") or []],
        "reviews": template.get("reviews") or [],
        "safety_gates": template.get("safety_gates") or [],
        "case_kinds": [{"name": k["name"]} for k in template.get("case_kinds") or []],
        # No field in the template, project or task names which agent does which step.
        "agents": None,
    }


def task_procedure(c, ws, pid, export_id):
    """The verified release's procedure for this export, or the reason it cannot be shown."""
    from anvil.rlgym.catalog.eval_readiness import verified_snapshot

    try:
        compiled, _ = verified_snapshot(c, ws, pid, export_id)
    except GymError as error:
        return None, error.message
    return procedure_view(compiled["template"]), None
