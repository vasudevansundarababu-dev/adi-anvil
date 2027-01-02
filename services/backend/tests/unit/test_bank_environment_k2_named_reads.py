"""Decision #131: a K2 environment reads every rule input through named case-scoped reads, never data.query.
Decision #142: every catalog-7 read collection has a key, the id field the read names (`record_key`).

Catalog 7 is case-scoped as catalog 6 is. entity_parties.list also gives the entity, the person holding each role,
their title and the certification; documents.list and document.read the document's name and signing date; party.read
and entity.read the client's id and status; customer_requests.list the customer's requests and due dates. The case's
people are found through its links (A-615): a person who is not on the case is never named or read, and a party
outside the case is refused, as before. Every collection these reads return has a key, and every record carries it
(#109).

Fixtures only: an in-memory Fineract and PostgREST stand in for the restored tenant and its satellite, with an invented
legal entity, two linked people and one person the case does not list. The catalog is a trimmed copy of Studio's
catalog 7 (see the fixture's own note). No model, database, network or Docker.
"""

import importlib
import io
import json
import shutil
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest

BACKEND = Path(__file__).resolve().parents[2]
SERVICE = BACKEND.parent / "bank-environment"
CATALOG = BACKEND / "tests/fixtures/bank_environment/k2-named-reads.v7.json"
MODULES = ("server", "reads", "routing", "fineract", "query_views", "content_hash", "sqlquery", "build")

ENTITY, OWNER, SIGNER, STRANGER = "ENT-1", "PER-OWNER", "PER-SIGNER", "PER-STRANGER"
CASE = "CASE-K2-1"
APPLICATION = "CASE-K2-1"
NATIVE = {ENTITY: 11, OWNER: 12, SIGNER: 13, STRANGER: 14}

# A template's step reads: the K2 rule inputs (facts and the links between them), not the keys that lead to them.
READ_SCOPE = sorted({
    "public.dt_entity_party.client_id", "public.dt_entity_party.person_client_id",
    "public.dt_entity_party.dt_entity_party_party_role_cd_party_role", "public.dt_entity_party.full_name",
    "public.dt_entity_party.ownership_pct", "public.dt_entity_party.title", "public.dt_entity_party.certified_on",
    "public.dt_entity_party.certified_by",
    "public.m_client.id", "public.m_client.external_id", "public.m_client.display_name",
    "public.m_client.fullname", "public.m_client.legal_form_enum", "public.m_client.status_enum",
    "public.m_document.name", "public.dt_identity_document.signed_on", "public.dt_identity_document.dated_on",
    "compliance.customer_request.client_id", "compliance.customer_request.kind",
    "compliance.customer_request.requested_on", "compliance.customer_request.due_on",
    "compliance.customer_request.status",
    "public.dt_review_schedule.cure_due", "public.dt_review_schedule.trigger",
    "public.dt_kyc_profile.dt_kyc_profile_risk_tier_cd_risk_tier",
    "compliance.screening_run.run_at", "compliance.screening_run.lists", "compliance.screening_run.client_id",
})

ROLES = {1: "ownership_prong", 2: "control_prong", 3: "authorised_signer"}


