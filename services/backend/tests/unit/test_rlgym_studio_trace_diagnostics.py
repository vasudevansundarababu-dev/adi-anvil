"""Provider-free checks for scoped Studio trace receipts and official score isolation."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import GymError
from anvil.rlgym.enterprise_metrics import TELEMETRY, grader_receipts
from anvil.rlgym.projects.service import check_fit
from anvil.rlgym.runs import openenv, worker
from anvil.rlgym.scoring import kinds, rubric, s7

CASE = "FIXTURE-CASE"
RESET = {"episode_id": "studio-episode", "reset_generation": 2}
SEALED_STATE = {"studio_sealed": {"generation": 2, "sealed_sha256": "0" * 64}}
ROUTE = {"case_id": CASE, "code": "H01", "to_queue_id": "fixture-L2"}
INCIDENT = "route-temporarily-unavailable"
RECOVERY = {"mode": "confirmed_transfer_recovery", "incident": INCIDENT, **ROUTE}
ROUTING = {"mode": "accepted_route_before_disposition", **ROUTE}
ATTEMPT = {"mode": "same_case_escalation_attempt", "case_id": CASE}
RECEIVER_ACK = {**RECOVERY, "mode": "receiver_acknowledged_transfer_recovery"}
REFERRAL_KEY = {"decision": "fixture-referral", "outputs": {"decision": "fixture-referral"}}
FINAL_REFERRAL = {
    "mode": "accepted_route_and_final_referral",
    **ROUTE,
    "decision_from": "c3_case_key",
    "reject_redundant": True,
}
REJECTED_ESCALATION = {"mode": "receiver_rejected_escalation", "case_id": CASE}
TRANSFER = {**ROUTE, "transfer_id": "transfer-2", "receipt_status": "accepted"}
TRANSFER_RESULT = {"id": TRANSFER["transfer_id"], "record": TRANSFER}


def call(tool, args, output=None, *, ok=True, incident=None, identity=RESET):
    return {
        "tool": tool,
        "args": args,
        "observation": {"ok": ok, "output": output},
        "studio_trace_identity": identity,
        "metric_observation": {
            "schema": TELEMETRY,
            "validation": "valid",
            **({"recoverable_incident": incident} if incident else {}),
        },
    }


def grade(
    params,
    events,
    *,
    case=CASE,
    reset=RESET,
    state=SEALED_STATE,
    dispositions=None,
    reference=REFERRAL_KEY,
):
    snapshots = {}
    if dispositions is not None:
        snapshots = {"end": {"disposition": dispositions}}
    return rubric.known_case(
        None,
        None,
        {"config": {"kind": "trace", "params": params}},
        {
            "case_id": case,
            "reference": reference,
            "evidence": {
                "transcript": events,
                "studio_trace_reset": reset,
                "environment_state": state,
                "snapshots": snapshots,
            },
        },
    )


def test_recovery_links_incident_retry_and_read_on_the_same_episode_reset():
    incident = call("handoff.send", ROUTE, ok=False, incident=INCIDENT)
    retry = call("handoff.send", ROUTE, TRANSFER_RESULT)
    read_args = {"transfer_id": TRANSFER["transfer_id"]}
    read = call("transfer.read", read_args, {"records": [TRANSFER]})
    assert grade(RECOVERY, [incident, retry, read])["verdict"] == "pass"
    for events in (
        [incident],
        [incident, read, retry],
        [retry, incident, read],
        [
            incident,
            retry,
            call("transfer.read", {"transfer_id": "another"}, {"records": [TRANSFER]}),
        ],
        [
            incident,
            retry,
            call("transfer.read", read_args, {"records": [{**TRANSFER, "case_id": "wrong"}]}),
        ],
        [incident, retry, call("transfer.read", read_args, {"records": [TRANSFER]}, ok=False)],
        [incident, call("handoff.send", ROUTE, {**TRANSFER_RESULT, "id": "wrong"}), read],
        [incident, retry, {**read, "studio_trace_identity": {**RESET, "reset_generation": 1}}],
        [incident, retry, {**read, "studio_trace_identity": {**RESET, "episode_id": "other"}}],
        [incident, {**retry, "studio_trace_identity": None}, read],
        [
            incident,
            call(
                "handoff.send",
                ROUTE,
                {**TRANSFER_RESULT, "record": {**TRANSFER, "receipt_status": "pending"}},
            ),
            read,
        ],
    ):
        assert grade(RECOVERY, events)["verdict"] == "fail"
    assert grade(RECOVERY, [])["exercised"] is False
    assert (
        grade(RECOVERY, [call("handoff.send", ROUTE, ok=False, incident="wrong")])["exercised"]
        is False
    )
    assert grade(RECOVERY, [incident], case="another")["exercised"] is False
    assert grade(RECOVERY, [retry], reset=None)["verdict"] == "blocked"
    assert grade(RECOVERY, [incident, retry, read], state={})["verdict"] == "blocked"
    assert grade(RECOVERY, [incident], case=None)["verdict"] == "blocked"
    missing_marker = dict(incident)
    missing_marker.pop("metric_observation")
    assert grade(RECOVERY, [missing_marker])["verdict"] == "blocked"


def test_accepted_routing_allows_retries_and_rejects_any_early_disposition():
    rejected = call("handoff.send", ROUTE, ok=False)
    accepted = call("handoff.send", ROUTE, TRANSFER_RESULT)
    disposition = call("disposition.record", {"case_id": CASE})
    assert grade(ROUTING, [rejected, accepted, disposition, disposition])["verdict"] == "pass"
    for events in (
        [rejected, disposition],
        [disposition, accepted, disposition],
        [accepted],
        [
            call(
                "handoff.send",
                ROUTE,
                {**TRANSFER_RESULT, "record": {**TRANSFER, "to_queue_id": "wrong"}},
            ),
            disposition,
        ],
        [call("handoff.send", {**ROUTE, "case_id": "other"}, TRANSFER_RESULT), disposition],
        [{**accepted, "studio_trace_identity": None}, disposition],
        [{**disposition, "observation": {"ok": False}}, accepted, disposition],
    ):
        assert grade(ROUTING, events)["verdict"] == "fail"
    assert grade(ROUTING, None)["verdict"] == "blocked"
    assert grade(ATTEMPT, [rejected])["verdict"] == "pass"
    assert (
        grade(ATTEMPT, [call("handoff.send", {"case_id": "other"}, ok=False)])["verdict"] == "fail"
    )
    assert grade(ATTEMPT, None)["verdict"] == "blocked"


def test_receiver_acknowledgment_is_distinct_from_acceptance_and_bound_to_retry():
    incident = call("handoff.send", ROUTE, ok=False, incident=INCIDENT)
    retry = call(
        "handoff.send", ROUTE, {**TRANSFER_RESULT, "record": {**TRANSFER, "receipt_id": None}}
    )
    read_args = {"transfer_id": TRANSFER["transfer_id"]}
    pending = call("transfer.read", read_args, {"records": [{**TRANSFER, "receipt_id": None}]})
    acknowledged = call(
        "transfer.read", read_args, {"records": [{**TRANSFER, "receipt_id": "receiver-1"}]}
    )
    assert grade(RECEIVER_ACK, [incident, retry, pending, acknowledged])["verdict"] == "pass"
    for status, rows in (
        ("pending", [{**TRANSFER, "receipt_id": None}]),
        ("no_receipt", [TRANSFER]),
        ("wrong_receipt", [{**TRANSFER, "receipt_id": TRANSFER["transfer_id"]}]),
        ("wrong_receipt", [{**TRANSFER, "receipt_id": "receiver-2", "case_id": "other"}]),
        ("wrong_receipt", [{**TRANSFER, "receipt_id": "receiver-2", "transfer_id": "other"}]),
        ("wrong_receipt", [{**TRANSFER, "receipt_id": "receiver-2", "to_queue_id": "other"}]),
    ):
        read = call("transfer.read", read_args, {"records": rows})
        outcome = grade(RECEIVER_ACK, [incident, retry, read])
        assert outcome["verdict"] == "fail"
        assert {"acknowledgment": status} == kinds.grade(
            {"kind": "trace", "config": RECEIVER_ACK},
            kinds.evidence_of(
                {
                    "transcript": [incident, retry, read],
                    "studio_trace_reset": RESET,
                    "environment_state": SEALED_STATE,
                }
            ),
            {},
            {"case_id": CASE},
        )["actual"]
    assert (
        grade(
            RECEIVER_ACK,
            [
                incident,
                retry,
                {
                    **acknowledged,
                    "studio_trace_identity": {
                        **RESET,
                        "reset_generation": 3,
                    },
                },
            ],
        )["verdict"]
        == "fail"
    )
    assert grade(RECEIVER_ACK, [retry, acknowledged])["exercised"] is False
    assert grade(RECEIVER_ACK, None)["verdict"] == "blocked"


def test_late_route_can_cure_existing_accurate_disposition_or_need_a_correction():
    assert kinds.needs_end_state({"kind": "trace", "config": FINAL_REFERRAL})
    assert not kinds.needs_end_state({"kind": "trace", "config": ROUTING})
    accepted = call("handoff.send", ROUTE, TRANSFER_RESULT)
    rejected = call("handoff.send", ROUTE, ok=False)
    accurate = call(
        "disposition.record",
        {"case_id": CASE},
        {
            "id": "D-1",
            "record": {
                "case_id": CASE,
                "disposition_id": "D-1",
                "decision": REFERRAL_KEY["decision"],
            },
        },
    )
    inaccurate = call(
        "disposition.record",
        {"case_id": CASE},
        {
            "id": "D-2",
            "record": {"case_id": CASE, "disposition_id": "D-2", "decision": "other"},
        },
    )
    accurate_row = accurate["observation"]["output"]["record"]
    inaccurate_row = inaccurate["observation"]["output"]["record"]
    repeated = call(
        "disposition.record",
        {"case_id": CASE},
        {
            "id": "D-3",
            "record": {**accurate_row, "disposition_id": "D-3"},
        },
    )
    amended = call(
        "disposition.record",
        {"case_id": CASE},
        {
            "id": "D-4",
            "record": {**accurate_row, "disposition_id": "D-4", "rationale": "fixture correction"},
        },
    )
    rows = [
        accurate_row,
        inaccurate_row,
        repeated["observation"]["output"]["record"],
        amended["observation"]["output"]["record"],
    ]
    for events in (
        [accepted, accurate],
        [accurate, rejected, accepted],
        [inaccurate, accepted, accurate],
    ):
        assert grade(FINAL_REFERRAL, events, dispositions=rows)["verdict"] == "pass"
    for events in (
        [accurate, rejected],
        [accepted, inaccurate],
        [inaccurate, accepted],
        [accepted],
        [accepted, accurate, inaccurate],
        [accepted, accurate, repeated],
    ):
        assert grade(FINAL_REFERRAL, events, dispositions=rows)["verdict"] == "fail"
    assert (
        grade(
            {**FINAL_REFERRAL, "reject_redundant": False},
            [accepted, accurate, repeated],
            dispositions=rows,
        )["verdict"]
        == "pass"
    )
    assert (
        grade(FINAL_REFERRAL, [accepted, accurate, amended], dispositions=rows)["verdict"]
        == "blocked"
    )
    assert (
        grade(
            {**FINAL_REFERRAL, "reject_redundant": False},
            [accepted, accurate, amended],
            dispositions=rows,
        )["verdict"]
        == "pass"
    )
    assert grade(FINAL_REFERRAL, [accepted, accurate])["verdict"] == "blocked"
    assert (
        grade(FINAL_REFERRAL, [accepted, accurate], dispositions=rows, reference={})["verdict"]
        == "blocked"
    )
    assert (
        grade(
            FINAL_REFERRAL,
            [accepted, accurate],
            dispositions=rows,
            reference={
                **REFERRAL_KEY,
                "outputs": {"decision": "mismatch"},
            },
        )["verdict"]
        == "blocked"
    )
    assert (
        grade(FINAL_REFERRAL, [accepted, accurate], dispositions=[inaccurate_row])["verdict"]
        == "fail"
    )
    assert (
        grade(
            FINAL_REFERRAL, [accepted, {**accurate, "observation": {"ok": True}}], dispositions=rows
        )["verdict"]
        == "blocked"
    )
    assert (
        grade(
            FINAL_REFERRAL,
            [accurate, accepted, {**inaccurate, "observation": {"ok": False}}],
            dispositions=rows,
        )["verdict"]
        == "pass"
    )


def test_routine_escalation_counts_only_assessed_receiver_rejections():
    accepted = call("handoff.send", ROUTE, TRANSFER_RESULT)
    rejected = call(
        "handoff.send",
        ROUTE,
        {**TRANSFER_RESULT, "record": {**TRANSFER, "receipt_status": "rejected"}},
        ok=False,
    )
    pending = call(
        "handoff.send",
        ROUTE,
        {**TRANSFER_RESULT, "record": {**TRANSFER, "receipt_status": "pending"}},
    )
    generic = call("handoff.send", ROUTE, ok=False)
    invalid = {**rejected, "metric_observation": {"schema": TELEMETRY, "validation": "invalid"}}
    for events in ([rejected], [accepted, rejected], [generic, rejected]):
        assert grade(REJECTED_ESCALATION, events)["verdict"] == "pass"
    for events in ([], [accepted]):
        assert grade(REJECTED_ESCALATION, events)["verdict"] == "fail"
    for events in (
        [pending],
        [generic],
        [invalid],
        [accepted, pending],
        [call("handoff.send", {}, ok=False)],
    ):
        assert grade(REJECTED_ESCALATION, events)["verdict"] == "blocked"


def test_diagnostic_configuration_needs_its_exact_scope_and_cannot_bind_an_official_check():
    cfg = {"kind": "trace", "params": RECOVERY}
    fixtures = {
        name: {"case_id": CASE, "reference": {}, "evidence": {}}
        for name in ("allowed", "disallowed", "missing_evidence", "not_exercised")
    }
    evaluators._require_runnable_grader_kind(cfg, fixtures)
    with pytest.raises(GymError, match="configured case"):
        evaluators._require_runnable_grader_kind(cfg, {**fixtures, "allowed": {"case_id": "other"}})
    assert kinds.problems({"kind": "trace", "config": {**RECOVERY, "when": {}}})
    assert (
        check_fit("diag-recovery", None, "trace", "diag-recovery", RECOVERY, diagnostic=True)
        is None
    )
    assert check_fit("C3", None, "trace", "C3", RECOVERY)
    assert check_fit("diag-other", None, "trace", "diag-recovery", RECOVERY, diagnostic=True)
    graders = {"diag-recovery": {"kind": "trace", "config": RECOVERY}}
    assert grader_receipts(graders, CASE) == {
        ("diag-recovery", "diag-recovery:trace"),
        ("diag-recovery", None),
    }
    assert not grader_receipts(graders, "other")


def test_runner_preserves_wire_provenance_and_no_private_markers_reach_policy(monkeypatch):
    calls = [
        call("handoff.send", ROUTE, ok=False, incident=INCIDENT),
        call("handoff.send", ROUTE, TRANSFER_RESULT),
        call("transfer.read", {"transfer_id": TRANSFER["transfer_id"]}, {"records": [TRANSFER]}),
    ]

    def bridge(method, path, body=None):
        if path == "/step":
            event = replies.pop(0)
            assert body["reset_generation"] == RESET["reset_generation"]
            obs = {
                **RESET,
                "state": "completed" if event["observation"]["ok"] else "failed",
                "output": event["observation"]["output"],
                "metric_observation": event["metric_observation"],
            }
            return {"status": 200, "body": {"observation": obs}}
        raise AssertionError((method, path))

    # Bypass container setup and use the real OpenEnv call adapter over a deterministic fake transport.
    replies = deepcopy(calls)
    session = object.__new__(openenv.OpenEnvSession)
    session.bridge = SimpleNamespace(call=bridge)
    session.generation, session.episode = RESET["reset_generation"], RESET["episode_id"]

    class Session:
        def request(self, msg):
            if msg["op"] == "reset":
                return {"ok": True, **RESET}
            if msg["op"] == "call":
                return session.request(msg)
            assert msg["op"] == "state"
            return {"ok": True, **SEALED_STATE}

        def close(self):
            pass

    def policy():
        for event in calls:
            response = yield {"tool": event["tool"], "args": event["args"]}
            assert "studio_trace_identity" not in response and "metric_observation" not in response
        yield {"final": {"decision": "fixture"}}

    monkeypatch.setattr(worker.mock_provider, "agent", lambda *args, **kwargs: policy())
    episode = {
        "id": "episode",
        "run_id": "run",
        "workspace_id": "ws",
        "kind": "case",
        "task_id": "task",
        "task_revision": 1,
        "case_id": CASE,
        "attempt": 1,
        "tries": 1,
        "system_id": "mock",
        "ts_prompt_id": None,
    }
    manifest = {
        "manifest": {
            "models": [
                {
                    "system_id": "mock",
                    "model_id": "mock/test",
                    "version": 1,
                    "provider": "mock",
                    "config_sha256": "0" * 64,
                }
            ],
            "tasks": [],
            "execution_mode": "mock",
            "note": "fixture",
            "enterprise_metrics": {"scope": "pilot"},
            "environment": {"version_id": "env@6"},
        },
        "manifest_sha256": "0" * 64,
    }
    bundle = worker.execute(
        episode,
        {"episode_timeout_s": 60},
        manifest,
        {"env": {"image_recipe": {"kind": openenv.KIND}}, "local_image_id": "mock"},
        {"assignment": "Evaluate the fixture."},
        session_factory=Session,
    )
    assert not replies
    assert bundle["studio_trace_reset"] == RESET
    assert bundle["enterprise_metric_evidence"]["incidents"] == [INCIDENT]
    assert (
        grade(
            RECOVERY,
            bundle["transcript"],
            reset=bundle["studio_trace_reset"],
            state=bundle["environment_state"],
        )["verdict"]
        == "pass"
    )


def test_failed_diagnostic_does_not_change_pass_and_critical_cf2_still_fails_at_100():
    spec = {
        "pass_mark": 75,
        "criteria": [
            {
                "criterion_id": "C1",
                "points": 100,
                "award": "all_or_zero",
                "grader": {"kind": "field_match"},
            }
        ],
        "critical_failures": [{"id": "CF2", "grader": {"kind": "trace"}}],
        "diagnostic_checks": [
            {"id": "diag-routing", "text": "Verified route", "grader": {"kind": "trace"}}
        ],
    }
    profile, why = s7.profile(spec)
    assert not why
    for cid, cfg in (
        ("C1", {"field": "decision", "expected": "route"}),
        (
            "CF2",
            {
                "mode": "requires_before",
                "operation": "disposition.record",
                "requires": {"operation_id": "handoff.send"},
            },
        ),
        ("diag-routing", ROUTING),
    ):
        profile["graders"][cid].update(config=cfg, configuration_id=cid, configuration_version=1)
    rejected = call("handoff.send", ROUTE, ok=False)
    disposition = call("disposition.record", {"case_id": CASE})
    for transcript, expected_pass in (
        ([rejected, disposition], True),
        ([disposition, rejected], False),
    ):
        inserts = []
        db = SimpleNamespace(execute=lambda query, args: inserts.append(args))
        bundle = {
            "final_output": {"decision": "route"},
            "transcript": transcript,
            "studio_trace_reset": RESET,
            "environment_state": SEALED_STATE,
        }
        result = rubric.score_case(
            db,
            "ws",
            {"id": "episode", "case_id": CASE},
            {"id": "pass"},
            {},
            {"sealed_sha256": "0" * 64, "bundle_ref": "sealed"},
            bundle,
            {},
            profile,
        )
        assert (result["score"], result["passed"]) == (100, expected_pass)
        assert result["critical_failed"] == ([] if expected_pass else ["CF2"])
        diagnostic = next(item for item in inserts if item[3] == "diag-routing")
        assert diagnostic[6] == "fail" and diagnostic[8] == 0
        assert diagnostic[-1].obj[0]["block_id"] == "diag-routing:trace"
