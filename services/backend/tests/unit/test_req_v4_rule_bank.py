from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from anvil.rlgym.catalog import dataset_proof, rule_bank, rule_studio
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256

SHAPE = {
    "party_id": "string", "status": "string",
    "subject": {"party_id": "string", "status": "string"},
    "evidence": [{"party_id": "string", "amount": "number"}],
}


def decision(field="matchesParty", expression='party_id == evidence[0].party_id'):
    nodes = [
        {"id": "input", "name": "Facts", "type": "inputNode", "position": {"x": 0, "y": 0}},
        {"id": "derive", "name": "Compare parties", "type": "expressionNode", "position": {"x": 1, "y": 0},
         "content": {"passThrough": True,
                     "expressions": [{"id": "e1", "key": "matchesParty", "value": expression}]}},
        {"id": "table", "name": "Check record", "type": "decisionTableNode", "position": {"x": 2, "y": 0},
         "content": {"hitPolicy": "first", "inputs": [{"id": "i", "name": "Match", "field": field}],
                     "outputs": [{"id": "o", "name": "Accept", "field": "accept"}],
                     "rules": [{"_id": "yes", "i": "true", "o": "true"}, {"_id": "no", "i": "", "o": "false"}]}},
        {"id": "output", "name": "Result", "type": "outputNode", "position": {"x": 3, "y": 0}},
    ]
    return {"nodes": nodes, "edges": [
        {"id": str(i), "sourceId": parent["id"], "targetId": node["id"], "type": "edge"}
        for i, (parent, node) in enumerate(zip(nodes, nodes[1:]))
    ]}


def draft(jdm):
    return {
        "jdm": jdm, "assumptions": [], "highlights": [], "missing": None,
        "examples": [
            {"name": name, "input": {
                "party_id": "sample", "status": "open",
                "subject": {"party_id": "sample", "status": "open"},
                "evidence": [{"party_id": party, "amount": amount}],
            }, "expected": {"accept": party == "sample"}}
            for name, party, amount in [("matching", "sample", 10), ("different", "another", 10),
                                         ("zero amount", "sample", 0)]
        ],
    }


def test_req_v4_d87_resolves_bank_fields_and_upstream_expression_dependencies():
    direct = decision("subject.status")
    assert rule_bank.bindings(direct, SHAPE) == ({("subject", "status")}, set())
    assert rule_bank.bindings(decision(), SHAPE) == (
        {("party_id",), ("evidence", "0", "party_id")}, set(),
    )
    counted = decision(expression='count(evidence, #.amount >= 10) > 0')
    assert rule_bank.bindings(counted, SHAPE) == ({("evidence",)}, set())
    wrong_field = decision("invented")
    assert rule_bank.bindings(wrong_field, SHAPE)[1] == {"invented"}
    wrong_expression = decision(expression="party_id == evidence[0].invented")
    assert rule_bank.bindings(wrong_expression, SHAPE)[1] == {"evidence[0].invented", "matchesParty"}
    assert rule_bank.bindings(decision(expression='count(evidence, #.invented) > 0'), SHAPE)[1] == {
        "#.invented", "matchesParty",
    }
    assert rule_bank.bindings(decision(expression="evidence[party_id].amount > 0"), SHAPE)[1]
    disconnected = decision()
    disconnected["edges"][1]["sourceId"] = "input"
    assert rule_bank.bindings(disconnected, SHAPE)[1] == {"matchesParty"}


def test_req_v4_d87_projects_only_canonical_fields_available_in_the_environment():
    spec = {"input": {"record_type": "case"}, "schema": {"collections": [
        {"name": "case", "fields": [{"name": "status"}, {"name": "invented"}]},
        {"name": "party", "fields": [{"name": "party_id"}]},
        {"name": "episode_work", "fields": [{"name": "note"}]},
    ]}}
    assert rule_bank.fact_shape("banking-canonical@4", spec) == {
        "status": "enum", "case": {"status": "enum"}, "party": [{"party_id": "string"}],
    }


def test_req_v4_d87_gets_the_fact_shape_from_the_arrived_release(monkeypatch):
    from anvil.rlgym.catalog import dataset_proof

    ctx = SimpleNamespace(c=object(), ws=uuid4())
    env = {"id": "fitted-environment"}

    def snapshot(connection, workspace, project, export):
        assert (connection, workspace, project, export) == (ctx.c, ctx.ws, "project", "export")
        return {"template": {"canonical_model": {"pack": "banking-canonical", "version": 4}}}, {}

    def fitted(context, release, *, allow_registered):
        assert context is ctx and release == "release" and allow_registered
        return env, []

    def registered_spec(connection, environment):
        assert connection is ctx.c and environment is env
        return {"input": {"record_type": "case"}, "schema": {"collections": [
            {"name": "case", "fields": [{"name": "subject_party_id"}]},
        ]}}

    monkeypatch.setattr(rule_studio.eval_readiness, "verified_snapshot", snapshot)
    monkeypatch.setattr(rule_studio.environment_readiness, "dataset_environment", fitted)
    monkeypatch.setattr(dataset_proof, "environment_spec", registered_spec)
    assert rule_studio.bank_shape(ctx, "project", {
        "export_sha256": "export", "template": {"release_id": "release"},
    }) == {"subject_party_id": "string", "case": {"subject_party_id": "string"}}


