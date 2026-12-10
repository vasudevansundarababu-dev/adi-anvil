"""Actor-facing planning guidance from the approved task, policy and qualified tool catalog."""

import hashlib
import json
from dataclasses import dataclass
from datetime import date

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import pddl_lite

_AUTHORED_LISTS = {
    "type_sections": ("type", "recognise", "decision_rule"),
    "procedure_rows": ("check", "clause", "needs_first", "result_type"),
    "human_reviews": ("role", "before_action", "evidence_package"),
}


def procedure(task, provenance, bundle_sha256, *, bindings, as_of=None):
    """Read and project only the exact approved analyst procedure and cited policy words."""
    from anvil.rlgym import integrations

    human = provenance["owner_task_binding"]
    raw = task["private"]
    require(
        isinstance(raw, dict)
        and jcs_sha256(raw) == task["package_sha256"]
        and raw.get("task_id") == str(task["task_id"]) == human["task_id"]
        and raw.get("revision") == task["revision"] == human["submission_version"]
        and raw.get("authored", {}).get("scenario") == task["actor"].get("assignment"),
        "HASH_MISMATCH",
        "The analyst procedure does not match the approved imported task",
    )
    authored = raw["authored"]
    require(
        all(
            isinstance(authored.get(name), list)
            and all(isinstance(row, dict) and set(fields) <= row.keys() for row in authored[name])
            for name, fields in _AUTHORED_LISTS.items()
        ),
        "CONTENT_BLOCKED",
        "The signed task does not contain its structured procedure",
    )
    visible = {
        name: [{key: row[key] for key in fields} for row in authored[name]]
        for name, fields in _AUTHORED_LISTS.items()
    }
    clauses = sorted({row["clause"] for row in visible["procedure_rows"]})
    require(clauses, "CONTENT_BLOCKED", "The signed analyst procedure has no cited clauses")
    by_id = {row["id"]: row for row in bindings}
    require(
        {row["check"] for row in visible["procedure_rows"]} == by_id.keys()
        and all(
            by_id[row["check"]]["result_type"] == row["result_type"]
            and row["clause"] in by_id[row["check"]]["clauses"]
            for row in visible["procedure_rows"]
        ),
        "HASH_MISMATCH",
        "The signed analyst checks differ from the approved compiled procedure",
    )
    library, values = integrations.authoring_plan_sources(
        provenance["project_id"], bundle_sha256, provenance["policy"], provenance["values"]
    )
    mappings = values.get("clause_map") or {}
    reviewed = []
    current = as_of or date.today()
    for clause in clauses:
        rules = [rule for rule in library["rules"] if rule["rule_id"] == mappings.get(clause)]
        require(
            len(rules) == 1,
            "CONTENT_BLOCKED",
            "A cited clause has no exact reviewed policy mapping",
        )
        versions = [
            version
            for version in rules[0]["versions"]
            if version["approval"]["state"] == "approved"
            and version["effective"]["mode"] == "from_date"
            and version["effective"].get("from")
            and date.fromisoformat(version["effective"]["from"]) <= current
        ]
        require(
            len(versions) == 1,
            "CONTENT_BLOCKED",
            "A cited clause needs one current approved revision in the pinned policy package",
        )
        (version,) = versions
        text = version.get("text")
        source = version["source"]
        documents = [
            item
            for item in library["documents"]
            if (item["document_id"], item["document_version"])
            == (source["document_id"], source["document_version"])
        ]
        require(
            isinstance(text, str)
            and bool(text.strip())
            and hashlib.sha256(text.encode()).hexdigest() == version["text_sha256"]
            and len(documents) == 1
            and bool(source.get("locator")),
            "HASH_MISMATCH",
            "The reviewed clause text or its cited document did not match the policy revision",
        )
        reviewed.append(
            {
                "clause": clause,
                "text": text,
                "source": {"title": documents[0]["title"], "locator": source["locator"]},
                "effective_from": version["effective"]["from"],
            }
        )
    return {"authored": visible, "reviewed_policy_clauses": reviewed}


@dataclass(frozen=True)
class Contract:
    problem: dict
    guidance: str


