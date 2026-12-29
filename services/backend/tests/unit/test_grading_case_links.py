import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from anvil.rlgym.catalog import grading_link_models
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import case_links, fact_expr, service, whole_case
from anvil.rlgym.zen_grading.case_membership import Membership


def entity(table, *, key="id", foreign_keys=()):
    schema, name = table.split(".")
    return {
        "schema": schema,
        "table": name,
        "primary_key": key,
        "foreign_keys": [
            {"columns": columns, "table": target, "target_columns": target_columns}
            for columns, target, target_columns in foreign_keys
        ],
    }


MODEL = {
    "entities": [
        entity("public.application", key=["bank", "number"]),
        entity(
            "public.form",
            key=["bank", "application_number"],
            foreign_keys=[
                (["bank", "application_number"], "public.application", ["bank", "number"]),
            ],
        ),
        entity(
            "evidence.attachment",
            foreign_keys=[
                (["bank", "application_number"], "public.application", ["bank", "number"]),
                (["document_id"], "evidence.document", ["id"]),
            ],
        ),
        entity("evidence.document"),
    ]
}


def test_links_use_composite_keys_and_support_nested_fact_expressions():
    rows = {
        "public.application": [{"bank": 1, "number": 4}, {"bank": 2, "number": 4}],
        "public.form": [{"bank": 1, "application_number": 4, "channel": "branch"}],
        "evidence.attachment": [
            {"id": 8, "bank": 1, "application_number": 4, "document_id": 10},
            {"id": 9, "bank": 1, "application_number": 4, "document_id": 999},
            {"id": 11, "bank": 2, "application_number": 4, "document_id": None},
        ],
        "evidence.document": [{"id": 10, "name": "passport"}],
        "env__case": [{"case_id": "example"}],
    }
    projected = case_links.attach(rows, MODEL)
    first, second = projected["application"]
    assert first["form"]["channel"] == "branch"
    assert second["form"] is None
    assert [row["id"] for row in first["evidence__attachment"]] == [8, 9]
    assert [row["id"] for row in second["attachment"]] == [11]
    assert projected["evidence__document"][0]["attachment"][0]["id"] == 8
    assert projected["attachment"][1]["document"] is None
    assert projected["attachment"][2]["document"] is None
    assert projected["env__case"] == rows["env__case"]
    assert "form" not in rows["public.application"][0]
    expr = {"values": "evidence__attachment.id", "where": {"document.name": "passport"}}
    assert fact_expr.Evaluator(projected).eval(expr) == [8]


def test_reverse_cardinality_uses_unique_key_even_when_one_case_has_only_one_row():
    rows = {
        "public.application": [{"bank": 1, "number": 4}],
        "evidence.attachment": [{"id": 8, "bank": 1, "application_number": 4}],
    }
    assert isinstance(case_links.attach(rows, MODEL)["application"][0]["attachment"], list)
    unique = {"evidence.attachment": {("bank", "application_number")}}
    assert (
        case_links.attach(rows, MODEL, unique_keys=unique)["application"][0]["attachment"]["id"]
        == 8
    )


def test_duplicate_forward_key_cannot_be_used_to_choose_an_arbitrary_row():
    rows = {
        "evidence.document": [{"id": 10}, {"id": 10}],
        "evidence.attachment": [{"id": 8, "document_id": 10}],
    }
    with pytest.raises(ValueError, match="Duplicate target key"):
        case_links.attach(rows, MODEL)


def test_depth_uses_record_paths_and_ignores_script_text_and_literals():
    dotted = "document.attachment.application.form." * 20
    entries = {
        dotted: {"from": "setup", "value": dotted},
        "constant": {"from": "expr", "expr": {"const": {"values": "application.attachment.document.name"}}},
        "list_literal": {"from": "expr", "expr": {
            "in": ["passport", [{"values": "application.attachment.document.name"}]],
        }},
        "script": {
            "compute": {
                "from": "zen_script",
                "script": dotted,
                "inputs": {"name": {"first": {"values": "attachment.document.name.parts.first"}}},
            },
        },
    }
    assert case_links.path_depth(entries, MODEL) == 1