def test_registered_bank_rule_binds_and_proves_through_tools(monkeypatch):
    spec = {
        "input": {"record_type": "case"},
        "deployment": {"image_digest": "fixture-image"},
        "schema": {"collections": [{
            "name": "case", "primary_key": ["case_id"],
            "fields": [{"name": "case_id", "type": "string"}, {"name": "eligible", "type": "boolean"}],
        }]},
        "operations": [{
            "operation_id": "case.read", "effect": "read", "collections": ["case"],
            "input_schema": {"type": "object", "required": ["case_id"],
                             "properties": {"case_id": {"type": "string"}}},
        }],
    }
    environment = {"id": "registered-env", "spec_sha256": jcs_sha256(spec), "image_digest": "fixture-image",
                   "image_recipe": {"environment_service": {"catalog_id": "synthetic-bank@1"}}}
    pin = {"export_sha256": "export", "template": {"release_id": "release"}}
    kind = "fixture-kind"
    jdm = decision(expression="case.eligible")
    approval = {"id": "approved", "decision_sha256": "rule-hash", "draft": {"jdm": jdm},
                "receipt": {"real_bank": {"passed": True, "reason": None,
                                          "scope": {"export_sha256": "export", "case_kinds": [kind]},
                                          "environment_spec_sha256": jcs_sha256(spec)}}}
    source = {"reference": "rule", "source": {"text_sha256": "rule-text"}, "case_kinds": [kind]}
    compiled = {"template": {"canonical_model": {"pack": "synthetic-bank", "version": 1}}}
    ctx = SimpleNamespace(c=object(), ws=uuid4())
    monkeypatch.setattr(dataset_proof.registry, "registration_entry", lambda *_: {"spec": spec})
    monkeypatch.setattr(rule_studio.environment_readiness, "dataset_environment", lambda *_, **__: (environment, []))
    monkeypatch.setattr(rule_studio.eval_readiness, "verified_snapshot", lambda *_: (compiled, []))
    monkeypatch.setattr(dataset_proof.datasets, "project_pin", lambda *_: pin)
    monkeypatch.setattr(rule_studio, "source_rows", lambda *_: ("export", [source]))
    monkeypatch.setattr(rule_studio, "latest_approval", lambda *_: approval)
    monkeypatch.setattr(rule_studio, "registered", lambda *_: (jdm, {"image": "fixture-zen"}))
    assert rule_studio.bank_shape(ctx, "project", pin)["case"]["eligible"] == "boolean"
    verified_spec = dataset_proof.environment_spec(ctx.c, environment)
    _, approved, gaps, scopes = dataset_proof.rules(ctx, "project", spec=verified_spec, environment=environment)
    assert not gaps and approved["rule"][3] == {("case", "eligible")}

    row = {"case_id": "fixture-case", "eligible": True}
    subject = {"collection": "case", "id_field": "case_id", "id": row["case_id"]}
    block = {"case": {"body": {"subject": subject, "collections": {"case": [row]}}}}
    replayed = []

    def call(method, path, body):
        assert (method, path) == ("POST", "/step")
        assert body["action"] == {"operation_id": "case.read", "arguments": {"case_id": row["case_id"]}}
        replayed.append(body["reset_generation"])
        return {"status": 200, "body": {"observation": {"state": "completed",
                "output": {"collection": "case", "records": [row]}}}}

    def run(engine, model, inputs, **_):
        assert engine["image"] == "fixture-zen" and model == jdm
        return {"results": [{"result": {"accept": facts["case"]["eligible"]}, "trace": [{"row": 1}]}
                            for facts in inputs]}

    monkeypatch.setattr(dataset_proof.rule_studio_zen, "run", run)
    monkeypatch.setattr(dataset_proof, "reference_environment", lambda _: nullcontext(SimpleNamespace(call=call)))
    monkeypatch.setattr(dataset_proof.openenv, "_content_reset", lambda *_: (True, {"generation": 1}))
    entry, = dataset_proof.prove_cases(environment, verified_spec, [(row["case_id"], kind, block, {})],
                                       approved, gaps, scopes)
    assert replayed == [1]
    assert entry["proof_sha256"] and not entry["failures"]