class Tenant:
    """The Fineract calls the bank service makes for one entity case."""

    def __init__(self):
        status = {"id": 300, "code": "clientStatusType.active", "value": "Active"}
        self.clients = {ref: {"id": native, "externalId": ref, "displayName": ref.title(), "fullname": ref.title(),
                              "activationDate": [2026, 1, 5], "status": status,
                              "legalForm": {"id": 2 if ref == ENTITY else 1,
                                            "code": "entity" if ref == ENTITY else "person"}}
                        for ref, native in NATIVE.items()}
        self.clients[ENTITY]["status"] = {"id": 100, "code": "clientStatusType.pending", "value": "Pending"}
        self.tables = {
            ("dt_entity_party", NATIVE[ENTITY]): [
                {"id": "41", "client_id": NATIVE[ENTITY], "dt_entity_party_party_role_cd_party_role": 1,
                 "full_name": "Per Owner", "ownership_pct": 60, "person_client_id": NATIVE[OWNER],
                 "certified_on": [2026, 12, 1], "certified_by": "Per Signer", "title": None},
                {"id": "42", "client_id": NATIVE[ENTITY], "dt_entity_party_party_role_cd_party_role": 3,
                 "full_name": "Per Signer", "person_client_id": NATIVE[SIGNER], "title": "Authorised signatory",
                 "certified_on": [2026, 12, 1], "certified_by": "Per Signer"},
                # A control person the case does not list: the row is the entity's, but the person is never named.
                {"id": "43", "client_id": NATIVE[ENTITY], "dt_entity_party_party_role_cd_party_role": 2,
                 "full_name": "Per Stranger", "person_client_id": NATIVE[STRANGER], "title": "Managing Member",
                 "certified_on": [2026, 12, 1], "certified_by": "Per Signer"},
            ],
            ("dt_review_schedule", NATIVE[ENTITY]): [
                {"id": 61, "client_id": NATIVE[ENTITY], "cure_due": [2026, 12, 31], "trigger": "onboarding"},
            ],
            ("dt_identity_document", NATIVE[ENTITY]): [
                {"id": "51", "client_id": NATIVE[ENTITY], "document_id": 71, "dated_on": [2019, 3, 4],
                 "signed_on": None},
                {"id": "52", "client_id": NATIVE[ENTITY], "document_id": 72, "dated_on": [2026, 12, 1],
                 "signed_on": [2026, 12, 1]},
            ],
        }
        self.account = {"id": 900, "externalId": APPLICATION, "clientId": NATIVE[ENTITY],
                        "status": {"submittedAndPendingApproval": True}, "timeline": {"submittedOnDate": [2026, 12, 1]}}
        self.documents = {71: {"name": "certificate_of_formation", "type": "physical"},
                          72: {"name": "bo_certification", "type": "physical"}}

    def external(self, collection, identity):
        if collection == "clients" and identity in self.clients:
            return self.clients[identity]
        if collection == "savingsaccounts" and identity == APPLICATION:
            return self.account
        raise AssertionError(f"unexpected lookup {collection}/{identity}")

    def get(self, path, **_query):
        parts = path.strip("/").split("/")
        if parts[2] == "accounts":
            owned = int(parts[1]) == self.account["clientId"]
            return {"savingsAccounts": [{"externalId": APPLICATION}] if owned else []}
        if parts[2] == "identifiers":
            return []
        if parts[2] == "addresses":
            return []
        if parts[2] == "documents":
            return self.documents[int(parts[3])]
        raise AssertionError(f"unexpected path {path}")

    def data_table(self, name, parent_id):
        return [dict(row) for row in self.tables.get((name, parent_id), [])]

    def code_values(self, code):
        return ROLES if code.endswith("party_role") else {}


SATELLITE = {
    "customer_request": [
        {"request_id": "REQ-1", "client_id": NATIVE[ENTITY], "kind": "missing_document",
         "requested_on": "2026-12-01", "due_on": "2026-12-31", "status": "pending"},
    ],
    "screening_run": [
        {"run_id": "RUN-1", "client_id": NATIVE[ENTITY], "savings_account_id": 900, "lists": ["ofac_sdn"],
         "run_at": "2026-12-01T10:00:00-08:00"},
        {"run_id": "RUN-2", "client_id": NATIVE[OWNER], "savings_account_id": 900, "lists": ["ofac_sdn"],
         "run_at": "2026-12-01T10:00:00-08:00"},
    ],
}


def postgrest(request, timeout=None):
    """PostgREST over the satellite rows: eq filters, select and offset, as the service sends them."""
    url = urlsplit(request.full_url)
    table = url.path.rsplit("/", 1)[1]
    query = parse_qsl(url.query)
    rows = [row for row in SATELLITE.get(table, []) if all(
        str(row.get(key)) == value[3:] for key, value in query if value.startswith("eq."))]
    if dict(query).get("offset", "0") != "0":
        rows = []
    select = dict(query).get("select")
    if select:
        rows = [{key: row.get(key) for key in select.split(",")} for row in rows]
    return io.BytesIO(json.dumps(rows).encode())


