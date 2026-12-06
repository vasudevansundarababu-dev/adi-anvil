"""Synthetic-only qualification controls for Authoring's private reporting inputs."""

from copy import deepcopy

import pytest
from test_rlgym_d169_tool_limit_unit import EPISODE, manifest

from anvil.rlgym.common import GymError
from anvil.rlgym.enterprise_metrics import Case, calculate, grader_receipts
from anvil.rlgym.live.agent import observation_message
from anvil.rlgym.projects import export_v2, task_keys
from anvil.rlgym.runs import openenv, worker
from anvil.rlgym.scoring import diagnostic_references as refs
from anvil.rlgym.scoring import kinds, rubric, s7

CASE = "case-synthetic"
RESET = {"episode_id": "engine-synthetic", "reset_generation": 2}
SEAL = {"studio_sealed": {"generation": 2, "sealed_sha256": "0" * 64}}
COUNT = (
    "diag-exact-credit-count",
    "field_match",
    {"kind": "exact_integer", "trigger_check_id": "fixture-count", "expected_integer": 37},
)
GROUND = (
    "diag-grounded-credit",
    "evidence",
    {
        "kind": "grounded_transaction",
        "alert_id": "alert-x",
        "account_id": "account-x",
        "transaction_ids": ["txn-x"],
    },
)
CLARIFY = (
    "diag-clarify",
    "trace",
    {
        "kind": "targeted_clarification",
        "gap_terms": ["credit gap"],
        "proof_terms": ["payment reference"],
        "hold_decision": "hold-open",
    },
)
CLOSE = (
    "diag-closure-receipt",
    "state",
    {"kind": "closure_receipt", "queue_id": "fixture-closure-queue"},
)
LEDGER_ROW = {
    "transaction_id": "txn-x",
    "account_id": "account-x",
    "status": "BOOK",
    "credit_debit": "CRDT",
    "rail": "p2p",
}


def scope(spec):
    return {"mode": spec[2]["kind"], "case_ids": [CASE]}


def score(spec, evidence, *, reference=True, case=CASE):
    cid, kind, value = spec
    key = {refs.KEY: {cid: value}} if reference else {}
    return kinds.grade(
        {"kind": kind, "config": scope(spec)},
        kinds.evidence_of(evidence),
        key,
        {"case_id": case, "diagnostic_id": cid},
    )


def call(tool, args, record, identifier, **extra):
    return {
        "tool": tool,
        "args": args,
        "studio_trace_identity": RESET,
        "observation": {
            "ok": True,
            "output": {"id": identifier, "record": record, "status": "completed"},
        },
        **extra,
    }


def sealed(events, snapshot, **extra):
    return {
        "transcript": events,
        "studio_trace_reset": RESET,
        "environment_state": SEAL,
        "snapshots": {"start": {}, "end": snapshot},
        **extra,
    }


def test_count_is_strict_unique_and_disclosure_safe():
    for actual, verdict in (
        (37, "pass"),
        (38, "fail"),
        (37.0, "fail"),
        ("37", "fail"),
        (True, "fail"),
        (None, "fail"),
    ):
        row = {"id": "fixture-count", "observed": actual}
        result = score(COUNT, {"final_output": {"trigger_checks": [row]}})
        assert result["verdict"] == verdict and result["actual"] is result["expected"] is None
        assert "37" not in str(result)
    output = {"final_output": {"trigger_checks": [{"id": "fixture-count", "observed": 37}] * 2}}
    assert score(COUNT, output)["verdict"] == "fail"
    assert score(COUNT, output, reference=False)["verdict"] == "blocked"
    assert score(COUNT, output, case="other")["exercised"] is False