def test_unregistered_bank_model_cannot_use_another_models_catalog():
    with pytest.raises(GymError, match="The release's Synthetic Bank schema is unavailable."):
        rule_bank.fact_shape("unknown-bank@1", {}, registered_model="synthetic-bank@1")
    with pytest.raises(GymError, match="The release's Synthetic Bank schema is unavailable."):
        rule_bank.fact_shape("unknown-bank@1", {})


def test_req_v4_d87_checks_examples_before_calling_zen(monkeypatch):
    example_draft = draft(decision())
    job = {"id": uuid4(), "state": "queued", "draft": None, "export_id": "export", "rule_sha256": "sha",
           "source": {"kind": "rule", "workspace": "fixture", "setup_field": "policy", "text": "Check",
                      "fact_shape": SHAPE, "case_kinds": ["review"]}}
    monkeypatch.setattr(rule_studio, "_progress", lambda *_: None)

    def authoring(path, body, key, timeout):
        assert body["fact_shape"] == SHAPE and body["case_kinds"] == ["review"]
        assert set(body) == {"export_sha256", "workspace", "kind", "field", "text", "text_sha256",
                             "fact_shape", "case_kinds", "bank_values"}
        return {"draft": example_draft}

    calls = []

    def check_vectors(manifest, jdm, examples):
        calls.append(examples)
        assert jdm == example_draft["jdm"]
        return {"passed": True, "compile_error": None}

    monkeypatch.setattr(rule_studio, "_authoring_post", authoring)
    monkeypatch.setattr(rule_studio.rule_studio_zen, "engine", lambda: {"image": "offline"})
    monkeypatch.setattr(rule_studio.rule_studio_zen, "check_vectors", check_vectors)
    monkeypatch.setattr(rule_studio.rule_bank_check, "check", lambda *_: {"passed": True, "reason": None})
    def load_bank():
        return 0, [], "spec"

    assert rule_studio._advance(job, load_bank)[2]["passed"]
    assert calls == [example_draft["examples"]]
    invalid = deepcopy(example_draft)
    invalid["examples"][0]["input"]["matchesParty"] = True
    receipt = rule_studio._advance({**job, "draft": invalid}, load_bank)[2]
    assert not receipt["passed"] and "Use bank fields in boundary examples: matchesParty" == receipt["reason"]
    assert len(calls) == 1


@pytest.mark.parametrize("approved_by", [None, "Past reviewer"])
def test_req_i4_d87_refuses_approval_and_offers_retry_for_an_unbound_legacy_draft(monkeypatch, approved_by):
    export, project = "export", "fixture-project"
    pin = {"export_sha256": export}
    row = {"source": {"text_sha256": "text"}, "reference": "rule", "case_kinds": ["review"]}
    latest = {"id": uuid4(), "approved_by": approved_by, "draft": draft(decision("invented")),
              "receipt": {"passed": True}, "decision_sha256": "original"}
    ctx = SimpleNamespace(c=object(), ws=uuid4())
    monkeypatch.setattr(rule_studio.eval_readiness, "_project", lambda *_: pin)
    monkeypatch.setattr(rule_studio.datasets, "project_pin", lambda *_: pin)
    monkeypatch.setattr(rule_studio, "source_rows", lambda *_: (export, [deepcopy(row)]))
    monkeypatch.setattr(rule_studio, "_selected", lambda *_: (export, row, latest))
    monkeypatch.setattr(rule_studio, "_active", lambda *_: None)
    monkeypatch.setattr(rule_studio, "_latest", lambda *_: latest)
    monkeypatch.setattr(rule_studio, "latest_approval", lambda *_, **__: latest)
    monkeypatch.setattr(rule_studio, "bank_shape", lambda *_: SHAPE)
    monkeypatch.setattr(rule_studio, "require_writable_project", lambda *_: None)
    monkeypatch.setattr(rule_studio, "_enqueue", lambda *args, **_: args[-2:])
    original = deepcopy(latest)
    result, = rule_studio.status(ctx, project)["rules"]
    assert result["status"] == "Blocked"
    assert result["gap"] == "These facts are not in the bank: invented"
    with pytest.raises(GymError, match=result["gap"]):
        rule_studio.act(ctx, project, "approve", {}, "approval")
    assert rule_studio.act(ctx, project, "convert", {}, "retry") == ("convert", SHAPE)
    corrected = draft(decision())
    monkeypatch.setattr(rule_studio, "_enqueue", lambda _, p, e, r, draft, action, shape, **_kwargs: draft)
    assert rule_studio.act(ctx, project, "save", {
        "jdm": corrected["jdm"], "examples": corrected["examples"],
    }, "editor") == corrected
    assert latest == original