@pytest.fixture
def service(tmp_path, monkeypatch):
    for name in ("server.py", "reads.py", "routing.py", "fineract.py", "query_views.py", "build.py"):
        shutil.copyfile(SERVICE / name, tmp_path / name)
    shutil.copyfile(BACKEND / "src/anvil/rlgym/content_hash.py", tmp_path / "content_hash.py")
    (tmp_path / "sqlquery.py").touch()
    catalogs = tmp_path / "catalogs"
    catalogs.mkdir()
    shutil.copyfile(CATALOG, catalogs / "curated.v7.json")
    (catalogs / "environment-schema.json").write_text('{"entities": []}')
    (catalogs / "tool-api-mapping.csv").write_text("tool,backend\n")
    saved = {name: sys.modules.pop(name) for name in MODULES if name in sys.modules}
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        server = importlib.import_module("server")
        monkeypatch.setattr(server, "urlopen", postgrest)
        monkeypatch.setattr(sys.modules["reads"], "urlopen", postgrest)
        yield server
    finally:
        for name in MODULES:
            sys.modules.pop(name, None)
        sys.modules.update(saved)


def collections():
    """The record collections build.catalog_spec declares for the fixture's reads (the image's own build code), with
    the satellite's primary key as the bank model names it."""
    build, routing = importlib.import_module("build"), importlib.import_module("routing")
    tools = json.loads(CATALOG.read_text())["tools"]
    operations, routes = [], {}
    for tool in tools:
        routes[tool["tool_id"]] = routing.tool_route(tool, {}, {})
        operations.append({"tool_id": tool["tool_id"], "operation_id": tool["tool_id"], "effect": "read",
                           "output_schema": tool["output_schema"]})
    # party.read's collection is one the build declares itself (its native query view), keyed by party_id.
    declared = [build.native_collection(next(op for op in operations if op["tool_id"] == "party.read"))[0]]
    named = {tool["tool_id"]: tool["record_key"] for tool in tools if tool.get("record_key")}
    build.record_collections(operations, routes, declared, {"compliance.customer_request": "request_id"}, named)
    return declared


def episode(server, read_scope=READ_SCOPE, keyed=True):
    tenant = Tenant()
    bank = server.Bank({"catalog_id": "synthetic-bank@1", "catalog_version": 7, "fineract_url": "http://tenant",
                        "tenant": "t", "username": "u", "password": "p", "postgrest_url": "http://satellite"})
    bank.api = tenant
    case = {"case_id": CASE, "application_id": APPLICATION, "subject_party_id": ENTITY, "entity_id": ENTITY,
            "case_type": "legal-entity", "clock_now": "2026-12-21T00:00:00", "opened_on": "2026-12-01"}
    linked = (ENTITY, OWNER, SIGNER)  # A-615: the case lists its people; the stranger is not linked
    rows = [("case", case),
            *(("case_record", {"case_id": CASE, "record_ref": ref, "record_type": "m_client"}) for ref in linked),
            *(("case_record", {"case_id": CASE, "record_ref": str(doc), "record_type": "m_document"})
              for doc in tenant.documents)]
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
            **({"schema": {"collections": collections()}} if keyed else {})}
    body = {"subject": {"collection": "case", "id_field": "case_id", "id": CASE}, "collections": {}}
    digest = server.content_sha256
    reset = bank.reset({"environment_spec": {"body": spec, "sha256": digest(spec)},
                        "case": {"id": CASE, "body": body, "sha256": digest(body)},
                        "read_scope": read_scope})
    generation = reset["observation"]["reset_generation"]

    def call(operation, arguments):
        observed = bank.step({"reset_generation": generation,
                              "action": {"operation_id": operation, "arguments": arguments}})["observation"]
        return observed["state"], observed["output"]

    return bank, tenant, call


def items(output):
    return output.get("items", output.get("records", []))


def completed(call, operation, arguments):
    state, output = call(operation, arguments)
    assert state == "completed", (operation, arguments, output)
    return output


