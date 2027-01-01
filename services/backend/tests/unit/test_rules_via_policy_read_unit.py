"""Decisions #105 and #106 (owner, 1 Jan 2027): the agent finds each step's rules through policy.read.

Live Run 23 (K1 golden set) showed three gaps, each fixed here generically:
1. policy.read gave 38 rules with no step: now each pinned version carries the steps the project's Setup bound it to
   (the compiled plan's steps, as the grader reads them), its input fields, and a `step` filter (catalog 6).
2. rule.run refusals said only "not pinned" / "invalid inputs": now they say which version is pinned and which inputs,
   roles or fields to change, and never echo other text or any expected value.
3. The grader's answer names a party by the case's native id; the agent sees its external id. The rule service
   records a call on either id of the same party of this case under the answer's id.

Fixtures only (Run 23-shaped rule keys and step names, an in-memory tenant, a stand-in ZEN): no model, database,
network or Docker. Nothing here is an answer: bindings carry names, keys and types only."""

import importlib
import json
import shutil
import sys
from types import SimpleNamespace

import pytest
from test_bank_environment_case_parties import BACKEND, MODULES, SERVICE, Tenant

from anvil.rlgym.catalog import rule_studio_zen
from anvil.rlgym.content_hash import content_sha256
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content
from anvil.rlgym.suite_runs import rules
from anvil.rlgym.zen_grading import compiler, trace_grade
from anvil.rlgym.zen_grading.library import GradedRule
from anvil.rlgym.zen_grading.rule_service import RuleService, RuleStatusInput

CATALOG_V6 = BACKEND / "tests/fixtures/bank_environment/application-review-policy-read.v6.json"
ROUTE_STEP = "Read application and route cohort"
AGE_STEP = "Verify minor age against the applicable termination rule"
GOVERNING, AGE, UNBOUND = "R-GOVERNING-STATE-DESIGNATION", "R-TEEN-JOINT-ACCOUNT-AGE", "R-UNBOUND-GUIDANCE"


def atom(fact, value):
    return {"fact": fact, "op": "eq", "value": value}


def node(rule_id, version, met, condition=None):
    rule = GradedRule(rule_id, version, rule_id, "party", "case", condition, met, None, "", None)
    return rule.key, compiler.table(rule)[0]


NODES = dict([
    node(GOVERNING, 2, atom("governing_state", "CA"), atom("process", "account_opening")),
    node(AGE, 1, atom("minor_age_on_submission", 15), {"all": [atom("party_role", "minor"),
                                                                atom("prior_checks_failed", False)]}),
])
PINS = {key: jcs_sha256(compiler.jdm([table])) for key, table in NODES.items()}
PLAN = {"steps": [
    {"key": 1, "name": ROUTE_STEP, "rules": [f"{GOVERNING}@2"]},
    {"key": 2, "name": "Collect required party and document fields", "rules": []},
    {"key": 6, "name": AGE_STEP, "rules": [f"{AGE}@1"]},
]}
CATALOG = {
    "governing_state": {"type": "enum", "availability": "case_data"},
    "process": {"type": "enum", "availability": "case_data"},
    "minor_age_on_submission": {"type": "integer", "availability": "case_data"},
    "party_role": {"type": "enum", "availability": "case_data"},
    "prior_checks_failed": {"type": "boolean", "availability": "case_data"},
}
INTAKE = SimpleNamespace(rules=[SimpleNamespace(key=key) for key in NODES], value_rules={}, catalog=CATALOG)
FMAP = {"facts": {"prior_checks_failed": {"from": "rule_statuses", "status": ["not_satisfied"]}},
        "party": {"collection": "m_client", "key": "id", "links": {}}}
LIB = {"compiled": {"rules": {key: {"table": table} for key, table in NODES.items()}}}
SOURCE = {"rules": [
    {"rule_id": GOVERNING, "title": "Governing state designation", "kind": "policy",
     "versions": [{"version": 1, "text": "Earlier wording."}, {"version": 2, "text": "Current wording."}]},
    {"rule_id": AGE, "title": "Teen joint account age", "kind": "policy",
     "versions": [{"version": 1, "text": "Minor age wording."}]},
    {"rule_id": UNBOUND, "title": "Guidance no step runs", "kind": "policy",
     "versions": [{"version": 1, "text": "Guidance wording."}]},
]}
APPROVED = {"project_id": "prj", "rule_library": {
    "source_project_id": "prj", "library": SOURCE, "sha256": content_sha256(SOURCE), "export_id": "exp", "revision": 3}}


def policy_tool(path):
    return next(t for t in json.loads(path.read_text())["tools"] if t["tool_id"] == "policy.read")


