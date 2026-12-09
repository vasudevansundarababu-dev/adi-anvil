import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import actor_checks, scoped_record_query
from anvil.rlgym.v3.case_manifest import GozenInputs


def _setup(present=True):
    case_id, action, field = "CASE-1", "read:document.lookup", "document.lookup"
    rule = {
        "collection": "document",
        "table": "documents",
        "key_column": "document_id",
        "case_column": "case_id",
        "selector_column": "title",
        "selector_value": "Scoped source",
        "columns": ["document_id", "case_id", "title", "sections"],
    }
    args = {
        "sql": "SELECT document_id, case_id, title, sections FROM documents WHERE case_id = 'CASE-1' AND title = 'Scoped source' ORDER BY document_id"
    }
    rows = (
        [
            {
                "document_id": "record-1",
                "case_id": case_id,
                "title": "Scoped source",
                "sections": {"verified_raw": 3},
            }
        ]
        if present
        else []
    )
    actor = {
        "subject": {"id": case_id, "collection": "case", "id_field": "case_id"},
        "collections": {"document": rows},
    }
    environment = {
        "schema": {
            "collections": [
                {
                    "name": "document",
                    "primary_key": ["document_id"],
                    "fields": [
                        {"name": column, "type": "json" if column == "sections" else "string"}
                        for column in rule["columns"]
                    ],
                }
            ]
        },
        "operations": [
            {
                "operation_id": "data.query",
                "tool_id": "data.query",
                "effect": "read",
                "handler": {"kind": "reviewed_adapter", "adapter_ref": "adi.data.query.v1"},
            }
        ],
    }
    prepared = (
        {
            "case": {"body": actor, "sha256": jcs_sha256(actor)},
            "environment_spec": {"body": environment, "sha256": jcs_sha256(environment)},
        },
        {},
    )
    case = SimpleNamespace(case_id=case_id, reset_digest=jcs_sha256(actor))
    bound = {
        "operation_id": "data.query",
        "effect_class": "READ",
        "scoped_record_query": rule,
        "arguments_by_case": {case_id: args},
        "result_paths": {field: "/rows"},
    }
    pin = {
        "schema_version": "studio.scoped-record-query.v1",
        "case_id": case_id,
        "reset_sha256": case.reset_digest,
        "environment_spec_sha256": jcs_sha256(environment),
        "action_id": action,
        "operation_id": "data.query",
        "arguments_sha256": jcs_sha256(args),
        "query_scope_sha256": jcs_sha256(rule),
        "row_count": len(rows),
        "rows_sha256": jcs_sha256(rows),
    }
    pin["receipt_sha256"] = jcs_sha256(pin)
    observed = {
        "status": "completed",
        "columns": rule["columns"],
        "rows": [
            [row["document_id"], row["case_id"], row["title"], json.dumps(row["sections"])]
            for row in rows
        ],
        "row_count": len(rows),
        "truncated": False,
        "returned_ids": [value for row in rows for value in (row["document_id"], row["case_id"])],
    }
    return action, field, case, prepared, bound, pin, observed, rows


@pytest.mark.parametrize("present", [True, False])
def test_req_rp2_qualified_scoped_query_projects_exact_present_or_exhaustive_empty_rows(present):
    action, field, case, prepared, bound, pin, output, rows = _setup(present)
    typed = GozenInputs.model_validate(
        {
            "row_type": "case",
            "project": {},
            "facts": {},
            "available": {},
            "scoped_record_query_receipts": {action: pin},
        }
    ).model_dump(exclude_none=True)["scoped_record_query_receipts"]
    scoped = scoped_record_query.prepare(case, prepared, {action: bound}, typed, [action])
    result = scoped_record_query.normalize(scoped[action], output)
    assert result == {field: rows}


