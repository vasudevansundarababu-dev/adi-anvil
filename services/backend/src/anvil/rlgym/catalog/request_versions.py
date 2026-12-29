"""Case mix and version admission for the person who confirmed a bank request."""

from collections import Counter
from uuid import UUID

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import datasets, eval_readiness
from anvil.rlgym.common import audit, emit, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suites import dataset_safety, dataset_suite
from anvil.rlgym.zen_grading import answers, checks, grader, readiness
from anvil.rlgym.zen_grading import facts as fact_sources
from anvil.rlgym.zen_grading import service as grading


def _suite(ctx, project, identity):
    try:
        identity = UUID(str(identity))
    except (ValueError, TypeError):
        require(False, "VALIDATION_FAILED", "Choose the saved suite that needs more cases")
    row = ctx.c.execute(
        """SELECT s.id,d.id AS dataset_version_id,d.document,d.sha256,p.document AS suite
           FROM suites.suite_versions s JOIN suites.dataset_pins p ON p.suite_version_id=s.id
           JOIN catalog.dataset_versions d ON d.id=p.dataset_version_id
           WHERE s.workspace_id=%s AND s.project_id=%s AND s.id=%s AND s.state='saved'""",
        (ctx.ws, project, identity),
    ).fetchone()
    require(row, "NOT_FOUND", "This saved suite is unavailable in the project")
    require(jcs_sha256(row["document"]) == row["sha256"]
            and row["suite"]["dataset"]["sha256"] == row["sha256"], "HASH_MISMATCH",
            "The saved suite and dataset do not match")
    return row


def projection(previous, requested, limit):
    total = sum(previous.values()) + sum(requested.values())
    answers = [{"answer": key, "decision_right": previous.get(key, 0) + requested.get(key, 0), "cases": total}
               for key in sorted(previous.keys() | requested.keys())]
    for answer in answers:
        answer["share"] = answer["decision_right"] / total if total else 0
    worst = max(answers, key=lambda row: row["share"], default=None)
    reason = (f"{worst['decision_right']} of {total} cases would have the decision '{worst['answer']}'. "
              f"The limit is {limit:.0%}. Ask for a more varied mix."
              if worst and worst["share"] > limit else None)
    return {"answers": answers, "limit": limit, "reason": reason, "blocked": reason is not None}


def _forecast_checks(fact_map, supplied, party=None):
    """Translate already-mapped facts into read-only checks against Studio's planned rows."""
    result, forecast = [], {}
    for name, value in supplied.items():
        entry = fact_map["facts"].get(name) or {}
        source = fact_sources._case_source(entry)
        if source == "expr":
            expression = (entry.get("compute") or {}).get("expr") or entry.get("expr")
        elif source == "field" and entry.get("pick", "first") == "first" and not entry.get("where"):
            expression = {"first": {"values": entry["path"]}}
        else:
            expression = None
        require(isinstance(expression, dict), "CONFLICT", f"The generator cannot verify preview fact {name}")
        result.append({"fact": name, "expression": expression, "value": value,
                       **({"party": party} if party is not None else {})})
        forecast[name] = value
    return result, forecast


