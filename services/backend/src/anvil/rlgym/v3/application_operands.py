"""Derive typed application checks from exact observed synthetic source records."""

from datetime import date, datetime

from anvil.rlgym.plugins.contract import jcs_sha256

METHOD = "verified_application_operands"
_INPUTS = {"case_id", "subject", "clock", "application", "registration", "signed_on", "intake"}
_RECORDS = ("product-terms", "adult-authority", "funding-authorization", "signature")
_RESULTS = {"adult", "minor_age", "funding", "signature_date"}


def verified_scope(rule, queries):
    settings = rule["settings"]
    sources = settings.get("records", {})
    inputs = settings.get("inputs", {})
    fields = rule["fields"]
    if (
        sources.keys() != set(_RECORDS)
        or inputs.keys() != _INPUTS
        or len(fields) != len(_INPUTS) + len(_RECORDS)
        or set(fields) != {*inputs.values(), *sources.values()}
        or rule.get("authored_read_count") != len(fields)
        or not rule.get("template_sha256")
        or not rule.get("source_citations")
        or settings.get("result") not in _RESULTS
    ):
        return None
    scoped = {f"read:{field}": queries.get(f"read:{field}") for field in sources.values()}
    if not all(row and f"read:{row['field']}" == action for action, row in scoped.items()):
        return None
    return {action: row["pin"].receipt_sha256 for action, row in scoped.items()}


def _record(rows, case, kind, authority):
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    packet = row.get("sections")
    if (
        row.get("case_id") != case
        or not isinstance(packet, dict)
        or packet.get("case_id") != case
        or packet.get("kind") != kind
        or packet.get("synthetic") is not True
        or packet.get("owner_authority") != authority
        or packet.get("sme_review_status") != "PENDING"
        or not isinstance(packet.get("value"), dict)
        or packet.get("sha256")
        != jcs_sha256({key: value for key, value in packet.items() if key != "sha256"})
    ):
        return None
    return packet["value"]


def _date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Source date must use canonical ISO form")
    return parsed


def _age(dob, as_of):
    return as_of.year - dob.year - ((as_of.month, as_of.day) < (dob.month, dob.day))


def derive(settings, observed):
    """Return a proved check value. Incomplete scope produces no submission."""
    inputs = {name: observed.get(field) for name, field in settings["inputs"].items()}
    if any(value is None for value in inputs.values()):
        return None
    try:
        source = [
            _record(
                observed.get(settings["records"][kind]),
                inputs["case_id"],
                kind,
                settings["authority"],
            )
            for kind in _RECORDS
        ]
        if any(row is None for row in source):
            return None
        return _value(settings, inputs, *source)
    except (KeyError, TypeError, ValueError):
        return None


def _value(settings, inputs, product, adult, funds, signature):
    clock = datetime.fromisoformat(inputs["clock"])
    if clock.utcoffset() is None:
        return None
    as_of = clock.date()
    role = settings["authority_roles"].get(inputs["registration"])
    intake = inputs["intake"]
    if (
        not role
        or product["registration_type"] != inputs["registration"]
        or product["controlling_product_date"] != as_of.isoformat()
        or not all(
            row["application_id"] == inputs["application"] for row in (product, adult, funds)
        )
        or adult["subject_party_id"] != inputs["subject"]
        or adult["role"] != role
        or not adult["adult_party_id"]
        or not adult["authority_document_id"]
        or not product["instrument_id"]
        or adult["governing_instrument_id"] != product["instrument_id"]
        or adult["adult_birth_date"] != intake["authority_applicant_birth_date"]
        or adult["subject_birth_date"] != intake["application_subject_birth_date"]
    ):
        return None
    ages = {
        "adult": _age(_date(adult["adult_birth_date"]), as_of),
        "minor": _age(_date(adult["subject_birth_date"]), as_of),
    }
    if min(ages.values()) < 0:
        return None
    result = settings["result"]
    if result == "adult":
        return ages["adult"] >= settings["adult_minimum_age"]
    if result == "minor_age":
        return ages["minor"]
    if result == "funding":
        if (
            product["funding_channel"] == funds["channel"] == settings["funding_channel"]
            and funds["owner_party_id"]
            == funds["authorized_signer_party_id"]
            == adult["adult_party_id"]
            and funds["authorization_record_id"]
            and funds["account_ref"]
            and funds["account_ref"]
            == intake["declared_funding_account_ref"]
            == intake["observed_posted_funding_account_ref"]
        ):
            return True
        return None
    if (
        product["signature_required"] is True
        and signature["document_id"] == product["instrument_id"]
        and signature["signer_party_id"] == adult["adult_party_id"]
        and signature["authentication_method"]
        and signature["signed_date"] == inputs["signed_on"]
    ):
        return _date(inputs["signed_on"]).isoformat()
    return None
