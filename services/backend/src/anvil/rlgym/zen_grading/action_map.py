"""Write-tool obligations owned by the project and pinned with its eval plan."""

from anvil.rlgym.common import require

FIELD = "action_mapping"


def validate(entries, plan, rules, write_tools=None):
    """Each entry requires one call to any of its ordered tools."""
    require(isinstance(entries, list), "VALIDATION_FAILED", "Send a list of required actions.")
    outcome = next(step for step in plan["steps"] if step.get("outcome"))
    finding = outcome.get("finding") or {}
    decisions = [finding.get("otherwise"), *(row.get("value") for row in finding.get("rules", []))]
    associated = {key for step in plan["steps"] for key in step.get("rules", [])}
    seen = set()
    for entry in entries:
        require(isinstance(entry, dict) and set(entry) == {"trigger", "value", "tools", "supports"},
                "VALIDATION_FAILED", "Choose a decision or rule, its write tools, and supporting rules.")
        trigger, value = entry["trigger"], entry["value"]
        require(isinstance(value, str) and bool(value), "VALIDATION_FAILED", "Choose an action trigger.")
        require(
            (trigger == "decision" and value in decisions)
            or (trigger == "rule" and value in associated and rules.get(value) == "action"),
            "VALIDATION_FAILED", f"{value} is not a decision or action rule in this eval plan.",
        )
        tools, supports = entry["tools"], entry["supports"]
        for choices in (tools, supports):
            require(isinstance(choices, list) and choices
                    and all(isinstance(item, str) and item for item in choices)
                    and len(set(choices)) == len(choices),
                    "VALIDATION_FAILED", "Choose distinct write tools and supporting rules for each action.")
        require(write_tools is None or set(tools) <= write_tools, "VALIDATION_FAILED",
                "Choose write tools from the project's fitted environment.")
        require(all(key in associated and rules.get(key) == "case" for key in supports),
                "VALIDATION_FAILED", "Choose supporting case rules associated with this eval plan.")
        identity = (trigger, value, frozenset(tools), frozenset(supports))
        require(identity not in seen, "VALIDATION_FAILED", "The same action is already listed for this trigger.")
        seen.add(identity)


def obligations(entries, decision, rows, *, excluded=None):
    """Resolve plan entries to answer IDs. None means a required supporting rule did not apply."""
    applying = [row for row in rows if row["applies"]]
    action_rules = {row["rule"] for row in applying if row["kind"] == "action"}
    obligations = {}
    for entry in entries:
        triggers = {decision} if entry["trigger"] == "decision" else action_rules
        if entry["value"] not in triggers:
            continue
        supports = set(entry["supports"]).difference(excluded or ())
        supporting = [row for row in applying if row["kind"] == "case" and row["rule"] in supports]
        complete = {row["rule"] for row in supporting} == supports
        rests_on = tuple(row["answer_evaluation"] for row in supporting) if complete else None
        tools = tuple(entry["tools"])
        # A decision and an applicable rule can name the same obligation.
        obligations.setdefault((frozenset(tools), rests_on), (tools, rests_on))
    return list(obligations.values())


def episode_evidence(entries, decision, rules, fact_map, trace):
    """Apply the plan's alternatives to matching action_taken facts for each affected rule."""
    from anvil.rlgym.zen_grading import facts

    evidence = {}
    for rule in rules:
        if rule.kind != "action":
            continue
        for fact in rule.facts:
            source = fact_map.get(fact) or {}
            if source.get("from") != "trace" or source.get("method") != "action_taken":
                continue
            params = source.get("parameters") or {}
            configured = set(facts._operations(params))
            accepted = {
                tool
                for entry in entries
                if entry["value"] == (decision if entry["trigger"] == "decision" else rule.key)
                and configured.intersection(entry["tools"])
                for tool in entry["tools"]
            }
            if accepted:
                evidence.setdefault(rule.key, {})[fact] = facts._action_taken(
                    facts._episode_evidence_trace(trace), {**params, "operation": sorted(accepted)}
                )
    return evidence
