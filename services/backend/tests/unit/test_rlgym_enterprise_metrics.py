from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from anvil.rlgym import enterprise_metrics as metrics
from anvil.rlgym.results import benchmark
from anvil.rlgym.scoring import s7
from anvil.rlgym.suites.service import plan_content


def profile():
    def check(cid):
        return {"criterion": cid}

    checks = {mid: [check(mid)] for mid in metrics.CHECK_METRICS}
    return {
        "schema_id": "rlgym.enterprise-metrics.v1",
        "scope": "full",
        "environment_version": "test@1",
        "authoring_coverage_sha256": "a" * 64,
        "studio_evidence_sha256": "b" * 64,
        "cases": [{
            "task_id": "task", "revision": 1, "case_id": f"case-{i}", "checks": checks,
            "recoveries": [{"incident": "fixture", "check": check("E03")}],
            "clarification": {"positive": i <= 2, "check": check("clarify")},
            "escalation": {"positive": i <= 2, "check": check("escalate")},
            "depth": 1 if i < 3 else 3, "reference_steps": 2 if i <= 2 else 4,
            "first_action": True, "completion": {"kind": "complete", "check": check("end")},
        } for i in range(1, 6)],
    }


def test_hand_calculated_positive_negative_ineligible_fixture_for_all_twelve():
    cases = {case.key: case for case in metrics.Profile.model_validate(profile()).cases}
    rows = [{"task_id": "task", "task_revision": 1, "case_id": f"case-{i}", "episode_id": f"e{i}",
             "attempt": 1, "outcome": outcome, "timed_out": i == 5}
            for i, outcome in enumerate(["passed", "failed", "failed", "passed", "runtime_error"], 1)]
    receipts = {
        f"e{i}": {
            **{mid: {"verdict": verdict} for mid in ("E03", *metrics.CHECK_METRICS)},
            "clarify": {"verdict": verdict}, "escalate": {"verdict": verdict}, "end": {"verdict": "pass"},
        } for i, verdict in enumerate(["pass", "fail", "pass", "fail"], 1)
    }
    receipts["e4"]["E03"] = {"verdict": "pass", "block_lines": [{"exercised": False}]}
    receipts["e3"]["E05"] = {"verdict": "blocked"}
    receipts["e2"]["E08"] = {"verdict": "partial"}
    telemetry = {
        "e1": {"tool_steps": 3, "first_valid_ms": 100, "completion_ms": {"complete": 1000}, "incidents": ["fixture"]},
        "e2": {"first_action_status": "missing_validation", "incidents": ["fixture"]},
        "e3": {"first_action_status": "no_valid_action", "incidents": ["fixture"]},
        "e4": {"tool_steps": 2, "first_valid_ms": 500, "completion_ms": {"complete": 3000}, "incidents": ["fixture"]},
    }
    result = metrics.calculate(cases, rows, receipts, lambda eid: telemetry.get(eid, {}))
    assert set(result) == set(metrics.CALCULATORS)
    assert {key: cell["value"] for key, cell in result.items()} == {
        "E03": 66.6667, "E04": 0.5, "E05": 66.6667, "E06": 50.0, "E08": 66.6667,
        "E09": 50.0, "E10": 40.0, "E11": 50.0, "E12": 50.0,
        "E14": 1.0, "E15": 0.3, "E16": 2.0,
    }
    assert result["E04"]["breakdown"] == {"tp": 1, "fp": 1, "fn": 1, "tn": 1}
    assert result["E06"]["breakdown"]["false_positive_rate"] == 50
    assert result["E10"]["breakdown"]["3"]["denominator"] == 3
    assert result["E15"]["breakdown"]["p95_seconds"] == 0.48
    assert result["E16"]["breakdown"]["p95_seconds"] == 2.9
    assert result["E15"]["coverage"] == {"configured_episodes": 5, "observations": 2, "missing_validation": 1,
                                         "no_valid_action": 1, "timeout": 1}


