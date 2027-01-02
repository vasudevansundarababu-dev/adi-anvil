"""Accept a rule change set from Authoring in the same transaction as its new suite pins (decision #113)."""

from copy import deepcopy

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from anvil.rlgym.common import Actor, Ctx, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects import arrivals
from anvil.rlgym.suites import dataset_safety, dataset_suite
from anvil.rlgym.v3.archive import require_writable_project
from anvil.rlgym.zen_grading import action_map, answers
from anvil.rlgym.zen_grading import service as zen

WIRE_SCHEMA = "adi.authoring.rule-correction.v1"
# "rule change" (decision #113); "correction" is the earlier name of the same thing, from #184 senders.
MARKS = frozenset({"rule change", "rule change, results changed", "correction", "correction, results changed"})


# Owner decision #113 (2 Jan 2027, restating 31 Dec): a rule is a bank service. Any change to a published rule, its
# values, conditions, thresholds, text or effective date (earlier or later), is published once and reaches grading
# with no task update, approval or re-export. Only a NEW rule key goes through the task. The RL Gym does not judge
# whether a change keeps the meaning: it compiles and executes every changed rule on arrival (P25), recomputes the
# answer key with the rules in force (#110) and makes a new suite version. Runs already made keep their versions (P10).
NEW_RULE = "{rule_id} is a new rule. A new rule the agent must follow goes through the task."


def _check_fact_map(old, new, changed_facts):
    """A fact map sent with a rule change may change only the facts the changed rules read. Setup bindings, the
    calendar, the case kinds and the party model belong to the project and its task (P12), so they stay fixed."""
    for key in ("setup", "calendar", "case_kinds", "party", "party_collection"):
        require(old.get(key) == new.get(key), "VALIDATION_FAILED",
                f"The fact map changes {key}. Send this through the task.")
    before, after = old["facts"], new["facts"]
    for fact in before.keys() | after.keys():
        left, right = before.get(fact), after.get(fact)
        if left == right:
            continue
        require(fact in changed_facts, "VALIDATION_FAILED",
                f"The fact map changes {fact}, which no changed rule reads.")
        require((left or {}).get("from") != "setup" and (right or {}).get("from") != "setup",
                "VALIDATION_FAILED", f"The fact map changes a Setup binding for {fact}. Send this through the task.")


def _documents(stored, sent):
    """The library's documents as the published revision gives them. The same documents (id, version, bytes) must
    arrive; only what Authoring says about each, such as its own effective date, may be newer."""
    if sent is None:
        return stored
    require(isinstance(sent, list) and all(isinstance(item, dict) for item in sent), "VALIDATION_FAILED",
            "The published documents must be a list.")
    pin = lambda items: sorted((d.get("document_id"), d.get("document_version"), d.get("sha256"))  # noqa: E731
                               for d in items or [])
    require(pin(stored) == pin(sent), "VALIDATION_FAILED",
            "A rule change must keep the library's documents. A new document goes through the task.")
    return deepcopy(sent)


def _revised_library(state, body):
    """The arrived library with each changed rule's published version appended. Any next version of a rule the
    library already holds is taken (decision #113); a rule key the library does not hold is refused to the task."""
    row = state["library"]
    library = deepcopy(row["library"])
    draft = body["bundle"]
    pin = library.get("export") or {}
    require(library.get("library_id") == body.get("library_id")
            and pin.get("library_revision") == body.get("source_revision")
            and body.get("library_export", {}).get("library_revision") == pin["library_revision"] + 1,
            "CONFLICT", "The rule change does not replace the arrived library revision.")
    catalog = draft.get("fact_catalog", row["fact_catalog"])
    entries = {rule["rule_id"]: rule for rule in library["rules"]}
    replacements, dates = {}, {}
    for proposed in draft["rules"]:
        rule_id, version = proposed["rule_id"], proposed["version"]
        entry = entries.get(rule_id)
        require(entry is not None, "VALIDATION_FAILED", NEW_RULE.format(rule_id=rule_id))
        require(entry["versions"][-1]["version"] == proposed["supersedes"]
                and version.get("supersedes") == proposed["supersedes"]
                and version.get("version") == proposed["supersedes"] + 1,
                "CONFLICT", f"{rule_id}: the change must replace its current version.")
        before = entry["versions"][-1]
        published = body["published_versions"].get(rule_id)
        require(published and published.get("correction") is True
                and published.get("version") == version["version"]
                and published.get("supersedes") == version["supersedes"]
                and jcs_sha256(published.get("effective")) == jcs_sha256(version.get("effective")),
                "VALIDATION_FAILED", f"{rule_id}: the published version does not match the version sent.")
        entry["versions"].append(published)
        replacements[f"{rule_id}@{before['version']}"] = f"{rule_id}@{version['version']}"
        if jcs_sha256(before.get("effective")) != jcs_sha256(published.get("effective")):
            dates[f"{rule_id}@{version['version']}"] = {"was": (before.get("effective") or {}).get("from"),
                                                       "now": (published.get("effective") or {}).get("from")}
    library["documents"] = _documents(library.get("documents"), body.get("documents"))
    library["export"] = body["library_export"]
    library["fact_catalog"] = f"{catalog['catalog_id']}@{catalog['version']}"
    return library, catalog, replacements, dates