def prerequisite(atom, actions):
    if atom == "gap-present":
        return "a declared decisive source is unavailable"
    if atom.startswith("not blocked-"):
        return "the signed safety gate permits the action"
    producers = [name for name, action in actions.items() if atom in action["adds"]]
    return " or ".join(producers) if producers else "an enabled source or required authority"


def public_actions(domain, offered_ids, initial_facts):
    candidates = {
        name: action
        for name, action in domain["actions"].items()
        if action.get("action_kind") != "deny_only"
        and (name in offered_ids or action["effect_class"] in {"CHECK", "HUMAN_REVIEW"})
    }
    possible = set(initial_facts)
    reachable = {}
    while True:
        added = {
            name: action
            for name, action in candidates.items()
            if name not in reachable
            and not pddl_lite._unmet(action["requires"], frozenset(possible))
        }
        if not added:
            return {name: action for name, action in candidates.items() if name in reachable}
        reachable.update(added)
        possible.update(atom for action in added.values() for atom in action["adds"])


def public_problem(domain, offered_ids):
    """Use public capabilities, never the scored case's goal or starting facts, for proposals."""
    offered = set(offered_ids)
    available = {
        atom
        for name, action in domain["actions"].items()
        if name in offered and action["effect_class"] == "READ"
        for atom in action["requires"]
        if atom.startswith("available-")
    }
    if "submit-for-review" in offered:
        available.update(
            atom
            for action in domain["actions"].values()
            if action["effect_class"] == "HUMAN_REVIEW"
            for atom in action["requires"]
            if atom.startswith("available-review-")
        )
    if any("gap-present" in domain["actions"][name]["requires"] for name in offered):
        # A proposed evidence-request branch is conditional even if a tool is available.
        available.add("gap-present")
    actions = public_actions(domain, offered, available)
    routes = [
        action["target"]
        for name, action in actions.items()
        if name in offered and action["target_type"] == "route"
    ]
    return pddl_lite.problem(available, routes)


def revalidate(domain, offered_ids, plans):
    """Repeat the exact public proposal checks on the recorded plans before private scoring."""
    from anvil.rlgym.v3.plan_gate import SUBMIT_PLAN, PlanGate

    catalog = {name: {"effect": domain["actions"][name]["effect_class"]} for name in offered_ids}
    gate = PlanGate(catalog, domain, public_problem(domain, offered_ids), public_feedback=True)
    return bool(plans) and all(gate.intercept(SUBMIT_PLAN, plan)["ok"] for plan in plans)


def contract(domain, offered_ids, procedure):
    problem = public_problem(domain, offered_ids)
    actions = public_actions(domain, offered_ids, problem["initial_facts"])
    rows = [
        {
            "action": name,
            "effect": action["effect_class"],
            "after": [
                prerequisite(atom, actions)
                for atom in action["requires"]
                if not atom.startswith("available-")
            ],
        }
        for name, action in actions.items()
    ]
    guidance = (
        "\n\nApproved analyst procedure\n"
        + json.dumps(
            {name: procedure["authored"][name] for name in _AUTHORED_LISTS},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n\nReviewed policy clauses\n"
        + "\n\n".join(
            f"{row['clause']} — {row['source']['title']} ({row['source']['locator']})\n{row['text']}"
            for row in procedure["reviewed_policy_clauses"]
        )
        + "\n\nPlanning action IDs (use these exact strings in submit_plan.steps[].action; do not write prose there). "
        + "Read and case actions use their matching tool IDs. Put check:<id> in the plan, then record that check "
        + "using submit_check with its check_id. Include the independent review as a plan step when required; "
        + "the environment supplies that review, and the actor must read its status before governed closure. "
        + "In version 1, plan a provisional route conditional on what the evidence shows. "
        + "Plan acceptance does not confirm a route or authorize action before evidence and independent review. "
        + "Request evidence only when an actual decisive gap is found. Replan with the same ID and a trigger "
        + "if the observed evidence calls for another route. "
        + "Start at plan version 1; rejected attempts do not advance the version.\n"
        + json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    )
    return Contract(problem, guidance)
