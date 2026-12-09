from types import SimpleNamespace
from uuid import UUID

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.v3 import dry_run, ordinary_rehearsal

HASH = "a" * 64
ACTIVATION = "00000000-0000-4000-a000-000000000001"
SUITE = "00000000-0000-4000-a000-000000000002"
REQUEST = {
    "dry_run": True,
    "project_id": "prj_pilot",
    "activation_id": ACTIVATION,
    "suite_version_id": SUITE,
    "suite_sha256": HASH,
    "release_sha256": HASH,
    "attempts": 4,
    "memory_snapshot": "none",
}


def test_req_p1_ordinary_saved_suite_dry_run_does_not_resolve_models_or_fixture(monkeypatch):
    from anvil.rlgym.projects import service as projects
    from anvil.rlgym.v3 import compiled_bundle, governed_run

    monkeypatch.setenv("ANVIL_LIVE_PROVIDERS_ENABLED", "false")
    monkeypatch.delenv("ANVIL_FIXTURE_MODE", raising=False)
    reference = {"template": {"bundle_sha256": HASH}, "release_sha256": HASH}
    project = {"config": {"authoring_export": reference}, "test_only": False}
    activation = {
        "activation_id": UUID(ACTIVATION),
        "bundle_sha256": HASH,
        "receipt": {"state": "active"},
    }
    monkeypatch.setattr(projects, "get_project_row", lambda *_: project)
    monkeypatch.setattr(projects, "project_compilation", lambda *_: activation)
    monkeypatch.setattr(compiled_bundle, "review_tables", lambda *_: {})
    calls = []

    def observe(*args, provider_free):
        assert provider_free and args[-1] == reference
        calls.append(args[2]["suite_version_id"])
        return {"suite_scope": {"bundle_sha256": HASH}}

    monkeypatch.setattr(governed_run, "release_inputs", observe)
    ctx = SimpleNamespace(c=None, ws="pilot")
    assert dry_run.admission(ctx, REQUEST)["passed"] and calls == [SUITE]
    assert not dry_run.admission(ctx, {**REQUEST, "authoring_fixture": {}})["passed"]
    project["test_only"] = True
    assert not dry_run.admission(ctx, REQUEST)["passed"]
    assert calls == [SUITE]


def test_req_p1_a130_replay_snapshot_uses_only_the_exact_grader_read(monkeypatch):
    from anvil.rlgym import integrations
    from anvil.rlgym.v3 import ordinary_rehearsal

    observed = []

    def read(artifact, digest):
        observed.append((artifact, digest))
        return {"collections": {}}

    monkeypatch.setattr(integrations, "studio_release_case_artifact", read)
    assert ordinary_rehearsal.load_query_snapshot(HASH) == {"collections": {}}
    assert observed == [("case-truth", HASH)]


def test_req_p1_a134_grade_without_native_receipt_never_reaches_database():
    from contextlib import nullcontext

    import pytest

    from anvil.rlgym.common import GymError
    from anvil.rlgym.v3 import ordinary_rehearsal
    from anvil.rlgym.v3.grade import GradedCase

    scope = {"cases": [{"case_id": "case-1"}]}
    check = {"_ordinary": {"suite": {}, "suite_scope": scope, "environment": {}, "attempts": 1}}
    forged = GradedCase({"case": {"status": "scored", "case_pass": True}, "checks": []}, {})
    with pytest.raises(GymError, match="exact sealed native evidence"):
        ordinary_rehearsal.store_receipt(
            SimpleNamespace(c=SimpleNamespace(transaction=nullcontext)),
            check,
            [
                {
                    "case_id": "case-1",
                    "attempt": 1,
                    "plan_sha256": HASH,
                    "studio_trace_sha256": HASH,
                    "tool_count": 2,
                    "_check_grade": forged,
                }
            ],
        )


def test_req_p1_a134_missing_or_duplicate_attempts_refuse_before_persistence():
    from contextlib import nullcontext

    import pytest

    from anvil.rlgym.common import GymError
    from anvil.rlgym.v3 import ordinary_rehearsal

    scope = {"cases": [{"case_id": "case-1"}]}
    check = {"_ordinary": {"suite": {}, "suite_scope": scope, "environment": {}, "attempts": 2}}
    ctx = SimpleNamespace(c=SimpleNamespace(transaction=nullcontext))
    row = {"case_id": "case-1", "attempt": 1}
    for rows in ([row], [row, row]):
        with pytest.raises(GymError, match="all exact saved-suite attempts in order"):
            ordinary_rehearsal.store_receipt(ctx, check, rows)


