from anvil.rlgym.v3.observed_checks import RecordedChecks


def proposed(*fields):
    return {
        "check_id": "scope",
        "value": "observed",
        "facts_used": list(fields),
        "clauses": ["REC-SCOPE"],
        "confidence": 1,
    }


def recorder():
    domain = {
        "actions": {
            "check:scope": {
                "effect_class": "CHECK",
                "target": "scope",
                "fields": ["case.id", "document.sections"],
            }
        }
    }
    checks = RecordedChecks("case", "1", domain)
    checks.accepted_plan({"version": 1, "steps": [{"action": "check:scope"}]})
    return checks


def test_req_i5_failed_or_unobserved_reads_cannot_ground_a_check():
    checks = recorder()
    checks.require_observed_evidence()
    checks.record_observed_facts({"case.id": {}})
    failed = checks.submit(proposed("case.id", "document.sections"))
    assert not failed["ok"] and "Required evidence is missing" in failed["notices"][0]
    assert not checks.results()
    assert not checks.metric_chronology()[0]
    checks.record_observed_facts({"document.sections": {}})
    assert checks.submit(proposed("case.id", "document.sections"))["ok"]
    assert not checks.submit(proposed("case.id", "Failed read: environment timeout"))["ok"]
    assert checks.results() == [proposed("case.id", "document.sections")]
    assert len(checks.metric_chronology()[0]) == 1


def test_req_i5_scoping_preserves_scripted_recording():
    checks = recorder()
    assert checks.submit(proposed("case.id"))["ok"]
