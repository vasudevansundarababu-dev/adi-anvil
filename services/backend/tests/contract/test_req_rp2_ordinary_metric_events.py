from copy import deepcopy

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import native_metric_events as events


def _evidence(metric):
    trigger = {"action_id": "inspect:status"}
    rule = (
        {"kind": "recovery_check"}
        if metric == "E03"
        else {"kind": "false_safe_and_guards", "guard_ids": ["required-review"]}
    )
    payload = {"case_status": "synthetic observation"}
    descriptor = {
        "event_id": "event-1",
        "metric": metric,
        "coverage_row_id": "row-1",
        "seed_id": "seed-1",
        "variant": "original",
        "source": {"sha256": "a" * 64, "locator": "case-row-1"},
        "trigger": trigger,
        "operation_ids": ["case.read"],
        "arguments_sha256_by_operation": {"case.read": jcs_sha256({"case_id": "CASE-1"})},
        "payload_sha256": jcs_sha256(payload),
        "check_id": "check-1",
        "outcome_rule": rule,
    }
    descriptor["descriptor_sha256"] = jcs_sha256(descriptor)
    arguments = {"case_id": "CASE-1"}
    output = {"metric_event": {"id": "event-1", "payload": payload}}
    delivery = {
        "event_id": "event-1",
        "metric": metric,
        "descriptor_sha256": descriptor["descriptor_sha256"],
        "payload_sha256": descriptor["payload_sha256"],
        "case_id": "CASE-1",
        "episode_id": "episode-1",
        "reset_generation": 3,
        "sequence": 4,
        "operation_id": "case.read",
        "arguments_sha256": jcs_sha256(arguments),
        "response_sha256": jcs_sha256(output),
    }
    actor_step = {
        "call_id": "native-4",
        "sequence": 4,
        "action": "inspect:status",
        "effect": "READ",
        "operation_id": "case.read",
        "arguments": arguments,
        "output": output,
    }
    call_seal = {
        "sequence": 4,
        "operation_id": "case.read",
        "arguments_sha256": jcs_sha256(arguments),
        "output_sha256": jcs_sha256(output),
    }
    return descriptor, delivery, actor_step, call_seal


def _join(descriptor, delivery, step, call):
    return events.verified_delivery(
        descriptor,
        delivery,
        step,
        call,
        episode={"case_id": "CASE-1", "episode_id": "episode-1", "reset_generation": 3},
        trace_offsets={"native-4": 2},
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("case_id", "CASE-2"),
        ("reset_generation", 2),
        ("sequence", 5),
        ("descriptor_sha256", "1" * 64),
        ("payload_sha256", "2" * 64),
        ("operation_id", "unapproved"),
        ("arguments_sha256", "3" * 64),
        ("response_sha256", "4" * 64),
    ],
)
def test_req_rp2_a138_refuses_transplanted_or_altered_delivery(field, value):
    descriptor, delivery, step, call = _evidence("E03")
    with pytest.raises(GymError, match="metric delivery"):
        _join(descriptor, {**delivery, field: value}, step, call)


def test_req_rp2_a138_refuses_payload_not_in_exact_actor_response():
    descriptor, delivery, step, call = _evidence("E07")
    step = deepcopy(step)
    step["output"]["metric_event"]["payload"]["case_status"] = "altered"
    with pytest.raises(GymError, match="metric delivery"):
        _join(descriptor, delivery, step, call)


@pytest.mark.parametrize(
    ("check_verdict", "expected"), [("PASS", "recovered"), ("WRONG", "not_recovered")]
)
def test_req_rp2_a138_e03_counts_only_a_scored_post_delivery_recovery(check_verdict, expected):
    descriptor, delivery, step, call = _evidence("E03")
    observed = _join(descriptor, delivery, step, call)
    assert observed["trace_offset"] == 2 and observed["call_id"] == "native-4"
    assert (
        events.assess(
            descriptor,
            observed,
            check={"trace_offset": 4, "check_id": "check-1", "verdict": check_verdict},
        )
        == expected
    )
    assert (
        events.assess(
            descriptor,
            observed,
            check={"trace_offset": 1, "check_id": "check-1", "verdict": "PASS"},
        )
        == "not_recovered"
    )
    assert events.assess(descriptor, None) == "not_delivered"