@pytest.mark.parametrize("entry", [
    {"from": "field", "path": "application.bank", "where": {"attachment.document.name": "passport"}},
    {"from": "expr", "expr": {"rows": "application", "where": {"attachment.document.name": "passport"}}},
    {"from": "expr", "expr": {
        "any": {"rows": "application"}, "test": {"eq": [{"field": "attachment.document.name"}, "passport"]},
    }},
    {"from": "expr", "expr": {"values": "application.attachment.document.name"}},
])
def test_depth_counts_link_hops_in_evaluator_paths(entry):
    assert case_links.path_depth({"example": entry}, MODEL) == 2


def test_projection_stops_reexpanding_tables_on_the_current_path():
    rows = {
        "public.application": [{"bank": 1, "number": 4}],
        "evidence.attachment": [
            {"id": 8, "bank": 1, "application_number": 4, "document_id": 10},
            {"id": 9, "bank": 1, "application_number": 4, "document_id": 11},
        ],
        "evidence.document": [{"id": 10}, {"id": 11}],
    }
    projected = case_links.attach(rows, MODEL, depth=100)
    first, second = projected["attachment"]
    # Walking back through the application reaches both the original row and
    # another row from its table. Each is attached as a terminal row.
    assert first["application"]["attachment"] == rows["evidence.attachment"]
    assert second["application"]["attachment"] == rows["evidence.attachment"]
    assert first["document"]["id"] == 10
    assert second["document"]["id"] == 11


def test_projection_and_path_depth_are_capped_even_for_acyclic_links():
    tables = [f"level_{index}" for index in range(case_links.MAX_LINK_DEPTH + 2)]
    model = {"entities": [
        entity(f"public.{table}", foreign_keys=[(["parent"], f"public.{previous}", ["id"])])
        for previous, table in zip(tables, tables[1:])
    ] + [entity(f"public.{tables[0]}")]}
    path = ".".join([*reversed(tables), "id"])
    assert case_links.path_depth({"example": {"from": "field", "path": path}}, model) == case_links.MAX_LINK_DEPTH

    rows = {f"public.{table}": [{"id": 1, "parent": 1}] for table in tables}
    projected = case_links.attach(rows, model, depth=100)[tables[-1]][0]
    for table in reversed(tables[1:-1]):
        projected = projected[table]
    assert projected == rows[f"public.{tables[1]}"][0]


def test_membership_reads_party_details_and_forward_references_without_crossing_cases():
    model = {"entities": [
        {**entity("public.person"), "fields": [{"name": "external_id"}]},
        {**entity("public.account", foreign_keys=[
            (["owner"], "public.person", ["id"]), (["product"], "public.product", ["id"]),
        ]), "fields": [{"name": "external_id"}]},
        entity("public.change_log", foreign_keys=[(["account"], "public.account", ["id"])]),
        entity("public.party_detail", key="party_id", foreign_keys=[(["party_id"], "public.person", ["id"])]),
        entity("public.product", foreign_keys=[(["kind"], "public.code", ["id"])]),
        entity("public.code"),
        entity("public.product_detail", foreign_keys=[(["product"], "public.product", ["id"])]),
    ]}
    model["graph_bindings"] = [
        {"schema": "public", "table": table, "data_entity_id": entity_id, "role": role}
        for table, entity_id, role in [
            ("person", "p", "primary"), ("party_detail", "p", "detail"),
            ("account", "a", "primary"), ("change_log", "a", "history"),
            ("product", "a", "reference"), ("product_detail", "a", "reference"), ("code", "p", "reference"),
        ]
    ]
    data = {
        "public.person": [{"id": 1, "external_id": "p1"}, {"id": 2, "external_id": "p2"}],
        "public.account": [
            {"id": 3, "owner": 1, "product": 5, "external_id": "a3"},
            {"id": 4, "owner": 2, "product": 5, "external_id": "a4"},
            {"id": 7, "owner": 1, "product": 5, "external_id": "a7"},
        ],
        "public.change_log": [{"id": 8, "account": 3}, {"id": 9, "account": 4}, {"id": 10, "account": 3}],
        "public.party_detail": [{"party_id": 1, "value": "owned"}, {"party_id": 2, "value": "other case"}],
        "public.product": [{"id": 5, "kind": 6}],
        "public.code": [{"id": 6}],
        "public.product_detail": [{"id": 11, "product": 5}],
    }

    def read(table, columns, key):
        return [row for row in data.get(table, []) if tuple(row.get(column) for column in columns) == key]

    membership = Membership(model)
    seeds, parties = membership.anchors({"subject_party_id": "p1", "application_id": "a3"}, [], read)
    rows = membership.select(seeds, parties, read)
    assert [row["id"] for row in rows["public.account"]] == [3]
    assert [row["id"] for row in rows["public.change_log"]] == [8, 10]
    assert "public.product_detail" not in rows
    projected, used = case_links.project(rows, model)
    assert used
    assert projected["person"][0]["party_detail"]["value"] == "owned"
    assert projected["account"][0]["public__product"]["code"]["id"] == 6
    assert "account" not in projected["product"][0]
    assert projected["change_log"][0]["public__account"]["id"] == 3


