"""Field-scope regression tests for the isolated bank reader."""

import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SERVICE = Path(__file__).resolve().parents[3] / "bank-environment"


def test_fact_read_projects_authorized_fields_from_joined_sources(monkeypatch):
    reads = runpy.run_path(str(SERVICE / "reads.py"))
    allowed = "public.m_address.country_id"

    class Reader:
        def __init__(self, bank):
            self.subject = "case-party"

        def parties(self):
            return {self.subject}

        def addresses(self, mapping, arguments):
            assert arguments == {"party_id": self.subject}
            return [
                {
                    "public.m_address": {"country_id": "US", "address_line_1": "omitted"},
                    "public.m_client_address": {"client_id": self.subject},
                }
            ]

    monkeypatch.setitem(
        sys.modules,
        "reads",
        SimpleNamespace(
            READERS={"addresses.list": "addresses"},
            BankReads=Reader,
            Refused=reads["Refused"],
        ),
    )
    monkeypatch.setitem(sys.modules, "sqlquery", SimpleNamespace())
    query = runpy.run_path(str(SERVICE / "query_views.py"))
    monkeypatch.setitem(
        query["schema_for"].__globals__,
        "bank_entities",
        lambda _model: [
            {
                "name": "address",
                "schema": "public",
                "table": "m_address",
                "primary_key": "id",
                "fields": [{"name": "country_id"}, {"name": "address_line_1"}],
            }
        ],
    )

    def require_reads(*, paths=(), tables=()):
        if set(paths) - {allowed} or set(tables) - {"public.m_address"}:
            raise reads["Refused"]("outside_task_scope")

    bank = SimpleNamespace(
        case_id="episode",
        scope={},
        read_scope={allowed},
        entities={},
        api=object(),
        catalog={
            "addresses.list": (
                {"parameters": [{"name": "party_id", "required": True}]},
                ("GET", None, {"tables": "public.m_address ; public.m_client_address"}),
            )
        },
        require_reads=require_reads,
        allowed_columns=lambda table: {"country_id"} if table == "public.m_address" else set(),
    )
    assert query["fact_records"](bank, [allowed]) == {"public.m_address": [{"country_id": "US"}]}
    with pytest.raises(reads["Refused"], match="outside_task_scope"):
        query["fact_records"](bank, [allowed, "public.m_client_address.client_id"])


def test_bank_timestamps_accept_fineract_datetime_arrays():
    reads = runpy.run_path(str(SERVICE / "reads.py"))
    assert reads["normalized"]({"received_at": [2026, 12, 5, 12, 30, 4, 123000000]}) == {
        "received_at": "2026-12-05T12:30:04.123000"
    }


@pytest.mark.parametrize(("stored", "expected"), [("true", True), ("false", False)])
def test_relationship_reader_serves_custodian_answer_as_boolean(monkeypatch, stored, expected):
    reads = runpy.run_path(str(SERVICE / "reads.py"))
    bank = SimpleNamespace(api=None, scope={"subject_party_id": "minor"}, case_id="app")
    reader = reads["BankReads"](bank)
    clients = {"minor": 1, "custodian": 2}
    monkeypatch.setattr(reader, "parties", lambda: set(clients))
    monkeypatch.setattr(reader, "client", lambda party: {"id": clients[party]})
    monkeypatch.setattr(
        reader,
        "data_table",
        lambda *_: [
            {"related_client_id": 2, "custodian_is_parent_or_guardian": stored},
            {"related_client_id": 3, "custodian_is_parent_or_guardian": "false"},
        ],
    )
    (frame,) = reader.relationships({}, {"from_party_id": "minor"})
    assert frame["public.dt_relationship"]["custodian_is_parent_or_guardian"] is expected
