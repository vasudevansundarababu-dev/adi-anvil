"""Step order for compiled procedures that declare conditional steps."""

from anvil.rlgym.v3.eval_plan import procedure_domain


def for_episode(template, case_kind, observation):
    """Return the applicable procedure and each scored step's unmet order requirements.

    The conditional-step contract opts into step-local order. Older compiled procedures
    retain their existing grades when a sealed episode is re-scored.
    """
    if not template or not any(step.get("skip_when") for step in template["steps"]):
        return template, None

    events = [event for event in observation.get("plan_actions", []) if event["applied"]]
    applicable = [step for step in template["steps"]
                  if not step.get("applies_to") or case_kind in step["applies_to"]]
    completed = {event["name"] for event in events if event["kind"] == "step"}
    finishing = next((step["name"] for step in applicable if step["finishing"]), None)
    applied_decision = next(
        (event["name"] for event in reversed(events) if event["kind"] == "decision" and event["name"]),
        None,
    )
    decision = _final_decision(template, observation, finishing, completed, applied_decision)
    optional = {step["name"] for step in applicable if decision in step.get("skip_when", [])}
    steps = [
        {**step, "mandatory": step["mandatory"] and step["name"] not in optional,
         "needs_first": [name for name in step["needs_first"] if name not in optional]}
        for step in applicable
        if step["name"] not in optional or step["name"] in completed or step["finishing"]
    ]
    procedure = {**template, "steps": steps}
    names, domain = procedure_domain(procedure, case_kind)
    failures = {step["name"]: set() for step in steps if "order" in step["parts"]}
    established = set()
    for event in events:
        kind, name = event["kind"], event["name"]
        action = names.get((kind, name))
        if action:
            step = name if kind == "step" else event.get("step")
            if kind == "decision" and step not in failures:
                step = finishing
            if step in failures:
                requirements = set(domain["actions"][action]["requires"])
                if kind == "decision":
                    step_action = names[("step", step)]
                    requirements.update(
                        fact for fact in domain["actions"][step_action]["requires"]
                        if fact.startswith("done:")
                    )
                if kind == "step" and step == finishing and decision and not applied_decision:
                    decision_action = names[("decision", decision)]
                    requirements.update(domain["actions"][decision_action]["requires"])
                failures[step].update(requirements - established)
        established.update(event["established_facts"])
    return procedure, {
        name: sorted(missing) if name in completed else ["Step completion was not recorded"]
        for name, missing in failures.items()
    }


def _final_decision(template, observation, finishing, completed, applied_decision):
    if not observation.get("finished"):
        return None
    decisions = {row["name"] for row in template.get("decisions", [])}
    if applied_decision:
        return applied_decision if applied_decision in decisions else None
    if finishing not in completed or any(
        event["kind"] == "decision" and event["name"] for event in observation.get("plan_actions", [])
    ):
        return None
    output = observation.get("procedure_outputs", observation.get("outputs", {})).get(finishing)
    if isinstance(output, dict):
        output = output.get("finding")
    return output if isinstance(output, str) and output in decisions else None
