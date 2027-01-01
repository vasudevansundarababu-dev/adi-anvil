from copy import deepcopy

import pytest

from anvil.rlgym.v3 import actor_checks

_TRIGGER_AUTHORITY = {
    "sha256": "36c5393251efc12b7c2faed7f1997d6ecd2913b827b5f88db26345ebca1e1437",
    "locator": "worksheet 2 B8 and B10; worksheet 3 A27",
    "translation_entry_sha256": "e436e0d2e1cc1171331e0e0911c2b2a379392705ae9b96ed81a155e969849d25",
}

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
                {
                    "sha256": _PACK["scope"]["sources"][0],
                    "clause_id": "SOP-L1-TRIAGE",
                    "locator": "SOP-L1-TRIAGE step 3, v0.4 paragraphs 12–15",
                },
            ],
            "actions": reads,
        },
    }
    template = {"key": "aml-uc1"}
    assert set(actor_checks.qualified_checks(template, obligations, bindings)) == {"scope"}
    qualified = actor_checks.qualified_checks(
        template, obligations, bindings, private_authorities={"trigger": _TRIGGER_AUTHORITY}
    )
    assert set(qualified) == {"scope", "trigger"}
    assert _TRIGGER_AUTHORITY["sha256"] not in repr(qualified)
    assert _TRIGGER_AUTHORITY["locator"] not in repr(qualified)
    assert _TRIGGER_AUTHORITY["translation_entry_sha256"] not in repr(qualified)
    assert (
        actor_checks.submission("trigger", _PACK["trigger"], observed, ["SOP-L1-TRIAGE"])["value"]
        is True
    )
    observed.pop("case.clock_now")
    assert actor_checks.submission("trigger", _PACK["trigger"], observed, ["SOP-L1-TRIAGE"]) is None
    for tamper in ("sha256", "locator", "translation_entry_sha256"):
        unauthorized = {**_TRIGGER_AUTHORITY, tamper: "wrong"}
        assert set(
            actor_checks.qualified_checks(
                template, obligations, bindings, private_authorities={"trigger": unauthorized}
            )
        ) == {"scope"}
    changed_cell = {**_TRIGGER_AUTHORITY, "locator": "worksheet 2 B8 and B11; worksheet 3 A27"}
    assert set(
        actor_checks.qualified_checks(
            template, obligations, bindings, private_authorities={"trigger": changed_cell}
        )
    ) == {"scope"}
    obligations["trigger"]["sources"].append({"sha256": _TRIGGER_AUTHORITY["sha256"]})
    assert set(
        actor_checks.qualified_checks(
            template, obligations, bindings, private_authorities={"trigger": _TRIGGER_AUTHORITY}
        )
    ) == {"scope"}
    obligations["trigger"]["sources"].clear()
    assert set(actor_checks.qualified_checks(template, obligations, bindings)) == {"scope"}
    assert actor_checks.qualified_checks({"key": "aml-uc2"}, obligations, bindings) == {}


_DISPOSITION_TEMPLATE = {
    "key": "aml-uc1",
    "sha256": "8f51b8ebc0b3d3ce8c1806bf01ebef48bcbfd4490cc3e73d881a751f6d7a7030",
}
_DISPOSITION_BINDINGS = {
    "cohort-escalation": {"clauses": ["ESC-02"], "result_type": "rule_result"},
    "decision": {"clauses": ["SOP-L1-TRIAGE"], "result_type": "decision"},
}
_PROFILE = "customer.current_profile"
_CAPABILITIES = {
    "read:" + _PROFILE: {
        "effect_class": "READ",
        "operation_id": "read.customer",
        "result_fields": {_PROFILE: {"column": "current_profile"}},
    },
}