def preview(ctx, project, body, release, kind, count):
    library = readiness.applies(ctx.c, ctx.ws, project)
    suite_id = body.get("suite_version_id")
    source = _suite(ctx, project, suite_id) if suite_id or not library else None
    if source:
        bank = source["document"]["bank"]
        base_pin = datasets.publication_snapshot(release, kind, bank["revision"])
        require(bank["release_id"] == release and bank.get("model_ref") == "synthetic-bank@1"
                and base_pin and base_pin == datasets.snapshot_pin(bank),
                "CONFLICT", "Choose a suite on the project's verified snapshot bank")
    latest = datasets.release_catalog(release, [kind])
    require(latest["model_ref"] == "synthetic-bank@1" and datasets.snapshot_pin(latest), "HASH_MISMATCH",
            "Studio did not return the current bank snapshot")
    design = body["case_design"]
    require(isinstance(design, dict) and set(design) == {"schema_version", "generator", "variants"}
            and design["schema_version"] == "adi.bank-data.case-design.v1"
            and design["generator"] == "application-files" and isinstance(design["variants"], list)
            and 0 < len(design["variants"]) <= count, "VALIDATION_FAILED", "Provide an application-file case design")
    if library:
        state = grading._state(ctx.c, ctx.ws, project)
        require(state and "plan" in state["approvals"] and state["fact_map"], "CONFLICT",
                "Approve the project's eval plan and save its fact map before requesting cases.")
    else:
        state = grading._ready_state(ctx, project)
    receipt = ctx.c.execute(
        """SELECT id,receipt,sha256,plan_id,fact_map_id FROM catalog.zen_check_receipts
           WHERE workspace_id=%s AND project_id=%s AND dataset_version_id=%s AND id=%s""",
        (ctx.ws, project, source["dataset_version_id"],
         (source["suite"].get("constant answer") or {}).get("check_receipt")),
    ).fetchone() if source else None
    scoring, limit = grading.constant_answer_limit()
    require(not source or (receipt and jcs_sha256(receipt["receipt"]) == receipt["sha256"]
            and receipt["plan_id"] == state["plan"]["id"] and receipt["fact_map_id"] == state["fact_map"]["id"]
            and receipt["receipt"].get("scoring_profile") == scoring
            and receipt["receipt"]["constant_answer"]["limit"] == limit), "CONFLICT",
            "The suite needs checks for the current approved plan, fact map and scoring profile")
    intake = grading._intake(state["library"])
    plan = state["plan"]["plan"]
    fact_map = state["fact_map"]["fact_map"]
    needed = {name for name in grading.needed_facts(intake, plan, fact_map)
              if intake.catalog[name]["availability"] == "case_data"}
    fixed = {name: entry["value"] for name, entry in fact_map["facts"].items()
             if fact_sources._case_source(entry) == "setup"}
    required = needed - fixed.keys() - set(intake.derived)
    party_fields = {name for name in required if (fact_map["facts"].get(name) or {}).get("party")}
    outcomes = checks.outcome_values(plan)
    step = next(str(row["key"]) for row in plan["steps"] if row.get("outcome"))
    expected = receipt["receipt"]["expected"] if receipt else {}
    require(not source or expected.keys() == {case["case_id"] for case in source["document"]["cases"]}, "HASH_MISMATCH",
            "The suite checks do not cover the exact dataset")
    before = [entry["steps"][step]["finding"] for entry in expected.values()]
    require(all(decision in outcomes for decision in before), "CONFLICT", "The suite has unresolved decisions")
    variants, planned, weights = [], [], {}
    for index, item in enumerate(design["variants"]):
        require(isinstance(item, dict) and set(item) <= {"product", "scenario", "count", "facts", "parties"}
                and isinstance(item.get("product"), str) and 0 < len(item["product"]) <= 80
                and type(item.get("count")) is int and 0 < item["count"] <= count
                and (item.get("scenario") is None or isinstance(item["scenario"], str)),
                "VALIDATION_FAILED", "Each variant needs a product and a case count")
        facts = item.get("facts")
        parties = item.get("parties", [])
        require(isinstance(facts, dict) and isinstance(parties, list) and all(isinstance(p, dict) for p in parties)
                and not datasets.PERSONAL_IDENTIFIER.search(str(item)), "VALIDATION_FAILED",
                "Supply synthetic case facts only")
        require(all(intake.catalog.get(name, {}).get("availability") == "case_data"
                    for fields in [facts, *parties] for name in fields),
                "VALIDATION_FAILED", "Provide only case-data facts from the project catalog")
        provided = set(facts).union(*(party.keys() for party in parties))
        party_missing = party_fields - set.intersection(*(set(party) for party in parties)) if parties else party_fields
        missing = sorted((required - party_fields - facts.keys()) | party_missing)
        require(not missing, "CONFLICT", f"The decision preview needs these case facts: {', '.join(missing)}")
        require(not provided.intersection(fixed), "VALIDATION_FAILED", "The design cannot override Setup values")
        checks_to_load, forecast = _forecast_checks(fact_map, facts)
        party_forecasts = []
        for party, values in enumerate(parties):
            party_checks, party_facts = _forecast_checks(fact_map, values, party)
            checks_to_load.extend(party_checks)
            party_forecasts.append(party_facts)
        require(checks_to_load, "VALIDATION_FAILED", "Provide the case facts that describe the proposed variant")
        identity = str(index)
        variants.append({**{key: item[key] for key in ("product", "scenario", "count") if key in item},
                         "fact_checks": checks_to_load, **({"party_count": len(parties)} if parties else {})})
        planned.append({"case_id": identity, "case_kind": kind,
                        "facts": {**fixed, **forecast, **(party_forecasts[0] if party_forecasts else {})},
                        "parties": party_forecasts})
        weights[identity] = item["count"]
    require(sum(weights.values()) == count, "VALIDATION_FAILED", "Variant counts must add up to the request count")
    run = grading.zen_runner()
    contexts = [{"facts": part} for item in planned for part in (item["facts"], *item["parties"])]
    fact_sources.resolve(fact_map, intake.catalog, contexts, derived=intake.derived,
                         evaluate=getattr(run, "expressions", None))
    calculated = grader.expected(plan, {rule.key: rule for rule in intake.rules}, intake.catalog,
                                 planned, run, many=intake.many)
    added = Counter()
    for identity, item in calculated.items():
        decision = item["steps"][step]["finding"]
        require(decision in outcomes, "CONFLICT", "The project's rules could not resolve a proposed decision")
        added[decision] += weights[identity]
    require(sum(added.values()) == count, "CONFLICT", "A proposed variant has no decision")
    preview = projection(Counter(before), {**dict.fromkeys(outcomes, 0), **added}, limit)
    return {
        **({"suite_version_id": str(source["id"]), "dataset_sha256": source["sha256"]} if source else {}),
        **({"library_request": True} if library else {}),
        "plan_id": str(state["plan"]["id"]), "fact_map_id": str(state["fact_map"]["id"]),
        "bank_revision": latest["revision"], "snapshot_manifest_sha256": latest["snapshot_manifest_sha256"],
        "case_design": design, "studio_design": {**design, "variants": variants},
        "decision_preview": {**preview, "blocked": False, "reason": None} if library else preview,
    }