def test_req_p1_a133_scripted_actor_cannot_use_single_report_as_required_elements():
    from anvil.rlgym.v3 import observed_checks

    action = {"target": "narrative", "fields": ["report.narrative"]}
    binding = {"clauses": ["RPT-01"]}
    observed = {"report.narrative": "All elements appear in this historical prose."}
    assert (
        observed_checks.scripted_check(
            action,
            binding,
            {"kind": "field_match", "config": {"compare": "required_elements"}},
            observed,
        )
        is None
    )
    assert (
        observed_checks.scripted_check(
            action, binding, {"kind": "field_match", "config": {"compare": "exact"}}, observed
        )["value"]
        == observed["report.narrative"]
    )


def _metered_native_attempt():
    from anvil.rlgym.live import scripted_ledger
    from anvil.rlgym.plugins.contract import jcs_sha256

    case = SimpleNamespace(
        case_id="case-1",
        reset_digest="a" * 64,
        truth_digest="b" * 64,
        planning_problem_digest="c" * 64,
    )
    evidence = {
        "schema": "rlgym.ordinary-native-observation.v1",
        "case_id": case.case_id,
        "attempt": 1,
        "reset_digest": case.reset_digest,
        "reset_generation": 1,
        "episode_id": "native-1",
        "studio_trace_sha256": "d" * 64,
        "elapsed_native_ms": 12,
        "actor_tool_steps": 1,
        "sealed_calls": [{"sequence": 1}],
        "trace": None,
    }
    turns = tuple(
        scripted_ledger.ScriptedTurn(
            1, 1, 6, 7, 33, "e" * 64, "f" * 64, card, "Local pinned tokenizer", True
        )
        for card in scripted_ledger.PILOT_PRICE_CARDS.values()
    )
    timing = {
        "first_valid_ms": 12,
        "first_action_status": "recorded",
        "completion_ms": {"done": 33},
    }
    evidence["scripted_metering"] = {
        "turns_sha256": scripted_ledger.pin(turns),
        "timing_sha256": jcs_sha256(timing),
    }
    row = {
        **{
            key: evidence[key]
            for key in (
                "case_id",
                "attempt",
                "reset_digest",
                "reset_generation",
                "studio_trace_sha256",
            )
        },
        "truth_digest": case.truth_digest,
        "planning_problem_digest": case.planning_problem_digest,
        "tool_count": 1,
        "_native_evidence": evidence,
        "_native_evidence_sha256": jcs_sha256(evidence),
        "_scripted_turns": turns,
        "_scripted_timing": timing,
    }
    return {"manifest": SimpleNamespace(cases=[case])}, row


def test_req_g4_a134_exact_native_scripted_metering_is_admitted():
    inputs, row = _metered_native_attempt()
    ordinary_rehearsal._verified_attempts(inputs, [row])


@pytest.mark.parametrize(
    "tamper", ["clock", "turns", "unbound", "no_native", "malformed", "drop_timing"]
)
def test_req_g4_a134_scripted_metering_must_match_its_own_native_attempt(tamper):
    from dataclasses import replace

    from anvil.rlgym.plugins.contract import jcs_sha256

    inputs, row = _metered_native_attempt()
    if tamper == "clock":
        row["_scripted_timing"]["first_valid_ms"] = 0
    if tamper == "turns":
        turns = row["_scripted_turns"]
        row["_scripted_turns"] = (replace(turns[0], tokens_in=91), *turns[1:])
    if tamper == "unbound":
        row["_native_evidence"].pop("scripted_metering")
        row["_native_evidence_sha256"] = jcs_sha256(row["_native_evidence"])
    if tamper == "no_native":
        row.pop("_native_evidence")
    if tamper == "malformed":
        timing = row["_scripted_timing"]
        timing["tool_steps"] = 0
        row["_native_evidence"]["scripted_metering"]["timing_sha256"] = jcs_sha256(timing)
        row["_native_evidence_sha256"] = jcs_sha256(row["_native_evidence"])
    if tamper == "drop_timing":
        row.pop("_scripted_timing")
    with pytest.raises(GymError, match="scripted meter"):
        ordinary_rehearsal._verified_attempts(inputs, [row])