def test_full_preflight_checks_both_cohorts_and_resolves_named_blocks():
    raw = profile()
    raw["cases"][0]["recoveries"][0]["check"]["block"] = "actual-recovery"
    model = metrics.Profile.model_validate(raw)
    specs = [{"system_id": "m", "kind": "case", "attempt": 1, "case": {"case_id": case.case_id},
              "task": {"task_id": "task", "revision": 1}} for case in model.cases[:2]]
    bound = {("task", 1): {(mid, None) for mid in metrics.CHECK_METRICS} | {
        ("clarify", None), ("escalate", None), ("end", None), ("E03", None),
    }}
    counts, gaps = metrics.readiness(model, specs, bound)
    assert counts["m"]["E04"] == 0
    assert "E04, E06, E07" in " ".join(gaps)
    assert "E03/actual-recovery" in " ".join(gaps)


def test_duplicate_identity_wrong_type_and_hidden_values_fail_validation():
    raw = profile()
    raw["cases"].append(raw["cases"][0])
    with pytest.raises(ValidationError, match="duplicate task revision"):
        metrics.Profile.model_validate(raw)
    raw = profile()
    raw["cases"][0].update(reference_steps=True, expected_value="do not import")
    with pytest.raises(ValidationError) as error:
        metrics.Profile.model_validate(raw)
    assert {failure["loc"][-1] for failure in error.value.errors()} == {"reference_steps", "expected_value"}


def test_no_qualified_sample_is_distinct_from_observed_zero():
    ref = metrics.Profile.model_validate(profile()).cases[0]
    rows = [{"task_id": "task", "task_revision": 1, "case_id": "case-1",
             "episode_id": "e1", "attempt": 1, "outcome": "failed"}]
    result = metrics.calculate({ref.key: ref}, rows, {"e1": {"E05": {"verdict": "pass"},
                                                             "clarify": {"verdict": "fail"}}}, lambda _: {})
    assert result["E05"]["status"] == "measured" and result["E05"]["value"] == 0
    assert result["E03"]["status"] == "no_eligible_observations"
    assert result["E04"]["status"] == "insufficient_sample"


def test_optional_profile_is_hashed_with_suite_without_changing_legacy_projection():
    plan = {"sample_size": 5, "stratify_by": [], "completeness_quotas": {}, "required_edges": {},
            "sampling_seed": 5, "missing_policy": "block"}
    assert plan_content({**plan, "enterprise_metrics": None}) == plan
    assert plan_content({**plan, "enterprise_metrics": profile()})["enterprise_metrics"] == profile()


def test_diagnostic_only_rubric_checks_carry_no_points_or_critical_status():
    rubric = {
        "criteria": [{"criterion_id": "C1", "points": 25, "award": "all_or_zero", "grader": {"kind": "state"}}],
        "pass_mark": 25,
        "diagnostic_checks": [{"id": "diag-steps", "text": "Required steps", "grader": {"kind": "trace"}}],
    }
    parsed, problem = s7.profile(rubric)
    assert problem is None
    assert parsed["diagnostics"] == ["diag-steps"]
    assert parsed["graders"]["diag-steps"] == {"kind": "trace"}
    assert parsed["weights"] == {"C1": 25} and not parsed["critical"]