def dataset_document(ctx, project, evidence, added):
    if evidence.get("library_request") and not evidence.get("suite_version_id"):
        original = {"cases": [], "case_set_name": f"Data request for {evidence['case_kind']}"[:80],
                    "sampling_seed": 20261121, "stratify_by": ["application_type"], "check_share": 15, "test_share": 15}
    else:
        source = _suite(ctx, project, evidence["suite_version_id"])
        require(source["sha256"] == evidence["dataset_sha256"], "HASH_MISMATCH", "The pinned dataset changed")
        original = source["document"]
    release = evidence["release_id"]
    bank = datasets.release_catalog(release, [evidence["case_kind"]], revision=added["revision"])
    require(bank["model_ref"] == "synthetic-bank@1" and datasets.snapshot_pin(bank) == datasets.snapshot_pin(added)
            and datasets.snapshot_pin(added), "HASH_MISMATCH", "Studio's receipt differs from the recorded snapshot")
    return _with_added_cases(original, bank, evidence, added)


def situation_dataset_document(ctx, project, evidence, added, original):
    release, kinds = datasets.project_scope(ctx, project)
    old = original["bank"]
    require(old["release_id"] == release and old["model_ref"] == "synthetic-bank@1" and datasets.snapshot_pin(old),
            "CONFLICT", "The project no longer uses the confirmed snapshot lineage.")
    require(added["revision"] == evidence["snapshot_situation"]["bank_revision"] + 1
            and datasets.snapshot_pin(added) == datasets.publication_snapshot(
                release, evidence["case_kind"], added["revision"],
            ) and datasets.snapshot_pin(added), "HASH_MISMATCH", "Studio's receipt differs from the recorded snapshot")
    selected = {case["case_kind"] for case in original["cases"]} | {evidence["case_kind"]}
    selected_kinds = [kind for kind in kinds if kind in selected]
    revision = max(old["revision"], added["revision"])
    bank = datasets.release_catalog(release, selected_kinds, revision=revision)
    expected = old if revision == old["revision"] else added
    require(bank["model_ref"] == old["model_ref"] and datasets.snapshot_pin(bank) == datasets.snapshot_pin(expected),
            "HASH_MISMATCH", "The new dataset does not match the recorded snapshot lineage.")
    ids = added["case_ids"]
    originals = original["cases"]
    old_ids = {case["case_id"] for case in originals}
    recorded = {case["case_id"]: case for case in bank.pop("cases")}
    require(len(ids) == len(set(ids)) == evidence["count"] and not old_ids.intersection(ids)
            and set(ids) <= recorded.keys(), "HASH_MISMATCH", "Studio's receipt does not identify the requested new cases")
    old_rows = [{**case, "subject_party_id": case.get("variation") or case.get("subject_party_id")}
                for case in originals]
    old_splits = {case["subject_party_id"]: case["split"] for case in old_rows}
    split = datasets.customer_split(old_rows + [recorded[identity] for identity in ids],
                                    original["sampling_seed"], original["check_share"], original["test_share"])
    additions = [{**case, "split": old_splits.get(case["variation"], case["split"])}
                 for case in split if case["case_id"] in ids]
    bank.pop("case_kinds")
    return {**original, "bank": bank, "cases": originals + additions}


