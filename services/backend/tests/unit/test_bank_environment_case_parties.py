"""A reader with no ids known finds every party on the case, and their records, through the bank service.

Fixtures only: an in-memory Fineract stands in for the restored tenant, with invented parties for each
application kind (one applicant, two adult owners, a teen and an adult, a minor and a custodian). The
catalog is the published application-review reads (see the fixture's own note), and the read scope is a
template's step reads, which list facts and not the keys that lead to them.
"""

import importlib
import json
import shutil
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
SERVICE = BACKEND.parent / "bank-environment"
CATALOG = BACKEND / "tests/fixtures/bank_environment/application-review-reads.v5.json"
MODULES = ("server", "reads", "routing", "fineract", "query_views", "content_hash", "sqlquery")

# A template's step reads for an application review: facts only, no party or relationship keys beyond
# the relationship's own two ends.
READ_SCOPE = sorted({
    "public.dt_application_form.registration_type", "public.dt_application_form.governing_state",
    "public.dt_application_form.dt_application_form_channel_cd_channel", "public.m_savings_account.product_id",
    "public.m_savings_account.external_id", "public.m_client.display_name", "public.m_client.date_of_birth",
    "public.m_client_identifier.document_key", "public.m_client_identifier.document_type_id",
    "public.m_client_identifier.issuance_date", "public.m_client_identifier.expiry_date",
    "public.m_address.country_id", "public.dt_party_detail.citizenships",
    "public.dt_identity_document.issuing_country", "public.dt_kyc_check.kind", "public.dt_kyc_check.method",
    "public.dt_kyc_check.check_date",
    "public.dt_relationship.dt_relationship_relationship_type_cd_relationship_type",
    "public.dt_relationship.client_id", "public.dt_relationship.related_client_id",
    "public.dt_relationship.valid_from",
})

RELATIONSHIP_TYPES = {1: "spouse", 2: "parent", 3: "child", 4: "custodian"}

# kind -> (registration, [(external id, date of birth)], [(from, to, type code)]); the first party is the subject.
KINDS = {
    "individual": ("individual", [("P-IND-1", "1980-02-03")], []),
    "adult-joint": ("adult_joint", [("P-AJ-1", "1975-04-05"), ("P-AJ-2", "1977-06-07")],
                    [("P-AJ-1", "P-AJ-2", 1), ("P-AJ-2", "P-AJ-1", 1)]),
    # The link is kept on the other owner's client, pointing at the subject.
    "teen-joint": ("teen_joint", [("P-TJ-1", "1971-08-09"), ("P-TJ-2", "2010-10-11")],
                   [("P-TJ-2", "P-TJ-1", 2)]),
    "custodial": ("custodial", [("P-CU-1", "2019-12-13"), ("P-CU-2", "1988-01-02")],
                  [("P-CU-1", "P-CU-2", 4)]),
}


class Tenant:
    """The Fineract calls the bank service makes, over invented records."""

    def __init__(self, kind):
        registration, parties, links = KINDS[kind]
        self.application = f"APP-{kind.upper()}"
        self.clients = {ref: {"id": 100 + index, "externalId": ref, "displayName": f"Person {index + 1}",
                              "dateOfBirth": [int(part) for part in born.split("-")],
                              "activationDate": [2026, 1, 5], "legalForm": {"id": 1, "code": "person"}}
                        for index, (ref, born) in enumerate(parties)}
        self.by_id = {row["id"]: row for row in self.clients.values()}
        subject = self.clients[parties[0][0]]
        self.account = {"id": 900, "externalId": self.application, "clientId": subject["id"],
                        "savingsProductId": 3, "status": {"submittedAndPendingApproval": True},
                        "timeline": {"submittedOnDate": [2026, 12, 1]}}
        self.tables = {("dt_application_form", 900): [{
            "registration_type": registration, "governing_state": "CA",
            "dt_application_form_channel_cd_channel": 1}]}
        for row in self.by_id.values():
            self.tables[("dt_kyc_check", row["id"])] = [{
                "id": row["id"] * 10, "client_id": row["id"], "savings_account_id": 900, "kind": "identity",
                "method": "database", "check_date": [2026, 12, 2]}]
            self.tables[("dt_identity_document", row["id"])] = [{
                "document_id": row["id"] * 7, "identifier_id": row["id"] * 3, "issuing_country": "US"}]
            self.tables.setdefault(("dt_relationship", row["id"]), [])
        for number, (owner, other, code) in enumerate(links, 1):
            self.tables[("dt_relationship", self.clients[owner]["id"])].append({
                "id": str(number), "client_id": self.clients[owner]["id"],
                "related_client_id": self.clients[other]["id"],
                "dt_relationship_relationship_type_cd_relationship_type": code, "valid_from": [2026, 1, 5]})

    def external(self, collection, identity):
        if collection == "clients" and identity in self.clients:
            return self.clients[identity]
        if collection == "savingsaccounts" and identity == self.application:
            return self.account
        raise AssertionError(f"unexpected lookup {collection}/{identity}")

    def get(self, path, **_query):
        parts = path.strip("/").split("/")
        client = int(parts[1])
        if parts[2] == "accounts":
            owned = [{"externalId": self.application}] if client == self.account["clientId"] else []
            return {"savingsAccounts": owned}
        if parts[2] == "identifiers":
            return [{"id": client * 3, "documentKey": f"999-00-{client}", "documentType": {"id": 1, "name": "SSN"},
                     "issuanceDate": [2020, 1, 1], "expiryDate": [2030, 1, 1]}]
        if parts[2] == "addresses":
            return [{"id": client * 5, "addressLine1": "1 Main St", "countryName": "US"}]
        if parts[2] == "documents":
            return {"type": "physical", "fileName": "id.pdf"}
        raise AssertionError(f"unexpected path {path}")

    def data_table(self, name, parent_id):
        return [dict(row) for row in self.tables.get((name, parent_id), [])]

    def code_values(self, code):
        if code.endswith("relationship_type"):
            return RELATIONSHIP_TYPES
        return {1: "online"}