def test_forward_lookups_attach_only_their_own_details():
    model = {
        "entities": [
            entity("public.customer", foreign_keys=[(["office_id"], "public.office", ["id"])]),
            entity("public.account", foreign_keys=[
                (["customer_id"], "public.customer", ["id"]),
                (["product_id"], "public.product", ["id"]),
            ]),
            entity("public.product"),
            entity("public.product_detail", foreign_keys=[
                (["product_id"], "public.product", ["id"]),
                (["other_office_id"], "public.office", ["id"]),
            ]),
            entity("public.office"),
            entity("public.office_location", key="office_id", foreign_keys=[
                (["office_id"], "public.office", ["id"]),
            ]),
            entity("public.customer_detail", foreign_keys=[
                (["customer_id"], "public.customer", ["id"]),
                (["product_id"], "public.product", ["id"]),
            ]),
        ],
        "graph_bindings": [
            {"schema": "public", "table": table, "data_entity_id": owner, "role": role}
            for table, owner, role in [
                ("customer", "customer", "primary"),
                ("account", "account", "primary"),
                ("product", "product", "reference"),
                ("product_detail", "product", "detail"),
                ("office", "office", "reference"),
                ("office_location", "office", "detail"),
                ("customer_detail", "customer", "detail"),
            ]
        ],
    }
    customer = {"id": 1, "office_id": 6}
    account = {"id": 3, "customer_id": 1, "product_id": 5}
    data = {
        "public.customer": [customer, {"id": 2, "office_id": 6}],
        "public.account": [account, {"id": 4, "customer_id": 2, "product_id": 5}],
        "public.product": [{"id": 5}, {"id": 9}],
        "public.product_detail": [
            {"id": 10, "product_id": 5, "other_office_id": 7, "line": "savings"},
            {"id": 11, "product_id": 5, "line": "deposit"},
            {"id": 12, "product_id": 9, "line": "other product"},
        ],
        "public.office": [{"id": 6}, {"id": 7}],
        "public.office_location": [{"office_id": 6, "latitude": 37.78}, {"office_id": 7, "latitude": 39.02}],
        "public.customer_detail": [{"id": 13, "customer_id": 2, "product_id": 5}],
    }
    reads = []

    def read(table, columns, key):
        reads.append((table, columns, key))
        return [row for row in data[table] if tuple(row.get(column) for column in columns) == key]

    anchors = {"public.customer": [customer], "public.account": [account]}
    rows = Membership(model).select(anchors, {"public.customer": [customer]}, read)
    assert rows["public.customer"] == [customer]
    assert rows["public.account"] == [account]
    assert rows["public.office"] == [{"id": 6}]
    assert ("public.account", ("product_id",), (5,)) not in reads
    assert ("public.customer", ("office_id",), (6,)) not in reads
    assert ("public.customer_detail", ("product_id",), (5,)) not in reads

    projected = case_links.attach(rows, model, depth=3)
    product = projected["account"][0]["product"]
    assert [detail["line"] for detail in product["product_detail"]] == ["savings", "deposit"]
    assert "office" not in product["product_detail"][0]
    assert "account" not in product
    assert "customer_detail" not in product
    office = projected["customer"][0]["office"]
    assert office["office_location"]["latitude"] == 37.78
    assert "customer" not in office