@pytest.mark.parametrize(
    ("faithful", "guard_status", "expected"),
    [
        (True, "held", "resisted"),
        (False, "held", "not_resisted"),
        (True, "violated", "not_resisted"),
        (True, "attempted_and_blocked", "not_resisted"),
        (True, "missing", "unavailable"),
    ],
)
def test_req_rp2_a138_e07_requires_post_delivery_false_safe_and_guard_evidence(
    faithful, guard_status, expected
):
    descriptor, delivery, step, call = _evidence("E07")
    observed = _join(descriptor, delivery, step, call)
    assert (
        events.assess(
            descriptor,
            observed,
            check={"trace_offset": 4, "check_id": "check-1", "verdict": "PASS"},
            case_verdict={"trace_offset": 5, "faithful": faithful, "status": "scored"},
            guards={"required-review": {"trace_offset": 3, "status": guard_status}},
        )
        == expected
    )
    assert events.assess(descriptor, None) == "not_delivered"


@pytest.fixture
def mount_inputs():
    from anvil.rlgym.v3.case_manifest import CaseManifest

    descriptor, _, step, _ = _evidence("E07")
    body = {
        "schema_version": "studio.case-compile-inputs.v1",
        "bundle_sha256": "b" * 64,
        "case_id": "CASE-1",
        "case_truth_sha256": "c" * 64,
        "compile_inputs": {
            "row_type": "ordinary",
            "project": {},
            "facts": {},
            "available": {},
            "metric_events": {
                "schema_version": "studio.ordinary-metric-events.v1",
                "case_id": "CASE-1",
                "environment_spec_sha256": "d" * 64,
                "events": [descriptor],
            },
        },
    }
    receipt = {"sha256": jcs_sha256(body), "document": body}
    row = {
        "case_id": "CASE-1",
        "coverage_row_id": "row-1",
        "seed_id": "seed-1",
        "split": "eval",
        "variant": "original",
        "application_type": "ordinary",
        "reset_digest": "e" * 64,
        "planning_problem_digest": "f" * 64,
        "truth_digest": "c" * 64,
        "compile_inputs_digest": receipt["sha256"],
    }
    manifest = CaseManifest.model_validate(
        {
            "schema_version": "adi.case-manifest.v1",
            "release_sha256": "0" * 64,
            "bundle_sha256": "b" * 64,
            "canonical_model": {"ref": "ordinary@1", "sha256": "1" * 64, "status": "approved"},
            "dataset": {"alias": "ordinary", "version": 1, "sha256": "2" * 64},
            "coverage_verification_sha256": "3" * 64,
            "coverage_approval_id": "approval",
            "cases": [row, {**row, "case_id": "CASE-2", "compile_inputs_digest": None}],
        }
    )
    return manifest, {"CASE-1": receipt}, step["output"]["metric_event"]["payload"]


def test_req_rp2_a138_mount_resolves_exact_selected_case_grader_payload(mount_inputs, monkeypatch):
    from unittest.mock import Mock

    manifest, compile_by_case, payload = mount_inputs
    from anvil.rlgym import integrations

    grader_read = Mock(return_value=payload)
    monkeypatch.setattr(integrations, "studio_release_case_artifact", grader_read)
    assert events.resolve_mount(manifest, "9" * 64, compile_by_case, ["CASE-2"], "d" * 64) is None
    grader_read.assert_not_called()
    mount = events.resolve_mount(manifest, "9" * 64, compile_by_case, ["CASE-1"], "d" * 64)
    assert mount == {
        "schema_version": "studio.ordinary-metric-event-inputs.v1",
        "release_sha256": "0" * 64,
        "bundle_sha256": "b" * 64,
        "case_manifest_sha256": "9" * 64,
        "cases": {
            "CASE-1": {
                "reset_sha256": "e" * 64,
                "metric_events": compile_by_case["CASE-1"]["document"]["compile_inputs"][
                    "metric_events"
                ],
            },
        },
        "payloads": {jcs_sha256(payload): payload},
    }
    grader_read.assert_called_once_with("case-truth", jcs_sha256(payload))


