from copy import deepcopy
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID, uuid5

from anvil.rlgym.live import approvals, replay_meter
from anvil.rlgym.plugins.contract import jcs_sha256


def _native_transcript():
    commands = [
        {"name": "submit_plan", "arguments": {"steps": ["read:case"]}, "result": {"ok": True}},
        {
            "name": "read_case",
            "arguments": {"case_id": "case-1"},
            "result": {"fields": ["case status"]},
            "sequence": 1,
        },
        {
            "name": "submit_check",
            "arguments": {"status": "complete"},
            "result": {"ok": True},
        },
    ]
    sealed = [{"sequence": 1, "clock_now": "2026-12-08T10:01:20+00:00"}]
    return "case-1", commands, sealed, {"opened": "2026-12-08T10:01:00+00:00"}


def test_req_g4_counts_pinned_bpe_from_real_replayed_frames_and_prices_all_four():
    turns = replay_meter.count_turns(*_native_transcript())
    assert turns == replay_meter.count_turns(*_native_transcript())
    assert len(turns) == 12
    seen = {turn.price.catalog_version for turn in turns}
    assert seen == {
        "claude-haiku-5.5-live@12",
        "deep-seek@1",
        "moon-shot-kimi@1",
        "qwen-4-max@1",
    }
    samples = [turn for turn in turns if turn.price.catalog_version == "claude-haiku-5.5-live@12"]
    assert [(turn.tokens_in, turn.tokens_out) for turn in samples] == [(30, 20), (61, 22), (96, 18)]
    assert [turn.latency_ms for turn in samples] == [0, 20000, 0]
    assert all(
        turn.approximate_tokenizer and turn.tokenizer_sha256 == replay_meter.TOKENIZER_SHA256
        for turn in turns
    )
    assert approvals.call_cost(samples[0].price.prices(), samples[0]) == Decimal("0.000013")


def test_req_g4_replay_meter_refuses_missing_and_backward_event_clock():
    case_id, commands, sealed, clock = _native_transcript()
    assert replay_meter.count_turns(case_id, commands, sealed, {}) == ()
    assert replay_meter.count_turns(case_id, commands, [], clock) == ()
    assert (
        replay_meter.count_turns(
            case_id,
            commands,
            [{"sequence": 1, "clock_now": "2026-12-08T10:00:59+00:00"}],
            clock,
        )
        == ()
    )


def _issued_review_transcript(episode, *, forged=False):
    opening = "2026-12-08T10:01:00+00:00"
    review = str(uuid5(UUID(episode), "submit_for_review:1"))
    actual = str(uuid5(UUID(episode), "unknown_effect:1")) if forged else review
    commands = [
        {
            "name": "case.submit_for_review",
            "arguments": {"case_id": "case-1"},
            "result": {
                "status": "completed",
                "review_id": actual,
                "record": {"case_id": "case-1", "review_id": actual, "status": "pending_review"},
            },
            "sequence": 1,
        },
        {
            "name": "case.read_review_status",
            "arguments": {"case_id": "case-1", "review_id": actual},
            "result": {"status": "completed", "review": {"status": "approved"}},
            "sequence": 2,
        },
    ]
    sealed = [
        {
            "sequence": command["sequence"],
            "operation_id": command["name"],
            "episode_id": episode,
            "state": "completed",
            "clock_now": opening,
            "arguments_sha256": jcs_sha256(command["arguments"]),
            "output_sha256": jcs_sha256(command["result"]),
        }
        for command in commands
    ]
    return ("case-1", commands, sealed, {"opened": opening})


