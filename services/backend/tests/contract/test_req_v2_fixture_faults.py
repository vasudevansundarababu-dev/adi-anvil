from types import SimpleNamespace

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.fixture_faults import compare, mutate
from anvil.rlgym.v3.grade import GradedCase
from anvil.rlgym.v3.plan_validate import FixtureExecution


def test_req_v2_fixture_fault_reseals_only_the_mutated_trace():
    trace = {"check_results": [{"check_id": "sample", "value": True}]}
    execution = FixtureExecution("case", "attempt", jcs_sha256(trace), {}, {}, {}, (), ())
    fixture = SimpleNamespace(trace=trace, execution=execution)
    fault = mutate(fixture, {"id": "sample"}, "wrong_value")
    assert trace["check_results"][0]["value"] is True
    assert fault.trace["check_results"][0]["value"] is False
    assert fault.execution.trace_sha256 == jcs_sha256(fault.trace)
    assert fault.execution.events == execution.events


def test_req_v2_fault_isolation_reports_collateral_check_changes():
    trace = {"check_results": [{"check_id": "sample", "value": True}]}
    execution = FixtureExecution("case", "attempt", jcs_sha256(trace), {}, {}, {}, (), ())
    fault = mutate(
        SimpleNamespace(trace=trace, execution=execution), {"id": "sample"}, "wrong_value"
    )
    baseline = GradedCase(
        {
            "checks": [
                {"check_id": "sample", "verdict": "PASS"},
                {"check_id": "other", "verdict": "PASS"},
            ]
        },
        {},
    )
    candidate = GradedCase(
        {
            "case": {"status": "scored"},
            "checks": [
                {"check_id": "sample", "verdict": "WRONG"},
                {"check_id": "other", "verdict": "SKIPPED"},
            ],
        },
        {},
    )
    measured = compare(fault, baseline, candidate)
    assert measured["actual"] == measured["expected"] == "WRONG"
    assert not measured["isolated"]
    assert measured["other_changed_checks"] == ["other"]