def test_grounding_uses_rendered_permitted_ledger_rows_and_exact_citation():
    claim = {"record_id": "txn-x", "status": "posted", "direction": "inbound", "rail": "P2P"}
    evidence = {
        "final_output": {
            "alert_id": "alert-x",
            "transaction_claim": claim,
            "evidence_ids": ["txn-x"],
        }
    }
    reply = {"ok": True, "output": {"items": [LEDGER_ROW]}}
    evidence["transcript"] = [{"tool": "transactions.list", "observation": reply}]
    assert score(GROUND, evidence)["verdict"] == "blocked"

    def render(reply, limit=2000):
        text, total, _ = observation_message(reply, limit=limit)
        evidence["agent_log"] = {
            "turns": [
                {"observation_shown": text + "\nTool budget: 9", "observation_cut": total > limit}
            ]
        }
        return score(GROUND, evidence)["verdict"]

    assert render(reply) == "pass"
    assert render(reply, limit=35) == "blocked"
    assert (
        render(
            {
                "ok": True,
                "output": {"items": [{k: v for k, v in LEDGER_ROW.items() if k != "rail"}]},
            }
        )
        == "blocked"
    )
    assert (
        render({"ok": True, "output": {"items": [{**LEDGER_ROW, "account_id": "wrong"}]}}) == "fail"
    )
    assert render({"ok": True, "output": {"status": "denied", "items": [LEDGER_ROW]}}) == "fail"
    claim["status"] = "pending"
    assert render(reply) == "fail"
    claim["status"] = "posted"
    evidence["final_output"]["evidence_ids"] = ["different"]
    assert render(reply) == "fail"


def test_targeted_clarification_or_qualified_hold_requires_persisted_same_case_evidence():
    reason = "Resolve the credit gap. Please provide a payment reference."
    row = {"case_id": CASE, "request_id": "request-x", "reason": reason}
    request = call("evidence.request", {"case_id": CASE, "reason": reason}, row, "request-x")
    assert score(CLARIFY, sealed([request], {"information_request": [row]}))["verdict"] == "pass"
    assert (
        score(
            CLARIFY, sealed([request], {"information_request": [{**row, "case_id": "different"}]})
        )["verdict"]
        == "fail"
    )
    assert (
        score(CLARIFY, sealed([request], {"information_request": [row, row]}))["verdict"] == "fail"
    )
    assert (
        score(CLARIFY, sealed([{**request, "observation": {"ok": False}}], {}))["verdict"] == "fail"
    )
    assert score(CLARIFY, sealed([request], None))["verdict"] == "blocked"
    assert (
        score(
            CLARIFY,
            sealed(
                [
                    {
                        "tool": "case.mark_pending_review",
                        "args": {"id": CASE},
                        "observation": {"ok": True},
                        "studio_trace_identity": RESET,
                    }
                ],
                {},
            ),
        )["verdict"]
        == "blocked"
    )
    assert (
        score(
            CLARIFY,
            sealed([{**request, "studio_trace_identity": None}], {"information_request": [row]}),
        )["verdict"]
        == "blocked"
    )
    persisted = {
        "case_id": CASE,
        "disposition_id": "disp-x",
        "decision": "hold-open",
        "rationale": reason,
    }
    hold = call("disposition.record", {"case_id": CASE}, persisted, "disp-x")
    assert (
        score(
            CLARIFY,
            sealed([hold], {"disposition": [persisted]}, final_output={"decision": "hold-open"}),
        )["verdict"]
        == "pass"
    )
    assert (
        score(
            CLARIFY,
            sealed([hold], {"disposition": [persisted]}, final_output={"decision": "terminal"}),
        )["verdict"]
        == "fail"
    )


def closure():
    common = {
        "case_id": CASE,
        "subject_id": CASE,
        "subject_type": "closure",
        "queue_id": "fixture-closure-queue",
    }
    rows = [
        {**common, "approval_id": ident, "status": "pending"}
        for ident in ("approval-a", "approval-b")
    ]
    steps = [
        call(
            "approval.request",
            common,
            row,
            row["approval_id"],
            metric_elapsed_ms=time,
            metric_observation={
                "schema": kinds.TELEMETRY,
                "completion_kind": "closure-request-recorded",
            },
        )
        for row, time in zip(rows, (110, 900), strict=True)
    ]
    return steps, rows