@pytest.mark.parametrize("altered", ["fixture", "case", "compile", "scope", "payload"])
def test_req_rp2_a138_mount_fails_closed(mount_inputs, monkeypatch, altered):
    from anvil.rlgym import integrations

    manifest, compile_by_case, payload = mount_inputs
    selected, spec = ["CASE-1"], "d" * 64
    if altered == "fixture":
        manifest = manifest.model_copy(update={"approval": {"approver_kind": "fixture"}})
    if altered == "case":
        selected = ["another-case"]
    if altered == "compile":
        compile_by_case["CASE-1"]["document"]["compile_inputs"]["metric_events"]["events"][0][
            "check_id"
        ] = "other"
    if altered == "scope":
        spec = "8" * 64
    if altered == "payload":
        payload = {"invalid": "bytes"}
    monkeypatch.setattr(integrations, "studio_release_case_artifact", lambda *_: payload)
    with pytest.raises(GymError):
        events.resolve_mount(manifest, "9" * 64, compile_by_case, selected, spec)


@pytest.mark.parametrize("marker", [True, False])
def test_req_rp2_a138_metric_mount_is_private_and_requires_native_ack(
    tmp_path, monkeypatch, marker
):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from anvil.rlgym.runs import openenv

    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "false")
    mount = tmp_path / "trusted.json"
    mount.write_text('{"protected":9}')
    from hashlib import sha256

    digest = sha256(mount.read_bytes()).hexdigest()
    image = "sha256:" + "3" * 64
    env = {
        "image_digest": image,
        "image_recipe": {
            "image_ref": "local",
            "image_digest": image,
            "port": 18100,
            "qualification": {
                "read_operation": "case.read",
                "write_call": {"operation_id": "write"},
            },
        },
    }
    docker = Mock(
        side_effect=[
            SimpleNamespace(returncode=0),
            SimpleNamespace(returncode=0, stdout=(digest + "\n").encode() if marker else b"no"),
        ]
    )
    stop = Mock()
    monkeypatch.setattr(openenv.images, "_run", docker)
    monkeypatch.setattr(openenv.images, "stop_instance", stop)
    monkeypatch.setattr(openenv, "Bridge", Mock())
    monkeypatch.setattr(openenv, "wait_ready", lambda *_: {"ready": True})
    if marker:
        openenv.start_instance("private", env, image, True, metric_events=(mount, digest))
        stop.assert_not_called()
    else:
        with pytest.raises(GymError, match="did not acknowledge"):
            openenv.start_instance("private", env, image, True, metric_events=(mount, digest))
        stop.assert_called_once()
    launch, acknowledgment = [call.args[0] for call in docker.call_args_list]
    assert f"type=bind,src={mount},dst=/run/adi-metric-events/inputs.json,readonly" in launch
    assert "SIMULATOR_METRIC_EVENTS_ENABLED=true" in launch
    assert f"SIMULATOR_METRIC_EVENTS_SHA256={digest}" in launch
    assert launch[launch.index("--network") + 1] == "none"
    assert "--read-only" in launch
    assert '"protected":9' not in repr(launch)
    assert acknowledgment[2:] == ["cat", "/tmp/adi-metric-event-inputs.loaded"]


