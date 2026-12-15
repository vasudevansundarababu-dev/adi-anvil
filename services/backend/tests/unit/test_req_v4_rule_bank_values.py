from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from test_req_v4_rule_bank import decision, draft

from anvil.rlgym.catalog import dataset_proof, rule_bank_check, rule_studio
from anvil.rlgym.common import GymError

KINDS = ["review"]
SHAPE = {
    "entity_id": "string", "owner_role": "enum",
    "case": {"entity_id": "string", "owner_role": "enum"},
    "evidence": [{"code": "enum", "record_id": "string"}],
}
FACTS = [
    {**subject, "case": subject, "evidence": [{"code": "active", "record_id": f"SYN-REC-{index:05d}"}]}
    for index in range(30)
    for subject in [{"entity_id": f"SYN-BANK_ENTITY-{index % 2:05d}", "owner_role": None}]
]
SCOPE = {"export_sha256": "export", "case_kinds": KINDS}
ENGINE = {"image": "sha256:offline"}
BANK = 7, FACTS, "spec"


def evaluate(results, *, fires=True):
    def run(_manifest, _jdm, inputs, **_):
        assert inputs == FACTS
        return {"results": [
            {"result": result, "trace": [{"row": 1 if fires else None}]} for result in results
        ]}

    return run


@pytest.mark.parametrize("expression", [
    'case.entity_id == "NB-US"',
    '"NB-US" != entity_id',
    'entity_id in ["SYN-BANK_ENTITY-00000", "NB-US"]',
    'some(evidence, #.code == "missing-code")',
])
def test_req_v4_d88_compared_value_must_exist_in_bank(monkeypatch, expression):
    monkeypatch.setattr(rule_bank_check.rule_studio_zen, "run", evaluate([{"accept": True}] * 30))
    jdm = decision(expression=expression)
    assert not rule_bank_check.rule_bank.bindings(jdm, SHAPE)[1]
    receipt = rule_bank_check.check(ENGINE, jdm, SHAPE, BANK)
    assert not receipt["passed"]
    assert receipt["reason"].startswith("This value never occurs in the bank:")
    assert "the bank has:" in receipt["reason"]
    assert receipt["run"] == 30


def test_req_v4_d88_empty_field_and_table_literal_block(monkeypatch):
    monkeypatch.setattr(rule_bank_check.rule_studio_zen, "run", evaluate([{"accept": True}] * 30))
    jdm = decision("case.owner_role", expression="true")
    assert rule_bank_check.check(ENGINE, jdm, SHAPE, BANK)["reason"] == (
        "This field is empty in the bank: case.owner_role."
    )
    jdm = decision("matchesParty", expression="case.entity_id")
    jdm["nodes"][2]["content"]["rules"][0]["i"] = '"NB-US"'
    reason = rule_bank_check.check(ENGINE, jdm, SHAPE, BANK)["reason"]
    assert reason == ('This value never occurs in the bank: "NB-US" for case.entity_id, the bank has: '
                      '"SYN-BANK_ENTITY-00000", "SYN-BANK_ENTITY-00001".')


@pytest.mark.parametrize(("results", "fires", "reason"), [
    ([{}] * 30, False, "On 30 bank cases this rule always gives no decision."),
    ([{"accept": False}] * 30, True, 'On 30 bank cases this rule always gives {"accept":false}.'),
    ([{"accept": True}, {"accept": False}] * 15, True, None),
])
def test_req_v4_d88_checks_real_case_outputs_and_reports_counts(monkeypatch, results, fires, reason):
    monkeypatch.setattr(rule_bank_check.rule_studio_zen, "run", evaluate(results, fires=fires))
    jdm = decision(expression='entity_id == "SYN-BANK_ENTITY-00000"')
    checked = rule_bank_check.check(ENGINE, jdm, SHAPE, BANK)
    assert checked["passed"] == (reason is None)
    assert checked["reason"] == reason and checked["run"] == 30
    assert sum(row["count"] for row in checked["outputs"]) == 30
    if checked["passed"]:
        assert checked["outputs"] == [
            {"result": '{"accept":false}', "count": 15}, {"result": '{"accept":true}', "count": 15},
        ]


def scope_draft(code):
    jdm = decision(expression=f'case.entity_id == "{code}"')
    examples = [
        {"name": str(i), "input": {"case": {"entity_id": entity}}, "expected": {"accept": code == entity}}
        for i, entity in enumerate([code, "SYN-BANK_ENTITY-00001", "SYN-BANK_ENTITY-00002"])
    ]
    return {**draft(jdm), "examples": examples}