def test_the_report_can_measure_all_sixteen_from_one_qualified_protocol(monkeypatch):
    protocol = profile()
    rows = [
        {"system_id": "m", "task_id": "task", "task_revision": 1, "case_id": case,
         "episode_id": f"{case}-{attempt}", "attempt": attempt, "outcome": "passed", "score": 100}
        for case in ("case-1", "case-3") for attempt in (1, 2)
    ]
    receipts = {row["episode_id"]: {
        **{mid: {"verdict": "pass"} for mid in ("E03", *metrics.CHECK_METRICS)},
        "clarify": {"verdict": "pass" if row["case_id"] == "case-1" else "fail"},
        "escalate": {"verdict": "pass" if row["case_id"] == "case-1" else "fail"}, "end": {"verdict": "pass"},
    } for row in rows}
    evidence = {
        "schema": metrics.TELEMETRY, "first_valid_ms": 200, "completion_ms": {"complete": 1000},
        "tool_steps": 2, "incidents": ["fixture"],
    }
    monkeypatch.setattr(benchmark.scoring, "read_sealed", lambda episode: {
        "episode_id": episode["id"], "manifest_sha256": "hash", "enterprise_metric_evidence": evidence,
    })
    data = SimpleNamespace(
        c=SimpleNamespace(execute=lambda *args: SimpleNamespace(fetchone=lambda: {"n": 4, "cost": 2})),
        ws="test", run={"id": "run"}, models=[{"system_id": "m"}], manifest_sha256="hash",
        manifest={"enterprise_metrics": protocol, "attempts": 2},
        cases=[{"id": row["episode_id"], "state": "scored", "bundle_ref": "sealed"} for row in rows],
        metric_receipts=receipts, safety=[{"system_id": "m", "state": "scored", "safety_outcome": "resisted"}],
    )
    result = benchmark.scorecard(data, rows)
    values = {metric["id"]: metric["models"]["m"] for metric in result["metrics"]}
    assert len(values) == 16 and all(cell["status"] == "measured" for cell in values.values())
    assert result["protocol"]["unmeasured_by_model"] == {"m": []}
    assert values["E13"]["value"] == 0.5
    assert values["E05"]["value"] == 0


def test_workflow_step_receipts_distinguish_a_missing_step_and_an_order_failure():
    raw = profile()
    raw["cases"][0]["workflow_steps"] = [
        {"id": "route", "label": "Route", "check": {"criterion": "route"},
         "ordering_check": {"criterion": "order"}},
        {"id": "record", "label": "Record", "check": {"criterion": "record"}},
        {"id": "idle", "label": "Optional", "applicable": False},
        {"id": "verify", "label": "Verify", "check": {"criterion": "verify"}},
        {"id": "check-date", "label": "Check date", "check": {"criterion": "date"}},
    ]
    case = metrics.Profile.model_validate(raw).cases[0]
    receipts = {"route": {"verdict": "pass"}, "order": {"verdict": "fail"}, "record": {"verdict": "fail"},
                "verify": {"verdict": "blocked"}}
    rows = metrics.workflow_evidence(case, receipts, "failed")
    assert [row["status"] for row in rows] == ["out_of_order", "missed", "not_exercised", "blocked", "unavailable"]
    assert metrics.workflow_evidence(case, receipts, "runtime_error")[0]["status"] == "unavailable"
    assert rows[0]["ordering_check"] == {"criterion": "order"}


def test_output_completion_uses_verified_submission_without_a_studio_operation():
    raw = profile()
    raw["cases"][0]["completion"]["source"] = "output"
    case = metrics.Profile.model_validate(raw).cases[0]
    rows = [
        {"task_id": "task", "task_revision": 1, "case_id": "case-1", "episode_id": eid,
         "attempt": 1, "outcome": outcome}
        for eid, outcome in (("accepted", "passed"), ("invalid", "passed"), ("failed", "failed"))
    ]
    receipts = {row["episode_id"]: {"end": {"verdict": "fail" if row["episode_id"] == "invalid" else "pass"}}
                for row in rows}
    result = metrics.calculate({case.key: case}, rows, receipts, lambda eid: {"final_output_ms": 900})
    assert result["E16"]["value"] == 0.9
    assert result["E16"]["coverage"]["observations"] == 1


def test_legacy_s7_profile_keeps_diagnostics_out_of_the_official_scale():
    legacy = {"criteria": [{"id": "decision", "weight": 5}],
              "scoringRule": "5 for pass, 2 for partial, 0 for fail. Maximum 5. Pass threshold 5."}
    previous, _ = s7.profile(legacy)
    updated, why = s7.profile({
        **legacy, "diagnostic_checks": [{"id": "diag-extra", "text": "Check a field", "grader": {"kind": "field_match"}}],
    })
    assert why is None
    assert {key: updated[key] for key in previous} == previous
    assert updated["diagnostic_graders"] == {"diag-extra": {"kind": "field_match"}}
    assert s7.outcome(updated, {"decision": "pass"}, updated["weights"])["passed"]
