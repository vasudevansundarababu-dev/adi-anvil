import json
from copy import deepcopy
from uuid import uuid4

import pytest

from anvil.rlgym.catalog import eval_readiness, rule_studio, rule_studio_zen
from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs, jcs_sha256


def test_req_v4_rule_studio_resolves_only_the_confirmed_setup_text():
    need = {"id": "policy", "kind": "rule", "rule_ref": "kind"}
    items = [{"evaluator_id": 1, "reference": "kind"} for _ in range(2)]
    value = {
        "section_or_clause": "2",
        "document": {
            "name": "Policy",
            "sections": [
                {"number": "1", "text": "Earlier clause"},
                {"number": "2", "text": "At the threshold, request review."},
            ],
        },
    }
    entries = {"policy": {"declaration": jcs_sha256(need), "value": value}}
    eval_readiness.resolve_rules(items, [need], entries, include_text=True)
    assert items[0]["source"]["text"] == value["document"]["sections"][1]["text"]
    assert items[0]["source"]["text_sha256"] == items[1]["source"]["text_sha256"]
    value["document"]["sections"].append(deepcopy(value["document"]["sections"][-1]))
    blocked = [{"evaluator_id": 1, "reference": "kind"}]
    eval_readiness.resolve_rules(blocked, [need], entries, include_text=True)
    assert blocked[0]["status"] == "Blocked"
    assert "uniquely" in blocked[0]["gap"]


def test_req_v4_rule_studio_uses_offline_pinned_zen_and_reports_trace():
    manifest = {"id": "gorules-zen", "version": "1.0.0", "image": "sha256:" + "a" * 64}
    jdm = {"nodes": [{"type": "decisionTableNode"}], "edges": []}

    def invoke(args, data, timeout):
        assert args[args.index("--network") + 1] == "none"
        assert "--read-only" in args and "--pull=never" in args
        assert manifest["image"] in args
        assert json.loads(data) == {"jdm": jcs(jdm), "inputs": [{"total": 10}]}
        line = {"result": {"review": True}, "trace": [{"node": "Threshold", "id": "t", "row": 1}]}
        return 0, json.dumps({"results": [line]}).encode(), b""

    vector = {"name": "exact threshold", "input": {"total": 10}, "expected": {"review": True}}
    checks = rule_studio_zen.check_vectors(manifest, jdm, [vector], invoke=invoke)
    assert checks["passed"]
    assert checks["examples"][0]["trace"][0]["row"] == 1
    wrong = {**vector, "expected": {"review": 1}}
    assert not rule_studio_zen.check_vectors(manifest, jdm, [wrong], invoke=invoke)["passed"]


def test_req_i4_rule_studio_grading_rejects_tampered_registered_json(monkeypatch):
    draft = {"nodes": [], "edges": []}
    digest = jcs_sha256(draft)
    row = {
        "draft": {"jdm": draft},
        "decision_sha256": digest,
        "registered_sha256": digest,
        "receipt": {"engine": "sha256:" + "a" * 64},
    }

    class Query:
        def execute(self, sql, params):
            assert "action='approved'" in sql
            return self

        def fetchone(self):
            return row

    monkeypatch.setattr(rule_studio_zen, "engine", lambda: {"image": row["receipt"]["engine"]})
    assert rule_studio.registered(Query(), uuid4(), uuid4(), "source", digest)[0] == draft
    row["draft"] = {"jdm": {**draft, "edges": [{"id": "changed"}]}}
    with pytest.raises(GymError, match="does not match the suite pin"):
        rule_studio.registered(Query(), uuid4(), uuid4(), "source", digest)