def library_fields(path):
    return content.library_read_fields({"policy.read": {"output_schema": policy_tool(path)["output_schema"]}})


# --- 1. the bindings and the library the RL Gym sends -------------------------------------------------------------


def test_bindings_are_the_plans_steps_and_the_pinned_tables_inputs_only():
    bound = rules.bindings(PLAN, LIB, INTAKE, FMAP)
    assert bound == {
        f"{GOVERNING}@2": {"steps": [{"name": ROUTE_STEP, "key": "1"}], "inputs": [
            {"name": "process", "type": "enum", "filled_by_engine": False},
            {"name": "governing_state", "type": "enum", "filled_by_engine": False}]},
        f"{AGE}@1": {"steps": [{"name": AGE_STEP, "key": "6"}], "inputs": [
            {"name": "party_role", "type": "enum", "filled_by_engine": True},
            {"name": "prior_checks_failed", "type": "boolean", "filled_by_engine": True},
            {"name": "minor_age_on_submission", "type": "integer", "filled_by_engine": False}]},
    }
    text = json.dumps(bound)
    for leak in ("CA", "account_opening", "15", "expected", "result", "applies"):
        assert leak not in text


def test_catalog_6_library_carries_pinned_steps_and_inputs_and_catalog_5_is_unchanged():
    bound = rules.bindings(PLAN, LIB, INTAKE, FMAP)
    six = content.dataset_library(APPROVED, library_fields(CATALOG_V6), bound)["body"]["rules"]
    versions = {(rule["rule_id"], v["version"]): v for rule in six for v in rule["versions"]}
    assert versions[(GOVERNING, 1)] == {"version": 1, "text": "Earlier wording.", "pinned": False, "effective": {}}
    assert versions[(GOVERNING, 2)]["pinned"] is True
    assert versions[(GOVERNING, 2)]["steps"] == [{"name": ROUTE_STEP, "key": "1"}]
    assert versions[(AGE, 1)]["inputs"][-1] == {"name": "minor_age_on_submission", "type": "integer",
                                                 "filled_by_engine": False}
    assert versions[(UNBOUND, 1)]["pinned"] is False and "steps" not in versions[(UNBOUND, 1)]
    # A catalog 5 spec declares none of the new fields (catalog 6 is catalog 5 plus them): the library body and its
    # hash are exactly as before.
    five = {table: columns - set(content.POLICY_BINDING_FIELDS)
            for table, columns in library_fields(CATALOG_V6).items()}
    assert five["env.library_policies"] >= {"rule_id", "version", "text"}
    assert content.dataset_library(APPROVED, five, bound) == content.dataset_library(APPROVED, five)


# --- 2. the bank image serves them, and filters by step -----------------------------------------------------------


@pytest.fixture
def server(tmp_path, monkeypatch):
    for name in ("server.py", "reads.py", "routing.py", "fineract.py", "query_views.py"):
        shutil.copyfile(SERVICE / name, tmp_path / name)
    shutil.copyfile(BACKEND / "src/anvil/rlgym/content_hash.py", tmp_path / "content_hash.py")
    (tmp_path / "sqlquery.py").touch()
    catalogs = tmp_path / "catalogs"
    catalogs.mkdir()
    shutil.copyfile(CATALOG_V6, catalogs / "curated.v6.json")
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


def teen_joint_episode(server):
    """A teen-joint case (P-TJ-1 adult, P-TJ-2 minor; native ids 100 and 101), reset with the catalog 6 library."""
    tenant = Tenant("teen-joint")
    bank = server.Bank({"catalog_id": "synthetic-bank@1", "catalog_version": 6, "fineract_url": "http://tenant",
                        "tenant": "t", "username": "u", "password": "p"})
    bank.api = tenant
    case = {"case_id": tenant.application, "application_id": tenant.application, "subject_party_id": "P-TJ-1",
            "case_type": "teen-joint", "clock_now": "2026-12-21T00:00:00", "opened_on": "2026-12-03"}
    rows = [("case", case), *(("case_record", {"case_id": tenant.application, "record_ref": ref,
                                               "record_type": "m_client"}) for ref in tenant.clients)]
    bank.rows.executemany("INSERT INTO records VALUES (?, ?)", [(name, json.dumps(row)) for name, row in rows])
    bank.rows.commit()
    bank.rows.execute("SAVEPOINT episode")
    tool = policy_tool(CATALOG_V6)
    spec = {"deployment": {"engine_id": server.ENGINE_ID}, "operations": [{
        "tool_id": "policy.read", "operation_id": "policy.read", "effect": "read",
        "input_schema": {"type": "object", "additionalProperties": False, "required": [],
                         "properties": {p["name"]: p["schema"] for p in tool["parameters"]}}}]}
    fields = library_fields(CATALOG_V6)
    library = content.dataset_library(APPROVED, fields, rules.bindings(PLAN, LIB, INTAKE, FMAP))
    scope = sorted(f"{table}.{column}" for table, columns in fields.items() for column in columns)
    body = {"subject": {"collection": "case", "id_field": "case_id", "id": tenant.application}, "collections": {}}
    digest = server.content_sha256
    generation = bank.reset({
        "environment_spec": {"body": spec, "sha256": digest(spec)},
        "case": {"id": tenant.application, "body": body, "sha256": digest(body)},
        "library_revision": {"body": library["body"], "sha256": library["sha256"]},
        "read_scope": scope,
    })["observation"]["reset_generation"]

    def call(arguments):
        observed = bank.step({"reset_generation": generation,
                              "action": {"operation_id": "policy.read", "arguments": arguments}})["observation"]
        return observed["state"], observed["output"]

    return bank, generation, call