def test_req_g4_a206_diagnostic_meter_projects_only_exact_issued_review_identifiers():
    first = _issued_review_transcript("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    second = _issued_review_transcript("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    altered = _issued_review_transcript("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", forged=True)
    original = deepcopy(first)
    assert replay_meter.count_turns(*first) != replay_meter.count_turns(*second)
    before = replay_meter.count_turns(*first, diagnostic_identity_projection=True)
    assert before == replay_meter.count_turns(*second, diagnostic_identity_projection=True)
    assert before != replay_meter.count_turns(*altered, diagnostic_identity_projection=True)
    second[2][0]["output_sha256"] = "f" * 64
    assert before != replay_meter.count_turns(*second, diagnostic_identity_projection=True)
    assert first == original


def test_req_g4_a206_independent_native_ids_leave_only_the_authorized_pricing_turn_changed():
    first = _issued_review_transcript("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    second = _issued_review_transcript("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    baseline = replay_meter.count_turns(*first, diagnostic_identity_projection=True)
    perturbed = replay_meter.count_turns(
        *second, diagnostic_identity_projection=True, price_control=True
    )
    changed = [
        (before, after)
        for before, after in zip(baseline, perturbed, strict=True)
        if before != after
    ]
    assert len(changed) == 4
    assert all(
        before.number == after.number == 2
        and before.latency_ms == after.latency_ms == 0
        and before.tokenizer_sha256 == after.tokenizer_sha256
        and before.price == after.price
        and before.tokens_in < after.tokens_in
        and before.tokens_out == after.tokens_out
        for before, after in changed
    )


def test_req_g4_meter_pins_are_fail_closed_and_no_ledger_write_for_unavailable(monkeypatch):
    monkeypatch.setattr(replay_meter, "_tokenizer", lambda: None)
    assert replay_meter.count_turns(*_native_transcript()) == ()
    record = Mock()
    monkeypatch.setattr(approvals, "record", record)
    replay_meter.persist(Mock(), "ws", "run-0001", "episode", ())
    record.assert_not_called()


def test_req_g4_replay_metric_times_use_the_clock_and_qualified_actor_events():
    _, commands, _, clock = _native_transcript()
    first = {
        "sequence": 1,
        "clock_now": "2026-12-08T10:01:20+00:00",
        "metric_observation": {"schema": "rlgym.metric-events.v1", "validation": "valid"},
    }
    assert replay_meter.timing_evidence(commands, [first], clock)["first_valid_ms"] == 0
    wait = {**first, "sequence": 2, "clock_now": "2026-12-08T10:01:50+00:00"}
    complete = {
        **first,
        "sequence": 3,
        "clock_now": "2026-12-08T10:02:00+00:00",
        "metric_observation": {
            "schema": "rlgym.metric-events.v1",
            "validation": "valid",
            "completion_kind": "case.route",
        },
    }
    commands += [{"name": "case.route", "sequence": 3}]
    result = replay_meter.timing_evidence(commands, [first, wait, complete], clock)
    assert result["completion_ms"] == {"case.route": 60_000}
    assert result["first_valid_ms"] == 0

    # A harness wait is never credited as actor completion.
    result = replay_meter.timing_evidence(commands[:3], [first, wait, complete], clock)
    assert result["completion_ms"] == {}
    unknown = {**first, "metric_observation": {}}
    result = replay_meter.timing_evidence(commands, [unknown, wait, complete], clock)
    assert result["first_action_status"] == "missing_validation"
    assert result["first_valid_ms"] is None
    assert replay_meter.timing_evidence(commands, [first, wait, complete], {}) == {}


def test_req_g4_scripted_estimate_requires_exact_studio_plan_and_dry_run_pin():
    from copy import deepcopy

    from anvil.rlgym.plugins.contract import jcs_sha256

    plan = replay_meter.studio_plan()
    plan_sha = "fe3cf02137781789a294cf231693b1b33c6d9220647b905090fb1cd69972193d"
    assert jcs_sha256(plan) == plan_sha
    source = "a" * 64
    descriptor = {"plan": plan, "plan_sha256": plan_sha, "manifest_sha256": source}
    tables = {
        "source_pins": {"dry_run": source},
        "ordinary_compile": {
            "metric_coverage": {"E13": "measured"},
            "scripted_ledger": descriptor,
        },
    }
    projection = {"status": "verified", "plan_sha256": plan_sha, "manifest_sha256": source}
    assert replay_meter.studio_plan_provenance(tables) == projection
    assert replay_meter.verified_report_meter(projection) == (
        replay_meter.TOKENIZER_NAME,
        replay_meter.TOKENIZER_SHA256,
        True,
    )
    bad_tables = deepcopy(tables)
    bad_tables["ordinary_compile"]["scripted_ledger"]["plan"]["tokenizer"]["approximate"] = 1
    bad_tables["ordinary_compile"]["scripted_ledger"]["plan_sha256"] = jcs_sha256(
        bad_tables["ordinary_compile"]["scripted_ledger"]["plan"]
    )
    assert replay_meter.studio_plan_provenance(bad_tables) == {"status": "unavailable"}
    assert replay_meter.studio_plan_provenance({}) == {"status": "unavailable"}
    assert replay_meter.studio_plan_provenance(
        {**tables, "source_pins": {"dry_run": "b" * 64}}
    ) == {"status": "unavailable"}
    assert replay_meter.verified_report_meter({**projection, "plan_sha256": "b" * 64}) is None


def test_req_rp1_a136_pricing_control_changes_only_final_measured_prompt_across_price_cards():
    args = _native_transcript()
    baseline = replay_meter.count_turns(*args)
    comparison = replay_meter.count_turns(*args, price_control=True)
    assert comparison[:8] == baseline[:8]
    for before, after in zip(baseline[8:], comparison[8:], strict=True):
        assert before.price == after.price
        assert before.latency_ms == after.latency_ms
        assert before.tokens_out == after.tokens_out
        assert before.tokens_in < after.tokens_in
        assert before.transcript_sha256 != after.transcript_sha256
        assert approvals.call_cost(before.price.prices(), before) < approvals.call_cost(
            after.price.prices(), after
        )
    assert replay_meter.count_turns(*args) == baseline