def test_each_named_read_declares_a_key_its_records_carry(service):
    keys = {row["name"]: row["primary_key"] for row in collections()}
    assert keys == {"party": ["party_id"], "entity": ["client_id"], "entity_parties": ["entity_party_id"],
                    "documents": ["document_id"], "document": ["document_id"], "customer_request": ["request_id"],
                    "review": ["review_id"], "customer_profile": ["customer_id"],
                    "screening_runs": ["screening_run_id"]}
    _, _, call = episode(service)
    outputs = {
        "entity_parties": completed(call, "entity_parties.list", {"case_id": CASE}),
        "documents": completed(call, "documents.list", {"party_id": ENTITY}),
        "customer_request": completed(call, "customer_requests.list", {"party_id": ENTITY}),
        "entity": completed(call, "entity.read", {"case_id": CASE}),
        "review": completed(call, "review.read", {"case_id": CASE}),
        "customer_profile": completed(call, "customer_profile.read", {"party_id": ENTITY}),
        "screening_runs": completed(call, "screening_runs.list", {"application_id": APPLICATION}),
    }
    for name, output in outputs.items():
        rows = items(output) or [output]
        assert rows and all(keys[name][0] in row for row in rows), name


def test_entity_parties_name_the_person_in_each_role_only_when_they_are_on_the_case(service):
    _, _, call = episode(service)
    rows = {row["entity_party_id"]: row for row in items(completed(call, "entity_parties.list", {"case_id": CASE}))}
    assert set(rows) == {"41", "42", "43"}
    assert rows["41"]["person_id"] == OWNER and rows["41"]["role"] == "ownership_prong"
    assert rows["42"] == {"entity_party_id": "42", "entity_id": ENTITY, "person_id": SIGNER, "full_name": "Per Signer",
                          "role": "authorised_signer", "title": "Authorised signatory", "certified_on": "2026-12-01",
                          "certified_by": "Per Signer"}
    # The stranger's row is the entity's own record, but the person is never named: no native id, no party id.
    assert "person_id" not in rows["43"] and rows["43"]["title"] == "Managing Member"
    assert all(row["entity_id"] == ENTITY for row in rows.values())
    # The role filter still applies.
    filtered = items(completed(call, "entity_parties.list", {"case_id": CASE, "role": "authorised_signer"}))
    assert [row["entity_party_id"] for row in filtered] == ["42"]


def test_the_person_named_by_a_role_is_read_by_that_id(service):
    _, _, call = episode(service)
    signer = next(row for row in items(completed(call, "entity_parties.list", {"case_id": CASE}))
                  if row["role"] == "authorised_signer")
    person = completed(call, "party.read", {"party_id": signer["person_id"]})
    assert person["party_id"] == person["client_id"] == SIGNER and person["client_status"] == "active"
    entity = completed(call, "entity.read", {"case_id": CASE})
    assert entity["client_id"] == ENTITY and entity["client_status"] == "pending"


def test_documents_give_their_name_and_signing_date(service):
    _, _, call = episode(service)
    rows = {row["document_id"]: row for row in items(completed(call, "documents.list", {"party_id": ENTITY}))}
    assert rows["71"]["name"] == "certificate_of_formation" and "signed_on" not in rows["71"]
    assert rows["72"]["name"] == "bo_certification" and rows["72"]["signed_on"] == "2026-12-01"


def test_customer_requests_list_the_customers_requests_and_due_dates(service):
    _, _, call = episode(service)
    rows = items(completed(call, "customer_requests.list", {"party_id": ENTITY}))
    assert rows == [{"request_id": "REQ-1", "party_id": ENTITY, "kind": "missing_document",
                     "requested_on": "2026-12-01", "due_on": "2026-12-31", "status": "pending"}]


