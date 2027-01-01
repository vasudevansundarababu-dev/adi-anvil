from types import SimpleNamespace

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3.fixture_faults import compare, mutate
from anvil.rlgym.v3.grade import GradedCase
from anvil.rlgym.v3.plan_validate import FixtureExecution


def test_req_v2_fixture_fault_reseals_only_the_mutated_trace():
    trace = {"check_results": [{"check_id": "sample", "value": True}]}
    execution = FixtureExecution("case", "attempt", jcs_sha256(trace), {}, {}, {}, (), ())
    fixture = SimpleNamespace(trace=trace, execution=execution, review_actions_by_check={})
    fault = mutate(fixture, {"id": "sample"}, "wrong_value")
    assert trace["check_results"][0]["value"] is True
    assert fault.trace["check_results"][0]["value"] is False
    assert fault.execution.trace_sha256 == jcs_sha256(fault.trace)
    assert fault.execution.events == execution.events


def test_req_v2_fault_isolation_reports_collateral_check_changes():
    trace = {"check_results": [{"check_id": "sample", "value": True}]}
    execution = FixtureExecution("case", "attempt", jcs_sha256(trace), {}, {}, {}, (), ())
    fault = mutate(
        SimpleNamespace(trace=trace, execution=execution, review_actions_by_check={}),
        {"id": "sample"},
        "wrong_value",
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
    assert measured["expected_dependent_checks"] == []
    assert measured["unexpected_changed_checks"] == ["other"]


def test_req_v2_fault_accepts_only_collateral_reachable_in_compiled_domain():
    def action(requires, adds, deletes=()):
        return {"requires": list(requires), "adds": list(adds), "deletes": list(deletes)}

    domain = {
        "actions": {
            "check:sample": action((), ("source-present",), ("review-hold",)),
            "prepare": action(("source-present",), ("prepared",)),
            "check:dependent": action(("prepared",), ()),
            "review:independent": action(("not review-hold",), ()),
            "check:review": action((), ()),
            "check:other": action(("different-source",), ()),
        }
    }
    trace = {"check_results": [{"check_id": "sample", "value": True}]}
    execution = FixtureExecution("case", "attempt", jcs_sha256(trace), {}, domain, {}, (), ())
    fixture = SimpleNamespace(
        trace=trace,
        execution=execution,
        review_actions_by_check={"check:review": ["review:independent"]},
    )
    fault = mutate(fixture, {"id": "sample"}, "wrong_value")

    def receipt(**changes):
        values = dict.fromkeys(("sample", "dependent", "review", "other"), "PASS") | changes
        return GradedCase(
            {
                "case": {"status": "scored"},
                "checks": [{"check_id": key, "verdict": value} for key, value in values.items()],
            },
            {},
        )

    observed = compare(
        fault, receipt(), receipt(sample="WRONG", dependent="SKIPPED", review="WRONG")
    )
    assert observed["isolated"]
    assert (
        observed["expected_dependent_checks"]
        == observed["other_changed_checks"]
        == [
            "dependent",
            "review",
        ]
    )
    unrelated = compare(fault, receipt(), receipt(sample="WRONG", other="SKIPPED"))
    assert not unrelated["isolated"]
    assert unrelated["unexpected_changed_checks"] == ["other"]


def test_req_v2_bad_citation_preserves_the_fact_shared_by_independent_checks():
    fact = {"field": "shared", "value": True, "citation": {"call_id": "read", "locator": "/shared"}}
    trace = {
        "calls": [{"call_id": "read"}, {"call_id": "unrelated"}],
        "facts": [fact],
        "check_results": [
            {"check_id": "target", "value": True, "facts_used": ["shared"]},
            {"check_id": "other", "value": True, "facts_used": ["shared"]},
        ],
    }
    execution = FixtureExecution("case", "attempt", jcs_sha256(trace), {}, {}, {}, (), ())
    fixture = SimpleNamespace(trace=trace, execution=execution, review_actions_by_check={})
    fault = mutate(fixture, {"id": "target"}, "right_value_wrong_citation")
    assert fault.trace["facts"][0] == fact
    assert fault.trace["check_results"][1] == trace["check_results"][1]
    target = fault.trace["check_results"][0]
    assert target["value"] is True
    assert target["facts_used"][-1] == fault.trace["facts"][-1]["field"]
    assert fault.trace["facts"][-1]["citation"]["call_id"] == "unrelated"


def test_req_v2_fault_isolation_discloses_workflow_wide_judgment_credit_loss():
    from anvil.rlgym.v3.fixture_faults import _whole_plan_skill_loss

    before = {
        "verdict": "PASS",
        "path": {"order": "pass"},
        "skills": ["plan_order", "judgement_decision"],
    }
    after = {**before, "skills": ["plan_order"]}
    assert _whole_plan_skill_loss(before, after)
    assert not _whole_plan_skill_loss(before, {**after, "verdict": "WRONG"})
    assert not _whole_plan_skill_loss(before, {**after, "skills": []})
    assert not _whole_plan_skill_loss(before, {**after, "path": {"order": "fail"}})