@pytest.mark.parametrize(
    ("corroborated", "missing_capability", "profile", "case_result"),
    [
        (True, (), "complete", (False, "close_case")),
        (False, (), "complete", (True, "send_h01")),
        (False, [_PROFILE], None, (False, "request_information")),
        (False, (), None, (None, None)),
        (True, [_PROFILE], "contradictory", (None, None)),
    ],
)
def test_req_p1_a175_ordinary_disposition_uses_only_native_operands(
    corroborated, missing_capability, profile, case_result
):
    registration, rows, register = _raw()
    actor_values = {
        "case.subject_party_id": "party-a",
        "account.customer_id": "customer-a",
        "alert.scenario_code": "US-SCN-STR-SB",
        "alert.transaction_ids": [row["id"] for row in rows],
        "case.clock_now": "2026-12-08T12:00:00+00:00",
        "activity.records": rows,
        "document.sections": registration,
        "document.cash_receipt_register": [{"sections": register}] if corroborated else [],
    }
    if profile is not None:
        actor_values[_PROFILE] = profile
    available = actor_checks.qualified_disposition_checks(
        _DISPOSITION_TEMPLATE,
        _PACK,
        _DISPOSITION_BINDINGS,
        {} if missing_capability else _CAPABILITIES,
        unavailable=frozenset(missing_capability),
    )
    assert set(available) == {"cohort-escalation", "decision"}
    results = [
        actor_checks.disposition_submission(
            check, available[check], _PACK, actor_values, frozenset(missing_capability)
        )
        for check in ("cohort-escalation", "decision")
    ]
    assert (
        tuple(result["value"] if result is not None else None for result in results) == case_result
    )
    assert all(
        set(result["facts_used"]) <= set(actor_values) for result in results if result is not None
    )


def test_req_p1_a175_disposition_requires_source_dependencies_and_correct_reviewed_scope():
    assert (
        actor_checks.qualified_disposition_checks(
            _DISPOSITION_TEMPLATE, {"scope": _PACK["scope"]}, _DISPOSITION_BINDINGS, _CAPABILITIES
        )
        == {}
    )
    assert (
        actor_checks.qualified_disposition_checks(
            {**_DISPOSITION_TEMPLATE, "sha256": "a" * 64},
            _PACK,
            _DISPOSITION_BINDINGS,
            _CAPABILITIES,
        )
        == {}
    )
    assert (
        actor_checks.qualified_disposition_checks(
            _DISPOSITION_TEMPLATE,
            _PACK,
            {**_DISPOSITION_BINDINGS, "decision": {"clauses": ["FORGED"]}},
            _CAPABILITIES,
        )
        == {}
    )


@pytest.mark.parametrize(
    ("version", "digest", "supported"),
    [
        (1, _DISPOSITION_TEMPLATE["sha256"], True),
        (2, "3448f859aa2996e38d361ab8f3c2df51c139c5a497b670c13e3c476f8ffa7eec", True),
        (1, "3448f859aa2996e38d361ab8f3c2df51c139c5a497b670c13e3c476f8ffa7eec", False),
        (2, _DISPOSITION_TEMPLATE["sha256"], False),
        (3, "3448f859aa2996e38d361ab8f3c2df51c139c5a497b670c13e3c476f8ffa7eec", False),
        (3, "0711d661a3886afc776652d8892b993f7fdaeefc151486eac3580b9b7e0a7fd4", True),
        (2, "0711d661a3886afc776652d8892b993f7fdaeefc151486eac3580b9b7e0a7fd4", False),
        (4, "0711d661a3886afc776652d8892b993f7fdaeefc151486eac3580b9b7e0a7fd4", False),
        (3, "a" * 64, False),
        (2, "a" * 64, False),
    ],
)
def test_req_p1_a201_verified_disposition_versions_are_exact(version, digest, supported):
    available = actor_checks.qualified_disposition_checks(
        {"key": "aml-uc1", "version": version, "sha256": digest},
        _PACK,
        _DISPOSITION_BINDINGS,
        _CAPABILITIES,
    )
    assert set(available) == ({"cohort-escalation", "decision"} if supported else set())

    wrong_route_check = {
        **_DISPOSITION_BINDINGS,
        "decision": {"result_type": "decision", "clauses": ["ESC-02"]},
    }
    assert not actor_checks.qualified_disposition_checks(
        {"key": "aml-uc1", "version": version, "sha256": digest},
        _PACK,
        wrong_route_check,
        _CAPABILITIES,
    )