def test_policy_read_serves_each_pinned_versions_steps_and_a_step_filter(server):
    _, _, call = teen_joint_episode(server)
    state, everything = call({})
    assert state == "completed"
    rows = {(row["rule_id"], row["version"]): row for row in everything["items"]}
    assert set(rows) == {(GOVERNING, 1), (GOVERNING, 2), (AGE, 1), (UNBOUND, 1)}
    assert rows[(GOVERNING, 1)]["pinned"] is False and "steps" not in rows[(GOVERNING, 1)]
    assert rows[(GOVERNING, 2)]["steps"] == [{"name": ROUTE_STEP, "key": "1"}]
    for step in ("6", AGE_STEP):
        state, output = call({"step": step})
        assert state == "completed"
        assert [(row["rule_id"], row["version"], row["pinned"]) for row in output["items"]] == [(AGE, 1, True)]
    assert call({"step": "2"})[1]["items"] == []
    assert sorted(row["version"] for row in call({"rule_id": GOVERNING})[1]["items"]) == [1, 2]


def test_case_parties_gives_only_this_cases_parties_native_and_external_ids(server):
    bank, _, _ = teen_joint_episode(server)
    reads = sys.modules["reads"]
    assert reads.BankReads(bank).case_party_ids() == [{"external_id": "P-TJ-1", "id": 100},
                                                      {"external_id": "P-TJ-2", "id": 101}]


class Bridge:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def call(self, method, path, body):
        self.calls.append((method, path, body))
        return self.reply


def test_party_aliases_read_the_harness_route_and_an_older_image_means_none():
    shape = {"collection": "m_client", "key": "id", "links": {}}
    rows = {"public.m_client": [{"external_id": "P-TJ-1", "id": 100}, {"external_id": "P-TJ-2", "id": 101}]}
    bridge = Bridge({"status": 200, "body": {"collections": rows}})
    assert rules.party_aliases(bridge, 7, shape) == {"P-TJ-1": "100", "P-TJ-2": "101"}
    assert bridge.calls == [("POST", "/case-parties", {"generation": 7})]
    assert rules.party_aliases(Bridge({"status": 404, "body": {"code": "not_found"}}), 7, shape) == {}
    assert rules.party_aliases(Bridge({"status": 200, "body": {}}), 7, None) == {}
    with pytest.raises(Exception, match="party ids"):
        rules.party_aliases(Bridge({"status": 409, "body": {"code": "wrong_reset_generation"}}), 7, shape)


# --- 3. rule.run: clearer refusals and one party under either id ---------------------------------------------------


@pytest.fixture
def zen(monkeypatch):
    monkeypatch.setattr(rule_studio_zen, "engine",
                        lambda: {"id": "gorules-zen", "version": "1.0.0", "image": "sha256:" + "a" * 64})
    calls = []

    def invoke(command, payload, timeout):
        job = json.loads(payload)
        calls.append(job)
        [table] = [n for n in json.loads(job["jdm"])["nodes"] if n["type"] == "decisionTableNode"]
        return 0, json.dumps({"results": [{"result": {table["id"]: "satisfied"},
                                           "zen_trace": {"id": table["id"], "traceData": {"index": 0}}}]}), ""

    return invoke, calls


def rule_service(invoke, aliases=None):
    return RuleService(
        "ep-23", PINS, NODES, invoke=invoke, input_types={k: v["type"] for k, v in CATALOG.items()},
        rule_status_inputs={"prior_checks_failed": RuleStatusInput(frozenset({f"{GOVERNING}@2"}),
                                                                   frozenset({"not_satisfied"}))},
        party_aliases=aliases,
    )


