"""Decision #109 (owner, 2 Jan 2027): every bank collection a read returns has a key, so a correct citation matches.

Run 24 showed documents, addresses, dt_kyc_check and dt_screening_hit with no key in the environment's schema (the
grader fell back to "id", which no record has), and relationships declaring relationship_id while its records, cut
to a template's read scope, did not carry it. Now:
- the spec's schema declares each bank read's collection with its key: the field holding the id column of the table
  its records are rows of (an existing natural id), under the first read's name for it; a later read naming the same
  column otherwise serves it under the key's name too;
- the image serves a declared key beside the fields the read scope allows (never opening another read);
- the RL Gym's collection_keys, the grader's citable facts and the live prompt's key list follow the schema.

Fixtures only (the published application-review reads, an in-memory tenant): no model, database, network or Docker."""

import json

from test_bank_environment_case_parties import (  # noqa: F401 (the service fixture)
    CATALOG, READ_SCOPE, episode, items, service,
)

from anvil.rlgym.suite_runs import grading, live

SERVICE_MODULES = ("build", "routing", "reads", "fineract", "query_views", "content_hash", "sqlquery")


def spec_parts(extra_tools=()):
    """The operations and record collections build.catalog_spec makes for the fixture catalog's reads (the image's
    own build and routing code, imported only for this call)."""
    import importlib
    import sys
    from test_bank_environment_case_parties import SERVICE

    saved = {name: sys.modules.pop(name) for name in SERVICE_MODULES if name in sys.modules}
    sys.path.insert(0, str(SERVICE))
    try:
        build, routing = importlib.import_module("build"), importlib.import_module("routing")
        tools = [*json.loads(CATALOG.read_text())["tools"], *extra_tools]
        operations, routes = [], {}
        for tool in tools:
            routes[tool["tool_id"]] = routing.tool_route(tool, {}, {})
            operations.append({"tool_id": tool["tool_id"], "operation_id": tool["tool_id"], "effect": "read",
                               "output_schema": tool["output_schema"]})
        collections = [{"name": "relationships", "primary_key": ["relationship_id"],
                        "fields": [{"name": "relationship_id", "type": "string"}]}]
        build.record_collections(operations, routes, collections)
        return operations, collections
    finally:
        sys.path.remove(str(SERVICE))
        for name in SERVICE_MODULES:
            sys.modules.pop(name, None)
        sys.modules.update(saved)


def test_each_bank_read_collection_is_keyed_by_its_rows_own_id():
    _, collections = spec_parts()
    keys = {row["name"]: row["primary_key"] for row in collections}
    assert keys == {"relationships": ["relationship_id"], "documents": ["document_id"], "addresses": ["address_id"],
                    "dt_kyc_check": ["verification_id"], "dt_screening_hit": ["hit_id"]}
    # The reads the schema already declares keep their own key; every key is a declared output field.
    for row in collections:
        assert row["primary_key"][0] in {field["name"] for field in row["fields"]}


def test_a_second_read_of_the_same_rows_serves_the_key_under_its_name():
    screening = next(t for t in json.loads(CATALOG.read_text())["tools"] if t["tool_id"] == "screening.read")
    listed = json.loads(json.dumps(screening))
    listed["tool_id"] = "screening_results.list"
    properties = listed["output_schema"]["properties"]["items"]["items"]["properties"]
    properties["screening_id"] = properties.pop("hit_id")
    operations, collections = spec_parts([listed])
    assert {row["name"]: row["primary_key"] for row in collections}["dt_screening_hit"] == ["hit_id"]
    second = next(op for op in operations if op["tool_id"] == "screening_results.list")
    served = second["output_schema"]["properties"]["items"]["items"]["properties"]
    assert served["hit_id"] == served["screening_id"] == {**properties["screening_id"]}
    # The catalog's own tool is not changed.
    assert "hit_id" not in properties


SCREEN_SCOPE = sorted({*READ_SCOPE, "public.dt_screening_hit.list_name"})


def keyed_episode(service):
    _, collections = spec_parts()
    bank, tenant, call = episode(service, "individual", SCREEN_SCOPE, collections)
    subject = next(iter(tenant.by_id.values()))
    tenant.tables[("dt_screening_hit", subject["id"])] = [{
        "id": 31, "client_id": subject["id"], "savings_account_id": 900, "list_name": "pep"}]
    return tenant, call, collections


def test_the_image_serves_each_declared_key_beside_the_read_scope(service):
    tenant, call, _ = keyed_episode(service)
    party = next(iter(tenant.clients))
    cases = {
        "documents.list": ({"party_id": party}, "document_id"),
        "addresses.list": ({"party_id": party}, "address_id"),
        "verifications.list": ({"party_id": party}, "verification_id"),
        "verification.read": ({"application_id": tenant.application}, "verification_id"),
        "screening.read": ({"application_id": tenant.application}, "hit_id"),
        "relationships.list": ({}, "relationship_id"),
    }
    client = tenant.clients[party]["id"]
    expected = {"document_id": str(client * 7), "address_id": client * 5, "verification_id": client * 10,
                "hit_id": 31}
    for operation, (arguments, key) in cases.items():
        state, output = call(operation, arguments)
        assert state == "completed", (operation, output)
        rows = items(output)
        if operation == "relationships.list":  # an individual has none; the key is declared all the same
            assert rows == []
            continue
        assert rows and all(key in row for row in rows), operation
        assert str(rows[0][key]) == str(expected[key]), operation
        # Nothing beyond the read scope and the key: no other id field is opened.
        assert not {"details", "name_on_document", "source"} & set(rows[0]), operation


def test_a_spec_without_keys_serves_records_as_before(service):
    bank, tenant, call = episode(service, "individual")
    party = next(iter(tenant.clients))
    for operation in ("documents.list", "addresses.list", "verifications.list"):
        rows = items(call(operation, {"party_id": party})[1])
        assert rows and not {"document_id", "address_id", "verification_id"} & set(rows[0]), operation


def test_relationships_records_carry_their_declared_key(service):
    _, collections = spec_parts()
    _, _, call = episode(service, "teen-joint", READ_SCOPE, collections)
    rows = items(call("relationships.list", {})[1])
    assert rows and [row["relationship_id"] for row in rows] == ["1"]


def test_a_correct_citation_matches_and_the_prompt_lists_every_key(service):
    tenant, call, collections = keyed_episode(service)
    party = next(iter(tenant.clients))
    keys = grading.collection_keys({"schema": {"collections": collections}})
    outputs = [call("documents.list", {"party_id": party})[1], call("addresses.list", {"party_id": party})[1],
               call("verifications.list", {"party_id": party})[1],
               call("screening.read", {"application_id": tenant.application})[1]]
    facts = grading.tool_facts(outputs, keys)
    client = tenant.clients[party]["id"]
    assert facts[f"documents/{client * 7}/number"] == f"999-00-{client}"
    assert facts[f"addresses/{client * 5}/country"] == "US"
    assert facts[f"dt_kyc_check/{client * 10}/method"] == "database"
    assert facts["dt_screening_hit/31/list_type"] == "pep"
    assert not any(ref.split("/")[1] == "None" for ref in facts)
    prompt = "\n".join(live.citing(keys, rules=False))
    for name, fields in keys.items():
        assert f"{name}: {' + '.join(fields)}" in prompt
