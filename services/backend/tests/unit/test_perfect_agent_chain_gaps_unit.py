"""Decisions #114 and #115 (owner, 2 Jan 2027): the chain gaps the offline perfect-agent check found.

1. #114.1: a case names a party's role in its own words ("primary", "joint"); rule.run and the case answer name it in
   the RL Gym's ("applicant", "joint_owner"). rule.run accepts either, records the RL Gym's, and fills the table's
   `party_role` input in the table's own words; the grader compares the two names as one role.
2. #114.2: the grader sees what the agent wrote: the bank's end state keeps the collections the agent writes to whole
   (the agent's reads keep the read scope).
3. #114.3: an item the agent asks for, named by the party id it sees, matches the answer's item on the native id.
4. #115: a row whose inputs the agent cannot read under the read scope is neither expected nor graded.

Fixtures only (no model, database, network or Docker). Nothing here is an answer."""

import importlib
import json
import shutil
import sys

import pytest
from test_bank_environment_case_parties import BACKEND, MODULES, SERVICE

from anvil.rlgym.catalog import rule_studio_zen
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import compiler, party_roles, read_scope, service, trace_grade
from anvil.rlgym.zen_grading.library import GradedRule
from anvil.rlgym.zen_grading.rule_service import RuleService

# --- 1. party role names (#114.1) ---------------------------------------------------------------------------------


def test_role_names_either_way_name_one_role():
    assert party_roles.canonical("primary") == "applicant"
    assert party_roles.canonical("joint") == "joint_owner"
    assert party_roles.canonical("minor") == "minor"
    assert party_roles.same("primary", "applicant") and party_roles.same("joint_owner", "joint")
    assert not party_roles.same("primary", "joint_owner") and not party_roles.same(None, "applicant")
    allowed = ["primary", "joint", "minor", "custodian"]
    assert party_roles.table_value("applicant", allowed) == "primary"
    assert party_roles.table_value("joint_owner", allowed) == "joint"
    assert party_roles.table_value("minor", allowed) == "minor"
    assert party_roles.table_value("applicant", None) == "applicant"  # a table in the RL Gym's own words


@pytest.fixture(autouse=True)
def offline_image(monkeypatch):
    monkeypatch.setattr(rule_studio_zen, "engine",
                        lambda: {"id": "gorules-zen", "version": "1.0.0", "image": "sha256:" + "a" * 64})


def _role_table():
    rule = GradedRule("R-OWNER-DATA", 1, "R-OWNER-DATA", "party", "case",
                      {"fact": "party_role", "op": "in", "value": ["primary", "joint"]},
                      {"fact": "owner_data_complete", "op": "eq", "value": True}, None, "", None)
    key, node = rule.key, compiler.table(rule)[0]
    return {key: jcs_sha256(compiler.jdm([node]))}, {key: node}


def _stand_in_zen(seen):
    """Passes only when the table gets its own words ("primary" / "joint") for party_role, as the compiled table does."""
    def invoke(command, payload, timeout):
        job = json.loads(payload)
        [inputs] = job["inputs"]
        seen.append(inputs)
        nid = job["trace_node"]
        status, row = ("satisfied", 0) if inputs.get("party_role") in ("primary", "joint") else ("not_applicable", 3)
        return 0, json.dumps({"results": [{"result": {nid: status},
                                           "zen_trace": {"id": nid, "traceData": {"index": row}}}]}), ""
    return invoke


def _request(role, inputs, party="C-EXT-1"):
    return {"episode_id": "ep", "tool": "rule.run", "request": {
        "step": "2", "rule": "R-OWNER-DATA@1", "party": {"id": party, "role": role}, "inputs": inputs}}


