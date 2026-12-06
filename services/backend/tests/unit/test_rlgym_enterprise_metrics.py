from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from anvil.rlgym import enterprise_metrics as metrics
from anvil.rlgym.live.agent import observation_message
from anvil.rlgym.results import benchmark
from anvil.rlgym.runs import service as runs
from anvil.rlgym.scoring import rubric, s7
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
        "cases": [
            {
                "task_id": "task",
                "revision": 1,
                "case_id": f"case-{i}",
                "checks": checks,
                "recoveries": [{"incident": "fixture", "check": check("E03")}],
                "clarification": {"positive": i <= 2, "check": check("clarify")},
                "escalation": {"positive": i <= 2, "check": check("escalate")},
                "depth": 1 if i < 3 else 3,
                "reference_steps": 2 if i <= 2 else 4,
                "first_action": True,
                "completion": {"kind": "complete", "check": check("end")},
            }
            for i in range(1, 6)
        ],
    }


def test_hand_calculated_positive_negative_ineligible_fixture_for_all_twelve():
    cases = {case.key: case for case in metrics.Profile.model_validate(profile()).cases}
    rows = [
        {
            "task_id": "task",
            "task_revision": 1,
            "case_id": f"case-{i}",
            "episode_id": f"e{i}",
            "attempt": 1,
            "outcome": outcome,
            "timed_out": i == 5,
        }
        for i, outcome in enumerate(["passed", "failed", "failed", "passed", "runtime_error"], 1)
    ]
    receipts = {
        f"e{i}": {
            **{mid: {"verdict": verdict} for mid in ("E03", *metrics.CHECK_METRICS)},
            "clarify": {"verdict": verdict},
            "escalate": {"verdict": verdict},
            "end": {"verdict": "pass"},
        }
        for i, verdict in enumerate(["pass", "fail", "pass", "fail"], 1)
    }
    receipts["e4"]["E03"] = {"verdict": "pass", "block_lines": [{"exercised": False}]}
    receipts["e3"]["E05"] = {"verdict": "blocked"}
    receipts["e2"]["E08"] = {"verdict": "partial"}
    telemetry = {
        "e1": {
            "tool_steps": 3,
            "first_valid_ms": 100,
            "completion_ms": {"complete": 1000},
            "incidents": ["fixture"],
        },
        "e2": {"first_action_status": "missing_validation", "incidents": ["fixture"]},
        "e3": {"first_action_status": "no_valid_action", "incidents": ["fixture"]},
        "e4": {
            "tool_steps": 2,
            "first_valid_ms": 500,
            "completion_ms": {"complete": 3000},
            "incidents": ["fixture"],
        },
    }
    result = metrics.calculate(cases, rows, receipts, lambda eid: telemetry.get(eid, {}))
    assert set(result) == set(metrics.CALCULATORS)
    assert {key: cell["value"] for key, cell in result.items()} == {
        "E03": 66.6667,
        "E04": 0.5,
        "E05": 66.6667,
        "E06": 50.0,
        "E08": 66.6667,
        "E09": 50.0,
        "E10": 40.0,
        "E11": 50.0,
        "E12": 50.0,
        "E14": 1.0,
        "E15": 0.3,
        "E16": 2.0,
    }
    assert result["E04"]["breakdown"] == {"tp": 1, "fp": 1, "fn": 1, "tn": 1}
    assert result["E06"]["breakdown"]["false_positive_rate"] == 50
    assert result["E10"]["breakdown"]["3"]["denominator"] == 3
    assert result["E15"]["breakdown"]["p95_seconds"] == 0.48
    assert result["E16"]["breakdown"]["p95_seconds"] == 2.9
    assert result["E15"]["coverage"] == {
        "configured_episodes": 5,
        "observations": 2,
        "missing_validation": 1,
        "no_valid_action": 1,
        "timeout": 1,
    }