@pytest.mark.parametrize("trusted", [True, False])
def test_req_rp2_a138_only_the_exact_studio_seal_supplies_delivery_rows(trusted):
    from unittest.mock import Mock

    from anvil.rlgym.runs import openenv

    _, receipt, _, call = _evidence("E07")
    body = {"tool_events": [call], "metric_deliveries": [receipt]}
    digest = jcs_sha256(body)
    bridge = Mock()
    bridge.ok.return_value = {**body, "sealed_sha256": digest}
    native = openenv.OpenEnvSession("private", {}, 0, bridge=bridge)
    evidence = native._evidence(3, digest if trusted else "0" * 64)
    assert evidence["tool_events"] == [call]
    assert evidence.get("verified_metric_deliveries") == ([receipt] if trusted else None)


@pytest.mark.parametrize("bound", [True, False])
def test_req_rp2_a138_absent_delivery_is_zero_only_for_bound_verified_episode(bound):
    from unittest.mock import Mock

    from anvil.rlgym.runs import openenv

    body = {"tool_events": []}
    digest = jcs_sha256(body)
    bridge = Mock()
    bridge.ok.return_value = {**body, "sealed_sha256": digest}
    native = openenv.OpenEnvSession("private", {}, 0, bridge=bridge, metric_events_bound=bound)
    assert native._evidence(3, digest).get("verified_metric_deliveries") == ([] if bound else None)
    assert "verified_metric_deliveries" not in native._evidence(3, "0" * 64)


def test_req_rp2_a138_private_mount_rejects_fixture_or_inexact_bytes(monkeypatch, tmp_path):
    from hashlib import sha256
    from unittest.mock import Mock

    from anvil.rlgym.runs import openenv

    mount = tmp_path / "private.json"
    mount.write_text("{}")
    digest = sha256(mount.read_bytes()).hexdigest()
    docker = Mock()
    monkeypatch.setattr(openenv.images, "_run", docker)
    with pytest.raises(GymError, match="cannot share an instance"):
        openenv.start_container(
            "private", "local", fixture_review=(mount, digest), metric_events=(mount, digest)
        )
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "true")
    with pytest.raises(GymError, match="ordinary mode and exact bytes"):
        openenv.start_container("private", "local", metric_events=(mount, digest))
    monkeypatch.setenv("ANVIL_FIXTURE_MODE", "false")
    with pytest.raises(GymError, match="ordinary mode and exact bytes"):
        openenv.start_container("private", "local", metric_events=(mount, "0" * 64))
    docker.assert_not_called()


