"""Decision #108 (owner, 2 Jan 2027): policy.read also serves regulations, following #105 and #106.

Run 24 showed the agent runs every rule policy.read gives it, but regulations never reached it: the RL Gym left them out
of the library revision, and the bank image put them only in its regulation-only table, which no current catalog reads.
Now a regulation is listed like any other rule (kind, versions, pinned version, Setup steps, inputs); restricted rules
and versions stay hidden and the effective-date filter is unchanged. Binding, rule.run pinning and grading already key
on the plan's rule keys, whatever the rule's kind: the tests show a pinned regulation is run and credited.

Fixtures only (generic rule keys, an in-memory tenant, a stand-in ZEN): no model, database, network or Docker."""

import json
import sys
from types import SimpleNamespace

from test_bank_environment_case_parties import Tenant
from test_rules_via_policy_read_unit import (  # noqa: F401 (the server and zen fixtures)
    CATALOG_V6, atom, library_fields, node, policy_tool, server, zen,
)

from anvil.rlgym.content_hash import content_sha256
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content
from anvil.rlgym.suite_runs import rules
from anvil.rlgym.zen_grading import compiler, trace_grade
from anvil.rlgym.zen_grading.rule_service import RuleService

POLICY, REG, LATER, HIDDEN = "R-POLICY-ROUTE", "R-REG-IDENTITY-ELEMENTS", "R-REG-NOT-YET-IN-FORCE", "R-REG-RESTRICTED"
ROUTE_STEP, COLLECT_STEP = "Read application and route cohort", "Collect required party and document fields"
NODES = dict([
    node(POLICY, 1, atom("governing_state", "CA")),
    node(REG, 2, atom("identity_elements_collected", True)),
])
PINS = {key: jcs_sha256(compiler.jdm([table])) for key, table in NODES.items()}
PLAN = {"steps": [
    {"key": 1, "name": ROUTE_STEP, "rules": [f"{POLICY}@1"]},
    {"key": 2, "name": COLLECT_STEP, "rules": [f"{REG}@2"]},
]}
CATALOG = {"governing_state": {"type": "enum", "availability": "case_data"},
           "identity_elements_collected": {"type": "boolean", "availability": "case_data"},
           "party_role": {"type": "enum", "availability": "case_data"}}
INTAKE = SimpleNamespace(rules=[SimpleNamespace(key=key) for key in NODES], value_rules={}, catalog=CATALOG)
FMAP = {"facts": {}, "party": {"collection": "m_client", "key": "id", "links": {}}}
LIB = {"compiled": {"rules": {key: {"table": table} for key, table in NODES.items()}}}
SOURCE = {"rules": [
    {"rule_id": POLICY, "title": "Route", "kind": "policy", "versions": [{"version": 1, "text": "Route wording."}]},
    {"rule_id": REG, "title": "Identity elements", "kind": "regulation", "issuer": "Regulator",
     "jurisdiction": "US", "versions": [
         {"version": 1, "text": "Earlier regulation wording."},
         {"version": 2, "text": "Regulation wording.", "supersedes": 1, "effective": {"from": "2026-01-01"}},
         {"version": 3, "text": "Restricted draft.", "access_scope": "restricted"}]},
    {"rule_id": LATER, "title": "Not yet in force", "kind": "regulation",
     "versions": [{"version": 1, "text": "Later wording.", "effective": {"from": "2027-06-01"}}]},
    {"rule_id": HIDDEN, "title": "Restricted", "kind": "regulation", "access_scope": "restricted",
     "versions": [{"version": 1, "text": "Restricted wording."}]},
]}
APPROVED = {"project_id": "prj", "rule_library": {
    "source_project_id": "prj", "library": SOURCE, "sha256": content_sha256(SOURCE), "export_id": "exp", "revision": 4}}


def library():
    return content.dataset_library(APPROVED, library_fields(CATALOG_V6), rules.bindings(PLAN, LIB, INTAKE, FMAP))


def test_the_library_lists_regulations_like_any_rule_and_keeps_restricted_ones_out():
    body = library()["body"]
    listed = {rule["rule_id"]: rule for rule in body["rules"]}
    assert set(listed) == {POLICY, REG, LATER}
    reg = listed[REG]
    assert (reg["kind"], reg["issuer"], reg["jurisdiction"]) == ("regulation", "Regulator", "US")
    assert [v["version"] for v in reg["versions"]] == [1, 2]
    assert reg["versions"][0]["pinned"] is False and "steps" not in reg["versions"][0]
    assert reg["versions"][1] == {
        "version": 2, "text": "Regulation wording.", "supersedes": 1, "pinned": True,
        "steps": [{"name": COLLECT_STEP, "key": "2"}],
        "inputs": [{"name": "identity_elements_collected", "type": "boolean", "filled_by_engine": False}],
        "effective": {"from": "2026-01-01"}}
    # Nothing restricted, and nothing of the answer.
    text = json.dumps(body)
    for leak in ("Restricted", "expected", "result", "applies"):
        assert leak not in text