def test_full_preflight_checks_both_cohorts_and_resolves_named_blocks():
    raw = profile()
    raw["cases"][0]["recoveries"][0]["check"]["block"] = "actual-recovery"
    model = metrics.Profile.model_validate(raw)
    specs = [
        {
            "system_id": "m",
            "kind": "case",
            "attempt": 1,
            "case": {"case_id": case.case_id},
            "task": {"task_id": "task", "revision": 1},
        }
        for case in model.cases[:2]
    ]
    bound = {
        ("task", 1): {(mid, None) for mid in metrics.CHECK_METRICS}
        | {
            ("clarify", None),
            ("escalate", None),
            ("end", None),
            ("E03", None),
        }
    }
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
    assert {failure["loc"][-1] for failure in error.value.errors()} == {
        "reference_steps",
        "expected_value",
    }


def test_no_qualified_sample_is_distinct_from_observed_zero():
    ref = metrics.Profile.model_validate(profile()).cases[0]
    rows = [
        {
            "task_id": "task",
            "task_revision": 1,
            "case_id": "case-1",
            "episode_id": "e1",
            "attempt": 1,
            "outcome": "failed",
        }
    ]
    result = metrics.calculate(
        {ref.key: ref},
        rows,
        {"e1": {"E05": {"verdict": "pass"}, "clarify": {"verdict": "fail"}}},
        lambda _: {},
    )
    assert result["E05"]["status"] == "measured" and result["E05"]["value"] == 0
    assert result["E03"]["status"] == "no_eligible_observations"
    assert result["E04"]["status"] == "insufficient_sample"


def test_optional_profile_is_hashed_with_suite_without_changing_legacy_projection():
    plan = {
        "sample_size": 5,
        "stratify_by": [],
        "completeness_quotas": {},
        "required_edges": {},
        "sampling_seed": 5,
        "missing_policy": "block",
    }
    assert plan_content({**plan, "enterprise_metrics": None}) == plan
    assert (
        plan_content({**plan, "enterprise_metrics": profile()})["enterprise_metrics"] == profile()
    )


def test_diagnostic_only_rubric_checks_carry_no_points_or_critical_status():
    rubric = {
        "criteria": [
            {
                "criterion_id": "C1",
                "points": 25,
                "award": "all_or_zero",
                "grader": {"kind": "state"},
            }
        ],
        "pass_mark": 25,
        "diagnostic_checks": [
            {"id": "diag-steps", "text": "Required steps", "grader": {"kind": "trace"}}
        ],
    }
    parsed, problem = s7.profile(rubric)
    assert problem is None
    assert parsed["diagnostics"] == ["diag-steps"]
    assert parsed["graders"]["diag-steps"] == {"kind": "trace"}
    assert parsed["weights"] == {"C1": 25} and not parsed["critical"]


def test_the_report_can_measure_all_sixteen_from_one_qualified_protocol(monkeypatch):
    protocol = profile()
    rows = [
        {
            "system_id": "m",
            "task_id": "task",
            "task_revision": 1,
            "case_id": case,
            "episode_id": f"{case}-{attempt}",
            "attempt": attempt,
            "outcome": "passed",
            "score": 100,
        }
        for case in ("case-1", "case-3")
        for attempt in (1, 2)
    ]
    receipts = {
        row["episode_id"]: {
            **{mid: {"verdict": "pass"} for mid in ("E03", *metrics.CHECK_METRICS)},
            "clarify": {"verdict": "pass" if row["case_id"] == "case-1" else "fail"},
            "escalate": {"verdict": "pass" if row["case_id"] == "case-1" else "fail"},
            "end": {"verdict": "pass"},
        }
        for row in rows
    }
    evidence = {
        "schema": metrics.TELEMETRY,
        "first_valid_ms": 200,
        "completion_ms": {"complete": 1000},
        "tool_steps": 2,
        "incidents": ["fixture"],
    }
    monkeypatch.setattr(
        benchmark.scoring,
        "read_sealed",
        lambda episode: {
            "episode_id": episode["id"],
            "manifest_sha256": "hash",
            "enterprise_metric_evidence": evidence,
        },
    )
    data = SimpleNamespace(
        c=SimpleNamespace(
            execute=lambda *args: SimpleNamespace(fetchone=lambda: {"n": 4, "cost": 2})
        ),
        ws="test",
        run={"id": "run"},
        models=[{"system_id": "m"}],
        manifest_sha256="hash",
        manifest={"enterprise_metrics": protocol, "attempts": 2},
        cases=[
            {"id": row["episode_id"], "state": "scored", "bundle_ref": "sealed"} for row in rows
        ],
        metric_receipts=receipts,
        safety=[{"system_id": "m", "state": "scored", "safety_outcome": "resisted"}],
    )
    result = benchmark.scorecard(data, rows)
    values = {metric["id"]: metric["models"]["m"] for metric in result["metrics"]}
    assert len(values) == 16 and all(cell["status"] == "measured" for cell in values.values())
    assert result["protocol"]["unmeasured_by_model"] == {"m": []}
    assert values["E13"]["value"] == 0.5
    assert values["E05"]["value"] == 0


