"""Data Studio (owner's design, 1 Jan 2027): Data sets for run, and Request data.

Data sets for run: the person describes a data set in their own words; the in-app model turns the words into case
kinds, a number of applications and application facts; code checks every one, picks the matching applications from
the bank and runs the existing dataset-ready test on them (right answers worked out, every case proven solvable).
Save is a separate step and runs the same test again before anything is kept.

Request data: the in-app model turns a scenario into situations (case kind, number of applications, facts); code
checks them; "Check request" records the first situation as a Data Studio preview and "Send" asks Studio's generator to
make it. A request of several situations is sent one after the other, each on the bank the last one left.

Deciding-rule coverage is information only (owner decision #76, 1 Jan 2027). Nothing here writes to the bank; new data
is only added, by Studio, through the existing data-request path. The model never gives a right answer.
"""

import json
import re
from uuid import uuid4

from anvil.rlgym.catalog import datasets
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256

MIN_CASES = 10  # the existing dataset-save rule: at least 10 distinct applications

FIND_SYSTEM = (
    "You pick applications for an evaluation data set from a bank. From the description, say which CASE KINDS it is "
    "about (none means all), how many applications it wants (null means every matching one) and the facts the "
    "applications must have. Use ONLY the facts listed under FACTS, with a value of the stated type; where allowed "
    "values are listed, use one of them exactly. Do not guess facts the description does not state. Never say what "
    'the right decision for a case is. Reply with JSON only: {"case_kinds": ["<kind>"], "count": <number or null>, '
    '"facts": [{"fact": "<id>", "value": <value>, "quote": "<the words it comes from>"}], '
    '"outside": ["<words no listed fact can hold>"]}'
)
REQUEST_SYSTEM = (
    "You plan synthetic applications a bank's data generator should make. Split the description into situations: "
    "each has one case kind from CASE KINDS, how many applications (work it out from the description; 1 to 50 per "
    "situation) and the facts those applications must have. Use ONLY the facts listed under FACTS, with a value of "
    "the stated type; where allowed values are listed, use one of them exactly. Never say what the right decision "
    'for a case is. Reply with JSON only: {"situations": [{"case_kind": "<kind>", "cases": <number>, "facts": '
    '[{"fact": "<id>", "value": <value>, "quote": "<the words it comes from>"}]}], '
    '"outside": ["<words no listed fact can hold>"]}'
)


# --- shared ----------------------------------------------------------------------------------------------------

def _text(body, key, what, limit):
    value = body.get(key)
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit, "VALIDATION_FAILED",
            f"Enter the {what} (up to {limit} characters).")
    require(not datasets.PERSONAL_IDENTIFIER.search(value), "VALIDATION_FAILED",
            f"Remove personal identifiers from the {what}. Data Studio works with synthetic data only.")
    return value.strip()


def _rules(ctx, project):
    """The project's rule state, as the dataset-ready test needs it (the same refusals as Make dataset ready)."""
    from anvil.rlgym.zen_grading import readiness
    from anvil.rlgym.zen_grading import service as zen

    require(readiness.applies(ctx.c, ctx.ws, project), "CONFLICT",
            "This project grades no library rules, so there is no dataset-ready test to run.")
    state = readiness.require_rules(ctx, project)
    intake = zen._intake(state["library"])
    return state, intake


def _model(client=None):
    from anvil.rlgym.zen_grading import scenario

    return client or scenario.client_for_scenarios()


def _is_mock(client):
    from anvil.rlgym.zen_grading import scenario

    return isinstance(client, scenario.MockScenarioModel)


def _allowed(intake, plan, fmap, *, parties):
    """The application facts the project's rules use; Find matches facts of the application as a whole only."""
    from anvil.rlgym.zen_grading import scenario
    from anvil.rlgym.zen_grading import service as zen

    allowed = scenario.allowed_facts(intake, set(zen.plan_keys(plan)))
    if parties:
        return allowed
    mapped = (fmap or {}).get("facts") or {}
    return [fact for fact in allowed if not (mapped.get(fact["id"]) or {}).get("party")]


def _prompt(kinds, allowed, text):
    from anvil.rlgym.zen_grading import scenario

    return "CASE KINDS\n" + "\n".join(f"- {kind}" for kind in kinds) + "\n\n" + scenario.prompt(text, allowed)


