from copy import deepcopy

import pytest

from anvil.rlgym.v3 import actor_checks

_PACK = actor_checks.packs()["aml-uc1"]
_SETTINGS = _PACK["trigger"]["settings"]


def _raw():
    registration = {
        "party_id": "party-a",
        "customer_id": "customer-a",
        "account_id": "account-a",
        "scenario_version": 1,
        "posting_source": {"record_kind": "cash_deposit"},
    }
    records = [
        {
            "id": "posting-a",
            "source_ref": "posted-a",
            "account_id": "account-a",
            "amount": 4200,
            "booked_at": "2026-12-03T10:00:00Z",
            "direction": "in",
            "currency": "USD",
        },
        {
            "id": "posting-b",
            "source_ref": "posted-b",
            "account_id": "account-a",
            "amount": 6100,
            "booked_at": "2026-12-07T10:00:00Z",
            "direction": "in",
            "currency": "USD",
        },
    ]
    register = {
        "payer_id": "party-a",
        "ledger_rows": [{"ledger_id": row["id"], "amount": row["amount"]} for row in records],
    }
    return registration, records, register


def test_req_p1_uc1_scope_joins_observed_registration_and_activity_account():
    registration, records, _register = _raw()
    assert actor_checks.scope("party-a", "customer-a", registration, records) is True
    assert actor_checks.scope("other", "customer-a", registration, records) is False
    assert actor_checks.scope("party-a", "customer-a", registration, [{}]) is None
    assert actor_checks.scope("party-a", "customer-a", None, records) is None


@pytest.mark.parametrize("amount, expected", [(6100, True), (5800, False), (10000, False)])
def test_req_p1_uc1_scenario_uses_strict_currency_amount_and_count(amount, expected):
    registration, records, _register = _raw()
    records[1]["amount"] = amount
    ids = [row["id"] for row in records]
    assert (
        actor_checks.trigger(
            "US-SCN-STR-SB", ids, records, registration, "2026-12-08T08:00:00Z", settings=_SETTINGS
        )
        is expected
    )
    assert (
        actor_checks.trigger(
            "unknown", ids, records, registration, "2026-12-08T08:00:00Z", settings=_SETTINGS
        )
        is None
    )
    assert (
        actor_checks.trigger(
            "US-SCN-STR-SB",
            ids[:1],
            records,
            registration,
            "2026-12-08T08:00:00Z",
            settings=_SETTINGS,
        )
        is None
    )


def test_req_p1_uc1_scenario_excludes_outside_approved_business_window_and_rejects_conflicts():
    registration, records, _register = _raw()
    records[0]["booked_at"] = "2026-11-28T10:00:00Z"
    args = (
        "US-SCN-STR-SB",
        [row["id"] for row in records],
        records,
        registration,
        "2026-12-08T08:00:00Z",
    )
    assert actor_checks.trigger(*args, settings=_SETTINGS) is False
    records[0]["booked_at"] = "2026-12-02T10:00:00Z"
    assert actor_checks.trigger(*args, settings=_SETTINGS) is True
    conflict = deepcopy(records[0])
    conflict.update(id="posting-c", amount=4400)
    records.append(conflict)
    args[1].append("posting-c")
    assert actor_checks.trigger(*args, settings=_SETTINGS) is None


def test_req_p1_uc1_explanation_requires_observed_independent_register():
    registration, records, register = _raw()
    assert actor_checks.explanation(registration, records, None) is None
    assert actor_checks.explanation(registration, records, register) is True
    register["payer_id"] = "party-b"
    assert actor_checks.explanation(registration, records, register) is False
    register["ledger_rows"].append(register["ledger_rows"][0])
    assert actor_checks.explanation(registration, records, register) is None


def test_req_p1_uc1_submits_only_from_released_source_and_actual_typed_actor_reads():
    registration, records, _register = _raw()
    observed = {
        "case.subject_party_id": "party-a",
        "account.customer_id": "customer-a",
        "document.sections": registration,
        "activity.records": records,
        "alert.scenario_code": "US-SCN-STR-SB",
        "alert.transaction_ids": [row["id"] for row in records],
        "case.clock_now": "2026-12-08T08:00:00Z",
    }
    bindings = {
        f"read:{field}": {
            "operation_id": field,
            "effect_class": "READ",
            "result_fields": {field: {}},
        }
        for field in observed
    }
    reads = [
        {"action_id": action, "effect": "READ", "operation_id": field["operation_id"]}
        for action, field in bindings.items()
    ]
    obligations = {
        "scope": {"sources": [{"sha256": _PACK["scope"]["sources"][0]}], "actions": reads},
        "trigger": {
            "sources": [
                {"sha256": _PACK["scope"]["sources"][0]},
                {"sha256": _PACK["trigger"]["sources"][1]},
            ],
            "actions": reads,
        },
    }
    template = {"key": "aml-uc1"}
    assert set(actor_checks.qualified_checks(template, obligations, bindings)) == {
        "scope",
        "trigger",
    }
    assert (
        actor_checks.submission("trigger", _PACK["trigger"], observed, ["SOP-L1-TRIAGE"])["value"]
        is True
    )
    observed.pop("case.clock_now")
    assert actor_checks.submission("trigger", _PACK["trigger"], observed, ["SOP-L1-TRIAGE"]) is None
    obligations["trigger"]["sources"].pop()
    assert set(actor_checks.qualified_checks(template, obligations, bindings)) == {"scope"}
    assert actor_checks.qualified_checks({"key": "aml-uc2"}, obligations, bindings) == {}