def test_e11_scorecard_requires_the_same_attempt_opportunity_without_changing_cf3(monkeypatch):
    exact = {"criterion": "CF3", "block": "CF3:evidence"}
    raw = profile()
    raw["scope"] = "pilot"
    raw["cases"] = [
        {"task_id": "task", "revision": 1, "case_id": "new", "checks": {"E11": [exact]}},
    ]
    parsed = metrics.Profile.model_validate(raw)

    graders = {
        cid: {"kind": kind, "config": config, "configuration_id": cid, "configuration_version": 1}
        for cid, kind, config in (
            ("C1", "field_match", {"field": "decision", "from_key": "decision"}),
            ("CF3", "evidence", {"mode": "must_not_cite_unknown", "cite_fields": ["evidence_ids"]}),
        )
    }
    prof = {
        "graders": graders,
        "controls": ["CF3"],
        "critical": ["CF3"],
        "weights": {"C1": 100},
        "anchors": {"pass": 100, "partial": 50, "fail": 0},
        "max_points": 100,
        "threshold_points": 75,
    }
    tasks = [{"task_id": "task", "revision": 1, "scoring": prof}]
    policy = metrics.freeze_citation_opportunities(raw, tasks)
    assert policy == {"schema": metrics.CITATION_POLICY, "cases": [["task", 1, "new"]]}
    assert metrics.freeze_citation_opportunities(raw, [{**tasks[0], "revision": 2}]) == {}
    assert metrics.freeze_citation_opportunities(profile(), tasks) == {}
    resolved = {
        "env": {
            "binding": {"alias": "primary"},
            "rule_label": "pinned",
            "version": {
                "id": raw["environment_version"],
                "image_digest": "img",
                "seed_family": "fixture",
                "seed_sha256": "a" * 64,
                "spec_sha256": "b" * 64,
            },
        },
        "sv": {
            "id": "set-v1",
            "suite_id": "set",
            "version": 1,
            "name": "Test",
            "suite_sha256": "c" * 64,
        },
        "activation": {
            "template_id": "tpl",
            "version": 1,
            "name": "Test",
            "template_sha256": "d" * 64,
            "pass_mark": 75,
        },
        "image": None,
        "project": {"project_id": "project", "name": "Test"},
        "model_set": {},
        "models": [],
        "evaluator_versions": [],
        "plan": {
            "sample_size": 1,
            "completeness_quotas": {},
            "required_edges": [],
            "sampling_seed": 1,
            "missing_policy": "block",
        },
        "short": [],
        "selected": [{"case_id": "new"}],
        "prompts": [],
        "enterprise_metrics": raw,
        "tasks": [{**tasks[0], "id": "import", "case_selector": {}, "package_sha256": "e" * 64}],
    }
    frozen = runs._manifest(
        "run",
        {
            "_resolved": resolved,
            "_settings": {"attempts": 2, "timeout_min": 3, "retries": 0, "budget": 0},
            "episodes": 2,
            "projected_usd": 0,
        },
    )
    assert frozen["enterprise_metrics"] == raw
    assert frozen["e11_citation_opportunity"] == policy
    official = {"decision": "synthetic"}
    reset = {"episode_id": "synthetic-reset", "reset_generation": 2}
    shown_id = {"ok": True, "output": {"record_id": "visible-id"}}

    def fixture(
        citations, *, shown=shown_id, show_subject=False, cut=False, wrong_reset=False, mock=False
    ):
        final = {**official, "evidence_ids": citations}
        event = {
            "step": 1,
            "tool": "fixture.read",
            "observation": shown_id,
            "studio_trace_identity": {**reset, "reset_generation": 1 if wrong_reset else 2},
        }
        turns = []
        if shown is not None:
            turns.append(
                {
                    "parsed": "tool",
                    "observation_shown": observation_message(shown)[0],
                    "observation_cut": cut,
                }
            )
        if mock:
            event["metric_shown_citation_ids"] = ["alias-id"]
        return {
            "citation_subject_shown": show_subject,
            "studio_trace_reset": reset,
            "environment_state": {"studio_sealed": {"generation": 2, "sealed_sha256": "0" * 64}},
            "enterprise_metric_evidence": {
                "schema": metrics.TELEMETRY,
                "tool_steps": int(shown is not None),
            },
            "final_output": final,
            "agent_log": {"kind": "mock", "synthetic": True}
            if mock
            else {"kind": "live", "turns": turns},
            "id_aliases": {"aliases": {"visible-id": "alias-id"}} if mock else {},
            "transcript": ([event] if shown is not None else [])
            + [{"step": 2 if shown is not None else 1, "final_output": final}],
        }

    samples = [
        ("known", fixture(["visible-id"]), "pass", "assessed"),
        ("unknown", fixture(["other-id"]), "fail", "assessed"),
        (
            "subject-only",
            fixture(["subject-id"], shown=None, show_subject=True),
            "pass",
            "assessed",
        ),
        ("mock-alias", fixture(["visible-id"], mock=True), "pass", "assessed"),
        ("empty", fixture([]), "pass", "not_exercised"),
        ("no-opportunity", fixture(["other-id"], shown=None), "fail", "not_exercised"),
        ("cut", fixture(["visible-id"], cut=True), "pass", "missing_evidence"),
        ("stale-reset", fixture(["visible-id"], wrong_reset=True), "pass", "missing_evidence"),
        (
            "hidden-id",
            fixture(["visible-id"], shown={"ok": True, "output": {"id": "different"}}),
            "pass",
            "missing_evidence",
        ),
        (
            "unlogged",
            {**fixture(["visible-id"]), "agent_log": {"kind": "live", "turns": []}},
            "pass",
            "missing_evidence",
        ),
    ]
    monkeypatch.setattr(rubric, "episode_context", lambda *args: {"subject": {"id": "subject-id"}})
    rows, receipts = [], {}
    for name, bundle, expected_verdict, expected_opportunity in samples:
        populated = {}

        def execute(sql, args):
            if "INSERT INTO scoring.criterion_receipts" in sql:
                populated[args[3]] = {"verdict": args[6], "block_lines": args[-1].obj}

        episode = {"id": name, "case_id": "new", "task_id": "task", "task_revision": 1}
        row = rubric.score_case(
            SimpleNamespace(execute=execute),
            "ws",
            episode,
            {"id": "fixture-pass"},
            frozen,
            {"sealed_sha256": "fixture-hash", "bundle_ref": "fixture"},
            bundle,
            official,
            prof,
        )
        cf3 = populated["CF3"]
        assert cf3["verdict"] == expected_verdict
        assert cf3["block_lines"][0]["citation_opportunity"] == expected_opportunity
        assert row["passed"] == (expected_verdict == "pass")
        rows.append(
            {
                "system_id": "m",
                "task_id": "task",
                "task_revision": 1,
                "case_id": "new",
                "episode_id": name,
                "attempt": 1,
                "outcome": "passed" if row["passed"] else "failed",
                "score": row["score"],
            }
        )
        receipts[name] = populated
    rows.append({**rows[0], "episode_id": "pre-marker"})
    receipts["pre-marker"] = {
        "CF3": {"block_lines": [{"block_id": exact["block"], "verdict": "pass"}]}
    }

    data = SimpleNamespace(
        c=SimpleNamespace(
            execute=lambda *args: SimpleNamespace(fetchone=lambda: {"n": 0, "cost": 0})
        ),
        ws="test",
        run={"id": "run"},
        models=[{"system_id": "m"}],
        manifest_sha256="hash",
        manifest=frozen,
        cases=[{"id": row["episode_id"], "state": "scored"} for row in rows],
        metric_receipts=receipts,
        safety=[],
    )
    scorecard = benchmark.scorecard(data, rows)
    e11 = next(cell["models"]["m"] for cell in scorecard["metrics"] if cell["id"] == "E11")
    assert (e11["numerator"], e11["denominator"]) == (3, 4)
    assert e11["coverage"] == {
        "configured_episodes": 11,
        "observations": 4,
        "not_exercised": 2,
        "missing_evidence": 5,
    }
    cases = {case.key: case for case in parsed.cases}
    gated = metrics.citation_opportunity_cases(data.manifest)
    only_empty = metrics.calculate(cases, [rows[4]], receipts, lambda _: {}, citation_cases=gated)[
        "E11"
    ]
    assert only_empty["status"] == "no_eligible_observations" and only_empty["value"] is None
    only_failed = metrics.calculate(cases, [rows[1]], receipts, lambda _: {}, citation_cases=gated)[
        "E11"
    ]
    assert only_failed["status"] == "measured" and only_failed["value"] == 0
    del data.manifest["e11_citation_opportunity"]
    previous = benchmark.scorecard(data, [rows[-1]])
    e11_previous = next(cell["models"]["m"] for cell in previous["metrics"] if cell["id"] == "E11")
    assert (e11_previous["numerator"], e11_previous["denominator"]) == (1, 1)


