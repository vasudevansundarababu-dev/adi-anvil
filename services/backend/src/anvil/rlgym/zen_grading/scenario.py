"""Describe a scenario: the in-app model turns the RL Admin's words into case-model facts, and code checks every one.

The model only proposes. Code keeps a proposed fact only if it is a catalog fact this project's rules use, its value
has the fact's type and, where the catalog lists allowed values, is one of them. Everything else is listed as "not in
the case model". The RL Admin then judges each kept fact (Correct, Change or Exclude); nothing is used before that.
The model never gives a right answer: situations carry facts only, and the rules work out each case's answer.
"""

import json
import re

SYSTEM = (
    "You turn a short description of a banking case into facts from a fixed case model. Use ONLY the facts listed "
    "under FACTS, with a value of the stated type; where allowed values are listed, use one of them exactly. Do not "
    "guess facts the description does not state. Never say what the right decision for the case is. Reply with JSON "
    'only: {"facts": [{"fact": "<id>", "value": <value>, "quote": "<the words it comes from>"}], '
    '"outside": ["<words that describe something no listed fact can hold>"]}'
)
MAX_TEXT = 2000


class ScenarioError(ValueError):
    pass


def prompt(text, allowed):
    lines = []
    for fact in allowed:
        line = f"- {fact['id']} ({fact['type']})"
        if fact.get("allowed_values"):
            line += ": one of " + ", ".join(json.dumps(v) for v in fact["allowed_values"])
        if fact.get("label"):
            line += f" — {fact['label']}"
        lines.append(line)
    return "FACTS\n" + "\n".join(lines) + "\n\nDESCRIPTION\n" + text


def _date(text):
    from datetime import date

    if not isinstance(text, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text.strip()):
        raise ScenarioError("not a date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(text.strip()).isoformat()
    except ValueError:
        raise ScenarioError("not a real date") from None


def _typed(value, fact):
    if fact.get("cardinality") == "many" and not isinstance(value, dict):
        values = value if isinstance(value, list) else [value]
        if fact["type"] == "date":
            return [_date(entry) for entry in values]
        return [_scalar(entry, fact) for entry in values]
    return _scalar(value, fact)


def _scalar(value, fact):
    kind = fact["type"]
    if kind == "date":
        # A date fact takes one date or a range {"from", "to"} (Authoring's coverage situations, 20 Dec).
        if isinstance(value, dict):
            if set(value) != {"from", "to"}:
                raise ScenarioError("a date range has exactly 'from' and 'to'")
            start, end = _date(value["from"]), _date(value["to"])
            if start > end:
                raise ScenarioError("a date range must not end before it starts")
            return {"from": start, "to": end}
        return _date(value)
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "yes", "false", "no"):
            return value.lower() in ("true", "yes")
        raise ScenarioError("not yes or no")
    if kind == "number":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        if isinstance(value, str) and re.fullmatch(r"-?\d+(\.\d+)?", value.strip()):
            number = float(value)
            return int(number) if number.is_integer() else number
        raise ScenarioError("not a number")
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ScenarioError("not a single value")
    value = str(value)
    allowed = fact.get("allowed_values")
    if allowed and value not in [str(v) for v in allowed]:
        raise ScenarioError("not one of the allowed values")
    return value


def check_proposal(raw, catalog, allowed_ids):
    """Keep only case-model facts with valid values; list the rest as not in the case model."""
    try:
        reply = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
    except ValueError as error:
        raise ScenarioError("The model's reply was not readable. Try again or build the situation by hand.") from error
    kept, outside, seen = [], [], set()
    for item in reply.get("facts") or []:
        if not isinstance(item, dict):
            continue
        fact_id, quote = item.get("fact"), str(item.get("quote") or "")[:300]
        fact = catalog.get(fact_id)
        if fact is None or fact_id not in allowed_ids or fact.get("availability") != "case_data":
            outside.append({"quote": quote or str(fact_id), "why": "no such fact in this project's case model"})
            continue
        if fact_id in seen:
            continue
        try:
            value = _typed(item.get("value"), fact)
        except ScenarioError as error:
            outside.append({"quote": quote or str(item.get("value")), "why": f"{fact_id}: {error}"})
            continue
        seen.add(fact_id)
        kept.append({"fact": fact_id, "label": fact.get("label") or fact_id, "value": value, "quote": quote})
    for text in reply.get("outside") or []:
        if isinstance(text, str) and text.strip():
            outside.append({"quote": text.strip()[:300], "why": "not in the case model"})
    return {"facts": kept, "outside": outside}


def allowed_facts(intake, rule_keys):
    """The case facts this project's rules use: the only facts a scenario may set."""
    ids = []
    for rule in intake.rules:
        if rule.key in rule_keys:
            ids += [f for f in rule.facts if intake.catalog[f]["availability"] == "case_data" and f not in ids]
    return [
        {"id": f, **{k: intake.catalog[f].get(k) for k in ("type", "label", "allowed_values", "cardinality")}}
        for f in sorted(ids)
    ]