@pytest.mark.parametrize(("role", "inputs"), [
    ("applicant", {"owner_data_complete": True}),                           # party_role left out
    ("applicant", {"owner_data_complete": True, "party_role": "primary"}),  # the case's own name
    ("primary", {"owner_data_complete": True}),                             # the party named in the case's words
    ("joint", {"owner_data_complete": True, "party_role": "joint_owner"}),
])
def test_rule_run_takes_either_name_and_fills_the_tables_own_words(role, inputs):
    seen = []
    runner = RuleService("ep", *_role_table(), invoke=_stand_in_zen(seen),
                         input_values={"party_role": ["primary", "joint", "minor", "custodian"]},
                         party_aliases={"C-EXT-1": "1473"})
    reply = runner.request(_request(role, inputs))
    assert reply["result"] == "pass", reply
    [trace] = runner.traces().values()
    assert trace["party"] == {"id": "1473", "role": party_roles.canonical(role)}
    assert trace["inputs"]["party_role"] == party_roles.table_value(trace["party"]["role"], ["primary", "joint"])
    assert seen[0]["party_role"] in ("primary", "joint")
    assert runner.party_aliases() == {"C-EXT-1": "1473"}


def test_rule_run_still_refuses_another_role_and_unknown_roles():
    runner = RuleService("ep", *_role_table(), invoke=_stand_in_zen([]),
                         input_values={"party_role": ["primary", "joint", "minor", "custodian"]})
    clash = runner.request(_request("applicant", {"owner_data_complete": True, "party_role": "minor"}))
    assert clash["refused"] == "bad_inputs" and "party_role must equal" in clash["message"]
    assert runner.request(_request("spouse", {"owner_data_complete": True}))["refused"] == "bad_inputs"
    assert runner.traces() == {}


def _answer(rows, items=(), actions=()):
    return {"schema": trace_grade.ANSWER_SCHEMA, "case_id": "APP-1", "rules": list(rows),
            "missing_items": list(items), "required_actions": list(actions)}


def _row(rule="R-OWNER-DATA@1", party=("1473", "applicant"), inputs=None, n=1, step="2"):
    return {"step": step, "rule": rule, "party": {"id": party[0], "role": party[1]}, "kind": "case",
            "applies": True, "answer_evaluation": f"A-APP-1-{n:03d}", "expected_result": "pass",
            "expected_inputs": inputs if inputs is not None else {"party_role": "primary",
                                                                   "owner_data_complete": True}}


def _trace(role_value, party_role="applicant"):
    return {"evaluation_id": "E-ep-1", "episode_id": "ep", "seq": 1, "step": "2", "rule": "R-OWNER-DATA@1",
            "party": {"id": "1473", "role": party_role}, "result": "pass", "matched_row": 1,
            "inputs": {"party_role": role_value, "owner_data_complete": True}}


@pytest.mark.parametrize("given", ["primary", "applicant"])
def test_grader_compares_party_role_names_as_one_role(given):
    graded = trace_grade.grade(_answer([_row()]), [_trace(given)], {"episode_id": "ep", "actions": []},
                               steps=["2"])
    [step] = graded["steps"]
    assert [r["rule"] for r in step["rules_called"]["right"]] == ["R-OWNER-DATA@1"]
    assert not step["rules_called"].get("wrong")


# --- 2. the agent's own writes in the end state (#114.2) -----------------------------------------------------------


@pytest.fixture
def server(tmp_path, monkeypatch):
    for name in ("server.py", "reads.py", "routing.py", "fineract.py", "query_views.py"):
        shutil.copyfile(SERVICE / name, tmp_path / name)
    shutil.copyfile(BACKEND / "src/anvil/rlgym/content_hash.py", tmp_path / "content_hash.py")
    (tmp_path / "sqlquery.py").touch()
    catalogs = tmp_path / "catalogs"
    catalogs.mkdir()
    shutil.copyfile(BACKEND / "tests/fixtures/bank_environment/application-review-policy-read.v6.json",
                    catalogs / "curated.v6.json")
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


def _fields(*names):
    return [{"name": name, "type": "string"} for name in names]


