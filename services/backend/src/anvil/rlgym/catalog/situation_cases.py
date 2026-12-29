"""Data Studio cases made from situations, by Studio's fact-driven generator (owner, 20 Dec 2026).

A situation is facts with values and a number of cases (an SME's data request from the arrived export, or one the RL
Admin built). The RL Gym does not make cases. It sends the situation to Studio's
``POST /v4/publications/{release}/situation-cases`` with the project's fact map and the part of the fact catalog that
map covers. Studio makes each case on the canonical model pack the map names, appends its rows to the Synthetic Bank
under the person's name, and reads each one back through the same map.

The person approves before anything is appended. The preview checks the request here and keeps the exact body. Only
"Make the cases" sends it, under the name of the person who confirms, with an idempotency key fixed by the request,
so a retry cannot append a second time.

A date fact may be asked as a range ``{"from", "to"}``. Studio sets one value per case, so the range is spread over
the cases: one date per case, evenly from the first day to the last, and each case is its own situation. Nothing here
names a fact, a rule, a pack or a use case: those come from the project's map and catalog.
"""

from datetime import date, timedelta

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256

MAX_SITUATIONS = 50  # Studio's limit per request
MODEL = r"^[a-z][a-z0-9_-]*@[1-9][0-9]*$"


def project_map(ctx, project_id):
    """(fact map, fact catalog {id: item}, library row) of the project, or a refusal that says what is missing."""
    from anvil.rlgym.zen_grading import service

    state = service._state(ctx.c, ctx.ws, project_id)
    require(state, "CONFLICT", "Read the project's rule library first.")
    require(state["fact_map"], "CONFLICT", "Save the project's fact map first: Studio makes cases from it.")
    return state["fact_map"]["fact_map"], service._intake(state["library"]).catalog


def studio_catalog(fact_map, catalog):
    """The catalog entries of the facts the map covers, as the map's catalog.facts_sha256 names them."""
    return {fact: catalog[fact] for fact in (fact_map.get("facts") or {}) if fact in catalog}