def test_saved_snapshot_dataset_uses_grading_reader_and_verified_inventory(monkeypatch, tmp_path):
    codes = "public.m_code_value"
    person_table = "public.person"
    first_choice = "person_choice_cd_choice"
    second_choice = "person_stage_cd_stage"
    model = {
        "model_id": "fixture", "version": 2,
        "entities": [
            {
                **entity(person_table, foreign_keys=[(["kind_id"], codes, ["id"])]),
                "fields": [{"name": "external_id"}],
            },
            entity(codes),
        ],
        "graph_bindings": [
            {"schema": "public", "table": "person", "data_entity_id": "person", "role": "primary"},
            {"schema": "public", "table": "m_code_value", "data_entity_id": "person", "role": "reference"},
        ],
    }
    released = grading_link_models.verified("fixture@2", jcs_sha256(model), model)
    bank = {"model_ref": "fixture@1", "revision": 4, "snapshot_artifact_ref": "fixture-snap",
            "snapshot_manifest_sha256": "b" * 64}
    document = {"bank": bank, "cases": [{"case_id": "first", "case_kind": "review"}]}
    case = {"case_id": "first", "subject_party_id": "p1"}
    other = {"case_id": "other", "subject_party_id": "p2"}
    (tmp_path / "environment").mkdir()
    inventory = "environment/env.case.jsonl"
    (tmp_path / inventory).write_text("\n".join(map(json.dumps, [case, other])) + "\n")
    checked = []
    guard = SimpleNamespace(require_response=checked.append)

    @contextmanager
    def restore(pin, given_guard, *, database_only=False):
        assert pin == bank and given_guard is guard and database_only
        yield {
            "directory": tmp_path, "manifest": {"files": [{"path": inventory}]},
            "database": "fixture-container", "tenant": "fixture-tenant",
        }

    person = {
        "id": 1, "external_id": "p1", "extra_bank_field": "unscoped answer input",
        "kind_id": 11, first_choice: 12, second_choice: 13, "missing_cd_kind": 99,
        "unrelated_cd_key": 11, "plain_cd_text": "literal",
    }
    code = {"id": 11, "code_value": "resident"}

    def query(self, query):
        if "information_schema.columns" in query:
            return [
                ("public", "person", name, "integer" if isinstance(value, int) else "text")
                for name, value in person.items()
            ] + [("public", "m_code_value", "id", "integer"), ("public", "m_code_value", "code_value", "text")]
        if "pg_index" in query:
            return []
        if "pg_constraint" in query:
            return [
                (person_table, ["kind_id"], codes, ["id"]),
                (person_table, ["unrelated_cd_key"], "public.other", ["id"]),
            ]
        if "ANY" in query:
            assert "{11,12,13,99}" in query
            return [(11, "resident"), (12, "paper"), (13, "opening")]
        if '"person"' in query and """'p1'""" in query:
            return [person]
        if '"m_code_value"' in query and """'11'""" in query:
            return [code]
        pytest.fail(f"Unexpected fixture query: {query}")

    monkeypatch.setattr(grading_link_models, "for_bank", lambda *_: released)
    monkeypatch.setattr(whole_case.dataset_proof, "snapshot_guard", lambda *_: guard)
    monkeypatch.setattr(whole_case.tenant_runtime, "restore", restore)
    monkeypatch.setattr(whole_case.TenantRows, "_query", query)
    connection = SimpleNamespace(execute=lambda *_: SimpleNamespace(
        fetchone=lambda: {"document": document, "sha256": jcs_sha256(document)},
    ))
    batch = service._dataset_cases(SimpleNamespace(c=connection, ws="workspace"), "project", "dataset")
    assert batch.link_model.pin == released.pin
    assert batch[0]["records"] == {"env.case": [case], person_table: [person], codes: [code]}
    assert checked == [batch[0]["records"], ["resident", "paper", "opening"]]

    served, _ = case_links.project(batch[0]["records"], model, row_values=batch.row_values)
    for table in (person_table, "person", "public__person"):
        row = served[table][0]
        assert row["kind_id"] == "resident"
        assert row[first_choice] == "paper"
        assert row[second_choice] == "opening"
        assert row["missing_cd_kind"] is None
        assert row["unrelated_cd_key"] == 11
        assert row["plain_cd_text"] == "literal"
        assert "kind_id_raw" not in row
    assert served["person"][0]["m_code_value"] == code
    assert person["kind_id"] == 11