@pytest.mark.parametrize("rows", [[], [{"id": "history-1", "state": "open"}]])
def test_req_rp2_a175_record_query_submission_uses_native_observations(rows):
    from anvil.rlgym.v3 import observed_checks

    submitted = observed_checks.scripted_check(
        {"target": "overlap", "fields": ["history.overlap"]},
        {"clauses": ["SOP-L1-TRIAGE"]},
        {
            "kind": "query_result_equivalence",
            "config": {
                "field": "checks.overlap.value",
                "from_key": "expected.overlap.value",
                "key_columns": ["id"],
            },
        },
        {"history.overlap": rows, "expected.overlap.value": [{"id": "protected-reference"}]},
    )
    assert submitted["value"] == rows
    assert submitted["value"] is not rows
    assert submitted["facts_used"] == ["history.overlap"]
    assert "protected-reference" not in repr(submitted)


@pytest.mark.parametrize(
    "observed",
    [
        {},
        {"history.overlap": None},
        {"history.overlap": [None]},
        {"history.overlap": [{"not_id": "ambiguous"}]},
    ],
)
def test_req_rp2_a175_query_submission_does_not_conflate_absence_with_completed_empty(observed):
    from anvil.rlgym.v3 import observed_checks

    assert (
        observed_checks.scripted_check(
            {"target": "overlap", "fields": ["history.overlap"]},
            {"clauses": ["SOP-L1-TRIAGE"]},
            {
                "kind": "query_result_equivalence",
                "config": {
                    "field": "checks.overlap.value",
                    "from_key": "expected.overlap.value",
                    "key_columns": ["id"],
                },
            },
            observed,
        )
        is None
    )


@pytest.mark.parametrize(
    ("change", "verdict"),
    [
        (None, "pass"),
        ("reordered", "fail"),
        ("no_plan", None),
        ("different_seal", None),
        ("different_verdict", None),
        ("different_protocol", None),
        ("foreign_task", None),
        ("missing_binding", None),
        ("historical_no_native_evidence", None),
    ],
)
def test_req_rp1_e12_native_plan_order_needs_exact_signed_and_sealed_observation(change, verdict):
    from anvil.rlgym.plugins.contract import jcs_sha256
    from anvil.rlgym.v3.grade import GradedCase

    case = "case-1"
    task = ("00000000-0000-4000-a000-000000000003", 1)
    trace = {"case_record_ref": case, "plans": [{"version": 1, "steps": []}]}
    plan = {"valid": True, "adherence": {"order_ok": change != "reordered"}}
    if change == "no_plan":
        plan.pop("adherence")
    grade = GradedCase({"case": {"status": "scored", "plan": plan}, "checks": []}, {})
    evidence = {
        "schema": "rlgym.ordinary-native-observation.v1",
        "case_id": case,
        "attempt": 1,
        "studio_trace_sha256": HASH,
        "trace": trace,
        "verdict_sha256": jcs_sha256(grade.verdict),
    }
    if change == "different_verdict":
        evidence["verdict_sha256"] = "f" * 64
    row = {
        "case_id": case,
        "attempt": 1,
        "studio_trace_sha256": "f" * 64 if change == "different_seal" else HASH,
        "plan_sha256": jcs_sha256(trace["plans"][0]),
        "_check_grade": grade,
        "_native_evidence": evidence,
        "_native_evidence_sha256": jcs_sha256(evidence),
    }
    if change == "historical_no_native_evidence":
        row.pop("_native_evidence")
    protocol = {
        "cases": [
            {
                "case_id": case,
                "task_id": task[0],
                "revision": 2 if change == "foreign_task" else task[1],
                "checks": {
                    "E12": [] if change == "missing_binding" else [{"criterion": "plan-order"}]
                },
            }
        ]
    }
    inputs = {
        "protocol": protocol,
        "suite_scope": {
            "protocol_sha256": "f" * 64 if change == "different_protocol" else jcs_sha256(protocol),
        },
    }
    receipt = ordinary_rehearsal.native_plan_order_receipt(inputs, row, task)
    if verdict is None:
        assert receipt is None
    else:
        assert receipt["criterion_id"] == "plan-order" and receipt["verdict"] == verdict
        assert receipt["native_observation_sha256"] == row["_native_evidence_sha256"]
        assert receipt["protocol_sha256"] == inputs["suite_scope"]["protocol_sha256"]