@pytest.mark.parametrize(
    "mutate",
    [
        "foreign",
        "altered_json",
        "truncated",
        "denied",
        "duplicate",
        "count",
        "non_native_json",
        "partial_denial",
        "non_json_number",
    ],
)
def test_req_rp2_scoped_query_refuses_unqualified_readback_and_false_absence(mutate):
    action, _, case, prepared, bound, pin, output, _ = deepcopy(_setup())
    scoped = scoped_record_query.prepare(case, prepared, {action: bound}, {action: pin}, [action])
    if mutate == "foreign":
        output["rows"][0][1] = "OTHER"
    elif mutate == "altered_json":
        output["rows"][0][3] = '{"verified_raw":4}'
    elif mutate == "truncated":
        output["truncated"] = True
    elif mutate == "denied":
        output["status"] = "denied"
    elif mutate == "duplicate":
        output["rows"] *= 2
    elif mutate == "partial_denial":
        output["denied"] = [{"id": "foreign", "scope": "peer"}]
    elif mutate == "non_json_number":
        output["rows"][0][3] = '{"verified_raw":NaN}'
    elif mutate == "non_native_json":
        output["rows"][0][3] = {"verified_raw": 3}
    elif mutate == "count":
        output["row_count"] = 0
    with pytest.raises(GymError, match="scoped record query"):
        scoped_record_query.normalize(scoped[action], output)


@pytest.mark.parametrize(
    "tamper",
    [
        "missing_pin",
        "changed_sql_rehashed",
        "wrong_actor",
        "different_rule",
        "wrong_table",
        "boolean_count",
    ],
)
def test_req_rp2_scoped_query_refuses_wrong_scope_even_when_digest_recomputed(tamper):
    action, _, case, prepared, bound, pin, _, _ = deepcopy(_setup())
    if tamper == "missing_pin":
        pins = {}
    elif tamper == "changed_sql_rehashed":
        args = bound["arguments_by_case"][case.case_id]
        args["sql"] = args["sql"].replace("CASE-1", "OTHER")
        pin["arguments_sha256"] = jcs_sha256(args)
    elif tamper == "wrong_actor":
        pin["reset_sha256"] = "a" * 64
    elif tamper == "wrong_table":
        rule = bound["scoped_record_query"]
        rule["table"] = "events"
        args = bound["arguments_by_case"][case.case_id]
        args["sql"] = args["sql"].replace("FROM documents", "FROM events")
        pin["arguments_sha256"] = jcs_sha256(args)
        pin["query_scope_sha256"] = jcs_sha256(rule)
    elif tamper == "boolean_count":
        pin["row_count"] = True
    else:
        pin["query_scope_sha256"] = "b" * 64
    if tamper != "missing_pin":
        pin.pop("receipt_sha256")
        pin["receipt_sha256"] = jcs_sha256(pin)
        pins = {action: pin}
    with pytest.raises(GymError, match="scoped record query"):
        scoped_record_query.prepare(case, prepared, {action: bound}, pins, [action])


def test_req_rp2_native_register_authorizes_corroboration_only_with_verified_query():
    template = {"key": "aml-uc1"}
    spec = actor_checks.packs()[template["key"]]["explanation"]
    field = spec["fields"][2]
    bindings = {
        f"read:{name}": {
            "effect_class": "READ",
            "operation_id": "qualified.read",
            **(
                {"result_fields": {name: {}}}
                if name != field
                else {"result_paths": {name: "/rows"}}
            ),
        }
        for name in spec["fields"]
    }
    obligations = {
        "explanation": {
            "sources": [{"sha256": source} for source in spec["sources"]],
            "actions": [
                {"action_id": action, "effect": "READ", "operation_id": "qualified.read"}
                for action in bindings
            ],
        }
    }
    assert "explanation" not in actor_checks.qualified_checks(template, obligations, bindings)
    qualified = actor_checks.qualified_checks(
        template, obligations, bindings, scoped_queries={f"read:{field}": {"field": field}}
    )
    assert qualified["explanation"] == spec
    observed = {
        "document.sections": {"party_id": "party-a"},
        "activity.records": [{"id": "posting-a", "amount": 2}],
    }
    assert actor_checks.submission("explanation", spec, observed, []) is None
    observed[field] = []
    assert actor_checks.submission("explanation", spec, observed, [])["value"] is False
    observed[field] = [
        {
            "sections": {
                "payer_id": "party-a",
                "ledger_rows": [{"ledger_id": "posting-a", "amount": 2}],
            }
        }
    ]
    assert actor_checks.submission("explanation", spec, observed, [])["value"] is True