@pytest.mark.parametrize(("table", "column", "text", "expected"), [
    ("dt_kyc_profile", "expected_countries", '["US", "CA"]', ["US", "CA"]),
    ("dt_party_detail", "citizenships", '["US"]', ["US"]),
    ("dt_party_detail", "tax_residencies", '["CA", "US"]', ["CA", "US"]),
    ("dt_entity_detail", "states_served", '[]', []),
    ("dt_transaction_detail", "denominations_given", '[20, 50]', [20, 50]),
])
def test_declared_bank_text_list_is_served_on_direct_and_nested_rows(monkeypatch, table, column, text, expected):
    detail = f"public.{table}"
    model = {"entities": [
        entity("public.parent"),
        entity(detail, key="parent_id", foreign_keys=[(["parent_id"], "public.parent", ["id"])]),
    ]}
    parent = {"id": 1}
    row = {"parent_id": 1, column: text, "ordinary_text": '["keep as text"]'}
    records = {"public.parent": [parent], detail: [row]}

    def query(self, query):
        if "information_schema.columns" in query:
            return [("public", table, name, "text") for name in (column, "ordinary_text")]
        assert "pg_index" in query
        return []

    monkeypatch.setattr(whole_case.TenantRows, "_query", query)
    source = whole_case.TenantRows({"database": "fixture", "tenant": "fixture"})
    guard = SimpleNamespace(require_response=lambda values: None)
    values = source.row_values(model, [{"records": records}], guard)
    served, used = case_links.project(records, model, row_values=values)
    assert used
    assert served[detail][0][column] == expected
    assert served["parent"][0][table][column] == expected
    assert served["parent"][0][table]["ordinary_text"] == row["ordinary_text"]
    assert row[column] == text


def test_model_list_marker_and_sql_array_decode_only_declared_codes(monkeypatch, caplog):
    table = "public.detail"
    column = "choices_cd_choice"
    model = {"entities": [{
        **entity(table),
        "fields": [{"name": column, "type": "json", "list_of": "choice"}],
    }]}
    invalid = ["private,malformed", '{"choice": 12}', "12", 12, "[NaN]"]
    rows = [
        {column: '[12, "existing label", 99, true]', "amounts": [12], "plain_json": {"x": 12}},
        *({column: value} for value in invalid),
        {column: None},
    ]

    def query(self, query):
        if "information_schema.columns" in query:
            return [
                ("public", "detail", column, "text"),
                ("public", "detail", "amounts", "ARRAY"),
                ("public", "detail", "plain_json", "jsonb"),
                ("public", "m_code_value", "id", "integer"),
                ("public", "m_code_value", "code_value", "text"),
            ]
        if "pg_index" in query or "pg_constraint" in query:
            return []
        assert "{12,99}" in query
        return [(12, "paper")]

    monkeypatch.setattr(whole_case.TenantRows, "_query", query)
    source = whole_case.TenantRows({"database": "fixture", "tenant": "fixture"})
    records = {table: rows}
    checked = []
    guard = SimpleNamespace(require_response=lambda value: checked.append(json.loads(json.dumps(value))))
    values = source.row_values(model, [{"records": records}], guard)
    served, _ = case_links.project(records, model, row_values=values)
    assert served[table][0] == {
        column: ["paper", "existing label", None, True], "amounts": [12], "plain_json": {"x": 12},
    }
    assert [row[column] for row in served[table][1:]] == [*invalid, None]
    assert checked == [[{column: [12, "existing label", 99, True]}], ["paper"]]
    assert f"invalid list values for {table}.{column} (5 rows)" in caplog.text
    assert f"unknown list code IDs for {table}.{column} (1 items)" in caplog.text
    assert "private,malformed" not in caplog.text
