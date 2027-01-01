"""Case mix and version admission for the person who confirmed a bank request."""

from uuid import UUID

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import datasets, situation_cases
from anvil.rlgym.common import audit, emit, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import facts as fact_sources
from anvil.rlgym.zen_grading import readiness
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


def _readback_expression(entry):
    source = fact_sources._case_source(entry)
    if source == "expr":
        return (entry.get("compute") or {}).get("expr") or entry.get("expr")
    if source == "field" and entry.get("pick", "first") == "first" and not entry.get("where"):
        return {"first": {"values": entry["path"]}}
    return None


def _situation_inputs(fact_map, values, party=None):
    inputs = []
    for name, value in values.items():
        expression = _readback_expression(fact_map["facts"].get(name) or {})
        inputs.append({"fact": name, "value": value, **({"party": party} if party is not None else {}),
                       **({"expression": expression} if isinstance(expression, dict) else {})})
    return inputs


def _forecast_checks(fact_map, supplied, party=None):
    """Require expressions for the original single-situation preview route."""
    inputs = _situation_inputs(fact_map, supplied, party)
    for item in inputs:
        require("expression" in item, "CONFLICT", f"The generator cannot verify preview fact {item['fact']}")
    return inputs, supplied.copy()


def preview(ctx, project, body, release, kind, count):
    library = readiness.applies(ctx.c, ctx.ws, project)
    suite_id = body.get("suite_version_id")
    source = _suite(ctx, project, suite_id) if suite_id or not library else None
    if source:
        bank = source["document"]["bank"]
        base_pin = datasets.publication_snapshot(release, kind, bank["revision"])
        require(bank["release_id"] == release and base_pin and base_pin == datasets.snapshot_pin(bank),
                "CONFLICT", "Choose a suite on the project's verified snapshot bank")
    latest = datasets.release_catalog(release, [kind])
    require(datasets.snapshot_pin(latest), "HASH_MISMATCH",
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
    require(not source or (receipt and jcs_sha256(receipt["receipt"]) == receipt["sha256"]
            and receipt["plan_id"] == state["plan"]["id"] and receipt["fact_map_id"] == state["fact_map"]["id"]
            and receipt["receipt"].get("scoring_profile") == grading.scoring_profile_pin()), "CONFLICT",
            "The suite needs checks for the current approved plan, fact map and scoring profile")
    intake = grading._intake(state["library"])
    fact_map = state["fact_map"]["fact_map"]
    fixed = {name for name, entry in fact_map["facts"].items() if fact_sources._case_source(entry) == "setup"}
    expected = receipt["receipt"]["expected"] if receipt else {}
    require(not source or expected.keys() == {case["case_id"] for case in source["document"]["cases"]}, "HASH_MISMATCH",
            "The suite checks do not cover the exact dataset")
    situations = []
    for item in design["variants"]:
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
        require(not provided.intersection(fixed), "VALIDATION_FAILED", "The design cannot override Setup values")
        require(len(parties) <= 20, "VALIDATION_FAILED", "Provide at most 20 parties")
        inputs = _situation_inputs(fact_map, facts)
        for party, values in enumerate(parties):
            inputs.extend(_situation_inputs(fact_map, values, party))
        situations.append({"product": item["product"], "cases": item["count"], "facts": inputs,
                           **({"scenario": item["scenario"]} if item.get("scenario") else {}),
                           **({"party_count": len(parties)} if parties else {})})
    require(sum(situation["cases"] for situation in situations) == count, "VALIDATION_FAILED",
            "Variant counts must add up to the request count")
    return {
        **({"suite_version_id": str(source["id"]), "dataset_sha256": source["sha256"]} if source else {}),
        **({"library_request": True} if library else {}),
        "plan_id": str(state["plan"]["id"]), "fact_map_id": str(state["fact_map"]["id"]),
        "bank_revision": latest["revision"], "snapshot_manifest_sha256": latest["snapshot_manifest_sha256"],
        "case_design": design, "studio_design": {
            "schema_version": "adi.bank-data.situation-input.v1", "generator": design["generator"],
            "catalog_sha256": jcs_sha256(situation_cases.studio_catalog(fact_map, intake.catalog)),
            "situations": situations,
        },
    }


def _previous_request_dataset(ctx, project, release):
    row = ctx.c.execute(
        """SELECT latest.document, latest.sha256 FROM (
               SELECT id, document, sha256 FROM catalog.dataset_versions
               WHERE workspace_id=%s AND project_id=%s ORDER BY version DESC LIMIT 1
           ) latest
           JOIN catalog.dataset_request_jobs j ON j.workspace_id=%s AND j.project_id=%s AND j.state='succeeded'
           JOIN catalog.dataset_request_receipts r ON r.request_id=j.request_id AND r.workspace_id=j.workspace_id
           JOIN catalog.inbox_items i ON i.id=j.request_id AND i.workspace_id=j.workspace_id
             AND i.project_id=j.project_id
           WHERE coalesce(j.progress->'reconciliation'->'receipt', r.receipt)->'dataset'->>'id'=latest.id::text
             AND i.evidence->>'release_id'=%s AND i.evidence->>'library_request'='true'
             AND i.evidence->'studio_design'->>'schema_version'='adi.bank-data.situation-input.v1'
             AND NOT (i.evidence ? 'suite_version_id')""",
        (ctx.ws, project, ctx.ws, project, release),
    ).fetchone()
    if row:
        require(jcs_sha256(row["document"]) == row["sha256"], "HASH_MISMATCH",
                "The previous request's dataset failed verification")
        return row["document"]
    return None


def dataset_document(ctx, project, evidence, added):
    release = evidence["release_id"]
    if evidence.get("library_request") and not evidence.get("suite_version_id"):
        original = _previous_request_dataset(ctx, project, release) if (
            evidence.get("studio_design", {}).get("schema_version") == "adi.bank-data.situation-input.v1"
        ) else None
        original = original or {"cases": [], "case_set_name": f"Data request for {evidence['case_kind']}"[:80],
                                "sampling_seed": 20261121, "stratify_by": ["application_type"],
                                "check_share": 15, "test_share": 15}
    else:
        source = _suite(ctx, project, evidence["suite_version_id"])
        require(source["sha256"] == evidence["dataset_sha256"], "HASH_MISMATCH", "The pinned dataset changed")
        original = source["document"]
    kinds = {evidence["case_kind"], *(case["case_kind"] for case in original["cases"])}
    bank = datasets.release_catalog(release, sorted(kinds), revision=added["revision"], include_withdrawn=True)
    require(datasets.snapshot_pin(bank) == datasets.snapshot_pin(added)
            and datasets.snapshot_pin(added), "HASH_MISMATCH", "Studio's receipt differs from the recorded snapshot")
    previous = original.get("bank") or {}
    if previous.get("revision", 0) > added["revision"]:
        bank = datasets.release_catalog(release, sorted(kinds), revision=previous["revision"], include_withdrawn=True)
        require(datasets.snapshot_pin(bank) == datasets.snapshot_pin(previous), "HASH_MISMATCH",
                "The newer dataset's snapshot differs from its saved pin")
    return _with_added_cases(original, bank, evidence, added)


def situation_dataset_document(ctx, project, evidence, added, original):
    release, kinds = datasets.project_scope(ctx, project)
    old = original["bank"]
    require(old["release_id"] == release and datasets.snapshot_pin(old),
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
    old_rows = [{**case, "subject_party_id": case.get("variation") or case.get("subject_party_id")}
                for case in original["cases"]]
    cases = datasets.customer_split(
        old_rows + [by_id[identity] for identity in ids],
        original["sampling_seed"], original["check_share"], original["test_share"],
    )
    old_splits = {case["subject_party_id"]: case["split"] for case in old_rows}
    for case in cases:
        if case["variation"] in old_splits:
            case["split"] = old_splits[case["variation"]]
    return {**original, "bank": bank, "cases": cases}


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