def _qualified_absence(monkeypatch, *, present=False):
    action, field, case, prepared, bound, pin, output, _ = _setup(present)
    template = {"key": "test-process", "sha256": "a" * 64}
    signed = [
        {"sha256": "b" * 64, "clause_id": "INV-01", "locator": "Reviewed owner decision"},
        {"sha256": "d" * 64, "clause_id": "INV-01", "locator": "step 3"},
    ]
    monkeypatch.setattr(
        actor_checks,
        "packs",
        lambda: {
            "test-process": {
                "independent": {
                    "template_sha256": template["sha256"],
                    "method": "verified_record_absence",
                    "fields": [field],
                    "authored_read_count": 1,
                    "settings": {},
                    "sources": ["b" * 64, "d" * 64],
                    "source_citations": signed,
                }
            },
        },
    )
    obligations = {
        "independent": {
            "sources": signed,
            "actions": [{"action_id": action, "effect": "READ", "operation_id": "data.query"}],
        }
    }
    scoped = scoped_record_query.prepare(case, prepared, {action: bound}, {action: pin}, [action])
    checks = actor_checks.qualified_checks(
        template,
        obligations,
        {action: bound},
        scoped_queries=scoped,
    )
    return template, obligations, action, field, bound, signed, scoped, checks, output


@pytest.mark.parametrize("present", [False, True])
def test_req_p1_a213_only_verified_completed_empty_register_submits_false(monkeypatch, present):
    _, _, action, field, _, _, scoped, checks, output = _qualified_absence(
        monkeypatch, present=present
    )
    normalized = scoped_record_query.normalize(scoped[action], output)
    actual = actor_checks.submission(
        "independent",
        checks["independent"],
        normalized,
        ["INV-01"],
        observed_scoped_queries={action: scoped[action]["pin"].receipt_sha256},
    )
    expected = {
        "check_id": "independent",
        "value": False,
        "facts_used": [field],
        "clauses": ["INV-01"],
        "confidence": 1,
    }
    assert actual == (None if present else expected)


@pytest.mark.parametrize("marker", [None, "absent", "wrong"])
def test_req_p1_a213_missing_native_marker_cannot_forge_empty(monkeypatch, marker):
    _, _, action, field, _, _, _, checks, _ = _qualified_absence(monkeypatch)
    observed = None if marker is None else {} if marker == "absent" else {action: "9" * 64}
    assert (
        actor_checks.submission(
            "independent",
            checks["independent"],
            {field: []},
            ["INV-01"],
            observed_scoped_queries=observed,
        )
        is None
    )


@pytest.mark.parametrize("mutate", ["failed", "denied", "truncated", "foreign"])
def test_req_p1_a213_malformed_query_is_not_evidence_of_absence(monkeypatch, mutate):
    _, _, action, _, _, _, scoped, _, output = _qualified_absence(
        monkeypatch, present=mutate == "foreign"
    )
    changed = deepcopy(output)
    if mutate in {"failed", "denied"}:
        changed["status"] = mutate
    elif mutate == "truncated":
        changed["truncated"] = True
    else:
        changed["rows"][0][1] = "OTHER-CASE"
    with pytest.raises(GymError, match="scoped record query"):
        scoped_record_query.normalize(scoped[action], changed)


