"""The isolated bank's simulated business bureau check: route, case scope, legal form, clock and retry rules.

In process, with a fixture in place of Fineract's transport. No container, bank, network or vendor is used.
"""

import importlib
import io
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

SERVICE = Path(__file__).resolve().parents[3] / "bank-environment"
HASHING = Path(__file__).resolve().parents[2] / "src/anvil/rlgym"
MODULES = ("server", "reads", "routing", "query_views", "fineract", "content_hash")
FIELDS = ("name_on_file", "address_on_file", "bureau_address", "outcome", "check_date")
ENTITY, OWNER, OUTSIDER = "entity-1", "person-1", "entity-2"
TOOL = {
    "tool_id": "business.check",
    "result_schema": {"type": "object", "properties": {
        "items": {"type": "array", "items": {"type": "object", "properties": {
            field: {"type": "string", "x-source": f"public.dt_kyc_check.{field}"} for field in FIELDS
        }}},
        "next_page": {"type": "integer", "nullable": True},
    }},
}


@pytest.fixture
def bank_service(monkeypatch):
    monkeypatch.syspath_prepend(str(HASHING))
    monkeypatch.syspath_prepend(str(SERVICE))
    saved = {name: sys.modules.pop(name) for name in MODULES if name in sys.modules}
    monkeypatch.setitem(sys.modules, "sqlquery", sys.modules.get("sqlquery") or SimpleNamespace())
    try:
        yield importlib.import_module("server")
    finally:
        for name in MODULES:
            sys.modules.pop(name, None)
        sys.modules.update(saved)


class Fineract:
    """Fineract's client and data-table reads for one case, with a failure to raise on demand."""

    clients = {ENTITY: {"id": 11, "legalForm": {"id": 2}}, OWNER: {"id": 12, "legalForm": {"id": 1}},
               OUTSIDER: {"id": 13, "legalForm": {"id": 2}}}
    rows = {11: [
        {"source": "business bureau", "name_on_file": "Harbor Lane Holdings LLC", "address_on_file": "4 Quay St",
         "bureau_address": "19 Mill Rd", "outcome": "address_mismatch", "check_date": "2026-12-20"},
        {"source": "business bureau", "name_on_file": "Harbor Lane Holdings LLC", "outcome": "match",
         "check_date": "2027-03-01"},  # after the case clock: not yet visible
        {"source": "documentary", "name_on_file": "Harbor Lane Holdings LLC", "outcome": "verified",
         "check_date": "2026-12-01"},
    ], 12: [], 13: [{"source": "business bureau", "outcome": "match", "check_date": "2026-12-01"}]}

    def __init__(self):
        self.failure = None

    def external(self, kind, external_id):
        assert kind == "clients"
        if self.failure:
            raise self.failure
        return self.clients[external_id]

    def data_table(self, name, parent):
        assert name == "dt_kyc_check"
        return list(self.rows[parent])

    def code_values(self, _):
        return {}


def bank_for(server, api):
    bank = SimpleNamespace(
        api=api, case_id="case-1", scope={"subject_party_id": ENTITY}, checks={}, zone=UTC,
        clock=datetime(2027, 1, 1, tzinfo=UTC), config=None,
    )
    bank.collection = lambda name: [{"record_type": "m_client", "record_ref": OWNER}] if name == "case_record" else []
    bank.visible = lambda row: server.Bank.visible(bank, row)
    bank.event_time = lambda row: server.Bank.event_time(bank, row)
    bank.restricted = server.Bank.restricted
    return bank


def check(server, bank, party):
    reads = server.BankReads(bank)
    pending = reads.business_check(TOOL, {"party_id": party})
    assert pending["status"] == "pending"
    return reads.respond("responder GET /operations/{id}", {"id": pending["operation_id"]})["result"]


def test_the_case_entity_gets_only_its_visible_bureau_rows(bank_service):
    result = check(bank_service, bank_for(bank_service, Fineract()), ENTITY)
    assert result["items"] == [{
        "name_on_file": "Harbor Lane Holdings LLC", "address_on_file": "4 Quay St", "bureau_address": "19 Mill Rd",
        "outcome": "address_mismatch", "check_date": "2026-12-20",
    }]
    assert result["next_page"] is None


def test_the_clock_decides_which_rows_are_visible(bank_service):
    bank = bank_for(bank_service, Fineract())
    bank.clock = datetime(2027, 3, 2, tzinfo=UTC)
    assert [row["outcome"] for row in check(bank_service, bank, ENTITY)["items"]] == ["match", "address_mismatch"]
    bank.clock = datetime(2026, 12, 19, tzinfo=UTC)
    assert check(bank_service, bank, ENTITY)["items"] == []


