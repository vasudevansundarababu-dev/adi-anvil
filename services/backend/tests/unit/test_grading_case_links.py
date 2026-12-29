import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import answers, case_links, fact_expr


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


def test_linked_answers_wait_for_a_model_pin_in_the_answer_contract():
    batch = answers.CaseBatch([], link_model=MODEL)
    with pytest.raises(GymError, match="no pin for the grading link model"):
        answers.save(None, "project", "receipt", batch)