def _reply(raw):
    try:
        reply = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
    except ValueError as error:
        raise GymError("VALIDATION_FAILED", "The in-app model's reply was not readable. Try again.") from error
    require(isinstance(reply, dict), "VALIDATION_FAILED", "The in-app model's reply was not readable. Try again.")
    return reply


def _facts(items, outside, intake, allowed):
    """Keep the model's facts that the case model holds with a valid value (scenario.check_proposal's rules)."""
    from anvil.rlgym.zen_grading import scenario

    checked = scenario.check_proposal(json.dumps({"facts": items if isinstance(items, list) else [],
                                                  "outside": outside if isinstance(outside, list) else []}),
                                      intake.catalog, {fact["id"] for fact in allowed})
    return checked["facts"], checked["outside"]


def _mock_kinds(text, kinds):
    lowered = text.lower()
    return [kind for kind in kinds if kind.replace("_", " ").lower() in lowered or kind.lower() in lowered]


def _mock_count(text):
    match = re.search(r"\b(\d{1,3})\b", text)
    return int(match.group(1)) if match else None


# --- Data sets for run -----------------------------------------------------------------------------------------

def _matches(value, wanted):
    if isinstance(wanted, dict):  # a date range
        values = value if isinstance(value, list) else [value]
        return any(isinstance(v, str) and wanted["from"] <= v[:10] <= wanted["to"] for v in values)
    if isinstance(wanted, list):
        values = set(map(str, value if isinstance(value, list) else [value]))
        return all(str(v) in values for v in wanted)
    if isinstance(value, list):
        return str(wanted) in map(str, value)
    if isinstance(wanted, bool) or isinstance(value, bool):
        return value is wanted
    return str(value) == str(wanted)


def _document_cases(ctx, project, document):
    """The cases of a draft data set, read as a saved dataset version is read for its check."""
    from anvil.rlgym.zen_grading import service as zen
    from anvil.rlgym.zen_grading import whole_case

    bank = document["bank"]
    if datasets.snapshot_pin(bank):
        return whole_case.read(ctx, project, document)
    return [zen._bank_case(bank["release_id"], case, bank.get("revision")) for case in document["cases"]]


def _draft(catalog, rows, name):
    cases = datasets.customer_split(rows, 20261121, 15, 15)
    bank = {key: value for key, value in catalog.items() if key not in ("cases", "case_kinds")}
    return {"bank": bank, "cases": cases, "case_set_name": name, "sampling_seed": 20261121,
            "stratify_by": ["application_type"], "check_share": 15, "test_share": 15}


def _interpret(ctx, project, description, kinds, intake, state, client):
    """The model's reading of the description, checked: case kinds, number of applications, facts."""
    allowed = _allowed(intake, state["plan"]["plan"], state["fact_map"]["fact_map"], parties=False)
    raw = client.complete(FIND_SYSTEM, _prompt(kinds, allowed, description))
    reply = _reply(raw)
    if _is_mock(client):  # the local stand-in only proposes facts; kinds and number come from the words
        reply.setdefault("case_kinds", _mock_kinds(description, kinds))
        reply.setdefault("count", _mock_count(description))
    chosen = [kind for kind in reply.get("case_kinds") or [] if kind in kinds]
    unknown = [str(kind) for kind in reply.get("case_kinds") or [] if kind not in kinds]
    count = reply.get("count")
    if type(count) is not int or count < 1:
        count = None
    facts, outside = _facts(reply.get("facts"), reply.get("outside"), intake, allowed)
    outside += [{"quote": kind, "why": "not a case kind of this project"} for kind in unknown]
    return {"case_kinds": chosen, "count": count, "facts": facts, "outside": outside,
            "model": client.record() if hasattr(client, "record") else {}}


