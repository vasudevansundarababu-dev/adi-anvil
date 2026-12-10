import json
import os
import subprocess
import sys

import pytest

from anvil.rlgym.v3 import observed_checks, typed_checks

TEMPLATE = {
    "key": "aml-uc1",
    "version": 3,
    "sha256": "0711d661a3886afc776652d8892b993f7fdaeefc151486eac3580b9b7e0a7fd4",
}
DOMAIN = {
    "actions": {
        "check:trigger": {
            "effect_class": "CHECK",
            "target": "trigger",
            "fields": ["alert.scenario_code", "case.clock_now"],
        },
    }
}


@pytest.mark.parametrize("old_contract", [False, True])
def test_typed_check_contract_belongs_to_the_loaded_package(tmp_path, old_contract):
    root = tmp_path / "older-runtime"
    if old_contract:
        wrong_pack = root / "contracts/domain-packs/typed-check-submissions.json"
        wrong_pack.parent.mkdir(parents=True)
        wrong_pack.write_text(
            json.dumps({TEMPLATE["key"]: {**TEMPLATE, "version": "3", "checks": {}}})
        )
    script = (
        "from anvil.rlgym.v3 import typed_checks; "
        f"checks = typed_checks.for_template({TEMPLATE!r}); "
        "assert checks['trigger']['type'] == 'boolean'"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        env={
            "ANVIL_ROOT": str(root),
            "ANVIL_ENV": "local",
            "WEB_ORIGIN": "http://127.0.0.1:3202",
            "PYTHONPATH": os.pathsep.join(sys.path),
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_form_and_citation_equivalence_never_supply_omitted_fields():
    recorder = observed_checks.RecordedChecks("case", "1", DOMAIN)
    recorder.require_observed_evidence()
    recorder.use_typed_checks(typed_checks.for_template(TEMPLATE))
    recorder.accepted_plan({"version": 1, "steps": [{"action": "check:trigger"}]})
    recorder.record_observed_facts({"alert.scenario_code": {}, "case.clock_now": {}})
    claim = {
        "check_id": "trigger",
        "value": {"trigger": "met"},
        "facts_used": [
            "alert.scenario_code",
        ],
        "clauses": ["SOP"],
        "confidence": 1,
    }
    rejected = recorder.submit(claim)
    assert not rejected["ok"] and "case.clock_now" in " ".join(rejected["notices"])
    assert not recorder.results()
    claim["facts_used"].append({"field": "case.clock_now"})
    assert recorder.submit(claim)["ok"]
    assert recorder.results()[0]["value"] is True
    assert recorder.results()[0]["facts_used"] == ["alert.scenario_code", "case.clock_now"]
    assert (
        recorder.normalizations()[0]["raw_sha256"]
        != recorder.normalizations()[0]["canonical_sha256"]
    )


def test_wrong_results_and_ambiguous_or_missing_content_are_distinct():
    spec = typed_checks.for_template(TEMPLATE)
    assert (
        typed_checks.value(spec["cohort-escalation"], {"escalation_clause_applies": True}) is True
    )
    assert (
        typed_checks.value(spec["trigger"], {"trigger": "met", "result": "trigger_not_met"})
        is typed_checks.MISSING
    )
    assert (
        typed_checks.value(spec["cohort-gap"], {"customer_id": "customer-a"})
        is typed_checks.MISSING
    )
    assert typed_checks.value(spec["overlap"], {"overlap": []}) == []
    assert not typed_checks.for_template({**TEMPLATE, "sha256": "0" * 64})


def test_ambiguity_missing_records_and_non_equivalent_facts_are_rejected():
    spec = typed_checks.for_template(TEMPLATE)
    assert (
        typed_checks.value(spec["explanation"], "supported; concern remains: unresolved records")
        is typed_checks.MISSING
    )
    assert (
        typed_checks.value(
            spec["overlap"],
            {"value": [{"id": "one", "status": 1}], "overlap": [{"id": "one", "status": True}]},
        )
        is typed_checks.MISSING
    )
    assert (
        typed_checks.citation(
            "document outside-case",
            {"document.sections"},
            {("document", "case-local"): {"document.sections"}},
        )
        is None
    )
    assert (
        typed_checks.citation(
            "document case-local",
            {"document.sections"},
            {("document", "case-local"): {"document.sections"}},
        )
        == "document.sections"
    )
    assert typed_checks.citation("role label only", {"case.role", "user.role"}, {}) is None