def run(service, rule, inputs, party="P-TJ-2", role="minor", step="6"):
    return service.request({"episode_id": "ep-23", "tool": "rule.run", "request": {
        "step": step, "rule": rule, "party": {"id": party, "role": role}, "inputs": inputs}})


def test_refusals_name_the_pinned_version_and_what_to_change(zen):
    invoke, calls = zen
    service = rule_service(invoke)
    reply = run(service, f"{GOVERNING}@1", {}, party="APP-1", role="case", step="1")
    assert reply == {"refused": "unpinned_version",
                     "message": f"This version is not pinned. The pinned version is {GOVERNING}@2."}
    reply = run(service, f"{AGE}@1", {"date_of_birth": "2010-10-11", "prior_checks_failed": False,
                                      "minor_age_on_submission": "15"})
    assert reply["refused"] == "bad_inputs"
    message = reply["message"]
    assert f"inputs {AGE}@1 does not take: date_of_birth" in message
    assert "inputs the rule service fills itself (do not send): prior_checks_failed" in message
    assert "values of the wrong type: minor_age_on_submission" in message
    assert f"{AGE}@1 takes: minor_age_on_submission" in message
    assert "2010-10-11" not in message and "'15'" not in message
    role = run(service, f"{AGE}@1", {}, role="guardian")
    assert "party role must be one of applicant, beneficial_owner, business, case, custodian, joint_owner, minor" in role["message"]
    hidden = run(service, f"{AGE}@1", {"secret value; DROP": 1})
    assert "secret" not in hidden["message"] and "1 other" in hidden["message"]
    assert calls == [] and service.traces() == {}
    # A value of the wrong type alone is not a new refusal: the call runs as it did before.
    assert run(service, f"{AGE}@1", {"minor_age_on_submission": "15"})["result"] == "pass"


def test_a_call_on_the_external_id_is_recorded_under_the_cases_own_id_and_nothing_else_maps(zen):
    invoke, _ = zen
    service = rule_service(invoke, {"P-TJ-1": 100, "P-TJ-2": 101})
    run(service, f"{AGE}@1", {"minor_age_on_submission": 15})
    run(service, f"{AGE}@1", {"minor_age_on_submission": 15}, party="101")
    run(service, f"{AGE}@1", {"minor_age_on_submission": 15}, party="P-OTHER-CASE")
    assert [trace["party"]["id"] for trace in service.traces().values()] == ["101", "101", "P-OTHER-CASE"]


# --- 4. Run 23-shaped: no rule names in the task, the rules found through policy.read, and credit -------------------


def answer(case_id):
    return {"schema": trace_grade.ANSWER_SCHEMA, "case_id": case_id, "missing_items": [], "required_actions": [],
            "rules": [{"kind": "case", "rule": f"{AGE}@1", "step": "6", "party": {"id": "101", "role": "minor"},
                       "applies": True, "expected_inputs": {"minor_age_on_submission": 15},
                       "expected_result": "pass", "answer_evaluation": "A-1"}]}


def step_six(graded):
    return next(step for step in graded["steps"] if step["step"] == "6")


@pytest.mark.parametrize("aliased", [True, False])
def test_an_agent_with_no_rule_names_finds_the_steps_rules_and_is_credited(server, zen, aliased):
    bank, _, call = teen_joint_episode(server)
    invoke, _ = zen
    aliases = {row["external_id"]: row["id"] for row in sys.modules["reads"].BankReads(bank).case_party_ids()}
    service = rule_service(invoke, aliases if aliased else None)
    # The agent reads the step's rules, takes the pinned version and sends only the inputs it must fill,
    # for the minor it sees as P-TJ-2.
    [rule] = call({"step": AGE_STEP})[1]["items"]
    sent = {item["name"]: 15 for item in rule["inputs"] if not item["filled_by_engine"]}
    reply = run(service, f"{rule['rule_id']}@{rule['version']}", sent, party="P-TJ-2", step=rule["steps"][0]["key"])
    assert reply["result"] == "pass"
    graded = trace_grade.grade(answer("APP-TEEN-JOINT"), list(service.traces().values()), {"episode_id": "ep-23"},
                               steps=["1", "6"])
    called = step_six(graded)
    if aliased:
        assert (called["result"], called["answer_credit"], called["reason"]) == ("pass", 1.0, "matches the answer")
    else:  # Run 23: the external id was never credited.
        assert called["answer_credit"] < 1 and called["reason"].startswith(f"rules not run: {AGE}@1 [101]")