def test_a_party_outside_the_case_is_refused(bank_service):
    with pytest.raises(bank_service.Refused, match="outside_task_scope"):
        bank_service.BankReads(bank_for(bank_service, Fineract())).business_check(TOOL, {"party_id": OUTSIDER})


def test_a_natural_person_is_refused(bank_service):
    with pytest.raises(bank_service.Refused, match="legal_entity_required"):
        bank_service.BankReads(bank_for(bank_service, Fineract())).business_check(TOOL, {"party_id": OWNER})


def test_no_isolated_bank_is_refused(bank_service):
    with pytest.raises(bank_service.Refused, match="isolated_bank_required"):
        bank_service.BankReads(bank_for(bank_service, None)).business_check(TOOL, {"party_id": ENTITY})


def http(code):
    return HTTPError("http://fixture.invalid", code, "fixture", {}, io.BytesIO(b""))


@pytest.mark.parametrize(("failure", "status"), [
    (http(429), 429), (http(500), 503), (http(502), 503), (http(503), 503),
    (URLError("fixture unavailable"), 503), (TimeoutError(), 503),
])
def test_throttled_or_unavailable_reads_ask_for_a_retry(bank_service, failure, status):
    api = Fineract()
    api.failure = failure
    with pytest.raises(bank_service.BusinessCheckRetry) as retry:
        bank_service.BankReads(bank_for(bank_service, api)).business_check(TOOL, {"party_id": ENTITY})
    assert retry.value.status == status
    assert retry.value.code == ("business_check_busy" if status == 429 else "business_check_unavailable")


@pytest.mark.parametrize("code", [400, 403, 404])
def test_a_request_the_bank_refuses_is_a_refusal_not_a_retry(bank_service, code):
    api = Fineract()
    api.failure = http(code)
    with pytest.raises(bank_service.Refused, match="business_check_refused"):
        bank_service.BankReads(bank_for(bank_service, api)).business_check(TOOL, {"party_id": ENTITY})


def stepping(server, outcome):
    """A bank whose one selected operation is the business check, dispatching to `outcome`."""
    bank = SimpleNamespace(spec={}, generation=1, sequence=0, refuse=set(), episode="ep", config={})
    bank.selected = {"op-business": ({"effect": "write"}, TOOL, ("POST", None, server.BUSINESS_CHECK))}

    def dispatch(*_):
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    bank.dispatch = dispatch
    bank.step = lambda request: server.Bank.step(bank, request)
    return bank


def post(server, bank, body):
    handler = object.__new__(server.Handler)
    handler.server = SimpleNamespace(bank=bank)
    handler.path = server.BUSINESS_CHECK_PATH
    payload = json.dumps(body).encode()
    handler.headers = {"Content-Length": str(len(payload))}
    handler.rfile = io.BytesIO(payload)
    replies = []
    handler.respond = lambda status, data: replies.append((status, data))
    handler.do_POST()
    [reply] = replies
    return reply


def test_the_route_accepts_with_202_and_an_operation_id(bank_service):
    bank = stepping(bank_service, {"operation_id": "op-1", "status": "pending"})
    assert post(bank_service, bank, {"party_id": ENTITY}) == (202, {"operation_id": "op-1", "status": "pending"})


@pytest.mark.parametrize(("status", "code"), [(429, "business_check_busy"), (503, "business_check_unavailable")])
def test_the_route_and_the_tool_say_429_or_503(bank_service, status, code):
    bank = stepping(bank_service, bank_service.BusinessCheckRetry(status))
    assert post(bank_service, bank, {"party_id": ENTITY}) == (status, {"code": code})
    observation = bank.step({"reset_generation": 1,
                             "action": {"operation_id": "op-business", "arguments": {"party_id": ENTITY}}})
    assert observation["observation"]["state"] == "refused"
    assert observation["observation"]["output"] == {"status": "denied", "reason": code, "http_status": status}


@pytest.mark.parametrize("reason", ["outside_task_scope", "legal_entity_required", "business_check_refused"])
def test_the_route_says_409_for_a_refusal(bank_service, reason):
    bank = stepping(bank_service, bank_service.Refused(reason))
    assert post(bank_service, bank, {"party_id": ENTITY}) == (409, {"code": reason})


def test_the_route_is_absent_when_the_environment_does_not_offer_the_check(bank_service):
    bank = stepping(bank_service, {"operation_id": "op-1", "status": "pending"})
    bank.selected = {}
    assert post(bank_service, bank, {"party_id": ENTITY}) == (404, {"code": "not_found"})
    bank.spec = None
    assert post(bank_service, bank, {"party_id": ENTITY}) == (404, {"code": "not_found"})