@pytest.mark.parametrize(("operation", "arguments"), [
    ("customer_requests.list", {"party_id": OWNER}),       # a person on the case is not the customer
    ("customer_requests.list", {"party_id": STRANGER}),
    ("party.read", {"party_id": STRANGER}),                # never linked to the case
    ("documents.list", {"party_id": STRANGER}),
    ("entity_parties.list", {"case_id": "CASE-OTHER"}),
    ("entity.read", {"case_id": "CASE-OTHER"}),
])
def test_a_party_or_case_outside_the_case_is_refused(service, operation, arguments):
    _, _, call = episode(service)
    state, output = call(operation, arguments)
    assert (state, output["reason"]) == ("refused", "outside_task_scope")


def test_the_read_scope_still_trims_the_new_fields(service):
    scope = [path for path in READ_SCOPE if path not in {
        "public.dt_entity_party.certified_by", "public.dt_entity_party.person_client_id",
        "public.dt_identity_document.signed_on"}]
    _, _, call = episode(service, scope)
    rows = items(completed(call, "entity_parties.list", {"case_id": CASE}))
    assert rows and not {"certified_by", "person_id"} & {key for row in rows for key in row}
    assert all("entity_party_id" in row for row in rows)  # the key is served beside the scope (#109)
    documents = items(completed(call, "documents.list", {"party_id": ENTITY}))
    assert documents and not any("signed_on" in row for row in documents)


def test_a_catalog_that_is_not_case_scoped_keeps_native_client_ids(service):
    """Only a case-scoped catalog turns a client id into a party id; every other catalog projects as before."""
    bank, _, _ = episode(service)
    reads = sys.modules["reads"]
    schema = {"properties": {"items": {"items": {"properties": {
        "person_id": {"type": "string", "x-source": "public.dt_entity_party.person_client_id"},
        "count": {"type": "integer", "x-source": "public.dt_entity_party.ownership_pct"}}}}}}
    frame = [{"public.dt_entity_party": {"person_client_id": NATIVE[OWNER], "ownership_pct": 7}}]
    scoped = reads.BankReads(bank).project("entity_parties.list", schema, {}, frame)
    assert scoped["items"] == [{"person_id": OWNER, "count": 7}]
    bank.catalog_document = {**bank.catalog_document, "project_scoped_reads": False}
    plain = reads.BankReads(bank).project("entity_parties.list", schema, {}, frame)
    assert plain["items"] == [{"person_id": str(NATIVE[OWNER]), "count": 7}]


def test_the_keys_named_for_review_profile_and_screening_runs_carry_the_records_own_ids(service):
    """#142: the key a read names is a field the record already has, served beside the read scope."""
    _, _, call = episode(service)
    review = completed(call, "review.read", {"case_id": CASE})
    assert review["review_id"] == "61" and review["cure_due"] == "2026-12-31"
    profile = completed(call, "customer_profile.read", {"party_id": ENTITY})
    assert profile["customer_id"] == ENTITY
    runs = items(completed(call, "screening_runs.list", {"application_id": APPLICATION}))
    assert sorted(row["screening_run_id"] for row in runs) == ["RUN-1", "RUN-2"]


def test_a_read_without_a_named_key_in_its_catalog_is_keyed_as_before(service):
    """K1's catalogs name no record_key: their collections keep the keys #109 gave them (the source row's id)."""
    build, routing = importlib.import_module("build"), importlib.import_module("routing")
    profile = next(tool for tool in json.loads(CATALOG.read_text())["tools"]
                   if tool["tool_id"] == "customer_profile.read")
    operation = {"tool_id": "customer_profile.read", "operation_id": "customer_profile.read", "effect": "read",
                 "output_schema": profile["output_schema"]}
    route = {"customer_profile.read": routing.tool_route(profile, {}, {})}
    without = []
    build.record_collections([dict(operation)], route, without)
    assert without == []  # customer_id is m_client.external_id, not the row's id: no key unless the catalog names one
    named = []
    build.record_collections([dict(operation)], route, named, None, {"customer_profile.read": "customer_id"})
    assert [row["primary_key"] for row in named] == [["customer_id"]]
    unknown = []
    build.record_collections([dict(operation)], route, unknown, None, {"customer_profile.read": "no_such_field"})
    assert unknown == []  # a named key the read does not return declares nothing