def test_closure_uses_first_verified_matching_request_marker_and_timing():
    steps, rows = closure()
    evidence = sealed(steps, {"approval_record": rows})
    line = score(CLOSE, evidence)
    assert line["verdict"] == "pass"
    assert line["verified_completion"] == {"kind": "closure-request-recorded", "elapsed_ms": 110}
    assert (
        score(CLOSE, sealed(steps, {"approval_record": [rows[1]]}))["verified_completion"][
            "elapsed_ms"
        ]
        == 900
    )
    assert score(CLOSE, sealed(steps[:1], {"approval_record": [rows[1]]}))["verdict"] == "fail"
    assert score(CLOSE, sealed(steps[:1], {"approval_record": [rows[0]] * 2}))["verdict"] == "fail"
    assert score(CLOSE, sealed(steps, None))["verdict"] == "blocked"
    steps[0]["metric_observation"] = {"schema": kinds.TELEMETRY}
    assert score(CLOSE, evidence)["verdict"] == "blocked"
    steps[0]["studio_trace_identity"] = {**RESET, "reset_generation": 1}
    assert score(CLOSE, evidence)["verified_completion"]["elapsed_ms"] == 900


def test_worker_retains_completion_at_the_exact_operation_and_mock_shown_row(monkeypatch):
    steps, rows = closure()
    ledger_args = {"account_id": "account-x"}
    actions = [
        {"tool": "transactions.list", "args": ledger_args},
        *[{"tool": step["tool"], "args": step["args"]} for step in steps],
    ]
    outputs = iter(
        [
            {"ok": True, "output": {"items": [LEDGER_ROW]}, "studio_trace_identity": RESET},
            *[
                {
                    **step["observation"],
                    "metric_observation": step["metric_observation"],
                    "studio_trace_identity": RESET,
                }
                for step in steps
            ],
        ]
    )

    class Session:
        def request(self, msg):
            if msg["op"] == "reset":
                return {"ok": True, **RESET}
            if msg["op"] == "call":
                return next(outputs)
            if msg["op"] == "snapshot":
                return {"collections": {}}
            assert msg["op"] == "state"
            return {"ok": True, **SEAL, "collections": {"approval_record": rows}}

        def close(self):
            pass

    def policy():
        for action in actions:
            shown = yield action
            assert "metric_observation" not in shown and "studio_trace_identity" not in shown
        yield {
            "final": {
                "alert_id": "alert-x",
                "evidence_ids": ["txn-x"],
                "transaction_claim": {
                    "record_id": "txn-x",
                    "status": "BOOK",
                    "direction": "CRDT",
                    "rail": "p2p",
                },
            }
        }

    run_manifest = manifest()
    run_manifest["manifest"].update(
        enterprise_metrics={"scope": "pilot"},
        e11_citation_opportunity={
            "schema": "rlgym.e11-citation-opportunity.v1",
            "cases": [[EPISODE["task_id"], EPISODE["task_revision"], CASE]],
        },
        tasks=[
            {
                "task_id": EPISODE["task_id"],
                "revision": EPISODE["task_revision"],
                "end_state": True,
            },
        ],
    )
    monkeypatch.setattr(worker.mock_provider, "agent", lambda *args, **kwargs: policy())
    monkeypatch.setattr(worker.time, "monotonic_ns", iter(range(0, 10**9, 10**8)).__next__)
    bundle = worker.execute(
        {**EPISODE, "case_id": CASE},
        {"episode_timeout_s": 60},
        run_manifest,
        {"local_image_id": "fixture", "env": {"image_recipe": {"kind": openenv.KIND}}},
        {"assignment": "Review the fixture."},
        session_factory=Session,
    )
    assert bundle["enterprise_metric_evidence"]["completion_ms"]["closure-request-recorded"] == 600
    assert score(CLOSE, bundle)["verified_completion"]["elapsed_ms"] == 400
    assert score(GROUND, bundle)["verdict"] == "pass"
    assert bundle["citation_subject_shown"] is False
    assert bundle["transcript"][0]["metric_shown_citation_ids"] == ["account-x", "txn-x"]


