"""Per-step order for compiled procedures that opt in with an explicit marker.

A compiled procedure turns this on with ``order_grading: "per_step"``. Its presence, never the presence of
``skip_when``, decides how order is graded (principle 19: grading does not switch on template content).
Procedures without the marker, including every one released before it, keep their existing grades.

Which steps may be skipped follows the case's pinned right answer (owner decision #96): a step whose
``skip_when`` lists the case's right decision is optional. The agent's own decision never waives a step,
so an agent that skips a step the right answer needs has not completed it, a process failure.
"""

from anvil.rlgym.v3.eval_plan import procedure_domain

MARKER = "order_grading"
PER_STEP = "per_step"
NOT_COMPLETED = "Step completion was not recorded"


def enabled(template):
    return bool(template) and template.get(MARKER) == PER_STEP


def validate(template):
    """Refuse a malformed ``skip_when``: it must be a list of distinct decision names the procedure defines."""
    decisions = {row.get("name") for row in template.get("decisions") or []}
    for step in template.get("steps") or []:
        if "skip_when" not in step:
            continue
        names = step["skip_when"]
        if (not isinstance(names, list) or not names
                or not all(isinstance(name, str) and name for name in names)
                or len(set(names)) != len(names)):
            raise ValueError(f"Step {step.get('name')!r}: skip_when must be a list of distinct decision names.")
        unknown = sorted(set(names) - decisions)
        if unknown:
            raise ValueError(f"Step {step.get('name')!r}: skip_when names no decision of the procedure: "
                             + ", ".join(unknown) + ".")
    marker = template.get(MARKER)
    if marker is not None and marker != PER_STEP:
        raise ValueError(f"Unknown order_grading {marker!r}.")


def _values(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _values(item)
    elif isinstance(value, list):
        for item in value:
            yield from _values(item)
    else:
        yield value


def right_decision_from_reference(template, reference):
    """The case's right decision from the suite's case proof (derived from the case's pinned ZEN answers)."""
    names = {row["name"] for row in template.get("decisions") or []}
    exemplar = (reference or {}).get("exemplar") or {}
    decision = (exemplar.get("decision") or {}).get("name")
    return decision if isinstance(decision, str) and decision in names else None


def right_decision_from_answer(template, case_kind, answer):
    """The case's right decision from its pinned ZEN answer: the value rules' pinned results (``rule_results``,
    the values the grader compares the agent's decision with). Results of the deciding steps' rules count first
    (decision steps, else the finishing step); None unless exactly one decision of the procedure is named."""
    if not isinstance(answer, dict):
        return None
    names = {row["name"] for row in template.get("decisions") or []}
    steps = [step for step in template["steps"] if not step.get("applies_to") or case_kind in step["applies_to"]]
    deciding = [s for s in steps if s.get("result_kind") == "decision"] or [s for s in steps if s.get("finishing")]
    refs = {str(ref).split("@")[0] for step in deciding for ref in step.get("rule_refs") or []}
    results = [row for row in (answer.get("rule_results") or {}).values() if isinstance(row, dict)]
    for rows in ([r for r in results if str(r.get("rule") or "").split("@")[0] in refs], results):
        found = {value for row in rows for value in _values(row.get("value"))
                 if isinstance(value, str) and value in names}
        if found:
            return found.pop() if len(found) == 1 else None
    return None


def for_episode(template, case_kind, observation, right_decision=None):
    """Return the applicable procedure and each scored step's unmet order requirements.

    ``right_decision`` is the case's pinned right answer. Without the opt-in marker this returns
    ``(template, None)`` and the existing grading runs unchanged.
    """
    if not enabled(template):
        return template, None
    validate(template)

    events = [event for event in observation.get("plan_actions", []) if event["applied"]]
    applicable = [step for step in template["steps"]
                  if not step.get("applies_to") or case_kind in step["applies_to"]]
    completed = {event["name"] for event in events if event["kind"] == "step"}
    finishing = next((step["name"] for step in applicable if step["finishing"]), None)
    applied_decision = next(
        (event["name"] for event in reversed(events) if event["kind"] == "decision" and event["name"]),
        None,
    )
    # The agent's decision only decides which decision action's prerequisites (reviews, gates) it had to meet.
    agent_decision = _agent_decision(template, observation, finishing, completed, applied_decision)
    optional = {step["name"] for step in applicable
                if right_decision is not None and right_decision in step.get("skip_when", [])}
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
                if kind == "step" and step == finishing and agent_decision and not applied_decision:
                    decision_action = names[("decision", agent_decision)]
                    requirements.update(domain["actions"][decision_action]["requires"])
                failures[step].update(requirements - established)
        established.update(event["established_facts"])
    return procedure, {
        name: sorted(missing) if name in completed else [NOT_COMPLETED]
        for name, missing in failures.items()
    }


def _agent_decision(template, observation, finishing, completed, applied_decision):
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