def test_req_p1_a213_immutable_template_and_owner_source_required_for_new_scope(monkeypatch):
    template, obligations, action, field, bound, signed, scoped, checks, _ = _qualified_absence(
        monkeypatch
    )
    assert "independent" in checks
    assert actor_checks.has_source_authority(
        template, "independent", {"source_obligations": obligations}
    )
    assert not actor_checks.has_source_authority(template, "independent", {})
    assert not actor_checks.has_source_authority(
        template, "independent", {"source_obligations": {"independent": {"sources": signed[1:]}}}
    )
    prior = {**template, "sha256": "8" * 64}
    assert not actor_checks.requires_private_authority(prior, "independent")
    assert actor_checks.has_source_authority(prior, "independent", {})
    assert not actor_checks.qualified_checks(
        prior, obligations, {action: bound}, scoped_queries=scoped
    )
    assert not actor_checks.qualified_checks(
        template,
        obligations,
        {action: {**bound, "result_fields": {field: {}}}},
        scoped_queries={},
    )


@pytest.mark.parametrize("present", [False, True])
def test_req_p1_a214_all_signed_read_fields_support_the_negative_submission(monkeypatch, present):
    template, obligations, action, field, bound, _, scoped, _, output = _qualified_absence(
        monkeypatch, present=present
    )
    from anvil.rlgym.v3.grade import _path_verdicts

    auxiliary = {
        "document.document_id": "source-document",
        "document.sections": {"title": "Case independent invoice search record"},
        "event.payload": {"kind": "customer_explanation"},
    }
    fields = [*auxiliary, field]
    pack = actor_checks.packs()
    monkeypatch.setattr(actor_checks, "packs", lambda: pack)
    rule = pack[template["key"]]["independent"]
    rule.update(
        fields=fields,
        authored_read_count=len(fields),
        settings={
            "absence_field": field,
            "query_scope_sha256": scoped[action]["pin"].query_scope_sha256,
        },
    )
    seed = {
        f"read:{name}": {
            "effect_class": "READ",
            "operation_id": "record.read",
            "result_fields": {name: {}},
        }
        for name in auxiliary
    }
    compiled = {**seed, action: bound}
    actions = obligations["independent"]["actions"]
    actions.extend(
        {"action_id": name, "effect": "READ", "operation_id": "record.read"} for name in seed
    )
    prepared = actor_checks.qualified_checks(template, obligations, compiled, scoped_queries=scoped)
    assert set(prepared) == {"independent"}
    recipe_scope = rule["settings"]["query_scope_sha256"]
    rule["settings"]["query_scope_sha256"] = "f" * 64
    assert not actor_checks.qualified_checks(template, obligations, compiled, scoped_queries=scoped)
    rule["settings"]["query_scope_sha256"] = recipe_scope
    proof = {action: scoped[action]["pin"].receipt_sha256}
    observed = {**auxiliary, **scoped_record_query.normalize(scoped[action], output)}

    def result(facts):
        return actor_checks.submission(
            "independent", prepared["independent"], facts, ["INV-01"], observed_scoped_queries=proof
        )

    for name in fields:
        assert result({key: value for key, value in observed.items() if key != name}) is None
    actual = result(observed)
    if present:
        assert actual is None
        assert result({**observed, field: []}) is None
        return
    assert actual["value"] is False
    assert actual["facts_used"] == fields
    assert not actor_checks.qualified_checks(
        template,
        {"independent": {**obligations["independent"], "actions": actions[:-1]}},
        compiled,
        scoped_queries=scoped,
    )
    outputs = {
        **{name: {"read": value} for name, value in auxiliary.items()},
        field: output,
    }
    trace = {
        "facts": [
            {
                "field": name,
                "value": observed[name],
                "citation": {"call_id": name, "locator": "/rows" if name == field else "/read"},
            }
            for name in fields
        ],
        "calls": [{"call_id": name, "result_ref": name} for name in fields],
    }
    check = {"id": "independent", "clauses": ["INV-01"], "reads_required": fields}
    assert (
        _path_verdicts(trace, check, actual, ["evidence", "rules"], outputs, None)["evidence"]
        == "pass"
    )
    del outputs["event.payload"]
    assert (
        _path_verdicts(trace, check, actual, ["evidence", "rules"], outputs, None)["evidence"]
        == "fail"
    )