def test_req_i4_d88_old_approval_is_blocked_for_readiness_and_can_retry(monkeypatch):
    row = {"reference": "scope", "case_kinds": KINDS, "source": {"text_sha256": "digest"}}
    receipt = {"passed": True, "engine": ENGINE["image"]}
    latest = {
        "id": uuid4(), "approved_by": "Original reviewer", "draft": scope_draft("NB-US"),
        "receipt": receipt, "decision_sha256": "old-decision",
    }
    ctx = SimpleNamespace(c=None, ws=uuid4())
    original = deepcopy(latest)
    monkeypatch.setattr(rule_studio.eval_readiness, "_project", lambda *_: SCOPE)
    monkeypatch.setattr(rule_studio.datasets, "project_pin", lambda *_: SCOPE)
    monkeypatch.setattr(rule_studio, "source_rows", lambda *_: ("export", [deepcopy(row)]))
    monkeypatch.setattr(rule_studio, "_selected", lambda *_: ("export", row, latest))
    monkeypatch.setattr(rule_studio, "_active", lambda *_: None)
    monkeypatch.setattr(rule_studio, "_latest", lambda *_: latest)
    monkeypatch.setattr(rule_studio, "latest_approval", lambda *_, **__: latest)
    monkeypatch.setattr(rule_studio, "bank_shape", lambda *_, **__: SHAPE)
    monkeypatch.setattr(rule_studio, "require_writable_project", lambda *_: None)
    monkeypatch.setattr(rule_studio, "_enqueue", lambda *args, **_: args[-2])
    monkeypatch.setattr(rule_bank_check, "read", lambda *_, **__: BANK)
    monkeypatch.setattr(rule_studio.rule_studio_zen, "engine", lambda: ENGINE)
    monkeypatch.setattr(rule_studio.rule_studio_zen, "run", evaluate([{"accept": False}] * 30))
    result, = rule_studio.status(ctx, "project")["rules"]
    assert result["status"] == "Blocked"
    assert result["revision"]["approved_by"] == "Original reviewer"
    assert result["gap"].startswith('This value never occurs in the bank: "NB-US"')
    with pytest.raises(GymError, match=result["gap"]):
        rule_studio.act(ctx, "project", "approve", {}, "approval")
    assert rule_studio.act(ctx, "project", "convert", {}, "retry") == "convert"

    monkeypatch.setattr(rule_studio, "registered", lambda *_: (latest["draft"]["jdm"], ENGINE))
    _, approved, gaps, _ = dataset_proof.rules(ctx, "project")
    assert approved == {} and gaps == {"scope": result["gap"]}
    assert latest == original


def test_req_i5_d88_conversion_sends_only_value_sets_and_saves_real_case_summary(monkeypatch):
    proposed = scope_draft("SYN-BANK_ENTITY-00000")
    monkeypatch.setattr(rule_studio, "_progress", lambda *_: None)
    monkeypatch.setattr(rule_studio.rule_studio_zen, "engine", lambda: ENGINE)
    monkeypatch.setattr(rule_studio.rule_studio_zen, "check_vectors", lambda *_: {
        "passed": True, "compile_error": None,
    })
    monkeypatch.setattr(rule_studio.rule_studio_zen, "run", evaluate([{"accept": True}, {"accept": False}] * 15))

    def authoring(_path, body, _key, _timeout):
        assert set(body) == {"export_sha256", "workspace", "kind", "field", "text", "text_sha256",
                             "fact_shape", "case_kinds", "bank_values"}
        expected = {
            "count": 30, "distinct_count": 2, "values": ["SYN-BANK_ENTITY-00000", "SYN-BANK_ENTITY-00001"],
        }
        assert body["bank_values"] == {
            "entity_id": expected, "case.entity_id": expected,
            "owner_role": {"count": 0, "distinct_count": 0},
            "case.owner_role": {"count": 0, "distinct_count": 0},
            "evidence.*.code": {"count": 30, "distinct_count": 1, "values": ["active"]},
            "evidence.*.record_id": {"count": 30, "distinct_count": 30, "pattern": r"SYN\-REC\-[0-9]+"},
        }
        return {"draft": proposed}

    monkeypatch.setattr(rule_studio, "_authoring_post", authoring)
    job = {"id": uuid4(), "state": "queued", "draft": None, "export_id": "export", "rule_sha256": "digest",
           "source": {"kind": "scope", "workspace": "fixture", "setup_field": "rule", "text": "Check scope",
                      "fact_shape": SHAPE, "case_kinds": KINDS}}
    _, _, receipt = rule_studio._advance(job, lambda: BANK)
    assert receipt["passed"]
    assert receipt["real_bank"]["scope"] == SCOPE
    assert receipt["real_bank"]["run"] == 30
    assert receipt["real_bank"]["bank_revision"] == 7


def test_req_i5_d88_authoring_reason_reaches_rule_page(monkeypatch):
    class Client:
        def post(self, *_args, **_kwargs):
            return httpx.Response(502, json={"error": "RULE_DRAFT_UNAVAILABLE", "message": "Model stopped: MAX_TOKENS"})

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

    monkeypatch.setattr(rule_studio, "require_authoring_link", lambda: None)
    monkeypatch.setattr(rule_studio.integrations, "forge_url", lambda: "http://fixture.invalid")
    monkeypatch.setattr(rule_studio.integrations, "_headers", lambda *_, **__: {})
    monkeypatch.setattr(rule_studio.httpx, "Client", lambda **_: Client())
    with pytest.raises(GymError, match="Authoring: Model stopped: MAX_TOKENS"):
        rule_studio._authoring_post("rule-drafts", {}, "key", 1)