def _spread(value, n, i):
    start, end = date.fromisoformat(value["from"]), date.fromisoformat(value["to"])
    if n == 1:
        return (start + timedelta(days=(end - start).days // 2)).isoformat()
    return (start + timedelta(days=round(i * (end - start).days / (n - 1)))).isoformat()


def check_situation(situation, count):
    """A situation as sent: facts [{fact, value}] (a date fact may be a range {from, to}) and its number of cases.
    Anything else is a clear refusal, never a server error."""
    require(isinstance(situation, dict) and isinstance(situation.get("facts"), list) and situation["facts"]
            and situation.get("cases") == count, "VALIDATION_FAILED",
            "Send the situation's facts and the same number of cases")
    for item in situation["facts"]:
        require(isinstance(item, dict) and isinstance(item.get("fact"), str) and item["fact"] and "value" in item,
                "VALIDATION_FAILED", "Each fact of a situation is {fact, value}")
        value = item["value"]
        if isinstance(value, dict):
            try:
                start, end = date.fromisoformat(value["from"]), date.fromisoformat(value["to"])
            except (KeyError, TypeError, ValueError):
                start = end = None
            require(set(value) == {"from", "to"} and start is not None and start <= end, "VALIDATION_FAILED",
                    f"{item['fact']}: a date range is {{from, to}}, two dates (YYYY-MM-DD), from not after to")


def studio_situations(facts, cases, *, party_scope=False, catalog=None):
    """The situation as Studio takes it: one situation, or one per case when a date fact is a range."""
    def input_for(item, index):
        value = item["value"]
        if isinstance(value, dict):
            value = _spread(value, cases, index)
        if catalog and catalog.get(item["fact"], {}).get("cardinality") == "many" and not isinstance(value, list):
            value = [value]
        scope = {"party": item["party"]} if party_scope and "party" in item else {}
        return {"fact": item["fact"], "value": value, **scope}

    ranged = any(isinstance(item["value"], dict) for item in facts)
    if not ranged:
        return [{"facts": [input_for(item, 0) for item in facts], "cases": cases}]
    require(cases <= MAX_SITUATIONS, "VALIDATION_FAILED",
            f"A date range is spread over at most {MAX_SITUATIONS} cases per request.")
    return [{"facts": [input_for(item, index) for item in facts], "cases": 1} for index in range(cases)]


def problems(fact_map, catalog, facts):
    """Why Studio would refuse the request, found before anything is sent (an empty list when it can go)."""
    import re

    out = []
    model = fact_map.get("model")
    if not (isinstance(model, str) and re.fullmatch(MODEL, model)):
        out.append("The fact map does not name the canonical model pack its cases are made on (model, e.g. kyc@4).")
    sent = studio_catalog(fact_map, catalog)
    made_for = (fact_map.get("catalog") or {}).get("facts_sha256")
    if not made_for:
        out.append("The fact map does not say which fact catalog it was made for (catalog.facts_sha256).")
    elif made_for != jcs_sha256(sent):
        out.append(f"The fact map was made for catalog {made_for[:12]}…, not the project's ({jcs_sha256(sent)[:12]}…). "
                   "Rebuild the map for the project's catalog first.")
    entries = fact_map.get("facts") or {}
    for item in facts:
        entry = entries.get(item["fact"])
        if not isinstance(entry, dict) or entry.get("from") not in ("field", "derivation", "setup", "expr"):
            out.append(f"{item['fact']} has no case-data source in the fact map, so no case can be made for it.")
        elif entry.get("from") == "setup" and entry.get("value") != item["value"]:
            out.append(f"{item['fact']} is the project's Setup value {entry.get('value')!r}, not case data.")
    return out


def preview(fact_map, catalog, situation):
    """The exact body Studio will get (without the person, who is the one who confirms), and its SHA-256."""
    check_situation(situation, situation.get("cases") if isinstance(situation, dict) else None)
    scoped = next((item["fact"] for item in situation["facts"] if "party" in item), None)
    require(scoped is None, "CONFLICT", f"The legacy generator cannot use a party scope for {scoped}.")
    found = problems(fact_map, catalog, situation["facts"])
    require(not found, "CONFLICT", " ".join(found[:3]))
    sent = studio_catalog(fact_map, catalog)
    body = {
        "model": fact_map["model"],
        "situations": studio_situations(situation["facts"], situation["cases"], catalog=sent),
        "fact_map": fact_map,
        "catalog": sent,
        "catalog_sha256": jcs_sha256(sent),
        "seed": "rlgym",
    }
    return body, jcs_sha256(body)


def summary(body):
    """What the preview screen shows: each situation's facts and cases, the pack and the catalog's fingerprint."""
    return {"model": body["model"], "catalog_sha256": body["catalog_sha256"],
            "situations": [{"facts": s["facts"], "cases": s["cases"]} for s in body["situations"]]}


def snapshot_preview(bank, release, kind, fact_map, catalog, situation):
    from anvil.rlgym.catalog import datasets, request_versions

    model = bank["model_ref"]
    grading_model = fact_map.get("model") or ""
    require(isinstance(grading_model, str) and grading_model.split("@")[0] == model.split("@")[0],
            "CONFLICT", "This situation cannot use the legacy generator because the saved dataset uses the snapshot bank. "
            "Save a fact map for the snapshot bank.")
    require(bank.get("release_id") == release and datasets.snapshot_pin(bank), "HASH_MISMATCH",
            "The saved dataset does not pin this release's snapshot")
    found = problems(fact_map, catalog, situation["facts"])
    require(not found, "CONFLICT", " ".join(found[:3]))
    catalog_sha256 = jcs_sha256(studio_catalog(fact_map, catalog))
    scoped = []
    for item in situation["facts"]:
        fact = item["fact"]
        entry = fact_map["facts"][fact]
        require(catalog.get(fact, {}).get("availability") == "case_data", "CONFLICT",
                f"The snapshot generator cannot make the catalog fact {fact}.")
        party = item.get("party", 0 if entry.get("party") else None)
        require((party is None and not entry.get("party"))
                or (type(party) is int and 0 <= party < 20 and entry.get("party")),
                "VALIDATION_FAILED", f"Invalid party scope for {fact}.")
        require(not datasets.PERSONAL_IDENTIFIER.search(str(item["value"])), "VALIDATION_FAILED",
                f"Provide a synthetic value for {fact}.")
        scoped.append({**item, **({"party": party} if party is not None else {})})
    situations = studio_situations(scoped, situation["cases"], party_scope=True, catalog=catalog)
    variants = []
    for variant in situations:
        checks = [request_versions._forecast_checks(
            fact_map, {item["fact"]: item["value"]}, item.get("party"),
        )[0][0] for item in variant["facts"]]
        variants.append({"cases": variant["cases"], "facts": checks})
    latest = datasets.publication_snapshot(release, kind, bank["revision"])
    require(datasets.snapshot_pin(latest) == datasets.snapshot_pin(bank), "HASH_MISMATCH",
            "Studio did not return the saved snapshot")
    return {
        "snapshot_situation": {
            "bank_revision": bank["revision"], "snapshot_manifest_sha256": bank["snapshot_manifest_sha256"],
            "case_design": {
                "schema_version": "adi.bank-data.situation-input.v1", "generator": "application-files",
                "catalog_sha256": catalog_sha256, "situations": variants,
            },
        },
    }, {"model": model, "catalog_sha256": catalog_sha256, "situations": situations}


def append(release, evidence, actor, key):
    """Send the confirmed request to Studio under the confirming person's name. Studio appends the cases and reads
    each one back; its reply lists them (case id, the situation, each fact as asked and as read back, rows added)."""
    from anvil.rlgym import integrations

    body = evidence["situation_request"]
    require(jcs_sha256(body) == evidence["situation_request_sha256"], "HASH_MISMATCH",
            "The request differs from the confirmed preview.")
    return integrations.registry_post(
        f"/v4/publications/{release}/situation-cases",
        {"person": {"id": actor.id, "name": actor.name}, **body},
        headers={"Idempotency-Key": key}, timeout=180,  # Studio makes, stores and reads back every case
    )