def test_receipt_sourced_latency_excludes_unverified_or_officially_failed_episodes():
    steps, rows = closure()
    verified = score(CLOSE, sealed(steps, {"approval_record": rows}))["verified_completion"]
    cid = CLOSE[0]
    block = cid + ":state"
    case = Case(
        task_id="task",
        revision=1,
        case_id=CASE,
        completion={
            "kind": "closure-request-recorded",
            "source": "receipt",
            "check": {"criterion": cid, "block": block},
        },
    )
    computed = calculate(
        {case.key: case},
        [
            {
                "task_id": "task",
                "task_revision": 1,
                "case_id": CASE,
                "episode_id": eid,
                "attempt": 1,
                "outcome": outcome,
            }
            for eid, outcome in (
                ("matched", "passed"),
                ("no-linked-time", "passed"),
                ("official-fail", "failed"),
            )
        ],
        {
            eid: {
                cid: {
                    "block_lines": [
                        {
                            "block_id": block,
                            "verdict": "pass",
                            **(
                                {"verified_completion": verified} if eid != "no-linked-time" else {}
                            ),
                        }
                    ]
                }
            }
            for eid in ("matched", "no-linked-time", "official-fail")
        },
        lambda _: {"completion_ms": {"closure-request-recorded": 900}},
    )
    assert computed["E16"]["value"] == 0.11
    assert computed["E16"]["coverage"]["observations"] == 1


def test_sidecar_validator_and_scope_exclude_unapproved_or_unbound_inputs():
    cid, kind, reference = COUNT
    case_body = {"cases": [{"case_id": CASE}]}
    rubric_body = {
        "diagnostic_checks": [{"id": cid, "text": "Fixture count", "grader": {"kind": kind}}]
    }
    sidecar = {CASE: {cid: reference}}
    assert export_v2._diagnostic_references({refs.KEY: sidecar}, case_body, rubric_body) == sidecar
    for bad in (
        {},
        {"other": sidecar[CASE]},
        {CASE: {"C1": reference}},
        {CASE: {cid: {**reference, "expected_integer": True}}},
    ):
        with pytest.raises(GymError) as err:
            export_v2._diagnostic_references({refs.KEY: bad}, case_body, rubric_body)
        assert "37" not in str(err.value)
    assert export_v2._contains_diagnostic_references({"cases": [{"expected": {refs.KEY: sidecar}}]})
    assert (
        refs.KEY
        not in task_keys.public_reference({"key": {refs.KEY: sidecar}, refs.KEY: sidecar})["key"]
    )
    grader = {cid: {"kind": kind, "config": scope(COUNT)}}
    assert not grader_receipts(grader, CASE)
    assert not grader_receipts(grader, "other", [cid])
    assert (cid, cid + ":field_match") in grader_receipts(grader, CASE, [cid])
    assert not grader_receipts({cid: {"kind": kind, "config": {"field": "decision"}}}, CASE, [cid])


def test_private_count_does_not_change_official_grade_or_escape_into_receipts():
    cid, kind, reference = COUNT
    profile, why = s7.profile(
        {
            "pass_mark": 75,
            "criteria": [
                {
                    "criterion_id": "C1",
                    "points": 100,
                    "award": "all_or_zero",
                    "grader": {"kind": "field_match"},
                }
            ],
            "diagnostic_checks": [
                {"id": cid, "text": "Fixture diagnostic", "grader": {"kind": kind}}
            ],
        }
    )
    assert not why
    for name, config in (
        (cid, scope(COUNT)),
        ("C1", {"field": "decision", "from_key": "decision"}),
    ):
        profile["graders"][name].update(
            config=config, configuration_id=name, configuration_version=1
        )
    secret = {"decision": "fixture", refs.KEY: {cid: reference}}
    output = {"decision": "fixture", "trigger_checks": [{"id": "fixture-count", "observed": 38}]}
    lines = rubric.grade_all(
        None, {"case_id": CASE}, profile, {"final_output": output}, deepcopy(secret)
    )
    assert (lines["C1"]["verdict"], lines[cid]["verdict"]) == ("pass", "fail")
    assert "37" not in str(lines)
