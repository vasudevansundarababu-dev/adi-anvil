from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import actor_checks

RECORDS = {
    kind: f"document.test_{kind.replace('-', '_')}"
    for kind in ("product-terms", "adult-authority", "funding-authorization", "signature")
}
BASE = {
    "case_id": "case.case_id",
    "subject": "case.subject_party_id",
    "clock": "case.clock_now",
    "application": "application.application_id",
    "registration": "application.registration_type",
    "signed_on": "application.signed_on",
    "intake": "event.payload",
}
PIN = "a" * 64
CITATION = {"sha256": "b" * 64, "clause_id": "SIGNED-RULE", "locator": "step 1"}


def sample():
    values = {
        "product-terms": {
            "application_id": "app",
            "registration_type": "teen_joint",
            "controlling_product_date": "2026-12-07",
            "instrument_id": "instrument",
            "signature_required": True,
            "funding_channel": "ACH",
        },
        "adult-authority": {
            "application_id": "app",
            "subject_party_id": "minor",
            "adult_party_id": "adult",
            "role": "parent",
            "governing_instrument_id": "instrument",
            "authority_document_id": "authority",
            "adult_birth_date": "2000-12-08",
            "subject_birth_date": "2010-12-08",
        },
        "funding-authorization": {
            "application_id": "app",
            "account_ref": "account",
            "owner_party_id": "adult",
            "authorized_signer_party_id": "adult",
            "authorization_record_id": "authorization",
            "channel": "ACH",
        },
        "signature": {
            "document_id": "instrument",
            "signer_party_id": "adult",
            "authentication_method": "recorded acceptance",
            "signed_date": "2026-12-06",
        },
    }
    observed = dict(
        zip(
            BASE.values(),
            [
                "case",
                "minor",
                "2026-12-07T23:30:00-05:00",
                "app",
                "teen_joint",
                "2026-12-06",
                {
                    "authority_applicant_birth_date": "2000-12-08",
                    "application_subject_birth_date": "2010-12-08",
                    "declared_funding_account_ref": "account",
                    "observed_posted_funding_account_ref": "account",
                },
            ],
            strict=True,
        )
    )
    for kind, field in RECORDS.items():
        body = {
            "kind": kind,
            "case_id": "case",
            "synthetic": True,
            "record_id": "packet-" + kind,
            "owner_authority": "A-212",
            "sme_review_status": "PENDING",
            "value": values[kind],
        }
        observed[field] = [{"case_id": "case", "sections": {**body, "sha256": jcs_sha256(body)}}]
    return observed


@pytest.mark.parametrize(
    "result,expected",
    [("adult", True), ("minor_age", 15), ("funding", True), ("signature_date", "2026-12-06")],
)
def test_req_p1_a212_uses_only_exact_authored_plan_and_native_operand_receipts(
    monkeypatch, result, expected
):
    fields = [*BASE.values(), *RECORDS.values()]
    rule = {
        "template_sha256": PIN,
        "method": "verified_application_operands",
        "fields": fields,
        "sources": [CITATION["sha256"]],
        "source_citations": [CITATION],
        "authored_read_count": len(fields),
        "settings": {
            "inputs": BASE,
            "records": RECORDS,
            "result": result,
            "authority": "A-212",
            "adult_minimum_age": 18,
            "authority_roles": {"teen_joint": "parent"},
            "funding_channel": "ACH",
        },
    }
    check = "test-criterion"
    monkeypatch.setattr(actor_checks, "packs", lambda: {"test-project": {check: rule}})
    template = {"key": "test-project", "sha256": PIN}
    operations = {
        "read:" + field: {
            "effect_class": "READ",
            "operation_id": "data.query" if field in RECORDS.values() else "scoped.read",
            "result_fields": {} if field in RECORDS.values() else {field: {}},
        }
        for field in fields
    }
    obligations = {
        check: {
            "sources": [CITATION],
            "actions": [
                {"action_id": action, "effect": "READ", "operation_id": row["operation_id"]}
                for action, row in operations.items()
            ],
        }
    }
    receipts = {
        "read:" + field: {"field": field, "pin": SimpleNamespace(receipt_sha256=str(i) * 64)}
        for i, field in enumerate(RECORDS.values(), 1)
    }
    observed_receipts = {action: row["pin"].receipt_sha256 for action, row in receipts.items()}

    prepared = actor_checks.qualified_checks(
        template, obligations, operations, scoped_queries=receipts
    )
    assert set(prepared) == {check}
    observed = sample()

    def submit(values, performed=observed_receipts):
        return actor_checks.submission(
            check, prepared[check], values, ["SIGNED-RULE"], observed_scoped_queries=performed
        )

    assert submit(observed) == {
        "check_id": check,
        "value": expected,
        "facts_used": fields,
        "clauses": ["SIGNED-RULE"],
        "confidence": 1,
    }
    assert not actor_checks.qualified_checks(
        {**template, "sha256": "c" * 64}, obligations, operations, scoped_queries=receipts
    )
    assert not actor_checks.qualified_checks(
        template,
        {check: {**obligations[check], "sources": []}},
        operations,
        scoped_queries=receipts,
    )
    assert not actor_checks.qualified_checks(
        template,
        {check: {**obligations[check], "actions": []}},
        operations,
        scoped_queries=receipts,
    )
    assert not actor_checks.qualified_checks(template, obligations, operations, scoped_queries={})
    assert submit(observed, {}) is None
    corrupted = deepcopy(observed)
    target = RECORDS["adult-authority"]
    corrupted[target][0]["sections"]["value"]["adult_birth_date"] = "1990-01-01"
    assert submit(corrupted) is None
    foreign = deepcopy(observed)
    foreign[target][0]["case_id"] = "foreign"
    assert submit(foreign) is None


def test_req_p1_a212_future_configuration_is_not_installed():
    assert "kyc-k1" not in actor_checks.packs()