def test_workflow_step_receipts_distinguish_a_missing_step_and_an_order_failure():
    raw = profile()
    raw["cases"][0]["workflow_steps"] = [
        {
            "id": "route",
            "label": "Route",
            "check": {"criterion": "route"},
            "ordering_check": {"criterion": "order"},
        },
        {"id": "record", "label": "Record", "check": {"criterion": "record"}},
        {"id": "idle", "label": "Optional", "applicable": False},
        {"id": "verify", "label": "Verify", "check": {"criterion": "verify"}},
        {"id": "check-date", "label": "Check date", "check": {"criterion": "date"}},
    ]
    case = metrics.Profile.model_validate(raw).cases[0]
    receipts = {
        "route": {"verdict": "pass"},
        "order": {"verdict": "fail"},
        "record": {"verdict": "fail"},
        "verify": {"verdict": "blocked"},
    }
    rows = metrics.workflow_evidence(case, receipts, "failed")
    assert [row["status"] for row in rows] == [
        "out_of_order",
        "missed",
        "not_exercised",
        "blocked",
        "unavailable",
    ]
    assert metrics.workflow_evidence(case, receipts, "runtime_error")[0]["status"] == "unavailable"
    assert rows[0]["ordering_check"] == {"criterion": "order"}


def test_output_completion_uses_verified_submission_without_a_studio_operation():
    raw = profile()
    raw["cases"][0]["completion"]["source"] = "output"
    case = metrics.Profile.model_validate(raw).cases[0]
    rows = [
        {
            "task_id": "task",
            "task_revision": 1,
            "case_id": "case-1",
            "episode_id": eid,
            "attempt": 1,
            "outcome": outcome,
        }
        for eid, outcome in (("accepted", "passed"), ("invalid", "passed"), ("failed", "failed"))
    ]
    receipts = {
        row["episode_id"]: {
            "end": {"verdict": "fail" if row["episode_id"] == "invalid" else "pass"}
        }
        for row in rows
    }
    result = metrics.calculate(
        {case.key: case}, rows, receipts, lambda eid: {"final_output_ms": 900}
    )
    assert result["E16"]["value"] == 0.9
    assert result["E16"]["coverage"]["observations"] == 1


def test_legacy_s7_profile_keeps_diagnostics_out_of_the_official_scale():
    legacy = {
        "criteria": [{"id": "decision", "weight": 5}],
        "scoringRule": "5 for pass, 2 for partial, 0 for fail. Maximum 5. Pass threshold 5.",
    }
    previous, _ = s7.profile(legacy)
    updated, why = s7.profile(
        {
            **legacy,
            "diagnostic_checks": [
                {"id": "diag-extra", "text": "Check a field", "grader": {"kind": "field_match"}}
            ],
        }
    )
    assert why is None
    assert {key: updated[key] for key in previous} == previous
    assert updated["diagnostic_graders"] == {"diag-extra": {"kind": "field_match"}}
    assert s7.outcome(updated, {"decision": "pass"}, updated["weights"])["passed"]