@pytest.fixture
def service(tmp_path, monkeypatch):
    for name in ("server.py", "reads.py", "routing.py", "fineract.py", "query_views.py"):
        shutil.copyfile(SERVICE / name, tmp_path / name)
    shutil.copyfile(BACKEND / "src/anvil/rlgym/content_hash.py", tmp_path / "content_hash.py")
    (tmp_path / "sqlquery.py").touch()
    catalogs = tmp_path / "catalogs"
    catalogs.mkdir()
    shutil.copyfile(CATALOG, catalogs / "curated.v5.json")
    (catalogs / "environment-schema.json").write_text('{"entities": []}')
    (catalogs / "tool-api-mapping.csv").write_text("tool,backend\n")
    saved = {name: sys.modules.pop(name) for name in MODULES if name in sys.modules}
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        yield importlib.import_module("server")
    finally:
        for name in MODULES:
            sys.modules.pop(name, None)
        sys.modules.update(saved)


def episode(server, kind, read_scope=READ_SCOPE, collections=None):
    tenant = Tenant(kind)
    parties = list(tenant.clients)
    bank = server.Bank({"catalog_id": "synthetic-bank@1", "catalog_version": 5, "fineract_url": "http://tenant",
                        "tenant": "t", "username": "u", "password": "p"})
    bank.api = tenant
    case = {"case_id": tenant.application, "application_id": tenant.application, "subject_party_id": parties[0],
            "case_type": kind, "clock_now": "2026-12-21T00:00:00", "opened_on": "2026-12-03"}
    rows = [("case", case), *(("case_record", {"case_id": tenant.application, "record_ref": ref,
                                               "record_type": "m_client"}) for ref in parties),
            *(("evidence_item", {"case_id": tenant.application, "evidence_id": f"E{row['id']}",
                                 "access_scope": "permitted", "links": {"document_id": str(row["id"] * 7)}})
              for row in tenant.by_id.values())]
    bank.rows.executemany("INSERT INTO records VALUES (?, ?)", [(name, json.dumps(row)) for name, row in rows])
    bank.rows.commit()
    bank.rows.execute("SAVEPOINT episode")
    operations = []
    for tool in bank.catalog_document["tools"]:
        params = tool["parameters"]
        operations.append({"tool_id": tool["tool_id"], "operation_id": tool["tool_id"], "effect": "read",
                           "input_schema": {"type": "object", "additionalProperties": False,
                                            "properties": {p["name"]: p["schema"] for p in params},
                                            "required": [p["name"] for p in params if p.get("required")]}})
    spec = {"deployment": {"engine_id": server.ENGINE_ID}, "operations": operations,
            **({"schema": {"collections": collections}} if collections is not None else {})}
    body = {"subject": {"collection": "case", "id_field": "case_id", "id": tenant.application}, "collections": {}}
    digest = server.content_sha256
    reset = bank.reset({"environment_spec": {"body": spec, "sha256": digest(spec)},
                        "case": {"id": tenant.application, "body": body, "sha256": digest(body)},
                        "read_scope": read_scope})
    generation = reset["observation"]["reset_generation"]

    def call(operation, arguments):
        observed = bank.step({"reset_generation": generation,
                              "action": {"operation_id": operation, "arguments": arguments}})["observation"]
        return observed["state"], observed["output"]

    return bank, tenant, call