def find(ctx, project, body, *, client=None, run_zen=None):
    """Find in the bank: pick the applications the description asks for and run the dataset-ready test on them."""
    from anvil.rlgym.projects import service as projects
    from anvil.rlgym.zen_grading import checks
    from anvil.rlgym.zen_grading import service as zen

    require(ctx.actor.profile in ("admin", "rl_engineer"), "FORBIDDEN", "RL Admin or RL Engineer only")
    name = _text(body, "name", "data set name", 80)
    _text(body, "reason", "reason for the data set", 2000)  # checked now; kept with the version on Save
    description = _text(body, "description", "description of the data set", 2000)
    state, intake = _rules(ctx, project)
    catalog = datasets.bank_catalog(ctx, project)
    kinds = list(catalog["case_kinds"])
    asked = _interpret(ctx, project, description, kinds, intake, state, _model(client))
    active = [row for row in catalog["cases"] if not row.get("withdrawn")]
    candidates = [row for row in active if not asked["case_kinds"] or row["case_kind"] in asked["case_kinds"]]
    missing, selected, expected, solvability = [], [], {}, {}
    if asked["outside"]:
        missing.append("Some words could not be matched to this project's case model: "
                       + "; ".join(f"“{item['quote']}” ({item['why']})" for item in asked["outside"])
                       + ". Reword the description, or request the data.")
    if candidates:
        document = _draft(catalog, candidates, name)
        _, receipt = zen.check_case_mix(ctx, project, _document_cases(ctx, project, document),
                                        run_zen or zen.zen_runner())
        expected = receipt["expected"]
        solvability = {line["case_id"]: line for line in receipt["solvability"]["cases"]}
    matching = [row for row in candidates
                if all(_matches(expected.get(row["case_id"], {}).get("facts", {}).get(item["fact"]), item["value"])
                       for item in asked["facts"])]
    usable = [row for row in matching if solvability.get(row["case_id"], {}).get("scorable")]
    left_out = len(matching) - len(usable)
    if asked["count"] is not None:
        order = datasets.sample(usable, min(asked["count"], len(usable)), 20261121, ["application_type"])
        by_id = {row["case_id"]: row for row in usable}
        selected = [by_id[case_id] for case_id in order]
        if asked["count"] > len(usable):
            missing.append(f"The description asks for {asked['count']} applications; the bank has {len(usable)} "
                           "that match and are proven solvable.")
    else:
        selected = usable
    if len(selected) < MIN_CASES:
        missing.append(f"A data set needs at least {MIN_CASES} applications; {len(selected)} in the bank match and "
                       "are proven solvable.")
    missing_note = (f"{left_out} matching applications could not be proven solvable and were left out."
                    if left_out else None)
    ids = {row["case_id"] for row in selected}
    deciding = _deciding(intake, state)
    coverage = checks.deciding_rule_coverage(deciding, {k: v for k, v in expected.items() if k in ids})
    shown = [item["fact"] for item in asked["facts"]]
    cases = [{"case_id": row["case_id"], "case_kind": row["case_kind"],
              "facts": {fact: expected.get(row["case_id"], {}).get("facts", {}).get(fact) for fact in shown}}
             for row in sorted(selected, key=lambda row: (row["case_kind"], row["case_id"]))]
    projects.refresh_state(ctx.c, ctx.ws, project)
    return {
        "valid": not missing,
        "missing": missing,
        "note": missing_note,
        "asked": asked,
        "bank": {"revision": catalog["revision"], "applications": len(active), "candidates": len(candidates),
                 "matching": len(matching), "proven_solvable": len(usable)},
        "cases": cases,
        "case_ids": [case["case_id"] for case in cases],
        "selection_sha256": jcs_sha256({"revision": catalog["revision"], "case_ids": sorted(ids)}),
        # Information only (owner decision #76): not every case runs every rule.
        "deciding_rule_coverage": coverage,
    }


def _deciding(intake, state):
    from anvil.rlgym.zen_grading import service as zen

    rules = {rule.key: rule for rule in intake.rules}
    return sorted({key for key in zen.plan_keys(state["plan"]["plan"])
                   if key in rules and zen.case_rule(intake, rules[key])})


def save(ctx, project, body, *, run_zen=None):
    """Save the data set Find returned, after the same dataset-ready test passes on exactly these applications."""
    from anvil.rlgym.zen_grading import answers

    require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
    name = _text(body, "name", "data set name", 80)
    reason = _text(body, "reason", "reason for the data set", 2000)
    description = _text(body, "description", "description of the data set", 2000)
    case_ids = body.get("case_ids")
    require(isinstance(case_ids, list) and len(case_ids) >= MIN_CASES, "VALIDATION_FAILED",
            f"Find in the bank first: a data set needs at least {MIN_CASES} applications.")
    _rules(ctx, project)
    saved = datasets.save(ctx, project, {"case_set_name": name, "case_ids": case_ids,
                                         "reason": reason, "description": description})
    checked = answers.run_checks(ctx, project, {"dataset_version_id": str(saved["id"])}, run_zen=run_zen)
    # Raising rolls the whole request back: nothing is kept unless every case is proven solvable.
    require(not checked["blocked"], "CONFLICT",
            (checked.get("reason") or "Some applications could not be proven solvable.") + " Find in the bank again.")
    return {"id": str(saved["id"]), "version": saved["version"], "sha256": saved["sha256"],
            "check_receipt": checked["id"], "usable_for_run": True}


