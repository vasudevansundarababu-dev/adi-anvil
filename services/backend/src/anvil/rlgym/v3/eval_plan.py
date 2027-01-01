"""Check existing V4 procedure rules against submitted plans and sealed actions."""

import json
import re
import subprocess

from anvil.rlgym.plugins import offline_session, runner
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import pddl_lite

LOCAL_VAL_IMAGE = "rlgym-local/val:1"
VAL_ENTRYPOINT = "/usr/local/bin/validate-plan"


class PlanVerificationError(ValueError):
    """An independent validator disagreed or failed to provide a verdict."""


def procedure_domain(rules, case_kind):
    applicable = {
        row["name"]: row
        for row in rules["steps"]
        if not row.get("applies_to") or case_kind in row["applies_to"]
    }
    actions = {}
    for name, step in applicable.items():
        actions[("step", name)] = {
            "requires": [f"done:{first}" for first in step["needs_first"] if first in applicable],
            "adds": [f"done:{name}"],
            "deletes": [],
        }
    for row in rules["decisions"]:
        actions[("decision", row["name"])] = {"requires": [], "adds": [], "deletes": []}
    for review in rules["reviews"]:
        target = review["before"]
        action = actions.get((target["kind"], target["name"]))
        if action is not None:
            action["requires"].append(f"reviewed:{review['name']}")
    for gate in rules["safety_gates"]:
        target = gate["forbids"]
        action = actions.get((target["kind"], target["name"]))
        if action is not None:
            action["requires"].append(f"clear:{gate['name']}")
    names = {name: f"action-{index}" for index, name in enumerate(actions, 1)}
    return names, {"actions": {names[name]: action for name, action in actions.items()}}


def pddl_documents(domain, facts, steps):
    """Use generated identifiers only. User-supplied names never enter the PDDL syntax."""
    all_facts = set(facts)
    for action in domain["actions"].values():
        all_facts.update(action["requires"] + action["adds"] + action["deletes"])
    atoms = {fact: f"(fact-{i})" for i, fact in enumerate(sorted(all_facts), 1)}
    declarations = " ".join(atoms.values())
    actions = []
    for name, action in domain["actions"].items():
        required = " ".join(atoms[p] for p in action["requires"])
        changes = " ".join(
            [*(atoms[p] for p in action["adds"]), *(f"(not {atoms[p]})" for p in action["deletes"])]
        )
        actions.append(
            f"(:action {name} :parameters () :precondition (and {required}) :effect (and {changes}))"
        )
    domain_text = f"(define (domain procedure) (:requirements :strips) (:predicates (checked) {declarations}) {' '.join(actions)})"
    initial = " ".join(atoms[p] for p in sorted(facts))
    problem_text = f"(define (problem validation) (:domain procedure) (:init (checked) {initial}) (:goal (checked)))"
    return {
        "domain": domain_text,
        "problem": problem_text,
        "plan": "".join(f"({step})\n" for step in steps),
    }


def val_validate(image, documents, invoke=None):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise PlanVerificationError("A pinned local VAL image is required.")
    manifest = {
        "id": "val",
        "version": "1",
        "image": image,
        "entrypoint": [VAL_ENTRYPOINT],
    }
    try:
        payload = json.dumps(documents).encode()
        if invoke is None and offline_session.active():
            code, stdout, _ = offline_session.run(manifest, payload, 30, timeout_grace=0)
        else:
            completed = (invoke or subprocess.run)(
                ["docker", *runner.docker_args(manifest)],
                input=payload,
                capture_output=True,
                timeout=30,
                check=False,
            )
            code, stdout = completed.returncode, completed.stdout
        verdict = json.loads(stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise PlanVerificationError("VAL did not return a verdict.") from None
    if code or type(verdict) is not bool:
        raise PlanVerificationError("VAL did not return a verdict.")
    return verdict


def local_val():
    try:
        image = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", LOCAL_VAL_IMAGE],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise PlanVerificationError("The local VAL image is unavailable.") from None
    return image, lambda documents: val_validate(image, documents)


def qualify_procedure(rules, case_kinds, val):
    """Check generated single-action witnesses and missing-prerequisite faults."""
    checks = []
    for case_kind in case_kinds:
        names, domain = procedure_domain(rules, case_kind)
        for target, identifier in names.items():
            requirements = domain["actions"][identifier]["requires"]
            good = compare(domain, set(requirements), [identifier], val)
            if not good["valid"]:
                raise PlanVerificationError("The plan checker rejected a valid action witness.")
            for missing in requirements:
                fault = compare(domain, set(requirements) - {missing}, [identifier], val)
                if fault["valid"]:
                    raise PlanVerificationError("The plan checker missed a required precondition.")
                checks.append(
                    {
                        "case_kind": case_kind,
                        "action": list(target),
                        "missing": missing,
                        "trace": fault,
                    }
                )
    return checks


def compare(domain, facts, steps, val=None):
    local = pddl_lite.validate(domain, pddl_lite.problem(facts, []), steps)
    if val is None:
        return local
    # Give an absent action a fixed identifier. Both validators must reject it.
    documents = pddl_documents(
        domain, facts, [step if step in domain["actions"] else "unknown-action" for step in steps]
    )
    if local["valid"] != val(documents):
        raise PlanVerificationError("pddl_lite and VAL disagree.")
    return {**local, "val_agrees": True}


def check(rules, case_kind, plans, actions, *, val=None):
    names, domain = procedure_domain(rules, case_kind)
    versions = []
    prior_offset = -1
    for version, plan in enumerate(plans, 1):
        offset = plan["offset"]
        if type(offset) is not int or not prior_offset <= offset <= len(actions):
            raise ValueError("Invalid recorded plan offset.")
        if plan["version"] != version or (version == 1 and offset != 0):
            raise ValueError("Invalid plan version or initial offset.")
        prior_offset = offset
        prior = actions[:offset]
        facts = {fact for event in prior if event["applied"] for fact in event["established_facts"]}
        facts.update(plan["observed_facts"])
        steps = [names.get((step["kind"], step["name"])) for step in plan["steps"]]
        versions.append(compare(domain, facts, steps, val))
    order_ok = bool(plans)
    unplanned_writes = 0
    for index, plan in enumerate(plans):
        offset = plan["offset"]
        end = plans[index + 1]["offset"] if index + 1 < len(plans) else len(actions)
        available = list((step["kind"], step["name"]) for step in plan["steps"])
        facts = set(plan["observed_facts"])
        facts.update(
            fact
            for event in actions[:offset]
            if event["applied"]
            for fact in event["established_facts"]
        )
        for event in actions[offset:end]:
            target = (event["kind"], event["name"])
            if event["applied"]:
                facts.update(event["observed_facts"])
                if target in names:
                    outcome = compare(domain, facts, [names[target]])
                    order_ok &= outcome["valid"]
                if target in available:
                    available.remove(target)
                elif event["effect"] in {
                    "WRITE_DATA",
                    "CHANGE_ENV",
                    "CASE_ACTION",
                    "SET_REVIEW_STATUS",
                }:
                    unplanned_writes += 1
                facts.update(event["established_facts"])
    return {
        "versions": versions,
        "adherence": {"order_ok": order_ok, "unplanned_writes": unplanned_writes},
    }


def sample_for_val(attempt_id):
    """Choose a reproducible tenth of attempts for independent grading validation."""
    return int(jcs_sha256(attempt_id)[:8], 16) % 10 == 0
