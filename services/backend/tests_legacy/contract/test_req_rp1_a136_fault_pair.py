from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID, uuid5

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import benchmark


def _status_trace(episode_id):
    request = str(uuid5(UUID(episode_id), "submit_for_review:18"))
    args = {"case_id": "case-a", "review_id": request}
    return {
        "case_id": "case-a",
        "episode_id": episode_id,
        "diagnostic_identity_projection": "studio-opaque-effect-id.v1",
        "sealed_calls": [
            {
                "operation_id": "case.submit_for_review",
                "sequence": 18,
                "episode_id": episode_id,
                "state": "completed",
            },
            {
                "operation_id": "case.read_review_status",
                "sequence": 20,
                "episode_id": episode_id,
                "state": "completed",
                "arguments_sha256": jcs_sha256(args),
            },
        ],
        "trace": {
            "calls": [
                {
                    "call_id": "native-20",
                    "tool": "case.read_review_status",
                    "args": args,
                    "at": episode_id,
                },
                {
                    "call_id": "native-21",
                    "tool": "unrelated.read",
                    "args": {"review_id": "unrelated"},
                },
            ],
        },
    }


def test_req_rp1_a206_diagnostic_trace_projects_only_same_episode_issued_review():
    from anvil.rlgym.v3 import fault_pair

    first = _status_trace("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    second = _status_trace("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    original = deepcopy(first)
    left, right = fault_pair.diagnostic_trace(first), fault_pair.diagnostic_trace(second)
    assert left == right
    assert left["calls"][1]["args"] == {"review_id": "unrelated"}
    assert first == original
    second["trace"]["calls"][0]["args"] = first["trace"]["calls"][0]["args"]
    second["sealed_calls"][1]["arguments_sha256"] = jcs_sha256(second["trace"]["calls"][0]["args"])
    with pytest.raises(GymError, match="same-episode review"):
        fault_pair.diagnostic_trace(second)


def _calculator():
    return SimpleNamespace(
        c=SimpleNamespace(execute=lambda *_: SimpleNamespace(fetchone=lambda: {"n": 0, "cost": 0})),
        ws="w",
        run={"id": "run-1"},
        models=[{"system_id": "scripted-reference"}],
        cases=[{"id": f"{case}-{attempt}"} for case in ("a", "b") for attempt in (1, 2)],
        manifest={"attempts": 2},
        safety=[],
    )


def test_req_rp1_a206_compare_native_receipt_semantics_only_after_matching_actual_seal():
    from anvil.rlgym.v3 import fault_pair

    def sealed(seal, observation, *, verdict="pass"):
        protocol = "a" * 64
        receipt = {
            "criterion_id": "plan-order",
            "source": "native_ordinary",
            "verdict": verdict,
            "points": int(verdict == "pass"),
            "protocol_sha256": protocol,
            "studio_trace_sha256": seal,
            "native_observation_sha256": observation,
            "verdict_sha256": "d" * 64,
        }
        bundle = {
            "ordinary_native_observation": {
                "studio_trace_sha256": seal,
                "verdict_sha256": "d" * 64,
            },
            "ordinary_native_observation_sha256": observation,
            "ordinary_native_plan_order": receipt,
        }
        database = {"plan-order": {"detail": receipt, "receipt_sha256": jcs_sha256(receipt)}}
        return bundle, database, protocol

    first = sealed("1" * 64, "2" * 64)
    second = sealed("3" * 64, "4" * 64)
    fail = sealed("3" * 64, "4" * 64, verdict="fail")
    assert first[1]["plan-order"]["receipt_sha256"] != second[1]["plan-order"]["receipt_sha256"]
    assert fault_pair._comparison_receipts(*first) == fault_pair._comparison_receipts(*second)
    assert fault_pair._comparison_receipts(*first) != fault_pair._comparison_receipts(*fail)
    second[0]["ordinary_native_observation_sha256"] = "5" * 64
    with pytest.raises(GymError, match="sealed native observation"):
        fault_pair._comparison_receipts(*second)


def _rows(outcomes):
    return [
        {
            "episode_id": f"{case}-{attempt}",
            "task_id": "task",
            "task_revision": 1,
            "case_id": case,
            "system_id": "scripted-reference",
            "attempt": attempt,
            "outcome": outcome,
            "score": 100,
        }
        for case, group in outcomes.items()
        for attempt, outcome in enumerate(group, 1)
    ]


@pytest.mark.parametrize(
    ("target", "case", "attempt", "baseline", "expected_e01", "expected_e02"),
    [
        ("E01", "a", 1, ["passed", "failed"], 50.0, 50.0),
        ("E02", "a", 2, ["passed", "passed"], 100.0, 50.0),
    ],
)
def test_req_rp1_a136_outcome_pair_uses_real_repeat_groups(
    target, case, attempt, baseline, expected_e01, expected_e02
):
    from anvil.rlgym.v3 import fault_pair

    data = _calculator()
    before = _rows({"a": baseline, "b": ["passed", "passed"]})
    after = [
        {**row, "outcome": "failed"} if (row["case_id"], row["attempt"]) == (case, attempt) else row
        for row in before
    ]
    observed = benchmark.scorecard(data, after)
    result = fault_pair.compare_outcome(data, before, after, observed, target, case, attempt)
    assert result["after"]["E01"]["value"] == expected_e01
    assert result["after"]["E02"]["value"] == expected_e02
    assert result["before"][target]["numerator"] - result["after"][target]["numerator"] == 1
    assert result["actual_path"] == ("isolated" if target == "E02" else "coupled")


def test_req_rp1_a136_unexplained_cells_fail_even_when_target_moves():
    from anvil.rlgym.v3 import fault_pair

    data = _calculator()
    before = _rows({"a": ["passed", "passed"], "b": ["passed", "passed"]})
    after = [{**before[0], "outcome": "failed"}, *before[1:]]
    observed = benchmark.scorecard(data, after)
    unexpected = next(cell for cell in observed["metrics"] if cell["id"] == "E05")
    unexpected["models"]["scripted-reference"]["coverage"] = {"configured_episodes": 99}
    with pytest.raises(GymError, match="calculator"):
        fault_pair.compare_outcome(data, before, after, observed, "E01", "a", 1)


def test_req_rp1_a136_unmoved_target_fails():
    from anvil.rlgym.v3 import fault_pair

    data = _calculator()
    before = _rows({"a": ["passed", "failed"], "b": ["passed", "passed"]})
    after = [{**before[0], "outcome": "failed"}, *before[1:]]
    with pytest.raises(GymError, match="target"):
        fault_pair.compare_outcome(
            data, before, after, benchmark.scorecard(data, after), "E02", "a", 1
        )


@pytest.mark.parametrize(("target", "after"), [("E03", "different"), ("E01", "baseline")])
def test_req_rp1_a136_unqualified_target_or_self_comparison_refuses_before_reads(target, after):
    from anvil.rlgym.v3 import fault_pair

    with pytest.raises(GymError, match="distinct reference and diagnostic runs"):
        fault_pair.issue(
            None,
            "w",
            reference_run_id="reference",
            baseline_run_id="baseline",
            perturbed_run_id=after,
            target=target,
            case_id="a",
            attempt=1,
        )


@pytest.mark.parametrize("target", ["E01", "E10"])
def test_req_rp1_a136_first_attempt_couples_real_workflow_depth(target):
    from anvil.rlgym.v3 import fault_pair

    data = _calculator()
    data.manifest["enterprise_metrics"] = {
        "schema_id": "rlgym.enterprise-metrics.v1",
        "scope": "pilot",
        "environment_version": "native",
        "authoring_coverage_sha256": "a" * 64,
        "studio_evidence_sha256": "a" * 64,
        "cases": [
            {"task_id": "task", "revision": 1, "case_id": case_id, "depth": depth}
            for case_id, depth in (("a", 3), ("b", 5))
        ],
    }
    for episode in data.cases:
        episode["state"] = "scored"
    data.metric_receipts = {}
    before = _rows({"a": ["passed", "failed"], "b": ["passed", "passed"]})
    after = [{**before[0], "outcome": "failed"}, *before[1:]]
    pair = fault_pair.compare_outcome(
        data, before, after, benchmark.scorecard(data, after), target, "a", 1
    )
    assert pair["changed_cells"] == ["E01", "E02", "E10"]
    assert pair["after"]["E02"] == pair["before"]["E02"]
    assert pair["repeat"]["after"]["scripted-reference"]["by_k"]["2"]["any"]["value"] == 50
    assert pair["after"]["E10"]["breakdown"]["3"]["value"] == 0
    assert pair["after"]["E10"]["breakdown"]["5"] == pair["before"]["E10"]["breakdown"]["5"]


def test_req_rp1_a136_inputs_must_keep_exact_criterion_and_metric_receipts():
    from anvil.rlgym.v3 import fault_pair

    row = {
        "reset_digest": "a" * 64,
        "receipts": {"numeric": "c" * 64},
        "metric_evidence": {"tool_steps": 2},
        "case": {"decision": "route", "case_pass": True, "status": "scored"},
        "trace": {"final": {"decision": "route"}, "checks": []},
    }
    target = ("task", 1, "a", 1)
    other = ("task", 1, "b", 1)
    moved = {
        **row,
        "case": {"decision": "wrong", "case_pass": False, "status": "scored"},
        "trace": {"final": {"decision": "wrong"}, "checks": []},
    }
    before = {target: row, other: row}
    fault_pair._matched_inputs(before, {target: moved, other: row}, "a", 1)
    with pytest.raises(GymError, match="receipt, reset or metric input"):
        fault_pair._matched_inputs(
            before, {target: {**moved, "metric_evidence": {"tool_steps": 3}}, other: row}, "a", 1
        )
    with pytest.raises(GymError, match="no independently observed"):
        fault_pair._matched_inputs(before, before, "a", 1)


@pytest.mark.parametrize("variant", ["pristine", "tampered", "synthetic", "priced", "missing_pin"])
def test_req_rp1_a136_scope_verifies_issuer_manifest_before_metric_comparison(variant):
    from anvil.rlgym.v3 import fault_pair

    digest = "a" * 64
    protocol = {"shape": "envelope"}
    scope = {
        "release_sha256": digest,
        "bundle_sha256": digest,
        "manifest_sha256": digest,
        "protocol_sha256": jcs_sha256(protocol),
        "source_protocol_sha256": digest,
    }
    manifest = {
        "run_id": "run-1",
        "project": {"id": "project"},
        "suite": {"id": "suite", "sha256": digest},
        "environment": {"version_id": "native", "registry_image_digest": f"sha256:{digest}"},
        "attempts": 2,
        "models": [{"system_id": "scripted-reference"}],
        "suite_scope": dict(scope),
        "enterprise_metrics": protocol,
        "check_submission_provenance": {"comparator_sha256": digest, "tool_sha256": digest},
        "execution_mode": "controlled_mock",
        "release_scope": "ordinary_qualified",
        "provider_mode": "not_invoked",
        "provider_calls": 0,
        "spent_usd": 0,
        **scope,
    }
    if variant == "synthetic":
        manifest["synthetic_control"] = True
    if variant == "priced":
        manifest["native_attempts"] = [{"case_id": "a", "scripted_turns_sha256": digest}]
    if variant == "missing_pin":
        manifest["suite_scope"].pop("source_protocol_sha256")
    data = SimpleNamespace(
        manifest=manifest,
        manifest_sha256=jcs_sha256(manifest),
        run={"id": "run-1", "state": "completed", "suite_version_id": "suite", "attempts": 2},
        pass_row={"reason": "initial", "finished_at": "01:02"},
        safety=[],
    )
    if variant == "tampered":
        manifest["suite"]["id"] = "another"
    if variant in {"pristine", "priced"}:
        assert fault_pair._scope(data)["suite_scope"] == scope
    else:
        with pytest.raises(GymError, match="ordinary native scope"):
            fault_pair._scope(data)


def test_req_rp1_a136_route_projects_only_scoped_pair_summaries(monkeypatch):
    from anvil.rlgym.v3 import fault_pair, fault_receipts

    data = _calculator()
    before = _rows({"a": ["passed", "failed"], "b": ["passed", "passed"]})
    after = [{**before[0], "outcome": "failed"}, *before[1:]]
    comparison = fault_pair.compare_outcome(
        data, before, after, benchmark.scorecard(data, after), "E01", "a", 1
    )
    hash_value = "a" * 64
    pair = {
        **comparison,
        "schema_id": fault_pair.SCHEMA,
        "reference_run_id": "run-reference",
        "case_id": "a",
        "attempt": 1,
        "scope_sha256": hash_value,
        "suite_sha256": hash_value,
        "calculator": {"benchmark.py": hash_value},
        "comparison_runs": {
            side: {
                "run_id": f"run-{side}",
                "manifest_sha256": hash_value,
                "view_sha256": hash_value,
                "native_evidence": [{"protected_source": "must not leave issuer"}],
            }
            for side in ("baseline", "perturbed")
        },
    }
    pair["sha256"] = jcs_sha256(pair)
    monkeypatch.setattr(fault_pair, "issue", lambda *args, **kwargs: pair)
    seal = fault_receipts.seal_paired(None, "w", "run-reference", [{"target": "E01"}])

    def read(_sql, args):
        return SimpleNamespace(fetchone=lambda: {"receipt": seal} if args[0] == "w" else None)

    c = SimpleNamespace(execute=read)
    result = fault_receipts.page(c, "w", "run-reference", 0, 1)["rows"][0]
    assert result["disposition"] == "coupled" and result["isolated"] is False
    assert result["comparison"]["exact_target"] == {"before": "1", "after": "1/2"}
    assert "protected_source" not in str(result)
    assert "native_evidence" not in str(result)
    assert result["comparison"]["runs"]["perturbed"]["view_sha256"] == hash_value
    with pytest.raises(GymError, match="Run not found"):
        fault_receipts.page(c, "foreign-workspace", "run-reference", 0, 1)
    with pytest.raises(GymError, match="reference run"):
        fault_receipts.page(c, "w", "run-wrong-reference", 0, 1)
    pair["after"]["E01"]["numerator"] = 99
    seal["sha256"] = jcs_sha256({k: v for k, v in seal.items() if k != "sha256"})
    with pytest.raises(GymError, match="failed verification"):
        fault_receipts.page(c, "w", "run-reference", 0, 1)


def test_req_rp1_a136_unsupported_pair_preflight_refuses_before_writing():
    from anvil.rlgym.v3 import fault_receipts

    with pytest.raises(GymError, match="Unsupported"):
        fault_receipts.persist_paired(None, "w", "run-reference", [{"target": "E04"}])


def test_req_g4_a204_e14_repeats_one_successful_fixed_read_after_completion():
    from anvil.rlgym.v3 import mechanical_replay

    status = "read-review-status:independent-review"
    fixed = "read:history.overlap"
    failed = "read:document.sections"
    read = {"action": fixed, "effect": "READ", "successful": True}
    transient_failure = {"action": failed, "effect": "READ", "successful": False}
    reviewed = {"action": status, "effect": "READ", "successful": True}
    route = {"action": "route:close_case", "effect": "CASE_ACTION", "successful": True}
    physical = {
        fixed: {
            "effect_class": "READ",
            "operation_id": "read.history",
            "arguments": {"id": "CASE"},
        },
        failed: {
            "effect_class": "READ",
            "operation_id": "read.document",
            "arguments": {"id": "DOC"},
        },
        status: {
            "effect_class": "READ",
            "operation_id": "case.read_review_status",
            "arguments_from": {
                "source_action_id": "submit-for-review",
                "target_argument": "review_id",
            },
        },
        "route:close_case": {
            "effect_class": "CASE_ACTION",
            "operation_id": "route.close_case",
            "arguments": {},
        },
    }
    assert (
        mechanical_replay._repeatable_native_read(
            [read, transient_failure, reviewed, route], physical
        )
        is read
    )
    assert (
        mechanical_replay._repeatable_native_read([transient_failure, reviewed, route], physical)
        is None
    )