def usable(c, ws, project, dataset_version_id):
    """Usable for run: the dataset-ready test (right answers worked out, every case proven solvable) passed on this
    version with the project's current eval plan and scoring profile. Coverage is not a condition (decision #76)."""
    from anvil.rlgym.zen_grading import service as zen

    if zen._latest(c, ws, "zen_libraries", project) is None:
        return {"usable": True, "why": None}
    row = zen._latest(c, ws, "zen_check_receipts", project, "AND dataset_version_id=%s", (dataset_version_id,))
    if row is None:
        return {"usable": False, "why": "Not checked. Make a new data set with Find in the bank."}
    if "constant_answer" in row["receipt"] or row["blocked"]:
        return {"usable": False, "why": row["receipt"].get("reason") or "Not every case is proven solvable."}
    if row["receipt"].get("scoring_profile") != zen.scoring_profile_pin():
        return {"usable": False, "why": "The scoring profile changed since the check. Find in the bank again."}
    state = zen._state(c, ws, project)
    if state["plan"] is None or str(state["plan"]["id"]) != str(row["plan_id"]):
        return {"usable": False, "why": "The eval plan changed since the check. Find in the bank again."}
    return {"usable": True, "why": None,
            "deciding_rule_coverage": row["receipt"].get("deciding_rule_coverage") or []}


def list_sets(ctx, project):
    """The data sets made for this project, newest first, each with whether it is usable for a run."""
    history = datasets.request_history(ctx, project)
    made_by = {}
    for entry in history["requests"]:
        dataset = ((entry.get("receipt") or {}).get("dataset") or {})
        if dataset.get("id"):
            meta = (entry.get("evidence") or {}).get("request") or {}
            made_by[str(dataset["id"])] = meta.get("name") or entry.get("summary")
    out = []
    for row in datasets.versions(ctx, project):
        document = row["document"]
        check = usable(ctx.c, ctx.ws, project, row["id"])
        reason = document.get("reason")
        if not reason and str(row["id"]) in made_by:
            reason = f"Made by the data request “{made_by[str(row['id'])]}”"
        out.append({
            "id": str(row["id"]), "version": row["version"], "name": document.get("case_set_name"),
            "reason": reason, "description": document.get("description"),
            "applications": len(document["cases"]), "bank_revision": (document.get("bank") or {}).get("revision"),
            "saved_by": row["actor_name"], "saved_at": row["saved_at"],
            "usable_for_run": check["usable"], "why_not": check["why"],
            "deciding_rule_coverage": check.get("deciding_rule_coverage", []),
            "suite_versions": row["suite_versions"],
            "cases": [{"case_id": case["case_id"], "case_kind": case.get("case_kind"), "split": case.get("split")}
                      for case in document["cases"]],
        })
    return {"data_sets": out}


# --- Request data ----------------------------------------------------------------------------------------------

def _plan_request(ctx, project, description, kinds, intake, state, client):
    from anvil.rlgym.zen_grading import scenario
    from anvil.rlgym.zen_grading import service as zen

    allowed = _allowed(intake, state["plan"]["plan"], state["fact_map"]["fact_map"], parties=True)
    reply = _reply(client.complete(REQUEST_SYSTEM, _prompt(kinds, allowed, description)))
    if _is_mock(client) and "situations" not in reply:
        named = _mock_kinds(description, kinds) or kinds[:1]
        reply = {"situations": [{"case_kind": kind, "cases": min(50, _mock_count(description) or 1),
                                 "facts": reply.get("facts") or []} for kind in named],
                 "outside": reply.get("outside") or []}
    situations, outside = [], []
    for item in reply.get("situations") or []:
        if not isinstance(item, dict):
            continue
        facts, dropped = _facts(item.get("facts"), [], intake, allowed)
        outside += dropped
        situations.append({"case_kind": item.get("case_kind"), "cases": item.get("cases"),
                           "facts": [{"fact": fact["fact"], "value": fact["value"]} for fact in facts],
                           "labels": {fact["fact"]: fact["label"] for fact in facts}})
    _, more = _facts([], reply.get("outside"), intake, allowed)
    outside += more
    require(situations, "VALIDATION_FAILED", "The in-app model found no situation in the description. "
            "Name the kind of application and what it must have.")
    try:
        checked = scenario.check_situations([{k: v for k, v in item.items() if k != "labels"} for item in situations],
                                            intake, set(zen.plan_keys(state["plan"]["plan"])), kinds)
    except scenario.ScenarioError as error:
        raise GymError("VALIDATION_FAILED", str(error)) from error
    for item, source in zip(checked, situations, strict=True):
        item["labels"] = source["labels"]
    total = sum(item["cases"] for item in checked)
    require(total <= datasets.request_limit(), "VALIDATION_FAILED",
            f"The request asks for {total} applications; one request makes at most {datasets.request_limit()}.")
    return checked, outside, (client.record() if hasattr(client, "record") else {})