def test_end_state_keeps_the_agents_written_collections_whole_and_cuts_the_rest(server):
    bank = server.Bank({"catalog_id": "synthetic-bank@1", "catalog_version": 6, "fineract_url": "http://tenant",
                        "tenant": "t", "username": "u", "password": "p"})
    case = {"case_id": "APP-1", "application_id": "APP-1", "subject_party_id": "P-1", "case_type": "individual",
            "clock_now": "2026-12-21T00:00:00", "opened_on": "2026-12-03"}
    policy = next(t for t in json.loads((BACKEND / "tests/fixtures/bank_environment/"
                                          "application-review-policy-read.v6.json").read_text())["tools"]
                  if t["tool_id"] == "policy.read")
    reset_spec = {"deployment": {"engine_id": server.ENGINE_ID}, "operations": [{
        "tool_id": "policy.read", "operation_id": "policy.read", "effect": "read",
        "input_schema": {"type": "object", "additionalProperties": False, "required": [],
                         "properties": {p["name"]: p["schema"] for p in policy["parameters"]}}}]}
    # The episode's spec as the grader's end state reads it: its schema and a write operation (the fixture catalog
    # has no write tools, so the reset runs on its read and the spec is then the full one).
    spec = {**reset_spec,
            "schema": {"collections": [
                {"name": "case", "fields": _fields("case_id", "application_id", "subject_party_id")},
                {"name": "rating_proposals", "fields": _fields("proposal_id", "case_id", "proposed_rating")},
                {"name": "notes", "fields": _fields("note_id", "case_id", "kept", "cut")},
            ]},
            "operations": [*reset_spec["operations"],
                           {"tool_id": "rating.propose", "operation_id": "rating.propose", "effect": "write",
                            "collections": ["rating_proposals"],
                            "input_schema": {"type": "object", "properties": {}}}]}
    rows = [("case", case), ("notes", {"note_id": "n1", "case_id": "APP-1", "kept": "k", "cut": "c"})]
    bank.rows.executemany("INSERT INTO records VALUES (?, ?)", [(name, json.dumps(row)) for name, row in rows])
    bank.rows.commit()
    bank.rows.execute("SAVEPOINT episode")
    body = {"subject": {"collection": "case", "id_field": "case_id", "id": "APP-1"}, "collections": {}}
    digest = server.content_sha256
    bank.reset({"environment_spec": {"body": reset_spec, "sha256": digest(reset_spec)},
                "case": {"id": "APP-1", "body": body, "sha256": digest(body)},
                "read_scope": ["env.notes.kept", "env.library_policies.rule_id"]})
    bank.spec = spec
    bank.rows.execute("INSERT INTO records VALUES (?, ?)", ("rating_proposals", json.dumps(
        {"proposal_id": "p1", "case_id": "APP-1", "proposed_rating": "high"})))
    state = bank.state()["collections"]
    assert state["rating_proposals"] == [{"proposal_id": "p1", "case_id": "APP-1", "proposed_rating": "high"}]
    assert state["notes"] == [{"kept": "k"}]
    assert "case" not in state  # neither written by the agent nor in the read scope
    assert bank.read_scope == frozenset({"env.notes.kept", "env.library_policies.rule_id"})  # reads keep the scope


# --- 3. items asked for by the id the agent sees (#114.3) -------------------------------------------------------


def test_items_asked_for_match_the_agents_party_id_through_the_case_aliases():
    item = {"id": "expiry_date", "rule": "R-ID-EXPIRY@2", "party": {"id": "1469", "role": "applicant"}, "step": "3"}
    named = [{"id": "expiry_date", "rule": "R-ID-EXPIRY@2", "party_id": "C0DFCAEE5EC"}]
    assert trace_grade._path2([item], named)["missing"] == [item]  # before: external id against the native id
    matched = trace_grade._path2([item], named, {"C0DFCAEE5EC": "1469"})
    assert matched == {"right": [item], "missing": [], "extra": []}
    assert trace_grade._path2([item], [{**named[0], "party_id": "C-OTHER"}], {"C0DFCAEE5EC": "1469"})["missing"]
    episode = trace_grade.episode_from_trace({"party_aliases": {"C0DFCAEE5EC": "1469"}}, {}, {"steps": []})
    assert episode["party_aliases"] == {"C0DFCAEE5EC": "1469"}


# --- 4. rows the agent cannot read (#115) ----------------------------------------------------------------------


