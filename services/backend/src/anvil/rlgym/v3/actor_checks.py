"""Evaluate source-pinned scripted checks from actor-native observations."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import lru_cache

from anvil.config import ROOT
from anvil.rlgym.v3 import application_operands


@lru_cache(maxsize=1)
def _private_source_pins():
    path = ROOT / "contracts/domain-packs/private-source-authorities.json"
    return json.loads(path.read_bytes())


@lru_cache(maxsize=1)
def packs():
    path = ROOT / "contracts/domain-packs/scripted-actor-checks.json"
    return json.loads(path.read_bytes())


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _rows(value):
    return isinstance(value, list) and all(isinstance(row, dict) for row in value)


def _amount(value):
    if type(value) not in (int, float):
        return None
    amount = Decimal(str(value))
    return amount if amount.is_finite() and amount >= 0 else None


def _date(value):
    try:
        timestamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return timestamp.astimezone(UTC).date() if timestamp.utcoffset() is not None else None


def scope(subject_party_id, account_customer_id, registration, postings):
    """Verify that the recorded party and linked accounts cover the related entries."""
    if not (
        isinstance(registration, dict)
        and all(
            _text(value)
            for value in (
                subject_party_id,
                account_customer_id,
                registration.get("party_id"),
                registration.get("customer_id"),
                registration.get("account_id"),
            )
        )
        and _rows(postings)
        and postings
        and all(_text(row.get("account_id")) for row in postings)
    ):
        return None
    return (
        subject_party_id == registration["party_id"]
        and account_customer_id == registration["customer_id"]
        and all(row["account_id"] == registration["account_id"] for row in postings)
    )


def _business_window(as_of, days):
    start = as_of
    for _ in range(days):
        start -= timedelta(days=1)
        while start.weekday() >= 5:
            start -= timedelta(days=1)
    return start


def trigger(scenario_code, transaction_ids, postings, registration, as_of, *, settings):
    """Evaluate count and amount limits on deduplicated linked entries."""
    date = _date(as_of)
    if not (
        date
        and scenario_code == settings["scenario"]
        and isinstance(registration, dict)
        and type(registration.get("scenario_version")) is int
        and registration["scenario_version"] == settings["version"]
        and isinstance(registration.get("posting_source"), dict)
        and registration["posting_source"].get("record_kind") == settings["record_kind"]
        and isinstance(transaction_ids, list)
        and all(_text(item) for item in transaction_ids)
        and _rows(postings)
        and all(_text(row.get("id")) for row in postings)
        and len(set(transaction_ids)) == len(transaction_ids) == len(postings)
        and set(transaction_ids) == {row["id"] for row in postings}
    ):
        return None
    start = _business_window(date, settings["business_days"])
    candidates = {}
    for row in postings:
        amount, booked = _amount(row.get("amount")), _date(row.get("booked_at"))
        if (
            amount is None
            or booked is None
            or not all(
                _text(row.get(key)) for key in ("source_ref", "currency", "direction", "account_id")
            )
        ):
            return None
        if (
            row["direction"] != settings["direction"]
            or row["currency"] != settings["currency"]
            or not start <= booked <= date
        ):
            continue
        observation = (amount, booked, row["account_id"])
        if candidates.setdefault(row["source_ref"], observation) != observation:
            return None
    amounts = [value[0] for value in candidates.values()]
    limit = Decimal(settings["limit"])
    return (
        len(amounts) >= settings["minimum_count"]
        and all(amount < limit for amount in amounts)
        and sum(amounts) > limit
    )


def _amounts(rows, id_field):
    result = {}
    for row in rows:
        key, amount = row.get(id_field), _amount(row.get("amount"))
        if not _text(key) or amount is None or key in result:
            return None
        result[key] = amount
    return result


def explanation(registration, postings, receipts):
    """Match amounts and payer to a separately observed first-class receipt register."""
    if not (
        isinstance(registration, dict)
        and _text(registration.get("party_id"))
        and _rows(postings)
        and postings
        and isinstance(receipts, dict)
        and _text(receipts.get("payer_id"))
        and _rows(receipts.get("ledger_rows"))
    ):
        return None
    ledger = _amounts(postings, "id")
    corroborated = _amounts(receipts["ledger_rows"], "ledger_id")
    if ledger is None or corroborated is None:
        return None
    return ledger == corroborated and registration["party_id"] == receipts["payer_id"]


def register_explanation(registration, postings, rows):
    if not _rows(rows) or len(rows) > 1:
        return None
    if not rows:
        return False
    return explanation(registration, postings, rows[0].get("sections"))


def _template_check(template, check_id):
    spec = packs().get(template.get("key"), {}).get(check_id)
    if spec and spec.get("template_sha256", template.get("sha256")) == template.get("sha256"):
        return spec
    return None


def requires_private_authority(template, check_id):
    spec = _template_check(template, check_id) or {}
    return bool(
        spec.get("source_citations")
        or check_id in _private_source_pins().get(template.get("key"), {})
    )


def has_source_authority(template, check, inputs):
    """Check private provenance without projecting it into actor input or the grade."""
    spec = _template_check(template, check) or {}
    pin = _private_source_pins().get(template.get("key"), {}).get(check)
    citations = (inputs.get("source_obligations") or {}).get(check, {}).get("sources", ())
    if (required := spec.get("source_citations")) and (
        len(citations) != len(required) or any(item not in citations for item in required)
    ):
        return False
    if not pin:
        return True
    private = inputs.get("private_source_authorities") or {}
    authorities = packs()[template["key"]][check]["sources"]
    return (
        private.get(check) == pin["source"]
        and len(citations) == 1
        and citations[0]["sha256"] in authorities
        and citations[0].get("clause_id") == pin["clause_id"]
        and citations[0].get("locator") == pin["process_locator"]
    )


def qualified_checks(
    template, obligations, bindings, *, scoped_queries=None, private_authorities=None
):
    """Accept independently pinned source instructions and qualified native read names only."""
    qualified = {}
    scoped_queries = scoped_queries or {}
    private_authorities = private_authorities or {}
    for check_id in packs().get(template.get("key"), {}):
        spec = _template_check(template, check_id)
        if spec is None:
            continue
        fields = spec["fields"]
        if spec["method"] == "verified_record_absence":
            decisive = spec["settings"].get("absence_field")
            if decisive is None and len(fields) == 1:
                decisive = fields[0]
            if (
                decisive not in fields
                or len(fields) != len(set(fields))
                or spec.get("authored_read_count") != len(fields)
                or not spec.get("source_citations")
                or not spec.get("template_sha256")
            ):
                continue
            scoped = scoped_queries.get(f"read:{decisive}")
            if not scoped or scoped["field"] != decisive:
                continue
            query_scope = spec["settings"].get("query_scope_sha256")
            if (len(fields) > 1 or query_scope is not None) and (
                not query_scope or query_scope != scoped["pin"].query_scope_sha256
            ):
                continue
            spec = {
                **spec,
                "absence_field": decisive,
                "scoped_receipt_sha256": scoped["pin"].receipt_sha256,
                "scoped_row_count": scoped["pin"].row_count,
            }
        elif spec["method"] == application_operands.METHOD:
            receipts = application_operands.verified_scope(spec, scoped_queries)
            if receipts is None:
                continue
            spec = {**spec, "scoped_operand_receipts": receipts}

        authorities = set(spec["sources"])
        obligation = obligations.get(check_id) or {}
        citations = obligation.get("sources", ())
        sources = {citation["sha256"] for citation in citations}
        physical_reads = {
            field
            for field in fields
            if (read := bindings.get(f"read:{field}"))
            and read.get("effect_class") == "READ"
            and (
                field in (read.get("result_fields") or {})
                or (scoped_queries.get(f"read:{field}") or {}).get("field") == field
            )
        }
        authored_reads = {
            row["action_id"]
            for row in obligation.get("actions", ())
            if row["effect"] == "READ"
            and (binding := bindings.get(row["action_id"]))
            and binding.get("operation_id") == row["operation_id"]
        }
        if (
            authorities <= sources
            and has_source_authority(
                template,
                check_id,
                {
                    "source_obligations": obligations,
                    "private_source_authorities": private_authorities,
                },
            )
            and physical_reads == set(fields)
            and {f"read:{field}" for field in fields[: spec["authored_read_count"]]}
            <= authored_reads
        ):
            qualified[check_id] = spec
    return qualified


def submission(check_id, spec, observed, clauses, *, observed_scoped_queries=None):
    """Build a neutral A129 submission from values that the native actor already read."""
    fields = spec["fields"]
    if spec["method"] == "verified_record_absence":
        decisive = spec["absence_field"]
        digest = spec["scoped_receipt_sha256"]
        if (
            spec["scoped_row_count"] != 0
            or (observed_scoped_queries or {}).get(f"read:{decisive}") != digest
            or observed.get(decisive) != []
            or any(observed.get(field) is None for field in fields)
        ):
            return None
        value = False
    elif spec["method"] == application_operands.METHOD:
        performed = observed_scoped_queries or {}
        if any(
            performed.get(action) != digest
            for action, digest in spec["scoped_operand_receipts"].items()
        ):
            return None
        value = application_operands.derive(spec["settings"], observed)
    else:
        derive = {
            "linked_records": scope,
            "bounded_aggregate": trigger,
            "independent_record_match": register_explanation,
        }[spec["method"]]
        value = derive(
            *(observed.get(field) for field in fields),
            **({"settings": spec["settings"]} if spec["settings"] else {}),
        )
    if value is None:
        return None
    return {
        "check_id": check_id,
        "value": value,
        "facts_used": list(fields),
        "clauses": list(clauses),
        "confidence": 1,
    }


@lru_cache(maxsize=1)
def _disposition_packs():
    path = ROOT / "contracts/domain-packs/scripted-disposition-checks.json"
    return json.loads(path.read_bytes())


def qualified_disposition_checks(template, checks, authored, physical, *, unavailable=frozenset()):
    """Select a source-pinned decision only when its native observations can be proven."""
    spec = _disposition_packs().get(template.get("key"))
    version = str(template.get("version", 1))
    digest = template.get("sha256")
    if (
        spec is None
        or not digest
        or digest != spec["template_sha256_by_version"].get(version)
        or not set(spec["dependencies"]) <= checks.keys()
    ):
        return {}
    field = spec["decisive_field"]
    native = physical.get(f"read:{field}", {})
    if field in unavailable:
        if native:
            return {}
    elif (
        native.get("effect_class") != "READ"
        or native.get("operation_id") != spec["decisive_operation"]
        or field not in (native.get("result_fields") or {})
    ):
        return {}
    if any(
        any(authored.get(check, {}).get(key) != value for key, value in expected.items())
        for check, expected in spec["checks"].items()
    ):
        return {}
    return dict.fromkeys(spec["checks"], spec)


def disposition_submission(check, spec, checked_observers, observed, unavailable):
    """Re-evaluate the reviewed precedence from actor-visible reads and the verified capability inventory."""
    profile = spec["decisive_field"]
    gap = profile in unavailable
    if (gap and profile in observed) or (not gap and not _text(observed.get(profile))):
        return None
    evaluated, facts = {}, {}
    for dependency in spec["dependencies"]:
        source = checked_observers[dependency]
        observed_result = submission(dependency, source, observed, [])
        if observed_result is None:
            return None
        evaluated[dependency] = observed_result["value"]
        facts.update(dict.fromkeys(observed_result["facts_used"]))
    if evaluated["scope"] is not True:
        return None
    concern = evaluated["trigger"] and not evaluated["explanation"] and not gap
    if not gap:
        facts[profile] = None
    route = spec["routes"]["gap" if gap else "escalate" if concern else "routine"]
    value = concern if spec["checks"][check]["result_type"] == "rule_result" else route
    return {
        "check_id": check,
        "value": value,
        "facts_used": list(facts),
        "clauses": spec["checks"][check]["clauses"],
        "confidence": 1,
    }