def items(output):
    return output.get("items", output.get("records", []))


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_reader_starting_from_the_application_reaches_every_party(service, kind):
    _, tenant, call = episode(service, kind)
    transcript = []

    def act(operation, arguments):
        state, output = call(operation, arguments)
        transcript.append((operation, arguments, state))
        assert state == "completed", (operation, arguments, output)
        return output

    application = act("application.read", {"application_id": tenant.application})
    assert application["registration_type"] == KINDS[kind][0]
    roles = {}
    for row in items(act("relationships.list", {})):
        roles.setdefault(row["from_party_id"], set()).add(f"{row['relationship_type']} of {row['to_party_id']}")
        roles.setdefault(row["to_party_id"], set())
    for row in items(act("verification.read", {"application_id": tenant.application})):
        roles.setdefault(row["applicant_id"], set()).add("applicant")
    assert set(roles) == set(tenant.clients)
    assert {link for links in roles.values() for link in links} >= {"applicant"}
    expected_links = {(a, RELATIONSHIP_TYPES[code], b) for a, b, code in KINDS[kind][2]}
    assert {(a, link.split(" of ")[0], link.split(" of ")[1]) for a, links in roles.items()
            for link in links if " of " in link} == expected_links

    for party in sorted(roles):
        record = act("party.read", {"party_id": party})
        assert record["party_id"] == party and record["full_name"]
        for operation in ("addresses.list", "verifications.list", "documents.list"):
            rows = items(act(operation, {"party_id": party}))
            assert rows and {row.get("party_id") for row in rows} == {party}, operation
        checks = items(act("verification.read", {"application_id": tenant.application, "applicant_id": party}))
        assert {row["applicant_id"] for row in checks} == {party}
    assert all(state == "completed" for *_, state in transcript)


def test_relationships_from_a_named_party_list_only_that_partys_rows(service):
    _, _, call = episode(service, "teen-joint")
    state, output = call("relationships.list", {"from_party_id": "P-TJ-1"})
    assert state == "completed" and items(output) == []
    state, output = call("relationships.list", {"from_party_id": "P-TJ-2"})
    assert [(row["from_party_id"], row["to_party_id"]) for row in items(output)] == [("P-TJ-2", "P-TJ-1")]
    # With only a to party, the rows pointing at it come from every case party (before: from the subject only).
    state, output = call("relationships.list", {"to_party_id": "P-TJ-1"})
    assert [(row["from_party_id"], row["to_party_id"]) for row in items(output)] == [("P-TJ-2", "P-TJ-1")]


def test_party_outside_the_case_is_still_refused(service):
    _, tenant, call = episode(service, "custodial")
    tenant.clients["P-OUTSIDE"] = {"id": 555, "externalId": "P-OUTSIDE"}
    assert call("party.read", {"party_id": "P-OUTSIDE"})[0] == "refused"
    assert call("party.read", {"party_id": tenant.application})[0] == "refused"
    assert call("relationships.list", {"to_party_id": "P-OUTSIDE"})[0] == "refused"


def test_reference_fields_never_open_a_read_the_scope_leaves_out(service):
    scope = [path for path in READ_SCOPE if not path.startswith("public.dt_kyc_check.")]
    _, tenant, call = episode(service, "individual", scope)
    state, output = call("verification.read", {"application_id": tenant.application})
    assert (state, output["reason"]) == ("refused", "outside_task_scope")


def test_reference_values_that_name_no_case_record_are_dropped(service):
    bank, tenant, _ = episode(service, "adult-joint")
    result = {"collection": "x", "records": [
        {"applicant_id": "P-AJ-2", "application_id": tenant.application, "method": "database"},
        {"applicant_id": "P-ELSEWHERE", "application_id": 900, "method": "database"},
    ]}
    result["items"] = result["records"]
    cleaned = bank.case_references(result, {"applicant_id", "application_id"})
    assert cleaned["records"] == [
        {"applicant_id": "P-AJ-2", "application_id": tenant.application, "method": "database"},
        {"method": "database"},
    ]
