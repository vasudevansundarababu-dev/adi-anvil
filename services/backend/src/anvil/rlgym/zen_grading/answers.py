"""Build and retain case answers on the grading side of dataset checks."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from psycopg.types.json import Jsonb

from anvil.config import ROOT
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import action_map, compiler, facts, grader, party_roles
from anvil.rlgym.zen_grading import predicate as P

SCHEMA = "adi.case-answer.v1"
RESULT = {
    "satisfied": "pass",
    "not_satisfied": "fail",
    "missing": "missing_information",
    "not_applicable": "not_applicable",
}
PARTY_ROLES = {
    "applicant",
    "joint_owner",
    "custodian",
    "minor",
    "beneficial_owner",
    "business",
}
ROLE_ALIASES = party_roles.ROLE_ALIASES


class CaseBatch(list):
    """Carry answer evidence between the check and its private writer in the same transaction."""

    def __init__(self, cases, *, link_model=None, unique_keys=None, row_values=None):
        super().__init__(cases)
        self.documents = {}
        self.link_model = link_model
        self.unique_keys = unique_keys
        self.row_values = row_values


def _parties(case, fmap):
    shape = facts.party_shape(fmap)
    collection = shape["collection"] if shape else fmap.get("party_collection")
    records = case["records"].get(collection) or []
    if isinstance(records, dict):
        records = [records]
    key = shape["key"] if shape else "party_id"
    return [
        {
            "id": str(row[key]) if row.get(key) is not None else None,
            "role": row.get("role") or row.get("party_role"),
        }
        for row in records
        if isinstance(row, dict)
    ]


def _answer_parties(case, fmap, item):
    parties = _parties(case, fmap)
    resolved = item.get("parties") or [item["facts"]] * len(parties)
    for party, values in zip(parties, resolved, strict=True):
        role = values.get("party_role", party["role"])
        party["role"] = ROLE_ALIASES.get(role, role) if isinstance(role, str) else None
    return parties


def _required_operation(rule, fmap, expected_inputs, many):
    """Read an action obligation from the same action_taken fact used by episode grading."""
    action_facts = []
    for fact in rule.facts:
        entry = fmap["facts"].get(fact) or {}
        if entry.get("from") == "trace" and entry.get("method") == "action_taken":
            action_facts.append((fact, (entry.get("parameters") or {}).get("operation")))
    if len(action_facts) != 1:
        return None
    fact, operation = action_facts[0]
    evidence = {**expected_inputs, fact: True}
    if (
        isinstance(operation, str)
        and operation
        and "," not in operation
        and compiler.reference_status(rule, evidence, many) == "satisfied"
        and P.evaluate(rule.met, {**evidence, fact: False}, many) is False
    ):
        return operation
    return None


def _moment(text, zone):
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=zone)


def in_force(effective, clock_now, time_zone=None):
    """Decision #110: whether a rule version is in force at a case's clock, by the environment's own rule (the bank
    image serves a rule only when its `effective_from` is at or before the clock): a date is its start in the case's
    time zone, a time without an offset is read in that zone, and the zone is the case's operating profile's, else UTC
    (as the RL Gym's reset sets the clock). A version with no start date, or a case with no clock, is in force."""
    start = (effective or {}).get("from")
    if not isinstance(start, str) or not start or not isinstance(clock_now, str) or not clock_now:
        return True
    try:
        zone = ZoneInfo(time_zone or "UTC")
        return _moment(start, zone) <= _moment(clock_now, zone)
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        return True


def case_clock(case):
    """The case's simulated clock and time zone: the case record's `clock_now` and the profile's `time_zone`."""
    records = case.get("records") or {}
    rows = records.get("env.case") or records.get("case") or []
    if isinstance(rows, dict):
        rows = [rows]
    row = next((row for row in rows if isinstance(row, dict) and row.get("case_id") == case.get("case_id")), None)
    profile = case.get("profile") if isinstance(case.get("profile"), dict) else {}
    return (row or {}).get("clock_now"), profile.get("time_zone")


def not_in_force(case, plan, effective):
    """The plan's rule versions whose effective date is after this case's clock."""
    clock_now, zone = case_clock(case)
    return {key for step in plan.get("steps", []) for key in step.get("rules", [])
            if not in_force((effective or {}).get(key), clock_now, zone)}


def _required_actions(plan, rules, fmap, many, rows, excluded):
    """The answer's required actions from its rule rows (make_case's own derivation, also used to rebuild a stored
    answer for the rules in force): an action rule that applies and the eval plan does not map requires its action,
    resting on the case rows it shares inputs with (else the case rows of its step); the eval plan's mapped actions
    rest on their supporting rules. Returns (required actions, reasons a mapped action's support did not apply)."""
    mapping = action_map.rule_entries(plan.get(action_map.FIELD))
    case_rows = [row for row in rows if row["applies"] and row["kind"] == "case"]
    action_rows = []
    for row in rows:
        rule = rules.get(row["rule"])
        if rule is not None and rule.kind == "action" and row["applies"] \
                and not any(entry["value"] == row["rule"] for entry in mapping):
            operation = _required_operation(rule, fmap, row["expected_inputs"], many)
            if operation:
                action_rows.append((operation, row))
    actions = {}
    for operation, row in action_rows:
        related = [
            source["answer_evaluation"]
            for source in case_rows
            if (row["party"]["role"] == "case" or source["party"] == row["party"])
            and source["expected_inputs"].keys() & row["expected_inputs"].keys()
        ]
        actions.setdefault(operation, []).extend(related or [source["answer_evaluation"] for source in case_rows
                                                       if source["step"] == row["step"]])
    required_actions = [
        {"action": op, "rests_on": list(dict.fromkeys(ids))} for op, ids in actions.items()
    ]
    reasons = []
    if mapping:
        for tools, ids in action_map.obligations(mapping, rows, excluded=set(excluded or ())):
            required_actions.append({"action": tools[0], "rests_on": list(ids or ())})
            if ids is None:
                reasons.append(f"{tools[0]}: the eval plan's supporting rules did not all apply.")
    return required_actions, reasons


def clock_case(case_id, clock):
    """The case shape `not_in_force` reads, from an episode's assignment clock ({"now", "time_zone"})."""
    clock = clock if isinstance(clock, dict) else {}
    return {"case_id": case_id, "records": {"env.case": [{"case_id": case_id, "clock_now": clock.get("now")}]},
            "profile": {"time_zone": clock.get("time_zone")}}


def in_force_rows(answer, case, plan, rules, fmap, many, effective, excluded=None):
    """Decision #110 at grading (#120): a stored answer without the rule versions not yet in force at the case's clock,
    exactly as make_case leaves them out: their rows, guidance rows and missing items go, the remaining rows are
    renumbered in order, and the required actions are rebuilt from the rows that stay. An answer computed with #110
    holds no such version and is returned unchanged."""
    later = not_in_force(case, plan, effective)
    named = {row["rule"] for row in answer.get("rules") or []} | {
        item.get("rule") for item in (answer.get("guidance_rules") or []) + (answer.get("missing_items") or [])}
    if not later & named:
        return answer
    case_id = answer["case_id"]
    rows = []
    for row in answer["rules"]:
        if row["rule"] not in later:
            rows.append({**row, "answer_evaluation": f"A-{case_id}-{len(rows) + 1:03d}"})
    required_actions, _ = _required_actions(plan, rules, fmap, many, rows, set(excluded or ()) | later)
    return {**answer, "rules": rows,
            "guidance_rules": [g for g in answer.get("guidance_rules") or [] if g.get("rule") not in later],
            "missing_items": [m for m in answer.get("missing_items") or [] if m.get("rule") not in later],
            "required_actions": required_actions}


def make_case(case, plan, rules, catalog, fmap, many, details, rule_pins, *,
              parties, guidance_versions, produced=None, excluded=None, effective=None):
    """Project a single evaluation into the case-answer contract without another case-table run. Decision #110: a rule
    version not yet in force at the case's clock is neither expected nor an obligation's support (`effective`: each
    version's effective block)."""
    case_id = case["case_id"]
    rows, guidance, missing, case_rows = [], [], [], []
    reasons = []
    produced = produced or {}
    later = not_in_force(case, plan, effective)
    for step in plan["steps"]:
        step_key = str(step["key"])
        for key in dict.fromkeys(step.get("rules", [])):
            if key in later:
                continue
            if key in produced:
                result = produced[key]
                identity = {"step": step_key, "rule": key, "party": {"id": case_id, "role": "case"}}
                row = {
                    **identity, "answer_evaluation": f"A-{case_id}-{len(rows) + 1:03d}",
                    "kind": "case", "applies": True, "expected_inputs": result["inputs"],
                    "expected_result": result.get("status") or result["value"],
                    "matched_row": result["matched_row"],
                }
                rows.append(row)
                case_rows.append(row)
                missing.extend({**identity, "id": fact, "label": catalog[fact].get("label") or fact}
                               for fact in result.get("missing_inputs", []))
                continue
            if key in guidance_versions:
                rule = guidance_versions[key]
                subjects = parties if rule.subject == "party" else [{"id": case_id, "role": "case"}]
                guidance.extend({"step": step_key, "rule": key, "party": party, "applies": True}
                                for party in subjects
                                if party["id"] and party["role"] in PARTY_ROLES | {"case"})
                continue
            if key not in details:
                reasons.append(f"{step_key}: {key} has no compiled evaluation.")
                continue
            rule = rules[key]
            for check in details[key]:
                index = check["party"]
                party = {"id": case_id, "role": "case"}
                if rule.subject == "party":
                    if not parties:
                        reasons.append(f"{step_key}: {key} has no party record.")
                        continue
                    party = parties[0 if index is None else index]
                    if not party["id"] or party["role"] not in PARTY_ROLES:
                        reasons.append(
                            f"{step_key}: {key} has a party with no valid identity or role."
                        )
                        continue
                identity = {"step": step_key, "rule": key, "party": party}
                expected = RESULT.get(check["raw"])
                if expected is None or check["status"] == "unmapped":
                    reasons.append(f"{step_key}: {key} could not be evaluated on the mapped facts.")
                applies = expected != "not_applicable"
                if rule.judged:
                    guidance.append({**identity, "applies": applies})
                if rule.met is None or expected is None:
                    continue
                evaluation_id = f"A-{case_id}-{len(rows) + 1:03d}"
                row = {
                    **identity,
                    "answer_evaluation": evaluation_id,
                    "kind": "record" if check["status"] == "deferred" and rule.kind == "case" else rule.kind,
                    "applies": applies,
                    "expected_inputs": check["inputs"],
                    "expected_result": expected,
                    "matched_row": check["row"],
                }
                rows.append(row)
                if applies and row["kind"] == "case":
                    case_rows.append(row)
                if check["status"] == "missing_information":
                    missing.extend(
                        {
                            **identity,
                            "id": fact,
                            "label": catalog[fact].get("label") or fact,
                        }
                        for fact in check["facts"]
                        if catalog[fact]["availability"] == "case_data"
                    )
    if case.get("fact_errors"):
        reasons.append("A case fact could not be read.")
    required_actions, missing_support = _required_actions(plan, rules, fmap, many, rows,
                                                           set(excluded or ()) | later)
    reasons.extend(missing_support)
    return {
        "schema": SCHEMA,
        "case_id": case_id,
        "pins": {"rules": rule_pins},
        "rules": rows,
        "guidance_rules": guidance,
        "missing_items": missing,
        "required_actions": required_actions,
        "proof": {"solvable": not reasons, "reasons": list(dict.fromkeys(reasons))},
    }


def _party_rule_statuses(intake, plan, fmap, run_zen, unmapped):
    """Resolve existing rule-status facts from each party's own evaluation."""
    from anvil.rlgym.zen_grading import service

    entries = facts.rule_status_entries(fmap)
    if not entries:
        return None
    rules = {rule.key: rule for rule in intake.rules}
    scope = service._status_scope(intake, plan, fmap)
    excluded = service.known_gap_rules(intake, fmap)
    only = {
        "steps": [
            {
                "key": "rule-statuses",
                "rules": scope,
            }
        ]
    }

    def resolve(items):
        details = {}
        expected = grader.expected(
            only,
            rules,
            intake.catalog,
            items,
            run_zen,
            many=intake.many,
            with_episode=False,
            unmapped=set(unmapped),
            party_details=details,
            excluded=excluded,
        )
        for item in items:
            case_id = item["case_id"]
            checks = details[case_id]
            gaps = {key: expected[case_id]["rules"][key]["status"] for key in scope if key in excluded}
            whole = {(key, check["party"]): check["status"] for key in scope for check in checks[key]}
            whole.update(gaps)
            scopes = [(item["facts"], whole)]
            for index, party in enumerate(item.get("parties") or []):
                statuses = {
                    key: entry["status"]
                    for key in scope
                    for entry in checks[key]
                    if entry["party"] == index
                }
                statuses.update(gaps)
                scopes.append((party, statuses))
            for target, statuses in scopes:
                for fact, entry in entries.items():
                    value = facts.rule_status_value(entry, statuses) if statuses else None
                    if value is None:
                        target.pop(fact, None)
                    else:
                        target[fact] = value
        return True

    return resolve


def refuse_value_configuration(cases, problems):
    if problems:
        case_names = ", ".join(str(case["case_id"]) for case in cases[:5])
        require(False, "CONTENT_BLOCKED", f"Cases {case_names}: "
                + " ".join(f"{fact}: {problem}" for fact, problem in problems.items()))


def evaluate(cases, intake, plan, fmap, run_zen, unmapped, labels_document=None, *, excluded=None):
    """Dataset-check hook. Keep per-party values out of the ordinary check receipt."""
    from anvil.rlgym.zen_grading import service, value_rules

    refuse_value_configuration(cases, value_rules.configuration(intake, fmap, service.needed_facts(intake, plan, fmap)))
    rules = {rule.key: rule for rule in intake.rules}
    batch = cases if isinstance(cases, CaseBatch) else None
    details = {} if batch is not None else None
    deferred = {
        key for key, rule in rules.items() if not service.case_rule(intake, rule)
    } if batch is not None else set()
    model_pins = {}
    if batch is not None and batch.link_model is not None:
        from anvil.rlgym.zen_grading import case_links

        depth = case_links.path_depth(
            fmap.get("facts") or {}, batch.link_model.model, unique_keys=batch.unique_keys,
        )
        cases = []
        for case in batch:
            records, used = case_links.project(
                case["records"], batch.link_model.model, unique_keys=batch.unique_keys, depth=depth,
                row_values=batch.row_values,
            )
            cases.append({**case, "records": records})
            if used:
                model_pins[case["case_id"]] = batch.link_model.pin
    statuses = _party_rule_statuses if details is not None else service.rule_status_facts
    items = service._case_inputs(
        intake,
        fmap,
        cases,
        getattr(run_zen, "expressions", None),
        statuses(intake, plan, fmap, run_zen, unmapped),
        run_zen=run_zen,
        labels_document=labels_document,
    )
    if details is not None:
        # Some maps name a party collection but only read case-level facts.
        # Evaluate every party even when each receives the same case-level inputs.
        items = [
            item
            if item.get("parties")
            else {
                **item,
                "parties": [item["facts"] for _ in _parties(case, fmap)],
            }
            for case, item in zip(cases, items, strict=True)
        ]
    exp = grader.expected(
        plan,
        rules,
        intake.catalog,
        items,
        run_zen,
        many=intake.many,
        unmapped=set(unmapped),
        party_details=details,
        excluded=excluded,
        with_episode=details is None,
        deferred=deferred,
        rule_results_only=True,
    )
    if details is not None:
        keys = dict.fromkeys(
            key for step in plan["steps"] for key in step.get("rules", []) if key in rules
        )
        rule_pins = {
            key: jcs_sha256(compiler.jdm([compiler.table(rules[key], intake.many)[0]]))
            for key in keys
        }
        for case, item in zip(cases, items, strict=True):
            case_id = case["case_id"]
            produced = {result["rule"]: result for result in (item.get("rule_results") or {}).values()}
            value_pins = {key: result["table_sha256"] for key, result in produced.items()
                          if key in service.plan_keys(plan)}
            batch.documents[case_id] = make_case(
                {**case, "fact_errors": item.get("fact_errors")},
                plan,
                rules,
                intake.catalog,
                fmap,
                intake.many,
                details[case_id],
                {**rule_pins, **value_pins},
                parties=_answer_parties(case, fmap, item),
                guidance_versions=intake.guidance,
                produced=produced,
                excluded=excluded,
                effective=getattr(intake, "effective", None),
            )
            if case_id in model_pins:
                batch.documents[case_id]["pins"]["link_model"] = model_pins[case_id]
            if item.get("rule_results"):
                batch.documents[case_id]["rule_results"] = item["rule_results"]
    return items, exp


def save(ctx, project, receipt_id, batch):
    """Bind to the exact check and dataset. Store outside the JSON returned by the status route."""
    source = ctx.c.execute(
        """SELECT r.dataset_version_id, r.plan_id, d.document, p.config->'v4_arrival' AS arrival,
                  l.library, l.fact_catalog
           FROM catalog.zen_check_receipts r
           JOIN catalog.dataset_versions d ON d.id=r.dataset_version_id AND d.workspace_id=r.workspace_id
                                            AND d.project_id=r.project_id
           JOIN catalog.zen_plans plan ON plan.id=r.plan_id AND plan.workspace_id=r.workspace_id
                                       AND plan.project_id=r.project_id
           JOIN catalog.zen_libraries l ON l.id=plan.library_id AND l.workspace_id=r.workspace_id
                                         AND l.project_id=r.project_id
           JOIN projects.projects p ON p.workspace_id=r.workspace_id AND p.project_id=r.project_id
           WHERE r.workspace_id=%s AND r.project_id=%s AND r.id=%s""",
        (ctx.ws, project, receipt_id),
    ).fetchone()
    require(source, "NOT_FOUND", "No matching dataset check receipt.")
    bank = source["document"].get("bank") or {}
    arrival = source["arrival"] or {}
    snapshot = bank.get("snapshot_manifest_sha256")
    release = (arrival.get("template") or {}).get("release_id")
    setup = arrival.get("setup_revision")
    library_doc, catalog = source["library"], source["fact_catalog"]
    revision = (library_doc.get("export") or {}).get("library_revision")
    # Legacy checks remain readable. An answer is only saved when the actual immutable pins are available.
    if not (snapshot and release and release == bank.get("release_id") and setup and revision):
        return
    persisted_cases = {case["case_id"] for case in source["document"]["cases"]}
    require(
        set(batch.documents) == persisted_cases,
        "HASH_MISMATCH",
        "Answers do not cover the checked dataset.",
    )
    manifest = json.loads((ROOT / "services/plugins/gorules-zen/manifest.json").read_text())
    pins = {
        "dataset_version": str(source["dataset_version_id"]),
        "snapshot_sha256": snapshot,
        "template_release": release,
        "rule_library": f"{library_doc['library_id']}@{revision}",
        "eval_plan": str(source["plan_id"]),
        "setup_version": str(setup),
        "fact_catalog": f"{catalog['catalog_id']}@{catalog['version']}",
        "zen_engine": manifest["upstream"]["version"],
    }
    for case_id, draft in batch.documents.items():
        document = {**draft, "pins": {**pins, **draft["pins"]}}
        ctx.c.execute(
            """INSERT INTO catalog.zen_case_answers (workspace_id, project_id, check_receipt_id, case_id, answer, sha256)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (ctx.ws, project, receipt_id, case_id, Jsonb(document), jcs_sha256(document)),
        )


def load(c, workspace, project, receipt_id, case_id):
    """Fetch one verified answer for a grader by the suite's check-receipt pin."""
    row = c.execute(
        """SELECT answer, sha256 FROM catalog.zen_case_answers
           WHERE workspace_id=%s AND project_id=%s AND check_receipt_id=%s AND case_id=%s""",
        (workspace, project, receipt_id, case_id),
    ).fetchone()
    if row is None:
        return None
    document = row["answer"]
    require(
        document.get("schema") == SCHEMA
        and document.get("case_id") == case_id
        and jcs_sha256(document) == row["sha256"].strip(),
        "HASH_MISMATCH",
        "The case answer failed verification.",
    )
    return document


def run_checks(ctx, project, body, *, run_zen=None):
    """The manual dataset check retains its normal response and saves answers in its transaction."""
    from anvil.rlgym.projects import service as projects
    from anvil.rlgym.zen_grading import service

    batch = None

    def load_cases(check_ctx, check_project, dataset):
        nonlocal batch
        # Keep the Setup/export binding stable until its answer receipt has been saved.
        check_ctx.c.execute(
            "SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR NO KEY UPDATE",
            (check_ctx.ws, check_project),
        )
        loaded = service._dataset_cases(check_ctx, check_project, dataset)
        batch = loaded if isinstance(loaded, CaseBatch) else CaseBatch(loaded)
        return batch

    receipt = service.act(ctx, project, "checks", body, load_cases=load_cases, run_zen=run_zen)
    save(ctx, project, receipt["id"], batch)
    projects.refresh_state(ctx.c, ctx.ws, project)
    return receipt
