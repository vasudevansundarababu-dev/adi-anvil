import json
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from zen_grading_fixture import zen_available

from anvil.rlgym.catalog import bank_snapshot, datasets
from anvil.rlgym.common import Actor, GymError
from anvil.rlgym.zen_grading import compiler, library, phase_f, service


def eq(name, value):
    return {"fact": name, "op": "eq", "value": value}


def test_labelled_checker_matches_fixture_verdict_and_reports_agent_obligation():
    assert zen_available()
    case_rule = library.GradedRule("R-READY", 1, "", "case", "case", None, eq("ready", True), None, "", None)
    action = library.GradedRule("R-NOTE", 1, "", "case", "action", eq("review", True),
                                eq("noted", True), None, "", None)
    rules = [case_rule, action]
    model = compiler.jdm([compiler.table(rule)[0] for rule in rules])
    doc = {"project": "fixture", "background": {"ready": False, "noted": True}, "cases": [
        {"id": "case-1", "verdict": "Hold", "facts": {"ready": False, "review": True}, "remove": ["noted"]},
        {"id": "case-2", "verdict": "Proceed", "background": {"ready": True}, "facts": {"review": False}},
    ]}
    assert phase_f.check_labelled(doc, rules, frozenset(), model, service.zen_runner()) == [
        {"id": "case-1", "owner_verdict": "Hold", "case_rules_failing": ["R-READY"],
         "action_rules_that_apply": ["R-NOTE"]},
        {"id": "case-2", "owner_verdict": "Proceed", "case_rules_failing": [], "action_rules_that_apply": []},
    ]


def test_snapshot_sidecars_are_verified_and_private_to_review_and_calibration(tmp_path, monkeypatch):
    snapshot = tmp_path / "snapshot"
    labelled_path = "labels/labelled/fixture-cases.json"
    label_doc = {"schema_version": "adi.bank-dataset.labels.v1", "cases": {
        "demo": {"labels": {"truth_fixture_flag": {"value": True, "recipe": "hidden_design"}}},
    }}
    sidecar = {"project": "fixture", "background": {"ready": True}, "cases": [
        {"id": "case-1", "facts": {"ready": False}, "verdict": "Hold"},
        {"id": "case-2", "facts": {"ready": True}, "verdict": "Proceed"},
    ]}
    manifest = {
        "schema_version": bank_snapshot.SCHEMA, "publication_id": "fixture", "bank_revision": 1, "files": [],
        "leak_check": {"result": "pass", "hits": 0, "searched": ["tenant dump", "environment rows"]},
    }
    entries = {bank_snapshot.LABELS: label_doc, labelled_path: sidecar, "environment/env.fixture.jsonl": {}}
    for path, body in entries.items():
        file = snapshot / path
        file.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(body).encode()
        file.write_bytes(content)
        manifest["files"].append({"path": path, "bytes": len(content), "sha256": sha256(content).hexdigest()})
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    (snapshot / bank_snapshot.MANIFEST).write_bytes(encoded)
    monkeypatch.setenv("RLGYM_BANK_SNAPSHOT_ROOT", str(tmp_path))
    bank = {"release_id": "fixture", "revision": 1, datasets.SNAPSHOT_REFERENCE: snapshot.name,
            datasets.SNAPSHOT_DIGEST: sha256(encoded).hexdigest()}
    assert bank_snapshot.verify(bank) is None
    assert bank_snapshot.verify(bank, grading=True) == label_doc
    assert bank_snapshot.review_files(bank) == {labelled_path: sidecar}
    assert phase_f.calibration_cases(bank, "different-project", set()) == []
    assert phase_f.calibration_cases(bank, "fixture", {"case-2"}) == [
        {"case_id": "case-1", "facts": {"ready": False}, "right_answer": "Hold"},
    ]
    (snapshot / labelled_path).write_text("{}")
    with pytest.raises(GymError, match="failed verification"):
        bank_snapshot.review_files(bank)


def test_scenario_verdicts_come_from_zen_and_review_requires_a_person():
    assert zen_available()
    rule = library.GradedRule("R-READY", 1, "", "case", "case", None, eq("ready", True), None, "", None)
    files = {"labels/scenarios/catalog.json": {"use_cases": {"fixture": {"scenarios": [
        {"scenario_id": "known", "rule_id": "R-READY", "rule_key": rule.key, "title": "Ready"},
    ]}}}, "labels/scenarios/variations.json": [
        {"id": "clean", "asked_for": "known", "facts": {"ready": True}},
        {"id": "variation", "asked_for": "known", "facts": {"ready": False}},
        {"id": "candidate", "use_case": "fixture", "facts": {"ready": False}},
    ]}
    catalog, variations = phase_f._scenarios(files, [rule], compiler.jdm([compiler.table(rule)[0]]), service.zen_runner())
    assert [x["scenario_id"] for x in catalog] == ["known"]
    assert [x["verdict"] for x in variations] == ["clean", "variation", "candidate new scenario"]
    for kind, profile in [("service", "admin"), ("person", "rl_engineer")]:
        c = Mock()
        ctx = SimpleNamespace(c=c, actor=Actor("actor", kind, "Fixture actor", profile))
        with pytest.raises(GymError) as error:
            service.review_scenario(ctx, "fixture", {})
        assert error.value.code == "FORBIDDEN"
        c.execute.assert_not_called()