def _part_body(meta, situation, words):
    return {"case_kind": situation["case_kind"], "count": situation["cases"], "description": words,
            "situation": {"facts": situation["facts"], "cases": situation["cases"]}, "request": meta}


def check_request(ctx, project, body, *, client=None):
    """Check request: the model works out the situations and how many applications; code checks them; the first
    situation is recorded as a Data Studio preview. Nothing is made until Send."""
    from anvil.rlgym.catalog import situation_cases
    from anvil.rlgym.zen_grading import scenario

    require(ctx.actor.profile in ("admin", "rl_engineer"), "FORBIDDEN", "RL Admin or RL Engineer only")
    name = _text(body, "name", "request name", 80)
    reason = _text(body, "reason", "reason for the request", 2000)
    description = _text(body, "description", "scenario", 2000)
    state, intake = _rules(ctx, project)
    _, kinds = datasets.project_scope(ctx, project)
    situations, outside, model = _plan_request(ctx, project, description, kinds, intake, state, _model(client))
    require(not outside, "VALIDATION_FAILED", "Some words could not be matched to this project's case model: "
            + "; ".join(f"“{item['quote']}” ({item['why']})" for item in outside) + ". Reword the scenario.")
    fact_map, fact_catalog = situation_cases.project_map(ctx, project)
    for n, item in enumerate(situations, start=1):
        found = situation_cases.problems(fact_map, fact_catalog, item["facts"])
        require(not found, "CONFLICT", f"Situation {n}: " + " ".join(found[:3]))
    plain = [{k: v for k, v in item.items() if k != "labels"} for item in situations]
    meta = {"name": name, "reason": reason, "scenario": description, "group": str(uuid4()), "part": 1,
            "parts": len(plain), "remaining": plain[1:], "model": model}
    first = datasets.preview_request(ctx, project, _part_body(meta, plain[0],
                                                              scenario.describe(plain[0], intake.catalog)))
    return {"id": str(first["id"]), "group": meta["group"], "model": model,
            "applications": sum(item["cases"] for item in situations),
            "situations": [{"case_kind": item["case_kind"], "cases": item["cases"],
                            "facts": [{"fact": fact["fact"], "label": item["labels"].get(fact["fact"], fact["fact"]),
                                       "value": fact["value"]} for fact in item["facts"]]} for item in situations],
            # Studio's situation generator gives no preview of the rows before it makes them.
            "preview": None}


def next_part(ctx, project, evidence):
    """After a part of a request is made, record and send the next one under the same person (their own Send)."""
    from anvil.rlgym.catalog import dataset_requests
    from anvil.rlgym.zen_grading import scenario

    meta = evidence.get("request") or {}
    remaining = meta.get("remaining") or []
    if not remaining:
        return None
    state, intake = _rules(ctx, project)
    situation = remaining[0]
    following = {**meta, "part": meta["part"] + 1, "remaining": remaining[1:]}
    made = datasets.preview_request(ctx, project, _part_body(following, situation,
                                                             scenario.describe(situation, intake.catalog)))
    dataset_requests.enqueue(ctx, project, made["id"])
    return str(made["id"])


def check_request_meta(meta):
    """The request's own words and parts, as Data Studio keeps them with the preview (server-made, then checked)."""
    if meta is None:
        return None
    require(isinstance(meta, dict) and isinstance(meta.get("name"), str) and isinstance(meta.get("reason"), str)
            and isinstance(meta.get("group"), str) and type(meta.get("part")) is int
            and type(meta.get("parts")) is int and isinstance(meta.get("remaining"), list),
            "VALIDATION_FAILED", "The request's name, reason and parts are not readable.")
    return {key: meta[key] for key in ("name", "reason", "scenario", "group", "part", "parts", "remaining", "model")
            if key in meta}