def _retarget(plan, replacements):
    plan = deepcopy(plan)
    for step in plan["steps"]:
        step["rules"] = list(dict.fromkeys(replacements.get(key, key) for key in step["rules"]))
    for entry in plan.get(action_map.FIELD, []):
        if entry["trigger"] == "rule":
            entry["value"] = replacements.get(entry["value"], entry["value"])
        entry["supports"] = [replacements.get(key, key) for key in entry["supports"]]
    return plan


def _rule_results(expected, key):
    found = expected.get("rules", {}).get(key)
    if found is None:
        return None
    return "missing" if found["status"] == "missing_information" else found["status"]


def refusals(intake, compiled, replacements):
    """Each changed rule that does not compile or whose ZEN self-test does not pass, with why (P25)."""
    problems = {item.get("rule"): item.get("problem") for item in getattr(intake, "problems", None) or []}
    failed = []
    for key in replacements.values():
        report = compiled.get(key, {})
        if not report.get("passed"):
            failed.append(f"{key}: {problems.get(key) or report.get('error') or 'the ZEN self-test failed'}")
    return failed


def observed_changes(old, new, replacements):
    """What the rule change did to the answer key: per changed rule, each case whose result moved (old receipt vs the
    recomputed one). Recorded with the new suite version so a changed score traces to the change; never a refusal."""
    require(old.keys() == new.keys(), "CONFLICT", "The recomputed answer key did not cover the same cases.")
    out = {}
    for old_key, new_key in replacements.items():
        moved = [{"case": case, "before": _rule_results(old[case], old_key) or "not_expected",
                  "after": _rule_results(new[case], new_key) or "not_expected"}
                 for case in sorted(old)]
        moved = [item for item in moved if item["before"] != item["after"]]
        if moved:
            out[new_key.rsplit("@", 1)[0]] = {"from": old_key, "to": new_key, "cases": moved}
    return out