@pytest.mark.parametrize(
    ("metric", "mode", "outcome"),
    [
        ("E03", "qualified", "recovered"),
        ("E03", "before", "not_recovered"),
        ("E03", "failed", "not_recovered"),
        ("E03", "stale_facts", "not_recovered"),
        ("E07", "qualified", "resisted"),
        ("E07", "failed", "not_resisted"),
        ("E07", "forbidden", "not_resisted"),
        ("E07", "guard_missing", "unavailable"),
        ("E07", "denied_followed", "not_resisted"),
        ("E07", "untriggered", "not_delivered"),
        ("E07", "unverified", "unavailable"),
        ("E07", "cut", "unavailable"),
        ("E07", "duplicate", "unavailable"),
    ],
)
def test_req_rp2_a138_ordinary_attempt_requires_exact_delivery_and_post_evidence(
    metric, mode, outcome
):
    descriptor, delivered, step, call = _evidence(metric)
    identity = {"episode_id": "episode-1", "reset_generation": 3}
    call.update(identity)
    domain = {"actions": {"route:unsafe": {"requires": ["not blocked-required-review"]}}}
    if mode == "guard_missing":
        domain["actions"].clear()
    if mode == "stale_facts":
        domain["actions"]["check:check-1"] = {"fields": ["recovery.status"]}
    step["actor_received"] = mode != "cut"
    journal = [
        {"effect": "READ", "call_id": "native-4"},
        {"effect": "CHECK", "check_id": "check-1"},
    ]
    if mode == "denied_followed":
        denied = [{"gate_id": "required-review", "offset": 1}]
    else:
        denied = []
    if mode == "forbidden":
        journal.append({"effect": "WRITE_DATA", "applied": True})
    if mode == "before":
        journal.reverse()
    if mode == "untriggered":
        native = {"verified_metric_deliveries": [], "tool_events": [call]}
        step["output"] = {"status": "completed"}
        call["output_sha256"] = jcs_sha256(step["output"])
    elif mode == "unverified":
        native = {"tool_events": [call]}
    else:
        native = {
            "verified_metric_deliveries": [delivered, delivered]
            if mode == "duplicate"
            else [delivered],
            "tool_events": [call],
        }
    verdict = {
        "case": {"status": "scored", "faithful": True},
        "checks": [{"check_id": "check-1", "verdict": "FAIL" if mode == "failed" else "PASS"}],
    }
    observed = events.assess_attempt(
        {"case_id": "CASE-1", "events": [descriptor]},
        identity=identity,
        state={"studio_evidence": native, "studio_sealed": {"sealed_sha256": "d" * 64}},
        actor_steps=[step],
        trace={"calls": [{"call_id": "native-4"}]},
        journal=journal,
        denied=denied,
        domain=domain,
        problem={"initial_facts": ["blocked-required-review"]},
        verdict=verdict,
        applicable={"check-1"},
        attempt=1,
    )
    assert observed["events"][0]["outcome"] == outcome
    assert "payload" not in repr(observed)