FMAP = {"party": {"collection": "m_client", "key": "id", "links": {"m_client_address": "client_id"}},
        "facts": {
            "date_of_birth": {"from": "expr", "expr": {"first": {
                "test": {"in": [{"field": "id"}, {"values": "m_savings_account.client_id"}]},
                "values": "m_client.date_of_birth"}}},
            "address_type": {"from": "expr", "party": True, "expr": {"first": {
                "where": {"address_type_id": "residential"}, "values": "m_client_address.m_address.address_line_1"}}},
            "tin_kind": {"from": "expr", "expr": {"first": {"values": "m_client.legal_form_enum"}}},
            "process": {"from": "expr", "expr": {"exists": {"rows": "env__case", "where": {"trigger": "scheduled"}}}},
            "owner_ok": {"from": "expression", "expression": "facts.address_type and facts.date_of_birth"},
        }}
SCOPE = ["public.m_client.date_of_birth", "public.m_address.country_id", "public.m_client_identifier.document_type_id"]
OPERATIONS = [{"tool_id": "application.read", "effect": "read", "output_schema": {"properties": {
    "tin_kind": {"x-source": "public.m_client_identifier.document_type_id"},
    "customer_type": {"x-source": "public.m_client.legal_form_enum"}}}},
    {"tool_id": "rating.propose", "effect": "write", "output_schema": {"properties": {
        "address_type": {"x-source": "public.m_client_address.address_type_id"}}}}]


def test_unreadable_facts_are_the_bank_values_the_scope_leaves_out():
    served = read_scope.served_fields(OPERATIONS, SCOPE)
    assert served == ["tin_kind"]
    assert read_scope.unreadable_facts(FMAP, SCOPE, served) == {
        "address_type": ["public.m_address.address_line_1", "public.m_client_address.address_type_id"],
        "owner_ok": ["facts.address_type"],
    }
    # A read serving the fact by name is what makes tin_kind readable; without it, its own source is out of scope.
    assert read_scope.unreadable_facts(FMAP, SCOPE)["tin_kind"] == ["public.m_client.legal_form_enum"]
    # The whole bank in scope: nothing is left out.
    assert read_scope.unreadable_facts(FMAP, SCOPE + [
        "public.m_address.address_line_1", "public.m_client_address.address_type_id",
        "public.m_client.legal_form_enum"]) == {}


def test_rows_with_unreadable_inputs_drop_with_their_items_and_action_support():
    rows = [_row("R-ADDR@1", inputs={"address_type": "street"}, n=1),
            _row("R-DOB@1", inputs={"date_of_birth": "1970-01-01"}, n=2)]
    items = [{"id": "address_type", "rule": "R-ADDR@1", "party": rows[0]["party"], "step": "2"}]
    actions = [{"action": "case.decide", "rests_on": ["A-APP-1-001", "A-APP-1-002"]},
               {"action": "review.request", "rests_on": ["A-APP-1-001"]}]
    kept, dropped = read_scope.drop_unreadable(_answer(rows, items, actions), {"address_type": ["x"]})
    assert [r["rule"] for r in kept["rules"]] == ["R-DOB@1"]
    assert [(r["rule"], r["unreadable_inputs"]) for r in dropped] == [("R-ADDR@1", ["address_type"])]
    assert kept["missing_items"] == [] and kept["ungraded_missing_items"] == items
    assert kept["required_actions"] == [{"action": "case.decide", "rests_on": ["A-APP-1-002"]}]
    # Naming an item of a dropped row is neither right nor extra.
    assert trace_grade._path2([], [{"id": "address_type", "rule": "R-ADDR@1"}], None,
                              kept["ungraded_missing_items"]) == {"right": [], "missing": [], "extra": []}
    assert read_scope.drop_unreadable(_answer(rows), {}) == (_answer(rows), [])


def test_grading_leaves_out_unreadable_rows_only_for_an_episode_sealed_with_its_scope():
    answer = _answer([_row("R-ADDR@1", inputs={"address_type": "street"})])
    same, none = service._readable_answer(answer, FMAP, {})
    assert same is answer and none == []
    trace = {"read_scope": {"paths": SCOPE, "served_fields": ["tin_kind"]}}
    graded, lines = service._readable_answer(answer, FMAP, trace)
    assert graded["rules"] == []
    assert lines == [{"step": "2", "rule": "R-ADDR@1", "party": {"id": "1473", "role": "applicant"},
                      "reason": "not scored: the agent cannot read address_type under the read scope (#115)"}]