def convert(text, intake, rule_keys, client):
    """Ask the in-app model, then check its answer. client.complete(system, user) -> text."""
    if not isinstance(text, str) or not text.strip():
        raise ScenarioError("Describe the scenario first.")
    if len(text) > MAX_TEXT:
        raise ScenarioError(f"Keep the description under {MAX_TEXT} characters.")
    allowed = allowed_facts(intake, rule_keys)
    raw = client.complete(SYSTEM, prompt(text.strip(), allowed))
    out = check_proposal(raw, intake.catalog, {f["id"] for f in allowed})
    out["model"] = client.record() if hasattr(client, "record") else {}
    return out


def check_situations(situations, intake, rule_keys, case_kinds):
    """The structured situations the RL Admin sends: each fact a case fact of this project with a valid value."""
    allowed = {f["id"] for f in allowed_facts(intake, rule_keys)}
    if not isinstance(situations, list) or not situations:
        raise ScenarioError("Add at least one situation.")
    out = []
    for n, item in enumerate(situations, start=1):
        if not isinstance(item, dict) or not isinstance(item.get("facts"), list) or not item["facts"]:
            raise ScenarioError(f"Situation {n} needs at least one fact.")
        count = item.get("cases")
        if type(count) is not int or not 1 <= count <= 50:
            raise ScenarioError(f"Situation {n}: ask for between 1 and 50 cases.")
        kind = item.get("case_kind")
        if kind not in case_kinds:
            raise ScenarioError(f"Situation {n}: choose a case kind of this project.")
        clean = []
        for entry in item["facts"]:
            fact_id = entry.get("fact") if isinstance(entry, dict) else None
            if fact_id not in allowed:
                raise ScenarioError(f"Situation {n}: {fact_id} is not a case fact this project's rules use.")
            try:
                value = _typed(entry.get("value"), intake.catalog[fact_id])
            except ScenarioError as error:
                raise ScenarioError(f"Situation {n}: {fact_id} {error}.") from error
            scope = {}
            if "party" in entry:
                party = entry["party"]
                if type(party) is not int or not 0 <= party < 20:
                    raise ScenarioError(f"Situation {n}: {fact_id} needs a party index from 0 to 19.")
                scope["party"] = party
            clean.append({"fact": fact_id, "value": value, **scope})
        # A situation made from "Describe a scenario" keeps the
        # scenario's id, a local record in the RL Gym; its wording never travels with the request.
        scenario_id = item.get("scenario_id")
        out.append({"facts": clean, "cases": count, "case_kind": kind,
                    **({"scenario_id": str(scenario_id)[:64]} if isinstance(scenario_id, str) and scenario_id else {})})
    return out


def describe(situation, catalog):
    """A situation in plain words, for the Data Studio request."""
    parts = []
    for entry in situation["facts"]:
        label = (catalog[entry["fact"]].get("label") or entry["fact"]).rstrip(".")
        value = entry["value"]
        if isinstance(value, dict):
            value = f"from {value['from']} to {value['to']}"
        elif isinstance(value, list):
            value = ", ".join("yes" if entry is True else "no" if entry is False else str(entry).replace("_", " ")
                              for entry in value)
        else:
            value = "yes" if value is True else "no" if value is False else str(value).replace("_", " ")
        parts.append(f"{label}: {value}")
    return ("Cases where " + "; ".join(parts) + ".")[:2000]


class MockScenarioModel:
    """Local only (ANVIL_ENV=local and RLGYM_SCENARIO_MODEL=mock): a stand-in that proposes a fact when the text names
    its label or one of its allowed values. Its proposals go through the same checks and the same judgement, and the
    screen shows that the mock proposed them. Never used when a real in-app model is set up."""

    def complete(self, system, user):
        facts_part, _, text = user.partition("\n\nDESCRIPTION\n")
        lowered = text.lower()
        out = []
        for line in facts_part.splitlines()[1:]:
            match = re.match(r"- (\w+) \((\w+)\)(?:: one of (.*?))?(?: — (.*))?$", line)
            if not match:
                continue
            fact, kind, options, label = match.groups()
            for value in [json.loads(v) for v in re.findall(r'"[^"]*"|true|false|-?\d+(?:\.\d+)?', options or "")]:
                word = str(value).replace("_", " ").lower()
                if isinstance(value, str) and len(word) > 2 and word in lowered:
                    out.append({"fact": fact, "value": value, "quote": word})
                    break
            else:
                name = (label or fact).replace("_", " ").lower()
                if kind == "boolean" and name in lowered:
                    out.append({"fact": fact, "value": "no" if f"no {name}" in lowered else "yes", "quote": name})
        return json.dumps({"facts": out, "outside": []})

    def record(self):
        return {"family": "mock", "provider": "mock", "model": "mock-scenario-1", "route": "mock"}


def client_for_scenarios():
    """The in-app model (the configured judge model with a key set). Model calls in the application are always on."""
    import os

    from anvil.rlgym.common import GymError
    from anvil.rlgym.judge import providers

    for family, item in providers.configured_judges().items():
        if item["key_set"]:
            return providers.live_judge(family)
    if os.environ.get("ANVIL_ENV") == "local" and os.environ.get("RLGYM_SCENARIO_MODEL") == "mock":
        return MockScenarioModel()
    raise GymError("KEY_MISSING", "No in-app model is set up yet. Build the situation by hand below.")