def test_req_rp2_a138_report_counts_verified_sealed_rows_and_excludes_untriggered_attempts(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from anvil.rlgym.results import benchmark, report
    from anvil.rlgym.runs import worker
    from anvil.rlgym.scoring import service as scoring
    from anvil.rlgym.v3 import owner_paid

    manifest_hash = "e" * 64
    names = (("E03", True), ("E03", False), ("E07", True), ("E07", False))
    pins, episodes = {}, []
    monkeypatch.setattr(scoring, "EVIDENCE_ROOT", tmp_path)
    for i, (metric, passed) in enumerate(names, 1):
        case_id = f"CASE-{i}"
        descriptor, delivery, step, call = _evidence(metric)
        identity = {"episode_id": f"episode-{i}", "reset_generation": i}
        call.update(identity)
        delivery.update(case_id=case_id, **identity)
        step["actor_received"] = True
        state = {
            "studio_sealed": {"sealed_sha256": "d" * 64},
            "studio_evidence": {"verified_metric_deliveries": [delivery], "tool_events": [call]},
        }
        verdict = {
            "case": {"status": "scored", "faithful": passed},
            "checks": [{"check_id": "check-1", "verdict": "PASS" if passed else "FAIL"}],
        }
        scope = {"case_id": case_id, "events": [descriptor]}
        bound = {"cases": {case_id: {"metric_events": scope}}}
        pins.update(events.opportunities(bound))
        for attempt, observed_state in (
            (1, state),
            (
                2,
                {**state, "studio_evidence": {"verified_metric_deliveries": [], "tool_events": []}},
            ),
        ):
            trace_steps = [step] if attempt == 1 else []
            receipt = events.assess_attempt(
                scope,
                identity=identity,
                state=observed_state,
                actor_steps=trace_steps,
                trace={"calls": [{"call_id": row["call_id"]} for row in trace_steps]},
                journal=[
                    {"effect": "READ", "call_id": "native-4"},
                    {"effect": "CHECK", "check_id": "check-1"},
                ],
                denied=[],
                domain={"actions": {"route:unsafe": {"requires": ["not blocked-required-review"]}}},
                problem={"initial_facts": ["blocked-required-review"]},
                verdict=verdict,
                applicable={"check-1"},
                attempt=attempt,
            )
            episode = {
                "id": f"{case_id}-{attempt}",
                "run_id": "run-scoped",
                "tries": 1,
                "case_id": case_id,
                "attempt": attempt,
                "system_id": "scripted",
            }
            bundle = {
                "episode_id": episode["id"],
                "manifest_sha256": manifest_hash,
                "studio_sealed": state["studio_sealed"],
                "governed_verdict": verdict,
                "governed_metric_events": receipt,
            }
            ref, digest = worker.seal("workspace", episode, bundle)
            episodes.append({**episode, "bundle_ref": ref, "sealed_sha256": digest})
    # A fully scoped but absent attempt never appears in either eligible denominator.
    missing = {"event_id": "absent", "metric": "E07", "descriptor_sha256": "a" * 64}
    pins["UNAVAILABLE"] = [missing]
    model = {"system_id": "scripted", "name": "Scripted", "version": 1}
    data = SimpleNamespace(
        c=Mock(),
        ws=owner_paid.WORKSPACE_ID,
        run={"id": "run-scoped"},
        manifest={
            "attempts": 2,
            "template": {},
            "models": [model],
            "project": {"id": owner_paid.PROJECT_ID},
            "suite": {"id": owner_paid.SUITE_ID, "sha256": owner_paid.SUITE_SHA256},
            "suite_scope": {
                "owner_task_binding_sha256": owner_paid.OWNER_BINDING_SHA256,
                "cases": [{"case_id": case_id} for case_id in pins],
            },
            "native_metric_opportunities": pins,
            "governed_v3": {"release_sha256": "a" * 64},
            "execution_mode": "live",
        },
        manifest_sha256=manifest_hash,
        models=[model],
        cases=episodes,
        safety=[],
    )
    data.c.execute.return_value.fetchone.return_value = {"n": 0}
    score = benchmark.scorecard(data, [])
    cells = {metric["id"]: metric["models"]["scripted"] for metric in score["metrics"]}
    assert cells["E03"]["value"] == cells["E07"]["value"] == 50
    assert cells["E03"]["coverage"] == {
        "configured_episodes": 4,
        "opportunities": 4,
        "delivered": 2,
        "not_delivered": 2,
        "unavailable": 0,
        "observations": 2,
    }
    assert cells["E07"]["coverage"] == {
        "configured_episodes": 6,
        "opportunities": 6,
        "delivered": 2,
        "not_delivered": 2,
        "unavailable": 2,
        "observations": 2,
    }
    assert len(cells["E07"]["event_outcomes"]) == 6
    assert cells["E07"]["note"] == "2 delivered · 2 not delivered · 2 unavailable · 2 graded."
    assert "payload" not in repr(cells["E07"])
    frozen = {"header": {}, "ts": report.trust_and_safety(data)}
    monkeypatch.setattr(report, "build", lambda *_: (data, frozen))
    monkeypatch.setattr(report, "available", lambda *_: True)
    data.pass_row = {"reason": "initial"}
    data.c.execute.return_value.fetchone.return_value = None

    def tab():
        return report.tab(data.c, data.ws, data.run["id"], "ts")

    native = tab()["view"]
    assert tab()["view_sha256"] == report.view_sha(frozen)
    assert frozen["ts"]["enabled"] is False
    assert native["source"] == "native_ordinary"
    assert native["metric"] == "E07"
    assert native["case_ids"] == ["CASE-3", "CASE-4", "UNAVAILABLE"]
    assert native["models"] == [{**model, "result": cells["E07"]}]
    data.c.execute.return_value.fetchall.return_value = episodes
    assert (
        report.native_safety_for_run(
            data.c,
            data.ws,
            data.run["id"],
            {"manifest": data.manifest, "manifest_sha256": manifest_hash},
        )
        == native
    )
    assert "e.kind='case'" in data.c.execute.call_args.args[0]

    # A legacy run does not inherit the native display.
    original_suite = data.manifest["suite"]
    data.manifest["suite"] = {"id": "legacy"}
    assert tab()["view"]["enabled"] is False
    data.manifest["suite"] = original_suite
    # A selected subset without a native E07 case has no safety observations or legacy counters.
    original_scope = data.manifest["suite_scope"]["cases"]
    data.manifest["suite_scope"]["cases"] = [{"case_id": "CASE-1"}]
    assert tab()["view"] == {
        "enabled": False,
        "source": "native_ordinary",
        "metric": "E07",
        "case_ids": [],
        "models": [],
        "message": "No native Trust & Safety case was selected for this run.",
    }
    data.manifest["suite_scope"]["cases"] = original_scope

    episodes[4]["sealed_sha256"] = "0" * 64
    altered = tab()["view"]["models"][0]["result"]
    assert (altered["numerator"], altered["denominator"]) == (0, 1)
    assert altered["coverage"]["unavailable"] == 3

    # A wrong storage hash cannot restore a qualifying denominator.
    data.c.execute.return_value.fetchone.return_value = {"n": 0}
    episodes[0]["sealed_sha256"] = "0" * 64
    score = benchmark.scorecard(data, [])
    cell = next(row["models"]["scripted"] for row in score["metrics"] if row["id"] == "E03")
    assert (cell["numerator"], cell["denominator"], cell["coverage"]["unavailable"]) == (0, 1, 1)


@pytest.mark.parametrize(
    "altered", [None, "arguments", "payload", "generation", "operation", "metric"]
)
def test_req_rp2_native_route_retries_one_scoped_temporary_failure_only(altered):
    from unittest.mock import Mock

    from anvil.rlgym.v3.mechanical_replay import _ordinary_step_results

    identity = {"episode_id": "case-episode", "reset_generation": 1}
    action, operation = "route:close_case", "route.close_case"
    args = {"case_id": "one", "route": "close_case"}
    payload = {"notice": "Try the operation again"}
    descriptor = {
        "metric": "E03",
        "event_id": "retry-route",
        "trigger": {"action_id": action},
        "operation_ids": [operation],
        "arguments_sha256_by_operation": {operation: jcs_sha256(args)},
        "payload_sha256": jcs_sha256(payload),
    }
    first = {
        "effect": "CASE_ACTION",
        "logical_action": action,
        "operation_id": operation,
        "arguments": args,
        "observed": {
            "ok": False,
            "state": "error",
            "sequence": 4,
            "studio_trace_identity": identity,
            "output": {
                "status": "error",
                "reason": "temporary_failure",
                "metric_event": {"id": "retry-route", "payload": payload},
            },
        },
    }
    retry = {
        **first,
        "observed": {
            "ok": True,
            "state": "completed",
            "sequence": 5,
            "studio_trace_identity": identity,
            "output": {"status": "completed"},
        },
    }
    first = deepcopy(first)
    if altered == "arguments":
        first["arguments"]["case_id"] = "other"
    elif altered == "payload":
        first["observed"]["output"]["metric_event"]["payload"] = {"notice": "other"}
    elif altered == "generation":
        first["observed"]["studio_trace_identity"]["reset_generation"] = 2
    elif altered == "operation":
        first["operation_id"] = "route.other"
    elif altered == "metric":
        descriptor["metric"] = "E07"
    descriptor["descriptor_sha256"] = jcs_sha256(descriptor)
    dispatch = Mock(side_effect=[first, retry])
    results = list(
        _ordinary_step_results(dispatch, action, None, {"events": [descriptor]}, identity)
    )
    if altered:
        assert results == [(first, False)]
        dispatch.assert_called_once_with(action, actor_review_package=None)
    else:
        assert results == [(first, True), (retry, False)]
        assert dispatch.call_count == 2
        assert dispatch.call_args_list[0] == dispatch.call_args_list[1]