def episode(server):
    tenant = Tenant("teen-joint")
    bank = server.Bank({"catalog_id": "synthetic-bank@1", "catalog_version": 6, "fineract_url": "http://tenant",
                        "tenant": "t", "username": "u", "password": "p"})
    bank.api = tenant
    case = {"case_id": tenant.application, "application_id": tenant.application, "subject_party_id": "P-TJ-1",
            "case_type": "teen-joint", "clock_now": "2026-12-21T00:00:00", "opened_on": "2026-12-03"}
    bank.rows.executemany("INSERT INTO records VALUES (?, ?)", [("case", json.dumps(case))])
    bank.rows.commit()
    bank.rows.execute("SAVEPOINT episode")
    tool = policy_tool(CATALOG_V6)
    spec = {"deployment": {"engine_id": server.ENGINE_ID}, "operations": [{
        "tool_id": "policy.read", "operation_id": "policy.read", "effect": "read",
        "input_schema": {"type": "object", "additionalProperties": False, "required": [],
                         "properties": {p["name"]: p["schema"] for p in tool["parameters"]}}}]}
    fields = library_fields(CATALOG_V6)
    lib = library()
    body = {"subject": {"collection": "case", "id_field": "case_id", "id": tenant.application}, "collections": {}}
    digest = server.content_sha256
    generation = bank.reset({
        "environment_spec": {"body": spec, "sha256": digest(spec)},
        "case": {"id": tenant.application, "body": body, "sha256": digest(body)},
        "library_revision": {"body": lib["body"], "sha256": lib["sha256"]},
        "read_scope": sorted(f"{table}.{column}" for table, columns in fields.items() for column in columns),
    })["observation"]["reset_generation"]

    def call(arguments):
        observed = bank.step({"reset_generation": generation,
                              "action": {"operation_id": "policy.read", "arguments": arguments}})["observation"]
        assert observed["state"] == "completed"
        return observed["output"]["items"]

    return bank, call


def test_policy_read_serves_regulations_with_their_steps_and_the_date_filter_is_unchanged(server):
    _, call = episode(server)
    rows = {(row["rule_id"], row["version"]): row for row in call({})}
    # The regulation not yet in force at the case clock stays hidden, as any rule dated later does.
    assert set(rows) == {(POLICY, 1), (REG, 1), (REG, 2)}
    assert rows[(REG, 2)]["kind"] == "regulation" and "regulation_id" not in rows[(REG, 2)]
    assert rows[(REG, 2)]["steps"] == [{"name": COLLECT_STEP, "key": "2"}] and rows[(REG, 2)]["pinned"] is True
    assert rows[(REG, 1)]["pinned"] is False
    for step in ("2", COLLECT_STEP):
        assert [(r["rule_id"], r["version"], r["pinned"]) for r in call({"step": step})] == [(REG, 2, True)]
    assert sorted(r["version"] for r in call({"rule_id": REG})) == [1, 2]


def test_the_regulation_only_table_is_unchanged_for_the_catalogs_that_read_it(server):
    bank, _ = episode(server)
    query_views = sys.modules["query_views"]
    regulations = query_views.library_rows(bank, "library_regulations")
    assert [(r["regulation_id"], r["version"]) for r in regulations] == [(REG, "1"), (REG, "2")]
    policies = query_views.library_rows(bank, "library_policies")
    assert {r["kind"] for r in policies} == {"policy", "regulation"}


def test_a_pinned_regulation_found_through_policy_read_is_run_and_credited(server, zen):
    bank, call = episode(server)
    invoke, _ = zen
    aliases = {row["external_id"]: row["id"] for row in sys.modules["reads"].BankReads(bank).case_party_ids()}
    service = RuleService("ep-108", PINS, NODES, invoke=invoke,
                          input_types={k: v["type"] for k, v in CATALOG.items()}, party_aliases=aliases)
    [rule] = call({"step": "2"})
    sent = {item["name"]: True for item in rule["inputs"] if not item["filled_by_engine"]}
    reply = service.request({"episode_id": "ep-108", "tool": "rule.run", "request": {
        "step": rule["steps"][0]["key"], "rule": f"{rule['rule_id']}@{rule['version']}",
        "party": {"id": "P-TJ-1", "role": "applicant"}, "inputs": sent}})
    assert reply["result"] == "pass"
    answer = {"schema": trace_grade.ANSWER_SCHEMA, "case_id": "APP-TEEN-JOINT", "missing_items": [],
              "required_actions": [],
              "rules": [{"kind": "case", "rule": f"{REG}@2", "step": "2", "party": {"id": "100", "role": "applicant"},
                         "applies": True, "expected_inputs": {"identity_elements_collected": True},
                         "expected_result": "pass", "answer_evaluation": "A-1"}]}
    graded = trace_grade.grade(answer, list(service.traces().values()), {"episode_id": "ep-108"}, steps=["2"])
    step = next(s for s in graded["steps"] if s["step"] == "2")
    assert (step["result"], step["answer_credit"], step["reason"]) == ("pass", 1.0, "matches the answer")