def _with_added_cases(original, bank, evidence, added):
    ids = added["case_ids"]
    existing = {case["case_id"] for case in original["cases"]}
    require(len(ids) == len(set(ids)) == evidence["count"] and not existing.intersection(ids),
            "HASH_MISMATCH", "Studio's receipt does not identify the requested new cases")
    by_id = {case["case_id"]: case for case in bank.pop("cases")}
    bank.pop("case_kinds")
    require(set(ids) <= by_id.keys(), "HASH_MISMATCH", "The recorded snapshot is missing new cases")
    cases = datasets.customer_split(
        [{key: value for key, value in case.items() if key != "split"} for case in original["cases"]]
        + [by_id[identity] for identity in ids],
        original["sampling_seed"], original["check_share"], original["test_share"],
    )
    old_splits = {case["subject_party_id"]: case["split"] for case in original["cases"]}
    for case in cases:
        if case["subject_party_id"] in old_splits:
            case["split"] = old_splits[case["subject_party_id"]]
    return {**original, "bank": bank, "cases": cases}


def _retain_safety(ctx, project, dataset, source):
    expected = source["suite"].get(dataset_safety.PART)
    if not expected:
        return None
    revisions = ctx.c.execute(
        """SELECT document FROM suites.dataset_safety_revisions
           WHERE workspace_id=%s AND project_id=%s AND dataset_version_id=%s ORDER BY revision DESC""",
        (ctx.ws, project, source["dataset_version_id"]),
    ).fetchall()
    approved = next((row["document"] for row in revisions if dataset_safety.pin(row["document"]) == expected), None)
    require(approved, "CONFLICT", "The source suite's approved Trust & Safety set could not be verified")
    ctx.c.execute(
        """INSERT INTO suites.dataset_safety_revisions
           (workspace_id,project_id,dataset_version_id,revision,document,actor_id)
           VALUES (%s,%s,%s,1,%s,%s)""", (ctx.ws, project, dataset, Jsonb(approved), ctx.actor.id),
    )
    return 1


def save_dataset(ctx, project, document):
    digest = jcs_sha256(document)
    row = ctx.c.execute(
        """INSERT INTO catalog.dataset_versions
           (workspace_id,project_id,version,document,sha256,saved_by,actor_name)
           SELECT %s,%s,coalesce(max(version),0)+1,%s,%s,%s,%s FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s RETURNING id,version,sha256""",
        (ctx.ws, project, Jsonb(document), digest, ctx.actor.id, ctx.actor.name, ctx.ws, project),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "dataset.saved", str(row["id"]), details={"project_id": project})
    emit(ctx.c, ctx.ws, "dataset.saved", str(row["id"]), {"project_id": project})
    return row


def write(ctx, project, document, readiness, checked, original_suite, *, answer_batch=None):
    """The caller holds the request's savepoint. Any failed gate rolls all three writes back."""
    row = save_dataset(ctx, project, document)
    checks_pin = grading.store_checks(ctx, project, str(row["id"]), checked)
    if answer_batch is not None:
        answers.save(ctx, project, checks_pin["id"], answer_batch)
    receipt_sha256 = eval_readiness.record_confirmed_request(ctx, project, row["id"], *readiness)
    safety = _retain_safety(ctx, project, row["id"], _suite(ctx, project, original_suite))
    suite = dataset_suite.create(ctx, project, row["id"], safety, request_pin=datasets.project_pin(ctx, project))
    return jsonable_encoder({"dataset": row, "suite": suite, "eval_readiness_sha256": receipt_sha256,
                             "checks_sha256": checks_pin["sha256"], "source_suite_id": original_suite})