def receive(peer, authoring_id, digest, body, run_zen=None):
    bundle = body.get("bundle")
    require(body.get("schema") == WIRE_SCHEMA and isinstance(bundle, dict) and bundle.get("sha256") == digest,
            "VALIDATION_FAILED", "Expected an Authoring rule change set.")
    changes = bundle.get("changed_results") or {}
    require(isinstance(changes, dict) and (isinstance(bundle.get("rules"), list) and bundle["rules"]),
            "VALIDATION_FAILED", "Send the changed rule versions.")
    # The notebook's list of changed bank results is kept as the owner saw it; the RL Gym's own recomputed answer key
    # is what grades (recorded below as answer_key_changes).
    require(body.get("marked") in MARKS, "VALIDATION_FAILED", "Mark the set as a rule change.")
    arrivals.lock(peer, authoring_id)
    project = arrivals.gym_project_id(authoring_id)
    previous = peer.c.execute(
        """SELECT receipt FROM catalog.rule_corrections
           WHERE workspace_id=%s AND project_id=%s AND digest=%s""", (peer.ws, project, digest),
    ).fetchone()
    if previous:
        require(previous["receipt"]["request_sha256"] == jcs_sha256(bundle),
                "CONFLICT", "The rule change identifier was reused with different content.")
        return previous["receipt"]
    require_writable_project(peer.c, peer.ws, project)
    held = peer.c.execute(
        "SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
        (peer.ws, project),
    ).fetchone()
    require(held, "CONFLICT", "This project has not arrived from Authoring.")
    person = body.get("published_by") or {}
    require(person.get("id") and person.get("name") and person.get("role") == "ADMIN",
            "FORBIDDEN", "The rule change must name the publishing Admin.")
    ctx = Ctx(peer.c, peer.workspace, Actor(person["id"], "person", person["name"], "admin"))
    from anvil.rlgym.catalog.eval_readiness import _arrived_pin

    require(_arrived_pin(ctx, project)["export_sha256"] == body.get("project_export_sha256"),
            "CONFLICT", "The rule change was prepared for a different Authoring export.")
    state = zen._ready_state(ctx, project)
    suites = ctx.c.execute(
        """SELECT DISTINCT ON (p.dataset_version_id) p.dataset_version_id,p.document
           FROM suites.dataset_pins p JOIN suites.suite_versions s ON s.id=p.suite_version_id
           WHERE s.workspace_id=%s AND s.project_id=%s AND s.state='saved'
             AND p.document->'project'->>'export_sha256'=%s
           ORDER BY p.dataset_version_id,s.version DESC""",
        (ctx.ws, project, body["project_export_sha256"]),
    ).fetchall()
    require(suites, "CONFLICT", "The arrived project needs a saved suite before a rule change can be applied.")
    require(all(s["document"]["constant answer"]["plan_id"] == str(state["plan"]["id"])
                and s["document"]["constant answer"]["fact_map_id"] == str(state["fact_map"]["id"])
                for s in suites), "CONFLICT", "A saved suite is not on the current rule plan and fact map.")

    library, catalog, replacements, dates = _revised_library(state, body)
    runner = run_zen or zen.zen_runner()
    made = zen._intake_library(ctx, project, {
        "library": library, "fact_catalog": catalog, "requirements": state["library"]["requirements"],
    }, runner)
    arrived = zen._state(ctx.c, ctx.ws, project)["library"]
    compiled = arrived["compiled"]["rules"]
    failed = refusals(zen._intake(arrived), compiled, replacements)
    # P25: a rule that does not compile or execute is refused back to the library; nothing here is kept.
    require(not failed, "VALIDATION_FAILED", "Compilation or execution failed. " + "; ".join(failed))
    plan = zen._insert_plan(ctx, project, made["id"], _retarget(state["plan"]["plan"], replacements), "authoring")
    incoming_map = body.get("fact_map")
    if incoming_map is not None:
        zen._save_fact_map(ctx, project, {"fact_map": incoming_map})
        changed_map = zen._state(ctx.c, ctx.ws, project)["fact_map"]["fact_map"]
        changed = set(replacements.values())
        intake = zen._intake(zen._state(ctx.c, ctx.ws, project)["library"])
        inputs = {fact for rule in intake.rules if rule.key in changed for fact in zen._reads(intake, rule)}
        inputs |= {fact for key, rule in intake.value_rules.items() if key in changed for fact in rule.inputs}
        _check_fact_map(state["fact_map"]["fact_map"], changed_map, inputs)
    zen._approve(ctx, project, "plan", {"plan_id": str(plan["id"])})
    correction = {
        "sha256": digest, "marked": body["marked"], "published_by": person, "published_at": body["published_at"],
        "library_revision": body["library_export"]["library_revision"], "changed_results": changes,
        "versions": replacements, **({"start_dates": dates} if dates else {}),
    }
    versions = []
    for suite in suites:
        dataset = str(suite["dataset_version_id"])
        original = suite["document"]["constant answer"]
        old = zen._by_id(ctx.c, ctx.ws, "zen_check_receipts", original["check_receipt"])
        require(old and jcs_sha256(old["receipt"]) == original["sha256"],
                "HASH_MISMATCH", "The previous dataset check failed verification.")
        fresh = answers.run_checks(ctx, project, {"dataset_version_id": dataset}, run_zen=runner)
        require(not fresh["blocked"], "CONFLICT", fresh["reason"] or "Dataset solvability blocked the rule change.")
        new = zen._by_id(ctx.c, ctx.ws, "zen_check_receipts", fresh["id"])
        ready = zen.suite_part(ctx.c, ctx.ws, project, dataset)
        require(ready["ready"], "CONFLICT", " ".join(item["gap"] for item in ready.get("work", [])))
        observed = observed_changes(old["receipt"]["expected"], new["receipt"]["expected"], replacements)
        safety = dataset_safety.draft(ctx, project, dataset)
        require(dataset_safety.pin(safety) == suite["document"].get(dataset_safety.PART),
                "CONFLICT", "Trust & Safety changed since the suite was saved.")
        saved = dataset_suite.create(
            ctx, project, dataset, safety["revision"], correction={**correction, "answer_key_changes": observed},
            previous_document=suite["document"],
        )
        versions.append({**saved, "dataset_version_id": dataset, "answer_key_changes": observed})
    receipt = jsonable_encoder({
        "state": "published", "sha256": digest, "compiled": list(replacements.values()), "suite_versions": versions,
        "request_sha256": jcs_sha256(bundle),
        "compile_results": {
            key: {field: compiled[key][field] for field in ("passed", "examples", "unreached_rows")}
            for key in replacements.values()
        },
    })
    ctx.c.execute(
        "INSERT INTO catalog.rule_corrections (workspace_id,project_id,digest,receipt) VALUES (%s,%s,%s,%s)",
        (ctx.ws, project, digest, Jsonb(receipt)),
    )
    return receipt
